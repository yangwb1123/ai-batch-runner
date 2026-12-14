"""Actual AgentSession streaming remains bounded and authoritative under local control."""
import queue
import threading
import time

from pbatch.agent_session import AgentSession, STREAM_EVENT_BYTES, STREAM_EVENT_LIMIT
from pbatch.mobile_control import MAX_EVENTS, MAX_TURN_TEXT, MobileSessionManager
from pbatch.tui_protocol import RuntimeEvent
from test_hub_integration import _Runtime


class BoundedRuntime(_Runtime):
    def __init__(self):
        super().__init__(hold=True)
        self.queue = queue.Queue(maxsize=8)
        self.stopped = threading.Event()

    def emit(self, kind, payload=None):
        self.seq += 1
        handle = self.handle
        event = RuntimeEvent(f"evt_{self.seq}", self.seq, "now", self.session.workspace_id,
                             handle.session_id, handle.run_id, handle.turn_id, "agent", kind, payload or {})
        while not self.stopped.is_set():
            try:
                self.queue.put(event, timeout=0.05)
                return
            except queue.Full:
                continue

    def events(self):
        while not self.stopped.is_set():
            try:
                event = self.queue.get(timeout=0.05)
            except queue.Empty:
                continue
            yield event

    def close(self):
        self.stopped.set()


def until(predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("owned streaming fake did not converge")


def managed(tmp_path, monkeypatch, timeout=5):
    runtime, sessions, peak = BoundedRuntime(), [], {"events": 0, "bytes": 0}
    def factory(options):
        session = AgentSession(runtime, options)
        monkeypatch.setattr(session, "prompt", lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("production control must not aggregate the non-streaming prompt result")))
        buffer = session._buffer_event
        def observe(tracker, event):
            assert tracker.streaming
            result = buffer(tracker, event)
            peak["events"] = max(peak["events"], len(tracker.events))
            peak["bytes"] = max(peak["bytes"], tracker.queued_bytes)
            return result
        monkeypatch.setattr(session, "_buffer_event", observe)
        sessions.append(session)
        return session
    manager = MobileSessionManager(str(tmp_path), session_factory=factory, timeout=timeout)
    identity = manager.create("streaming")["session_id"]
    return manager, identity, runtime, sessions, peak


def produce(runtime, count):
    for _ in range(count):
        runtime.emit("message.delta", {"text": "界" * 128})
    runtime.emit("turn.completed")


def test_real_agent_session_streams_large_output_without_aggregation(tmp_path, monkeypatch):
    manager, identity, runtime, sessions, peak = managed(tmp_path, monkeypatch)
    try:
        job = manager.start_turn(identity, "bounded stream")
        until(lambda: manager.detail(identity)["active_turn_id"] != "")
        state = sessions[0].state
        assert (state["active_run_id"], state["active_turn_id"]) == ("run-1", "turn-1")
        state["active_run_id"] = "forged"
        assert sessions[0].state["active_run_id"] == "run-1"
        producer = threading.Thread(target=produce, args=(runtime, 1500))
        producer.start(); producer.join(timeout=4)
        assert not producer.is_alive()
        until(lambda: manager.job(job["job_id"])["state"] == "completed")
        detail = manager.detail(identity)
        assert len(detail["turns"]) == 1 and len(detail["events"]) <= MAX_EVENTS
        assert 0 < len(detail["turns"][0]["text"]) <= MAX_TURN_TEXT
        assert peak["events"] <= STREAM_EVENT_LIMIT and peak["bytes"] <= STREAM_EVENT_BYTES
        assert sessions[0].state["active_run_id"] == sessions[0].state["active_turn_id"] == ""
    finally:
        manager.close()


def test_late_terminal_after_stream_wait_timeout_still_finishes_owned_job(tmp_path, monkeypatch):
    manager, identity, runtime, _sessions, _peak = managed(tmp_path, monkeypatch, timeout=1)
    try:
        job = manager.start_turn(identity, "wait then complete")
        until(lambda: manager.job(job["job_id"])["result"].get("provider_continues") is True)
        assert manager.job(job["job_id"])["state"] == "running"
        producer = threading.Thread(target=produce, args=(runtime, 300))
        producer.start(); producer.join(timeout=4)
        assert not producer.is_alive()
        until(lambda: manager.job(job["job_id"])["state"] == "completed")
        assert len(manager.detail(identity)["turns"]) == 1
        assert manager.detail(identity)["error"] == ""
    finally:
        manager.close()


def test_global_and_filtered_stream_do_not_duplicate_reply_text(tmp_path, monkeypatch):
    manager, identity, runtime, _sessions, _peak = managed(tmp_path, monkeypatch)
    try:
        job = manager.start_turn(identity, "one short reply")
        until(lambda: manager.detail(identity)["active_turn_id"] != "")
        runtime.emit("message.delta", {"text": "alpha"})
        runtime.emit("message.delta", {"text": "beta"})
        runtime.emit("turn.completed")
        until(lambda: manager.job(job["job_id"])["state"] == "completed")
        assert manager.detail(identity)["turns"][0]["text"] == "alphabeta"
    finally:
        manager.close()


def test_cancel_can_bind_a_silent_active_turn_from_authoritative_state(tmp_path, monkeypatch):
    manager, identity, runtime, sessions, _peak = managed(tmp_path, monkeypatch)
    original = runtime.emit
    monkeypatch.setattr(runtime, "emit", lambda kind, payload=None: None if kind == "turn.started"
                        else original(kind, payload))
    try:
        job = manager.start_turn(identity, "silent turn")
        until(lambda: sessions[0].state["active_run_id"] != "")
        assert manager.job(job["job_id"])["turn_id"] == ""
        manager.cancel(identity, expected_job_id=job["job_id"])
        until(lambda: manager.job(job["job_id"])["state"] == "cancelled")
        assert manager.job(job["job_id"])["turn_id"] == "turn-1"
    finally:
        manager.close()
