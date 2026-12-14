"""Batch receipts describe one durable transaction, including its failures."""
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from pbatch.hub_store import HubStoreError
from pbatch.hub_store_lifecycle import OwnedConnection
from test_hub_store import Clock, _store, _session, _submit, _event


@pytest.fixture
def running(tmp_path):
    clock = Clock()
    store = _store(tmp_path, clock)
    _, session = _session(store)
    turn = _submit(store, session)["turn_id"]
    _event(store, "worker-a", 1, session, "running", "turn.running", turn)
    yield store, session["session_id"], turn, clock
    store.close()


def item(session, turn, identity="text", kind="message.completed"):
    return {"event_id": identity, "session_id": session, "turn_id": turn,
            "kind": kind, "payload": {"text": "bounded fixture evidence"}}


def append(store, rows, *, tenant="tenant-a", instance="worker-a", generation=1):
    return store.append_events(tenant, instance, generation, rows)


def test_order_duplicate_and_single_endpoint_fingerprint_compatibility(running):
    store, session, turn, _ = running
    rows = [item(session, turn), item(session, turn, "terminal", "turn.completed")]
    result = append(store, rows)
    assert [row["event_id"] for row in result] == ["text", "terminal"]
    assert result[0]["cursor"] < result[1]["cursor"]
    assert store.turn("tenant-a", turn)["state"] == "completed"
    repeated = append(store, rows)
    assert all(row["duplicate"] for row in repeated)
    assert [row["cursor"] for row in repeated] == [row["cursor"] for row in result]
    single = store.append_event("tenant-a", "worker-a", 1,
                                dict(rows[0], instance_id="worker-a", generation=1))
    assert single["cursor"] == result[0]["cursor"] and single["duplicate"] is True
    assert single["payload"] == rows[0]["payload"]


@pytest.mark.parametrize("problem", ["turn", "conflict", "transition"])
def test_late_rejection_rolls_back_prefix_cursor_and_terminal_state(running, problem):
    store, session, turn, _ = running
    before = store.events("tenant-a", session)
    bad = item(session, turn, "bad", "turn.completed")
    if problem == "turn":
        bad["turn_id"] = "foreign-turn"
    elif problem == "conflict":
        bad["event_id"] = "running"
    else:
        bad["kind"] = "turn.running"
    with pytest.raises(HubStoreError):
        append(store, [item(session, turn), bad])
    assert store.events("tenant-a", session) == before
    assert store.turn("tenant-a", turn)["state"] == "running"
    result = append(store, [item(session, turn)])
    assert result[0]["cursor"] == before[-1]["cursor"] + 1


def test_full_commit_failure_returns_no_receipt_and_rolls_back(running, monkeypatch):
    store, session, turn, _ = running
    before = store.events("tenant-a", session)

    def fail_commit(self):
        raise sqlite3.OperationalError("synthetic durable commit failure")

    monkeypatch.setattr(OwnedConnection, "commit", fail_commit)
    with pytest.raises(sqlite3.OperationalError):
        append(store, [item(session, turn), item(session, turn, "end", "turn.completed")])
    assert store.events("tenant-a", session) == before
    assert store.turn("tenant-a", turn)["state"] == "running"


def test_no_terminal_or_prefix_visibility_before_full_commit(running, monkeypatch):
    store, session, turn, _ = running
    entered, release = threading.Event(), threading.Event()
    original = OwnedConnection.commit

    def blocked_commit(connection):
        entered.set()
        assert release.wait(3)
        return original(connection)

    monkeypatch.setattr(OwnedConnection, "commit", blocked_commit)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(append, store, [item(session, turn), item(session, turn, "end", "turn.completed")])
        try:
            assert entered.wait(2)
            assert store.turn("tenant-a", turn)["state"] == "running"
            assert [row["event_id"] for row in store.events("tenant-a", session)] == [
                store.events("tenant-a", session)[0]["event_id"], "running"]
            assert not future.done()
        finally:
            release.set()
        assert len(future.result(timeout=2)) == 2


@pytest.mark.parametrize("boundary", ["tenant", "instance", "generation", "offline"])
def test_batch_preserves_authority_boundaries(running, boundary):
    store, session, turn, clock = running
    values = {}
    if boundary == "offline":
        clock.advance(31)
    else:
        values[boundary] = {"tenant": "other", "instance": "other", "generation": 2}[boundary]
    with pytest.raises(HubStoreError):
        append(store, [item(session, turn)], **values)
    assert len(store.events("tenant-a", session)) == 2


def test_frozen_duplicate_receipt_survives_but_fresh_batch_is_atomic(running):
    store, session, turn, _ = running
    old = item(session, turn)
    receipt = append(store, [old])[0]
    with store._write() as connection:
        connection.execute("UPDATE hub_sessions SET frozen=1 WHERE session_id=?", (session,))
    assert append(store, [old])[0]["cursor"] == receipt["cursor"]
    with pytest.raises(HubStoreError, match="no longer accepts"):
        append(store, [old, item(session, turn, "new")])
    assert len(store.events("tenant-a", session)) == 3


def test_batch_has_exactly_one_full_commit(running, monkeypatch):
    store, session, turn, _ = running
    committed = []
    original = OwnedConnection.commit

    def counted_commit(connection):
        committed.append(connection.execute("PRAGMA synchronous").fetchone()[0])
        return original(connection)

    monkeypatch.setattr(OwnedConnection, "commit", counted_commit)
    append(store, [item(session, turn, str(index)) for index in range(32)])
    assert committed == [2]


def test_commit_then_transport_like_failure_keeps_replay_idempotent(running, monkeypatch):
    store, session, turn, _ = running
    rows = [item(session, turn), item(session, turn, "end", "turn.completed")]
    original = OwnedConnection.commit

    def commit_then_fail(connection):
        original(connection)
        raise sqlite3.OperationalError("synthetic failure after durable commit")

    with monkeypatch.context() as scoped:
        scoped.setattr(OwnedConnection, "commit", commit_then_fail)
        with pytest.raises(sqlite3.OperationalError):
            append(store, rows)
    replay = append(store, rows)
    assert all(row["duplicate"] for row in replay)
    assert len(store.events("tenant-a", session)) == 4
    assert store.turn("tenant-a", turn)["state"] == "completed"


def test_legacy_direct_event_defaults_and_extra_outer_fields_stay_compatible(running):
    store, session, _, _ = running
    result = store.append_event("tenant-a", "worker-a", 1, {
        "session_id": session, "event_id": "legacy", "kind": "notice",
        "instance_id": "ignored-by-store", "generation": 99, "old_extra": True})
    assert result["turn_id"] == "" and result["payload"] == {} and result["turn_state"] == ""
    assert result["instance_id"] == "worker-a" and result["generation"] == 1
    assert set(result) == {"cursor", "event_id", "session_id", "turn_id", "instance_id", "generation",
                           "kind", "payload", "created_at", "duplicate", "turn_state"}
