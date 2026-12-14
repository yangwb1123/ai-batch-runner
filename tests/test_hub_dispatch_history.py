"""Persisted turn history over real Hub stores and authenticated HTTP."""

import json
from contextlib import closing
from dataclasses import replace
from urllib.parse import urlencode

import pytest

from pbatch import hub_dispatch_history, hub_turn_query
from pbatch.hub_errors import HubAccessError
from pbatch.hub_service import HubService, PREFIX
from pbatch.hub_store import HubStore
from pbatch.hub_store_helpers import HubStoreError
from test_hub_auth import signed
from test_hub_http import hub
from test_hub_task_sessions import principal, session, task_store, turn
from test_hub_web import web_env
from test_hub_web_control import authenticated, control
from test_hub_web_read_grants import readers

PATH = "/dispatch-history"
WEB = "/web/api" + PATH
FIELDS = {"instance_id", "session_id", "turn_id", "project_id", "name", "state", "created_at", "updated_at"}


def page(store, query=None, user=None):
    return HubService(store).dispatch("GET", PREFIX + PATH, query or {}, {}, user or principal())[1]


def test_history_pages_older_and_active_turns_by_created_time_only(task_store):
    first = session(task_store, "first")
    other = session(task_store, "other")
    completed = turn(task_store, first, "completed", "private-old-key", 100)
    failed = turn(task_store, other, "failed", "private-failed-key", 200)
    running = turn(task_store, first, "running", "private-live-key", 200)
    with task_store._write() as conn:
        conn.execute("UPDATE hub_turns SET updated_at=300 WHERE turn_id=?", (completed,))
    expected = sorted((failed, running), reverse=True) + [completed]
    result, got = page(task_store, {"limit": "1"}), []
    for index in range(3):
        assert set(result) == {"data", "next_cursor"} and len(result["data"]) == 1
        row = result["data"][0]
        assert set(row) == FIELDS
        assert "private" not in json.dumps(row)
        got.append(row["turn_id"])
        if index < 2:
            result = page(task_store, {"limit": "1", "before": result["next_cursor"]})
    assert got == expected and result["next_cursor"] == ""
    assert result["data"][0] == {
        "instance_id": "alpha", "session_id": first["session_id"], "turn_id": completed,
        "project_id": "Project catalog", "name": "first", "state": "completed",
        "created_at": 100.0, "updated_at": 300.0,
    }


@pytest.mark.parametrize("state,group", [
    ("queued", "active"), ("running", "active"), ("cancel_requested", "active"),
    ("failed", "attention"), ("lost", "attention"), ("interrupted", "attention"),
    ("cancelled", "attention"), ("completed", "completed"),
])
def test_state_groups_reflect_recorded_turn_state(task_store, state, group):
    row = session(task_store, state)
    identifier = turn(task_store, row, state, state)
    assert [item["turn_id"] for item in page(task_store, {"state": group})["data"]] == [identifier]
    for other in {"active", "attention", "completed"} - {group}:
        assert page(task_store, {"state": other}) == {"data": [], "next_cursor": ""}


def test_scope_and_exact_session_join_precede_page_limit(task_store):
    visible = session(task_store, "allowed")
    wanted = turn(task_store, visible, "completed", "wanted", 100)
    wrong_instance = turn(task_store, visible, "failed", "wrong-instance", 900)
    wrong_tenant = turn(task_store, visible, "completed", "wrong-tenant", 900)
    hidden = session(task_store, "denied", instance="beta")
    for index in range(25):
        turn(task_store, hidden, "completed", f"hidden-{index}", 200 + index)
    foreign = session(task_store, "other tenant", tenant="other")
    foreign_turn = turn(task_store, foreign, "completed", "other-tenant", 800)
    with task_store._write() as conn:
        conn.execute("UPDATE hub_turns SET instance_id='beta' WHERE turn_id=?", (wrong_instance,))
        conn.execute("UPDATE hub_turns SET tenant='other' WHERE turn_id=?", (wrong_tenant,))
    visible_rows = page(task_store, {"limit": "1"})
    assert [row["turn_id"] for row in visible_rows["data"]] == [wanted]
    assert visible_rows["next_cursor"] == ""
    assert [row["turn_id"] for row in page(task_store, user=principal(tenant_id="other"))["data"]] == [foreign_turn]
    with pytest.raises(HubAccessError, match="instance access denied"):
        page(task_store, {"instance_id": "beta"})


def test_issued_cursor_rechecks_filters_and_changed_authorized_principal(task_store):
    first = session(task_store, "first")
    for index in range(3):
        turn(task_store, first, "completed", f"cursor-{index}", 100 + index)
    wide = principal(instances=frozenset({"alpha", "beta"}))
    issued = page(task_store, {"limit": "1"}, wide)["next_cursor"]
    assert len(page(task_store, {"before": issued}, wide)["data"]) == 2
    for overrides in ({"state": "completed"}, {"instance_id": "alpha"}):
        with pytest.raises(ValueError, match="filters"):
            page(task_store, {"before": issued, **overrides}, wide)
    for changed in (principal(), replace(wide, tenant_id="other"), replace(wide, subject="other")):
        with pytest.raises(HubAccessError) as exc:
            page(task_store, {"before": issued}, changed)
        assert exc.value.status == 403
    session_cursor = task_store.turn_history("team", first["session_id"], limit=1)["next_cursor"]
    with pytest.raises(ValueError, match="cursor"):
        page(task_store, {"before": session_cursor}, wide)


def test_budget_exhaustion_never_returns_empty_success(task_store, monkeypatch):
    monkeypatch.setattr(hub_turn_query, "QUERY_VM_STEPS", 0)
    with pytest.raises(HubStoreError) as exc:
        page(task_store)
    assert exc.value.status == 503


def test_legacy_database_adds_indexes_without_rewriting_turns(tmp_path):
    path = tmp_path / "hub.sqlite"
    store = HubStore(path)
    try:
        row = session(store, "old")
        identifier = turn(store, row, "completed", "old")
        with store._write() as conn:
            conn.execute("DROP INDEX hub_turns_dispatch")
            conn.execute("DROP INDEX hub_turns_dispatch_instance")
    finally:
        store.close()
    resumed = HubStore(path)
    try:
        assert page(resumed)["data"][0]["turn_id"] == identifier
        with closing(resumed._connect()) as conn:
            indexes = {row["name"] for row in conn.execute("PRAGMA index_list(hub_turns)")}
        assert {"hub_turns_dispatch", "hub_turns_dispatch_instance"} <= indexes
    finally:
        resumed.close()


def test_bearer_transport_is_read_only_and_validates_query_and_headers(hub):
    call, store, _ = hub
    row = session(store, "bearer")
    turn(store, row, "completed", "bearer")
    status, result, _ = call(PATH, token="alpha-reader")
    assert status == 200 and len(result["data"]) == 1
    assert call(PATH, token="outsider")[1] == {"data": [], "next_cursor": ""}
    assert call(PATH, token="alpha")[0] == 403
    for query in ("limit=0", "limit=21", "limit=1&limit=2", "extra=1", "state=running", "state=%FF", "before=%21"):
        assert call(PATH + "?" + query)[0] == 400
    assert call(PATH + "?before=" + "A" * 2049)[0] == 400
    for headers in ({"Idempotency-Key": "denied"}, {"If-Match": "denied"}, {"Content-Length": "1"}):
        assert call(PATH, headers=headers)[0] == 400
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert call(PATH, method=method)[0] == 405


def test_cookie_facade_requires_exact_principal_but_no_write_grant(control, signed):
    call, server, store, _, _ = control
    server.auth.grants = [replace(grant, scopes=frozenset({"agent.instances:read", "agent.sessions:read"}))
                          for grant in server.auth.grants]
    cookie, access = authenticated(call)
    assert access["task_access"] and "agent.sessions:write" not in access["scopes"]
    row = session(store, "web")
    expected = turn(store, row, "cancelled", "web")
    status, _, raw = call(WEB + "?state=attention", cookie=cookie)
    result = json.loads(raw)
    assert status == 200 and result["data"][0]["turn_id"] == expected
    assert set(result["data"][0]) == FIELDS
    assert call(WEB)[0] == 401
    assert call(WEB, cookie=cookie, headers={"If-Match": "deny"})[0] == 400
    assert call(WEB, cookie=cookie, method="POST", headers={"Origin": "https://abr.test"})[0] == 405
    assert call(PREFIX + PATH, cookie=cookie)[0] == 401
    server.auth = server.web.auth = readers(signed[2])
    assert call(WEB, cookie=cookie)[0] == 403


def test_cookie_facade_rechecks_instance_grant_before_sending_fetched_rows(control, monkeypatch):
    call, server, store, _, _ = control
    server.auth.grants = [replace(grant, instances=frozenset({"alpha", "beta"})) for grant in server.auth.grants]
    cookie, _ = authenticated(call)
    beta = session(store, "revoked", instance="beta")
    turn(store, beta, "completed", "revoked")
    original = hub_dispatch_history._read

    def narrow(*args):
        result = original(*args)
        server.auth.grants = [replace(grant, instances=frozenset({"alpha"})) for grant in server.auth.grants]
        return result

    monkeypatch.setattr(hub_dispatch_history, "_read", narrow)
    status, _, body = call(WEB + "?" + urlencode({"instance_id": "beta"}), cookie=cookie)
    assert status == 403 and "data" not in json.loads(body)
    assert json.loads(call(WEB, cookie=cookie)[2]) == {"data": [], "next_cursor": ""}
