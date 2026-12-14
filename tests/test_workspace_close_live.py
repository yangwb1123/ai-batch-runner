"""Actual HTTP + AgentSession idle close; synthetic runtime, owned ephemeral listener."""
import http.client
import json
import time

from pbatch.agent_session import AgentSession
from pbatch.mobile_control import MobileSessionManager
from pbatch.workspace_control import WorkspaceControl
from test_agent_session import FakeRuntime
from test_workspace_control import key
from test_workspace_control_http_live import server, headers

PREFIX = "/api/workspace-control"


def test_real_http_close_receipt_waits_for_actual_sdk_cleanup_and_preserves_readable_history(server, tmp_path):
    httpd, original = server
    runtimes = []
    def factory(options):
        runtime = FakeRuntime(); runtimes.append(runtime)
        return AgentSession(runtime, options)
    manager = MobileSessionManager(str(tmp_path), max_sessions=1, session_factory=factory)
    service = WorkspaceControl(manager, origin=original.origin, source_id="src-live-close")
    httpd.workspace_control = service
    connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
    def request(method, path, body=None, number=1):
        values = headers(service, post=method == "POST")
        if method == "POST": values["Idempotency-Key"] = key(number)
        raw = json.dumps(body).encode() if body is not None else None
        connection.request(method, PREFIX + path, raw, values)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    try:
        status, created = request("POST", "/sessions", {"name": "owned"})
        assert status == 201
        identity = created["data"]["result"]["session_id"]
        status, accepted = request("POST", "/sessions/" + identity + "/close",
                                   {"expected_last_job_id": ""}, number=2)
        assert status == 202 and accepted["data"]["result"] == {"session_id": identity, "status": "closing"}
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status, detail = request("GET", "/sessions/" + identity)
            if detail["data"]["status"] == "closed": break
            time.sleep(0.01)
        assert status == 200 and detail["data"]["status"] == "closed" and runtimes[0].closed
        assert all(detail["data"][name] is False for name in ("can_send", "can_cancel", "can_close"))
        assert request("GET", "/requests/" + key(2))[1] == accepted
        assert request("GET", "/context")[1]["data"]["capacity"]["active_sessions"] == 0
        assert request("POST", "/sessions", {"name": "replacement"}, number=3)[0] == 201
        assert request("GET", "/sessions/" + identity)[1]["data"]["status"] == "closed"
    finally:
        connection.close(); service.close(); httpd.workspace_control = original
