"""Strict transport and exact request receipts for workspace-owned control."""
from email.message import Message
from io import BytesIO
from types import SimpleNamespace
import json

import pytest

from test_workspace_control import Manager, SESSION, JOB, key

PREFIX = "/api/workspace-control"
TOKEN = "synthetic-workspace-token"
ORIGIN = "http://127.0.0.1:8731"


class Connection:
    def __init__(self):
        self.timeout = None
        self.set_values = []

    def gettimeout(self):
        return self.timeout

    def settimeout(self, value):
        self.set_values.append(value)
        self.timeout = value


def handler(service, suffix, *, raw=b"{}", method="GET", change=None, duplicate=None):
    headers = Message()
    values = {"Authorization": "Bearer " + TOKEN}
    if service is not None:
        values["X-ABR-Workspace-Context"] = service.context
    if method == "POST":
        values.update({"Origin": ORIGIN, "Idempotency-Key": key(),
                       "Content-Length": str(len(raw)), "Content-Type": "application/json"})
    values.update(change or {})
    for name, value in values.items():
        if value is not None:
            headers.add_header(name, value)
    if duplicate:
        headers.add_header(*duplicate)
    server = SimpleNamespace(workspace_control=service, workspace_token=TOKEN, workspace_origin=ORIGIN)
    return SimpleNamespace(server=server, headers=headers, path=PREFIX + suffix,
                           connection=Connection(), rfile=BytesIO(raw), close_connection=False)


@pytest.fixture
def service():
    from pbatch.workspace_control import WorkspaceControl
    return WorkspaceControl(Manager(), origin=ORIGIN, source_id="src-owned")


def request(service, suffix, method="GET", *, raw=b"{}", change=None, duplicate=None):
    from pbatch.workspace_control_http import handle
    h = handler(service, suffix, raw=raw, method=method, change=change, duplicate=duplicate)
    return handle(h, method, h.path.split("?", 1)[0], {})


def test_disabled_context_is_authenticated_and_does_not_enable_other_routes():
    assert request(None, "/context") == (200, {"data": {"enabled": False}})
    assert request(None, "/context", change={"Authorization": None})[0] == 401
    assert request(None, "/sessions")[0] == 403


def test_create_read_receipt_send_and_owned_detail_use_envelopes(service):
    status, created = request(service, "/sessions", "POST", raw=b'{"name":"fixture"}')
    assert status == 201 and created["data"]["result"]["session_id"] == SESSION
    assert request(service, "/requests/" + key())[1] == created
    assert request(service, "/sessions")[1]["data"][0]["managed"] is True
    assert request(service, "/sessions/" + SESSION)[1]["data"]["session_id"] == SESSION
    sent = request(service, "/sessions/" + SESSION + "/turn", "POST", raw=b'{"prompt":"work"}',
                   change={"Idempotency-Key": key(2)})
    assert sent[0] == 202 and sent[1]["data"]["result"]["job_id"] == JOB


@pytest.mark.parametrize("header,value", [("Authorization", None), ("Authorization", "Bearer wrong"),
    ("X-ABR-Workspace-Context", "f" * 64), ("Origin", "http://foreign.invalid"),
    ("Idempotency-Key", "bad"), ("Content-Type", "text/plain"),
    ("Content-Encoding", "gzip"), ("Transfer-Encoding", "chunked"),
    ("Content-Length", "20481"), ("Content-Length", "-1")])
def test_invalid_security_and_transport_headers_never_execute(service, header, value):
    status, body = request(service, "/sessions", "POST", raw=b'{"name":"fixture"}', change={header: value})
    assert status >= 400 and "error" in body and service.manager.calls == []
    if header in {"Authorization", "X-ABR-Workspace-Context"}:
        assert "context" not in body and "invocation_started" not in body


@pytest.mark.parametrize("name,value", [("Authorization", "Bearer " + TOKEN),
    ("X-ABR-Workspace-Context", "a" * 64), ("Origin", ORIGIN), ("Idempotency-Key", key()),
    ("Content-Type", "application/json"), ("Content-Length", "2")])
def test_duplicate_security_headers_are_rejected(service, name, value):
    status, _body = request(service, "/sessions", "POST", duplicate=(name, value))
    assert status >= 400 and service.manager.calls == []


@pytest.mark.parametrize("raw", [b'{"name":"one","name":"two"}', b'{"name":NaN}',
    b'{"name":Infinity}', b'{"name":"one","cwd":"/foreign"}', b'[]', b'\xff\xfe',
    b'{"name":"\\ud800"}'])
def test_bad_json_is_rejected_with_no_manager_invocation(service, raw):
    status, result = request(service, "/sessions", "POST", raw=raw)
    assert status >= 400 and service.manager.calls == []
    assert result["invocation_started"] is False and result["context"] == service.context


@pytest.mark.parametrize("suffix", ["/context?foo=", "/context?token=", "/sessions?", "/sessions?limit=1"])
def test_raw_queries_cannot_disappear_through_parse_qs(service, suffix):
    assert request(service, suffix)[0] == 400
    assert service.manager.calls == []


def test_capacity_is_known_pre_admission_but_unknown_invocation_is_not(service):
    for number in range(126):
        service.execute(key(number), "create", "", {"name": "fixture"})
    status, response = request(service, "/sessions", "POST", raw=b'{"name":"fixture"}',
                               change={"Idempotency-Key": key(127)})
    assert status == 409 and response["error"]["code"] == "request_capacity"
    assert response["invocation_started"] is False and response["context"] == service.context


def test_unknown_operation_receipt_is_not_labeled_safe_to_replay(service):
    service.manager.failure = RuntimeError("outcome uncertain")
    status, response = request(service, "/sessions", "POST", raw=b'{"name":"fixture"}')
    assert status == 500 and response["data"]["status"] == "unknown"
    assert "invocation_started" not in response
    service.manager.failure = None
    assert request(service, "/sessions", "POST", raw=b'{"name":"fixture"}') == (status, response)
    assert len(service.manager.calls) == 1


def test_body_window_is_whole_request_and_restores_socket_timeout(service, monkeypatch):
    from pbatch import workspace_control_http as transport
    values = iter(range(0, 40, 3))
    monkeypatch.setattr(transport.time, "monotonic", lambda: next(values))
    h = handler(service, "/sessions", method="POST", raw=b'{"name":"fixture"}')
    stream = h.rfile
    h.rfile = SimpleNamespace(read1=lambda size: stream.read(1))
    status, response = transport.handle(h, "POST", h.path, {})
    assert status == 408 and response["invocation_started"] is False
    assert stream.tell() < len(b'{"name":"fixture"}')
    assert h.connection.timeout is None and h.close_connection
    waits = [value for value in h.connection.set_values if value is not None]
    assert waits == sorted(waits, reverse=True) and service.manager.calls == []


def test_entire_response_budget_fails_closed_instead_of_publishing_partial_detail(service):
    service.execute(key(), "create", "", {"name": "fixture"})
    service.manager.sessions[SESSION]["events"] = [{"payload": {"text": "界" * 400000}}]
    status, body = request(service, "/sessions/" + SESSION)
    assert status == 413 and "data" not in body


def test_mutation_origin_and_security_context_are_rechecked_after_body(service):
    from pbatch.workspace_control_http import handle
    h = handler(service, "/sessions", method="POST", raw=b'{"name":"fixture"}')
    stream = h.rfile
    def rotate(size):
        value = stream.read(size)
        h.server.workspace_token = "rotated-token"
        return value
    h.rfile = SimpleNamespace(read1=rotate)
    status, result = handle(h, "POST", h.path, {})
    assert status == 401 and "context" not in result and "invocation_started" not in result
    assert service.manager.calls == []
