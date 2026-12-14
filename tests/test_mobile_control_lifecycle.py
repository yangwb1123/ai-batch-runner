"""Owned idle closure releases verified capacity and preserves bounded evidence."""
import threading
import time

import pytest

from pbatch.mobile_control import MobileSessionManager
from pbatch.agent_session import AgentSession
from test_agent_session import FakeRuntime
from test_mobile_control_identity import HeldSession, wait_terminal


class Closable(HeldSession):
    def __init__(self, options):
        super().__init__(options)
        self.state.update(closed=False, busy=False, compacting=False)
        self.close_entered = threading.Event(); self.close_release = threading.Event()
        self.close_release.set()
        self.close_calls = 0; self.shutdown_calls = 0; self.close_failure = False

    def close_idle(self, *, expected_session_id, expected_workspace_id):
        assert expected_session_id == self.options.session_id
        assert expected_workspace_id == self.options.workspace_id
        self.close_calls += 1; self.close_entered.set()
        assert self.close_release.wait(3)
        if self.close_failure:
            self.state["closed"] = True
            raise RuntimeError("synthetic cleanup outcome unavailable")
        super().close(); self.state["closed"] = True

    def close(self):
        self.shutdown_calls += 1
        super().close()


@pytest.fixture
def owner(tmp_path):
    sessions = []
    def factory(options):
        value = Closable(options); sessions.append(value); return value
    manager = MobileSessionManager(str(tmp_path), max_sessions=1, session_factory=factory)
    try:
        yield manager, sessions
    finally:
        for value in sessions: value.close_release.set()
        manager.close()


def until(predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if predicate(): return
        time.sleep(0.01)
    pytest.fail("owned idle close did not converge")


def test_close_is_accepted_once_keeps_slot_until_complete_and_preserves_detail(owner):
    manager, sessions = owner
    first = manager.create("first"); identity = first["session_id"]
    sessions[0].close_release.clear()
    assert first["can_close"] is True and first["last_job_id"] == ""
    result = manager.close_session(identity, expected_last_job_id="")
    assert result == {"session_id": identity, "status": "closing"}
    assert sessions[0].close_entered.wait(1)
    assert manager.capacity_view()["active_sessions"] == 1
    with pytest.raises(RuntimeError): manager.create("blocked")
    with pytest.raises(RuntimeError): manager.start_turn(identity, "must not send")
    with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    sessions[0].close_release.set()
    until(lambda: manager.detail(identity)["status"] == "closed")
    assert manager.capacity_view()["active_sessions"] == 0
    assert manager.detail(identity)["turns"] == [] and manager.detail(identity)["can_close"] is False
    assert manager.create("replacement")["session_id"] != identity
    assert sessions[0].close_calls == 1


def test_failed_close_stays_reserved_and_shutdown_never_retries(owner):
    manager, sessions = owner
    identity = manager.create()["session_id"]
    sessions[0].close_failure = True
    manager.close_session(identity, expected_last_job_id="")
    until(lambda: manager.detail(identity)["status"] == "close_unknown")
    assert sessions[0].state["closed"] is True
    assert manager.capacity_view()["active_sessions"] == 1
    with pytest.raises(RuntimeError): manager.create()
    with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    manager.close()
    assert manager.detail(identity)["status"] == "close_unknown"
    assert sessions[0].close_calls == 1 and sessions[0].shutdown_calls == 0


def test_last_terminal_job_fence_preserves_reply_and_rejects_stale_display(owner):
    manager, sessions = owner
    identity = manager.create()["session_id"]
    job = manager.start_turn(identity, "fixture work")
    assert sessions[0].started.wait(1)
    sessions[0].listener(sessions[0].event("message.delta"))
    sessions[0].release.set()
    wait_terminal(manager, job)
    assert manager.detail(identity)["last_job_id"] == job["job_id"]
    with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    manager.close_session(identity, expected_last_job_id=job["job_id"])
    until(lambda: manager.detail(identity)["status"] == "closed")
    assert manager.detail(identity)["last_job_id"] == job["job_id"]
    assert manager.detail(identity)["turns"][0]["text"]


def test_retained_window_never_exceeds_eight_and_only_confirmed_closed_is_retired(owner):
    manager, sessions = owner
    identities = []
    for index in range(11):
        identity = manager.create(str(index))["session_id"]; identities.append(identity)
        assert len(manager.owned_list()) <= 8
        manager.close_session(identity, expected_last_job_id="")
        until(lambda: manager.detail(identity)["status"] == "closed")
    assert manager.capacity_view() == {"active_sessions": 0, "session_limit": 1,
        "retained_sessions": 8, "retained_limit": 8, "retired_sessions": 3}
    with pytest.raises(KeyError): manager.detail(identities[0])
    assert manager.detail(identities[-1])["status"] == "closed"


@pytest.mark.parametrize("change", [{"busy": True}, {"compacting": True}, {"closed": True},
    {"workspace_id": "/foreign"}, {"session_id": "foreign"}, {"active_run_id": "run"}])
def test_state_not_exactly_idle_never_admits_close(owner, change):
    manager, sessions = owner
    identity = manager.create()["session_id"]; sessions[0].state.update(change)
    assert manager.detail(identity)["can_close"] is False
    with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    assert sessions[0].close_calls == 0


def test_old_session_without_idle_close_capability_stays_readable_but_cannot_close(tmp_path):
    manager = MobileSessionManager(str(tmp_path), session_factory=HeldSession)
    try:
        identity = manager.create()["session_id"]
        assert manager.detail(identity)["can_close"] is False
        with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    finally:
        manager.close()


def test_shutdown_drains_only_its_existing_worker_and_retains_unconfirmed_capacity(owner):
    manager, sessions = owner
    identity = manager.create()["session_id"]; sessions[0].close_release.clear()
    manager.close_session(identity, expected_last_job_id="")
    assert sessions[0].close_entered.wait(1)
    worker = manager._find(identity).close_worker
    try:
        manager.close()
        assert manager.detail(identity)["status"] == "close_unknown"
        assert manager.capacity_view()["active_sessions"] == 1
        assert sessions[0].close_calls == 1 and sessions[0].shutdown_calls == 0
        assert worker.is_alive()
    finally:
        sessions[0].close_release.set(); worker.join(2)
    assert not worker.is_alive() and manager.detail(identity)["status"] == "closed"
    assert manager.capacity_view()["active_sessions"] == 0


def test_sdk_cleanup_does_not_hold_item_lock_needed_by_event_listeners(owner):
    manager, sessions = owner
    identity = manager.create()["session_id"]
    original = sessions[0].close_idle; probes = []
    def close(**kwargs):
        done = threading.Event()
        def inspect(): manager.detail(identity); done.set()
        probe = threading.Thread(target=inspect, daemon=True); probes.append(probe); probe.start()
        assert done.wait(1), "SDK cleanup must not hold the item lock"
        return original(**kwargs)
    sessions[0].close_idle = close
    try:
        manager.close_session(identity, expected_last_job_id="")
        until(lambda: manager.detail(identity)["status"] == "closed")
    finally:
        for probe in probes: probe.join(2)
    assert all(not probe.is_alive() for probe in probes)


def test_thread_start_failure_is_unknown_and_shutdown_does_not_retry(owner, monkeypatch):
    manager, sessions = owner
    identity = manager.create()["session_id"]
    def cannot_start(_self): raise RuntimeError("synthetic worker start failure")
    monkeypatch.setattr("pbatch.mobile_control_lifecycle.threading.Thread.start", cannot_start)
    with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    assert manager.detail(identity)["status"] == "close_unknown"
    assert manager.capacity_view()["active_sessions"] == 1
    with pytest.raises(RuntimeError): manager.close_session(identity, expected_last_job_id="")
    manager.close()
    assert sessions[0].close_calls == 0 and sessions[0].shutdown_calls == 1
    assert manager.detail(identity)["status"] == "close_unknown"
    assert manager.capacity_view()["active_sessions"] == 1
    manager.close()
    assert sessions[0].shutdown_calls == 1


def test_unknown_factory_failure_keeps_reserved_slot_without_fabricating_cleanup(tmp_path):
    calls = []
    def factory(_options):
        calls.append(True)
        raise RuntimeError("factory outcome unknown")
    manager = MobileSessionManager(str(tmp_path), max_sessions=1, session_factory=factory)
    try:
        with pytest.raises(RuntimeError): manager.create()
        row = manager.owned_list()[0]
        assert row["status"] == "error" and row["can_close"] is False
        assert manager.capacity_view()["active_sessions"] == 1
        with pytest.raises(RuntimeError): manager.create()
        assert len(calls) == 1
    finally:
        manager.close()


def test_concurrent_replacements_cannot_exceed_the_released_slot(owner):
    manager, _sessions = owner
    identity = manager.create()["session_id"]
    manager.close_session(identity, expected_last_job_id="")
    until(lambda: manager.detail(identity)["status"] == "closed")
    start = threading.Barrier(3); created, errors = [], []
    def create():
        start.wait()
        try: created.append(manager.create())
        except RuntimeError as error: errors.append(str(error))
    workers = [threading.Thread(target=create) for _ in range(2)]
    for worker in workers: worker.start()
    start.wait()
    for worker in workers: worker.join(2)
    assert all(not worker.is_alive() for worker in workers)
    assert len(created) == len(errors) == 1
    assert manager.capacity_view()["active_sessions"] == 1


@pytest.mark.parametrize("late", [False, True])
def test_final_shutdown_cleans_native_sdk_unclaimed_rejection_once_even_after_join_timeout(tmp_path, late):
    runtime = FakeRuntime(); original_close = runtime.close; calls = []
    def close(): calls.append(True); original_close()
    runtime.close = close
    manager = MobileSessionManager(str(tmp_path), session_factory=lambda options: AgentSession(runtime, options))
    identity = manager.create()["session_id"]; value = manager._find(identity).session
    value._stream_error = RuntimeError("stream became unavailable before close claim")
    entered, release = threading.Event(), threading.Event()
    original_idle = value.close_idle
    def idle(**kwargs):
        entered.set(); assert release.wait(3); return original_idle(**kwargs)
    if late: value.close_idle = idle
    worker = None
    try:
        manager.close_session(identity, expected_last_job_id="")
        worker = manager._find(identity).close_worker
        if late:
            assert entered.wait(1)
            manager.close()
            assert not runtime.closed and worker.is_alive()
        else:
            until(lambda: manager.detail(identity)["status"] == "close_unknown")
            manager.close()
        release.set(); worker.join(2)
        assert not worker.is_alive() and runtime.closed and len(calls) == 1
        assert manager.detail(identity)["status"] == "close_unknown"
        assert manager.capacity_view()["active_sessions"] == 1
        manager.close(); assert len(calls) == 1
    finally:
        release.set(); manager.close()
        if worker is not None: worker.join(2)
        original_close(); value._event_thread.join(2)
