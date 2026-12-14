"""Close receipts remain admission evidence; capacity and retained result are independent."""
import hashlib

import pytest

from pbatch.workspace_control import WorkspaceControl, WorkspaceControlError
from test_workspace_control import Manager, SESSION, JOB, key
from test_workspace_control_http import request


class CloseManager(Manager):
    def create(self, name):
        row = super().create(name)
        row.update(can_close=True, last_job_id="")
        return row

    def capacity_view(self):
        return {"active_sessions": sum(row["status"] != "closed" for row in self.sessions.values()),
                "session_limit": 2, "retained_sessions": len(self.sessions), "retained_limit": 8,
                "retired_sessions": 0}

    def close_session(self, session_id, *, expected_last_job_id):
        self.calls.append(("close", session_id, expected_last_job_id))
        self.sessions[session_id].update(status="closing", can_close=False, controllable=False)
        return {"session_id": session_id, "status": "closing"}


@pytest.fixture
def control():
    manager = CloseManager()
    value = WorkspaceControl(manager, origin="http://127.0.0.1:8731", source_id="src-owned")
    value.execute(key(), "create", "", {"name": "owned"})
    return value


def test_context_capacity_is_dynamic_and_does_not_change_limits_or_identity(control):
    before = control.context_view()
    assert before["capacity"] == {"active_sessions": 1, "session_limit": 2,
        "retained_sessions": 1, "retained_limit": 8, "retired_sessions": 0}
    control.manager.sessions[SESSION]["status"] = "closed"
    after = control.context_view()
    assert after["capacity"]["active_sessions"] == 0
    assert after["context"] == before["context"] and after["limits"] == before["limits"]


def test_missing_last_job_from_legacy_owner_is_unknown_not_fabricated_never_run():
    manager = Manager()
    value = WorkspaceControl(manager, origin="http://127.0.0.1:8731", source_id="src-owned")
    value.execute(key(), "create", "", {"name": "legacy"})
    manager.sessions[SESSION]["can_close"] = True
    summary = value.sessions()[0]
    assert "last_job_id" not in summary and summary["can_close"] is False
    with pytest.raises(WorkspaceControlError) as error:
        value.execute(key(2), "close", SESSION, {"expected_last_job_id": ""})
    assert error.value.code == "session_conflict" and error.value.pre_admission
    assert len(manager.calls) == 1


def test_close_receipt_is_exact_once_admission_not_capacity_release(control):
    body = {"expected_last_job_id": ""}
    receipt = control.execute(key(2), "close", SESSION, body)
    assert receipt["status"] == "completed" and receipt["http_status"] == 202
    assert receipt["result"] == {"session_id": SESSION, "status": "closing"}
    assert receipt["body_sha256"] == hashlib.sha256(b'{"expected_last_job_id":""}').hexdigest()
    assert control.context_view()["capacity"]["active_sessions"] == 1
    assert control.execute(key(2), "close", SESSION, body) == receipt
    with pytest.raises(WorkspaceControlError): control.execute(key(3), "close", SESSION, body)
    assert [call for call in control.manager.calls if call[0] == "close"] == [("close", SESSION, "")]
    assert control.request(key(2)) == receipt


def test_stale_close_job_is_pre_admission_and_does_not_reserve_or_invoke(control):
    with pytest.raises(WorkspaceControlError) as error:
        control.execute(key(2), "close", SESSION, {"expected_last_job_id": JOB})
    assert error.value.code == "job_conflict" and error.value.pre_admission
    with pytest.raises(WorkspaceControlError): control.request(key(2))
    assert len(control.manager.calls) == 1


@pytest.mark.parametrize("body", [{}, {"expected_last_job_id": "", "force": True},
    {"expected_last_job_id": " "}, {"expected_last_job_id": "wrong"}, {"expected_last_job_id": None}])
def test_invalid_close_body_never_invokes_manager(control, body):
    with pytest.raises(WorkspaceControlError): control.execute(key(2), "close", SESSION, body)
    assert len(control.manager.calls) == 1


def test_close_obeys_ordinary_receipt_capacity_and_keeps_cancel_reserve(control):
    for number in range(2, 127): control.execute(key(number), "create", "", {"name": "owned"})
    with pytest.raises(WorkspaceControlError) as error:
        control.execute(key(127), "close", SESSION, {"expected_last_job_id": ""})
    assert error.value.code == "request_capacity" and error.value.pre_admission
    control.manager.sessions[SESSION].update(active_job_id=JOB, active_job_state="running", can_close=False)
    result = control.execute(key(127), "cancel", SESSION, {"expected_job_id": JOB})
    assert result["result"]["state"] == "interrupting"


def test_close_http_route_uses_original_security_and_result_envelope(control):
    status, result = request(control, "/sessions/" + SESSION + "/close", "POST",
        raw=b'{"expected_last_job_id":""}', change={"Idempotency-Key": key(2)})
    assert status == 202 and result["data"]["result"] == {"session_id": SESSION, "status": "closing"}
    assert request(control, "/requests/" + key(2))[1] == result


@pytest.mark.parametrize("change", [{"Authorization": None}, {"Origin": "http://foreign.invalid"},
    {"X-ABR-Workspace-Context": "f" * 64}, {"Idempotency-Key": "bad"}])
def test_close_http_security_failure_never_invokes(control, change):
    status, _result = request(control, "/sessions/" + SESSION + "/close", "POST",
                              raw=b'{"expected_last_job_id":""}', change=change)
    assert status >= 400 and len(control.manager.calls) == 1
