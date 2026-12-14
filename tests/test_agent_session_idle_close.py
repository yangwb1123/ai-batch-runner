"""Idle shutdown is atomic with new operations and never trusts prior closure."""
import threading

import pytest

from pbatch.agent_session import AgentSessionOptions, create_agent_session
from pbatch.tui_runtime import CompactionHandle
from test_agent_session import FakeRuntime, ControlRuntime


def session(runtime):
    return create_agent_session(AgentSessionOptions(cwd="/fixed", session_id="owned", workspace_id="/fixed"),
                                runtime=runtime)


def idle_close(value):
    return value.close_idle(expected_session_id="owned", expected_workspace_id="/fixed")


def test_idle_close_releases_owned_runtime_and_drains_event_thread():
    runtime = FakeRuntime(); value = session(runtime)
    idle_close(value)
    assert runtime.closed and value.state["closed"] and not value._event_thread.is_alive()
    with pytest.raises(RuntimeError, match="closed"):
        idle_close(value)


@pytest.mark.parametrize("identity", [{"expected_session_id": "foreign"},
                                    {"expected_workspace_id": "/foreign"}])
def test_foreign_identity_is_rejected_before_closing(identity):
    runtime = FakeRuntime(); value = session(runtime)
    try:
        expected = dict(expected_session_id="owned", expected_workspace_id="/fixed")
        expected.update(identity)
        with pytest.raises((ValueError, RuntimeError)):
            value.close_idle(**expected)
        assert not runtime.closed and not value.state["closed"]
    finally:
        value.close()


def test_active_turn_and_compaction_and_failed_stream_cannot_be_closed_as_idle():
    runtime = FakeRuntime(); value = session(runtime)
    stream = value.prompt_events("work")
    worker = threading.Thread(target=lambda: next(stream, None)); worker.start()
    try:
        assert runtime.turn_started.wait(1)
        with pytest.raises(RuntimeError):
            idle_close(value)
        assert not runtime.closed
        runtime.emit(runtime.handles[0], "turn.completed"); worker.join(2); stream.close()
        value._compaction = CompactionHandle("owned", "compact", "now")
        with pytest.raises(RuntimeError):
            idle_close(value)
        assert not runtime.closed
        value._compaction = None
        value._stream_error = RuntimeError("stream failed")
        with pytest.raises(RuntimeError):
            idle_close(value)
        assert not runtime.closed
    finally:
        value.close(); worker.join(2)


def test_close_is_frozen_before_runtime_wait_and_new_prompt_never_starts():
    runtime = FakeRuntime(); entered, release = threading.Event(), threading.Event()
    original = runtime.close
    def close():
        entered.set(); assert release.wait(3); original()
    runtime.close = close
    value = session(runtime); errors = []
    closer = threading.Thread(target=lambda: idle_close(value)); closer.start()
    assert entered.wait(1)
    def prompt():
        try: value.prompt("must not start", timeout=0.1)
        except RuntimeError as error: errors.append(str(error))
    sender = threading.Thread(target=prompt); sender.start()
    release.set(); closer.join(2); sender.join(2)
    assert not closer.is_alive() and not sender.is_alive()
    assert errors and runtime.handles == []


@pytest.mark.parametrize("failure", ["raises", "undrained", "previously_closed"])
def test_failed_or_previous_cleanup_never_becomes_idle_close_success(failure):
    runtime = FakeRuntime(); original = runtime.close; calls = []
    def close():
        calls.append(True)
        if failure == "raises": raise OSError("cleanup unavailable")
        if failure == "previously_closed": original()
    runtime.close = close
    value = session(runtime)
    try:
        if failure == "previously_closed": value.close()
        with pytest.raises((RuntimeError, OSError)):
            idle_close(value)
        assert len(calls) == 1
        with pytest.raises(RuntimeError): idle_close(value)
        assert len(calls) == 1
    finally:
        original(); value._event_thread.join(2)


def test_legacy_close_failure_is_not_reinterpreted_as_verified_idle_cleanup():
    runtime = FakeRuntime(); original = runtime.close; calls = []
    def close():
        calls.append(True)
        raise OSError("legacy cleanup unavailable")
    runtime.close = close
    value = session(runtime)
    try:
        with pytest.raises(OSError): value.close()
        assert value.state["closed"] and not runtime.closed
        with pytest.raises(RuntimeError, match="closed"): idle_close(value)
        assert len(calls) == 1
    finally:
        original(); value._event_thread.join(2)


class PausedCompactionRelease:
    """Expose the existing outer operation-release publication gap deterministically."""
    def __init__(self):
        self.lock = threading.RLock(); self.depth = threading.local()
        self.released = threading.Event(); self.resume = threading.Event()

    def __enter__(self):
        self.lock.acquire(); self.depth.value = getattr(self.depth, "value", 0) + 1

    def __exit__(self, *_args):
        self.depth.value -= 1; self.lock.release()
        if self.depth.value == 0 and threading.current_thread().name == "idle-close-compactor":
            self.released.set(); assert self.resume.wait(3)


def test_compaction_handle_is_published_before_idle_close_can_acquire_operation_lock():
    runtime = ControlRuntime(); value = session(runtime); lock = PausedCompactionRelease()
    value._operation_lock = lock
    errors = []
    def compact():
        try: value.start_compaction()
        except Exception as error: errors.append(error)
    worker = threading.Thread(target=compact, name="idle-close-compactor"); worker.start()
    try:
        assert lock.released.wait(1)
        with pytest.raises(RuntimeError, match="compaction"):
            idle_close(value)
        assert not runtime.closed
    finally:
        lock.resume.set(); worker.join(2); value.close()
    assert not worker.is_alive() and errors == []
