"""Fixed-workspace operations retain evidence and never replay uncertain effects."""
import threading
import hashlib

import pytest

SESSION = "mb-" + "a" * 32
JOB = "job-" + "b" * 32


class Manager:
    cwd = "/fixed/workspace"
    agent = "synthetic"
    model = "fixture-model"
    provider = "fixture"
    runtime = "fixture"
    timeout = 30
    max_sessions = 2

    def __init__(self):
        self.calls = []
        self.sessions = {}
        self.failure = None
        self.entered = None
        self.release = None
        self.closed = False

    def create(self, name):
        self.calls.append(("create", name))
        if self.entered:
            self.entered.set()
            assert self.release.wait(2)
        if self.failure:
            raise self.failure
        self.sessions[SESSION] = {"session_id": SESSION, "name": name, "status": "idle",
                                  "managed": True, "controllable": True, "active_job_id": "",
                                  "active_turn_id": "", "turns": [], "events": [], "active_text": ""}
        return self.detail(SESSION)

    def owned_list(self):
        return list(self.sessions.values())

    def detail(self, session_id):
        if session_id not in self.sessions:
            raise KeyError("unknown owned session")
        return self.sessions[session_id]

    def start_turn(self, session_id, prompt):
        self.detail(session_id)
        self.calls.append(("send", session_id, prompt))
        self.sessions[session_id].update(status="running", controllable=False, active_job_id=JOB,
                                        active_turn_id="", active_job_state="queued")
        return {"session_id": session_id, "job_id": JOB, "turn_id": "", "state": "queued",
                "prompt": prompt, "result": {"text": "private reply"}}

    def cancel(self, session_id, *, expected_job_id):
        self.detail(session_id)
        self.calls.append(("cancel", session_id, expected_job_id))
        self.sessions[session_id]["active_job_state"] = "interrupting"
        return {"session_id": session_id, "job_id": expected_job_id, "turn_id": "turn-owned",
                "state": "interrupting", "result": {"text": "private reply"}}

    def close(self):
        self.closed = True


def key(number=1):
    return "wc-" + f"{number:032x}"


@pytest.fixture
def service():
    from pbatch.workspace_control import WorkspaceControl
    manager = Manager()
    return WorkspaceControl(manager, origin="http://127.0.0.1:8731", source_id="src-owned"), manager


def test_context_is_fixed_and_sessions_are_owned_only(service):
    control, manager = service
    context = control.context_view()
    assert context["workspace"] == manager.cwd and context["source_id"] == "src-owned"
    assert context["configuration"]["timeout_seconds"] == 30
    assert context["limits"] == {"prompt_bytes": 16384, "sessions": 2, "requests": 128}
    assert control.sessions() == []
    control.execute(key(), "create", "", {"name": "fixture"})
    assert [row["session_id"] for row in control.sessions()] == [SESSION]


def test_same_key_reuses_compact_receipt_and_changed_body_never_executes(service):
    from pbatch.workspace_control import WorkspaceControlError
    control, manager = service
    receipt = control.execute(key(), "create", "", {"name": "one"})
    assert receipt["status"] == "completed" and receipt["http_status"] == 201
    assert receipt["result"] == {"session_id": SESSION, "managed": True, "status": "idle"}
    assert receipt["body_sha256"] == hashlib.sha256(b'{"name":"one"}').hexdigest()
    assert control.execute(key(), "create", "", {"name": "one"}) == receipt
    with pytest.raises(WorkspaceControlError) as error:
        control.execute(key(), "create", "", {"name": "changed"})
    assert error.value.status == 409 and manager.calls == [("create", "one")]
    assert control.request(key()) == receipt and control.requests() == [receipt]


def test_concurrent_duplicate_is_pending_before_the_manager_returns(service):
    control, manager = service
    manager.entered = threading.Event(); manager.release = threading.Event()
    result = []
    worker = threading.Thread(target=lambda: result.append(control.execute(key(), "create", "", {"name": "one"})))
    worker.start()
    assert manager.entered.wait(2)
    pending = control.execute(key(), "create", "", {"name": "one"})
    assert pending["status"] == "pending" and pending["http_status"] == 202
    assert manager.calls == [("create", "one")]
    manager.release.set(); worker.join(timeout=3)
    assert not worker.is_alive() and result[0]["status"] == "completed"


@pytest.mark.parametrize("failure", [RuntimeError("adapter outcome uncertain"),
                                     ValueError("adapter wrote before rejecting"), KeyError("bad response")])
def test_uncertain_create_is_never_replayed_under_the_original_key(service, failure):
    control, manager = service
    manager.failure = failure
    first = control.execute(key(), "create", "", {"name": "one"})
    assert first["status"] == "unknown" and first["http_status"] == 500
    manager.failure = None
    assert control.execute(key(), "create", "", {"name": "one"}) == first
    assert len(manager.calls) == 1


def test_request_capacity_preserves_old_evidence_instead_of_evicting(service):
    from pbatch.workspace_control import WorkspaceControlError
    control, manager = service
    for number in range(126):
        control.execute(key(number), "create", "", {"name": "fixture"})
    with pytest.raises(WorkspaceControlError) as error:
        control.execute(key(126), "create", "", {"name": "fixture"})
    assert error.value.status == 409 and len(manager.calls) == 126
    assert control.request(key(0))["request_id"] == key(0)
    assert len(control.requests()) == 20
    manager.sessions[SESSION].update(active_job_id=JOB, active_turn_id="turn-owned", active_job_state="running")
    cancelled = control.execute(key(126), "cancel", SESSION, {"expected_job_id": JOB})
    assert cancelled["status"] == "completed" and cancelled["result"]["state"] == "interrupting"
    with pytest.raises(WorkspaceControlError):
        control.execute(key(127), "cancel", SESSION, {"expected_job_id": JOB})
    assert len(manager.calls) == 127


def test_send_cancel_receipts_exclude_prompt_reply_and_bind_the_exact_job(service):
    control, manager = service
    control.execute(key(1), "create", "", {"name": "fixture"})
    sent = control.execute(key(2), "send", SESSION, {"prompt": "private instruction"})
    assert sent["result"] == {"session_id": SESSION, "job_id": JOB, "turn_id": "", "state": "queued"}
    manager.sessions[SESSION].update(active_job_id=JOB, active_turn_id="turn-owned", active_job_state="running")
    cancelled = control.execute(key(3), "cancel", SESSION, {"expected_job_id": JOB})
    assert cancelled["result"]["state"] == "interrupting"
    assert "private" not in str(control.requests())


def test_send_replay_reuses_receipt_after_original_job_changed_session_state(service):
    from pbatch.workspace_control import WorkspaceControlError
    control, manager = service
    control.execute(key(1), "create", "", {"name": "fixture"})
    first = control.execute(key(2), "send", SESSION, {"prompt": "one instruction"})
    assert control.execute(key(2), "send", SESSION, {"prompt": "one instruction"}) == first
    with pytest.raises(WorkspaceControlError) as error:
        control.execute(key(3), "send", SESSION, {"prompt": "second instruction"})
    assert error.value.code == "session_conflict" and error.value.pre_admission
    assert len(manager.calls) == 2


@pytest.mark.parametrize("action,target,body", [
    ("create", "", {"name": "one", "cwd": "/foreign"}),
    ("create", "", {"name": "   "}),
    ("create", "", {"name": "\ud800"}),
    ("send", SESSION, {"prompt": ""}),
    ("send", SESSION, {"prompt": "界" * 6000}),
    ("send", "mb-foreign-session", {"prompt": "work"}),
    ("cancel", SESSION, {"expected_job_id": JOB}),
])
def test_invalid_or_foreign_requests_do_not_invoke_manager(service, action, target, body):
    from pbatch.workspace_control import WorkspaceControlError
    control, manager = service
    with pytest.raises(WorkspaceControlError):
        control.execute(key(), action, target, body)
    assert manager.calls == []


def test_detail_has_utf8_reply_limits_and_explicit_coverage(service):
    control, manager = service
    control.execute(key(), "create", "", {"name": "fixture"})
    manager.sessions[SESSION].update(turns=[{"text": "界" * 10000, "prompt": "excerpt"} for _ in range(64)],
                                    events=[{"kind": "message.delta", "payload": {"text": "event"}} for _ in range(80)])
    detail = control.detail(SESSION)
    assert len(detail["turns"]) == 10 and len(detail["events"]) == 20
    assert all(len(row["text"].encode()) <= 16384 and row["text_truncated"] for row in detail["turns"])
    assert all(row["prompt_is_excerpt"] for row in detail["turns"])
    assert detail["active_text_is_excerpt"] is True
    assert detail["coverage"] == {"turns_returned": 10, "turns_available_in_manager_window": 64,
                                  "events_returned": 20, "events_available_in_manager_window": 80,
                                  "history_is_bounded": True, "reply_byte_limit": 16384}


def test_close_rejects_new_mutations_and_closes_only_its_manager(service):
    from pbatch.workspace_control import WorkspaceControlError
    control, manager = service
    control.close()
    assert manager.closed and control.context_view() == {"enabled": False}
    with pytest.raises(WorkspaceControlError):
        control.execute(key(), "create", "", {"name": "fixture"})
    assert manager.calls == []
