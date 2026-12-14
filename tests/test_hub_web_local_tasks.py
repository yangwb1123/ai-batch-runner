"""Fixed-source task metadata via local HTTP and a synthetic signed SSO issuer."""

from __future__ import annotations

import hashlib
import http.client
import json
from contextlib import closing
from pathlib import Path
import re

import pytest

from pbatch import task_center_io
from pbatch.hub_errors import HubAccessError
from pbatch.hub_web import HubWeb
from test_hub_auth import signed
from test_hub_web import web_env
from test_hub_web_http import browser, sign_in
from test_task_center import agent_row, write_rows


ROUTE = "/web/api/local-tasks"
HEADER = "X-ABR-Local-Access"
KEY = "a" * 42 + "A"


@pytest.fixture
def local_config(tmp_path):
    source = tmp_path / "private-project-runtime"
    source.mkdir()
    return {
        "project": "ABR sample project", "data_dir": str(source), "instance_id": "alpha",
        "access_sha256": hashlib.sha256(KEY.encode("ascii")).hexdigest(),
    }


def settings_with_local(settings, local_config):
    return {**settings, "web": {**settings["web"], "local_tasks": local_config}}


@pytest.fixture
def local_browser(browser, local_config):
    call, server, (original, auth, transport, settings, clock) = browser
    # Match the deployment's tenant read policy. An otherwise eligible SSO
    # user still needs the separate workspace credential for this data.
    auth.grants.clear()
    auth.web_read_grants = {("team", "console"): frozenset({"alpha"})}
    server.web = HubWeb(settings_with_local(settings, local_config), auth,
                        transport=transport, clock=lambda: clock[0])
    try:
        yield call, server, auth, clock
    finally:
        server.web.close()
        server.web = original


@pytest.fixture
def ledger_reads(monkeypatch):
    opened = []
    original = task_center_io._open_regular

    def record(path):
        opened.append(path)
        return original(path)

    monkeypatch.setattr(task_center_io, "_open_regular", record)
    return opened


def write_ledger(local_config, rows):
    ledger = Path(local_config["data_dir"]) / "agents/ledger.jsonl"
    write_rows(ledger, rows)
    return ledger


def test_local_tasks_are_disabled_without_explicit_configuration(browser):
    call, _, _ = browser
    cookie, _, _ = sign_in(call)
    assert call(ROUTE, cookie=cookie, headers={HEADER: KEY})[0] == 404


@pytest.mark.parametrize("change", [
    {"data_dir": "relative/path"}, {"data_dir": "/no-such-abr-runtime-fixture"},
    {"project": ""}, {"project": "bad\nlabel"}, {"instance_id": "*"},
    {"access_sha256": "f" * 63}, {"access_sha256": "F" * 64}, {"unexpected": True},
])
def test_invalid_local_tasks_config_fails_closed(web_env, local_config, change):
    _, auth, transport, settings, _ = web_env
    with pytest.raises(ValueError):
        HubWeb(settings_with_local(settings, {**local_config, **change}), auth, transport=transport)


def test_symlink_runtime_is_rejected(web_env, local_config, tmp_path):
    _, auth, transport, settings, _ = web_env
    link = tmp_path / "linked-project-runtime"
    link.symlink_to(local_config["data_dir"], target_is_directory=True)
    with pytest.raises(ValueError):
        HubWeb(settings_with_local(settings, {**local_config, "data_dir": str(link)}),
               auth, transport=transport)


@pytest.mark.parametrize("headers,expected", [
    ({}, 403), ({HEADER: "b" * 42 + "A"}, 403), ({HEADER: "short"}, 403),
    ({HEADER: KEY, "Origin": "https://other.test"}, 403),
    ({HEADER: KEY, "Host": "other.test"}, 403),
    ({HEADER: KEY, "Authorization": "Bearer ignored"}, 400),
    ({HEADER: KEY, "Content-Length": "1"}, 400),
])
def test_denied_headers_do_not_read_ledger(local_browser, ledger_reads, headers, expected):
    call, _, _, _ = local_browser
    assert call(ROUTE, headers={HEADER: KEY})[0] == 401
    cookie, _, _ = sign_in(call)
    assert call(ROUTE, cookie=cookie, headers=headers)[0] == expected
    assert not ledger_reads


def test_rejects_duplicate_unlock_headers(local_browser, ledger_reads):
    call, server, _, _ = local_browser
    cookie, _, _ = sign_in(call)
    with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as connection:
        connection.putrequest("GET", ROUTE, skip_host=True)
        connection.putheader("Host", server.web.host)
        connection.putheader("Cookie", cookie)
        connection.putheader(HEADER, KEY)
        connection.putheader(HEADER, KEY)
        connection.endheaders()
        assert connection.getresponse().status == 403
    assert not ledger_reads


@pytest.mark.parametrize("method,path,status", [
    ("GET", ROUTE + "?limit=1", 400), ("GET", ROUTE + "?source=other", 400),
    ("POST", ROUTE, 405), ("DELETE", ROUTE, 405),
])
def test_read_route_has_no_write_or_source_switch(local_browser, ledger_reads, method, path, status):
    call, server, _, _ = local_browser
    cookie, _, _ = sign_in(call)
    headers = {HEADER: KEY, "Origin": server.web.origin}
    assert call(path, method=method, cookie=cookie, headers=headers)[0] == status
    assert not ledger_reads


def test_instance_scope_change_denies_even_with_key(local_browser, ledger_reads):
    call, _, auth, _ = local_browser
    cookie, _, _ = sign_in(call)
    auth.web_read_grants[("team", "console")] = frozenset({"private-beta"})
    assert call(ROUTE, cookie=cookie, headers={HEADER: KEY})[0] == 403
    assert not ledger_reads


def test_membership_denial_wins_even_with_key(local_browser, ledger_reads):
    call, server, _, _ = local_browser
    cookie, _, _ = sign_in(call)

    class DenyMembership:
        def check(self, principal):
            assert principal.subject == "alice"
            raise HubAccessError("membership_required", "membership required")

    server.service.identity = DenyMembership()
    assert call(ROUTE, cookie=cookie, headers={HEADER: KEY})[0] == 403
    assert not ledger_reads


def test_expired_session_and_key_cannot_read_or_control(local_browser, ledger_reads):
    call, _, _, clock = local_browser
    cookie, _, _ = sign_in(call)
    assert call("/web/api/task-sessions", cookie=cookie, headers={HEADER: KEY})[0] == 403
    clock[0] += 1801
    assert call(ROUTE, cookie=cookie, headers={HEADER: KEY})[0] == 401
    assert not ledger_reads


def test_logout_during_read_cannot_release_snapshot(local_browser, local_config, monkeypatch):
    call, server, _, _ = local_browser
    cookie, _, _ = sign_in(call)
    secret_title = "already authenticated private task"
    write_ledger(local_config, [agent_row(task_brief=secret_title)])
    window = server.web.local_tasks.window

    def read_then_logout():
        data = window()
        assert data["tasks"][0]["title"] == secret_title
        server.web.clear(cookie.split("=", 1)[1])
        return data

    monkeypatch.setattr(server.web.local_tasks, "window", read_then_logout)
    status, _, body = call(ROUTE, cookie=cookie, headers={HEADER: KEY})
    assert status == 401 and secret_title.encode() not in body


def test_source_replaced_by_symlink_is_unavailable(local_browser, local_config, tmp_path, ledger_reads):
    call, _, _, _ = local_browser
    root = Path(local_config["data_dir"])
    other = tmp_path / "other"
    write_rows(other / "agents/ledger.jsonl", [agent_row(task_brief="outside runtime")])
    root.rmdir()
    root.symlink_to(other, target_is_directory=True)
    cookie, _, _ = sign_in(call)
    status, _, body = call(ROUTE, cookie=cookie, headers={HEADER: KEY})
    assert status == 503 and b"outside runtime" not in body and str(root).encode() not in body
    assert not ledger_reads


def test_task_list_projects_only_fixed_source_metadata(local_browser, local_config, tmp_path, ledger_reads):
    call, _, _, _ = local_browser
    ledger = write_ledger(local_config, [
        agent_row(task_brief="completed task", reason="PRIVATE-DIAGNOSTIC",
                  outputs=["/outside/PRIVATE-OUTPUT"], prompt="PRIVATE-PROMPT", reply="PRIVATE-REPLY"),
        agent_row(task_id="task-b", ts="2026-10-10T00:00:11Z", status="running",
                  task_brief="token=PRIVATE-TOKEN current task"),
    ])
    with ledger.open("a", encoding="utf-8") as stream:
        stream.write("{malformed\n")
    write_rows(tmp_path / "other" / "agents/ledger.jsonl", [agent_row(task_brief="PRIVATE-OTHER")])
    cookie, _, _ = sign_in(call)
    status, headers, body = call(ROUTE, cookie=cookie, headers={HEADER: KEY})
    assert status == 200 and headers["Cache-Control"] == "no-store"
    payload = json.loads(body)
    assert set(payload) == {"data"}
    data = payload["data"]
    assert set(data) == {"schema", "project", "observed_count", "partial", "tasks"}
    assert data["schema"] == "abr.hub-local-tasks.v1" and data["project"] == local_config["project"]
    assert data["observed_count"] == 2 and data["partial"] is True
    rows = data["tasks"]
    assert len(rows) == 2 and [row["status"] for row in rows] == ["running", "succeeded"]
    assert [row["group"] for row in rows] == ["current", "history"]
    assert rows[0]["updated_at"] > rows[1]["updated_at"]
    assert rows[1]["title"] == "completed task" and "current task" in rows[0]["title"]
    assert all(set(row) == {"task_id", "title", "kind", "status", "group", "updated_at", "stage", "agent"}
               for row in rows)
    assert len({row["task_id"] for row in rows}) == 2
    assert b"PRIVATE-" not in body and KEY.encode("ascii") not in body
    assert local_config["data_dir"].encode() not in body
    assert ledger in ledger_reads
    assert all(path.is_relative_to(ledger.parent.parent) for path in ledger_reads)


def test_task_window_is_bounded_and_keeps_current_work_visible(local_browser, local_config):
    call, _, _, _ = local_browser
    rows = [agent_row(task_id="active", ts="2026-10-10T00:00:00Z", status="running")]
    rows.extend(agent_row(task_id=f"done-{index}") for index in range(205))
    write_ledger(local_config, rows)
    cookie, _, _ = sign_in(call)
    status, _, body = call(ROUTE, cookie=cookie, headers={HEADER: KEY})
    assert status == 200
    data = json.loads(body)["data"]
    assert data["observed_count"] == len(rows) and data["partial"] is True
    public = data["tasks"]
    assert len(public) == 200
    assert {row["group"] for row in public} == {"current", "history"}
    assert all(re.fullmatch(r"tc-[a-f0-9]{32}", row["task_id"]) for row in public)
    stamps = [row["updated_at"] for row in public]
    assert stamps == sorted(stamps, reverse=True)
