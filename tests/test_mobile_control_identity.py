"""Owned mobile jobs reject foreign evidence and stale worker/control callbacks."""
import threading
import time

import pytest

from pbatch.agent_session import TurnResult
from pbatch.mobile_control import MobileSessionManager
from pbatch.tui_protocol import RuntimeEvent


class HeldSession:
    def __init__(self, options):
        self.options = options
        self.state = {"workspace_id": options.workspace_id, "session_id": options.session_id,
                      "active_run_id": "", "active_turn_id": ""}
        self.listener = None
        self.count = 0
        self.abort_calls = 0
        self.started = threading.Event()
        self.release = threading.Event()
        self.late = None
        self.no_start = False
        self.closed = False

    def subscribe(self, listener):
        self.listener = listener

    def event(self, kind, index=None, **changes):
        number = self.count if index is None else index
        values = dict(event_id="evt_owned", seq=1, occurred_at="now",
                      workspace_id=self.options.workspace_id, session_id=self.options.session_id,
                      run_id=f"run_{number}", turn_id=f"turn_{number}", actor_id="agent_main",
                      kind=kind, payload={"text": "owned reply"})
        return RuntimeEvent(**dict(values, **changes))

    def prompt(self, prompt, timeout=None):
        self.count += 1
        number = self.count
        self.state.update(active_run_id=f"run_{number}", active_turn_id=f"turn_{number}")
        if not self.no_start:
            self.listener(self.event("turn.started", number))
        self.started.set()
        assert self.release.wait(3), "test must release its owned turn"
        terminal = self.event("turn.completed", number)
        self.state.update(active_run_id="", active_turn_id="")
        self.listener(terminal)
        if self.late:
            self.late(number)
        return TurnResult(self.options.session_id, f"run_{number}", f"turn_{number}",
                          "completed", "authoritative reply", terminal)

    def abort(self):
        self.abort_calls += 1
        self.state.update(active_run_id="", active_turn_id="")
        self.listener(self.event("turn.interrupted"))

    def close(self):
        self.closed = True
        self.release.set()


@pytest.fixture
def owned(tmp_path):
    sessions = []
    def factory(options):
        session = HeldSession(options)
        sessions.append(session)
        return session
    manager = MobileSessionManager(str(tmp_path), session_factory=factory)
    created = manager.create("owned")
    try:
        yield manager, created["session_id"], sessions[0]
    finally:
        manager.close()


def wait_terminal(manager, job):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        value = manager.job(job["job_id"])
        if value["state"] in {"completed", "cancelled", "failed"}:
            return value
        time.sleep(0.01)
    pytest.fail("owned fake job did not complete")


@pytest.mark.parametrize("change", [{"workspace_id": "foreign"}, {"session_id": "mb-foreign-session"},
                                    {"run_id": "foreign"}, {"turn_id": "foreign"}])
def test_foreign_terminal_never_finishes_or_populates_owned_job(owned, change):
    manager, session_id, session = owned
    job = manager.start_turn(session_id, "work")
    assert session.started.wait(2)
    session.listener(session.event("message.delta", **change))
    session.listener(session.event("turn.completed", **change))
    assert manager.job(job["job_id"])["state"] == "running"
    assert manager.detail(session_id)["active_text"] == ""
    session.release.set()
    assert wait_terminal(manager, job)["state"] == "completed"


def test_first_foreign_event_does_not_choose_the_owned_run_identity(owned):
    manager, session_id, session = owned
    session.no_start = True
    job = manager.start_turn(session_id, "work")
    assert session.started.wait(2)
    session.listener(session.event("turn.started", run_id="forged"))
    assert manager.job(job["job_id"])["turn_id"] == ""
    session.listener(session.event("turn.started"))
    assert manager.job(job["job_id"])["turn_id"] == "turn_1"
    session.release.set()
    wait_terminal(manager, job)


def test_terminal_without_start_is_completed_from_authoritative_result(owned):
    manager, session_id, session = owned
    session.no_start = True
    job = manager.start_turn(session_id, "work")
    assert session.started.wait(2)
    session.release.set()
    value = wait_terminal(manager, job)
    assert value["turn_id"] == "turn_1"
    assert value["result"]["text"] == "authoritative reply"


def test_cancel_is_bound_to_displayed_job_and_old_terminal_cannot_end_next_job(owned):
    manager, session_id, session = owned
    first = manager.start_turn(session_id, "first")
    assert session.started.wait(2)
    manager.cancel(session_id, expected_job_id=first["job_id"])
    assert wait_terminal(manager, first)["state"] == "cancelled"
    session.started.clear()
    second = manager.start_turn(session_id, "second")
    assert session.started.wait(2)
    with pytest.raises(RuntimeError, match="job"):
        manager.cancel(session_id, expected_job_id=first["job_id"])
    session.listener(session.event("turn.completed", 1))
    assert manager.job(second["job_id"])["state"] == "running"
    assert session.abort_calls == 1
    session.release.set()


@pytest.mark.parametrize("failure", [TimeoutError("late timeout"), RuntimeError("late error")])
def test_late_worker_failure_does_not_change_terminal_job_or_new_session_state(owned, failure):
    manager, session_id, session = owned
    late_started = threading.Event()
    allow_late = threading.Event()
    def late(number):
        if number == 1:
            late_started.set()
            assert allow_late.wait(3)
            raise failure
    session.late = late
    first = manager.start_turn(session_id, "first")
    assert session.started.wait(2)
    session.release.set()
    assert late_started.wait(2)
    assert manager.job(first["job_id"])["state"] == "completed"
    session.started.clear(); session.release.clear()
    second = manager.start_turn(session_id, "second")
    assert session.started.wait(2)
    allow_late.set()
    time.sleep(0.05)
    assert manager.job(first["job_id"])["state"] == "completed"
    assert manager.job(second["job_id"])["state"] == "running"
    detail = manager.detail(session_id)
    assert detail["status"] == "running" and detail["error"] == ""
    session.release.set()


def test_owned_list_never_scans_or_imports_memory(owned, monkeypatch):
    manager, session_id, _session = owned
    monkeypatch.setattr("pbatch.memory.recent", lambda *args, **kwargs: pytest.fail("history scan"))
    assert [row["session_id"] for row in manager.owned_list()] == [session_id]


@pytest.mark.parametrize("method", ["list", "owned_list"])
def test_list_releases_registry_lock_before_acquiring_each_item(owned, monkeypatch, method):
    manager, _session_id, _session = owned
    original = manager._summary
    monkeypatch.setattr("pbatch.memory.recent", lambda *args, **kwargs: [])
    probes = []
    def summary(item):
        acquired = threading.Event()
        def acquire():
            with manager._lock:
                acquired.set()
        probe = threading.Thread(target=acquire, daemon=True)
        probes.append(probe); probe.start()
        assert acquired.wait(1), "registry lock must not be held while reading a session"
        return original(item)
    monkeypatch.setattr(manager, "_summary", summary)
    try:
        getattr(manager, method)()
    finally:
        for probe in probes:
            probe.join(timeout=2)
            assert not probe.is_alive()


def test_close_during_factory_creation_closes_the_late_owned_session(tmp_path):
    entered, release = threading.Event(), threading.Event()
    sessions, errors = [], []
    def factory(options):
        entered.set(); assert release.wait(2)
        value = HeldSession(options); sessions.append(value)
        return value
    manager = MobileSessionManager(str(tmp_path), session_factory=factory)
    def create():
        try:
            manager.create("late")
        except RuntimeError as error:
            errors.append(str(error))
    worker = threading.Thread(target=create); worker.start()
    assert entered.wait(2)
    manager.close(); release.set(); worker.join(timeout=3)
    assert not worker.is_alive() and errors and sessions[0].closed


def test_starting_session_cannot_admit_a_turn_before_subscription_finishes(tmp_path):
    entered, release = threading.Event(), threading.Event()
    sessions, errors = [], []
    def factory(options):
        session = HeldSession(options); sessions.append(session)
        def subscribe(listener):
            session.listener = listener
            entered.set(); assert release.wait(2)
        session.subscribe = subscribe
        return session
    manager = MobileSessionManager(str(tmp_path), session_factory=factory)
    def create():
        try:
            manager.create("starting")
        except Exception as error:
            errors.append(error)
    worker = threading.Thread(target=create); worker.start()
    try:
        assert entered.wait(2)
        starting = manager.owned_list()[0]
        assert starting["status"] == "starting"
        with pytest.raises(RuntimeError, match="available"):
            manager.start_turn(starting["session_id"], "too early")
        assert sessions[0].count == 0
    finally:
        release.set(); worker.join(timeout=3); manager.close()
        assert not worker.is_alive() and not errors


def test_queued_worker_does_not_start_provider_after_manager_closes(owned, monkeypatch):
    manager, session_id, session = owned
    scheduled = []
    real_thread = threading.Thread
    def deferred_thread(*args, **kwargs):
        scheduled.append((kwargs["target"], kwargs["args"]))
        worker = real_thread(*args, **kwargs)
        worker.start = lambda: None
        return worker
    monkeypatch.setattr("pbatch.mobile_control.threading.Thread", deferred_thread)
    job = manager.start_turn(session_id, "queued")
    manager.close()
    target, args = scheduled[0]
    target(*args)
    assert session.count == 0
    assert manager.job(job["job_id"])["state"] == "queued"
    assert manager.detail(session_id)["status"] == "closed"


@pytest.mark.parametrize("failure", [TimeoutError("closing wait"), RuntimeError("closing error")])
def test_worker_failure_during_close_preserves_closed_session(owned, failure):
    manager, session_id, session = owned
    worker_done = threading.Event()
    def prompt(*args, **kwargs):
        session.started.set()
        assert session.release.wait(2)
        raise failure
    session.prompt = prompt
    original = manager._run_turn
    def run(*args):
        try:
            original(*args)
        finally:
            worker_done.set()
    manager._run_turn = run
    manager.start_turn(session_id, "close while waiting")
    assert session.started.wait(2)
    manager.close()
    assert worker_done.wait(2)
    detail = manager.detail(session_id)
    assert detail["status"] == "closed" and detail["error"] == ""
