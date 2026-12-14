"""Actual loopback HTTP transport; synthetic manager, no provider execution."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time

import pytest

from pbatch.workspace_control import WorkspaceControl
from pbatch.workspace_control_http import handle
from test_workspace_control import Manager, SESSION, key

TOKEN = "synthetic-live-control-token"
PREFIX = "/api/workspace-control"


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def dispatch(self, method):
            status, payload = handle(self, method, self.path.split("?", 1)[0], {})
            raw = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self.dispatch("GET")

        def do_POST(self):
            self.dispatch("POST")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    origin = "http://127.0.0.1:" + str(httpd.server_port)
    service = WorkspaceControl(Manager(), origin=origin, source_id="src-live")
    httpd.workspace_control, httpd.workspace_token, httpd.workspace_origin = service, TOKEN, origin
    worker = threading.Thread(target=httpd.serve_forever, daemon=True)
    worker.start()
    try:
        yield httpd, service
    finally:
        httpd.shutdown(); httpd.server_close(); worker.join(timeout=3); service.close()
        assert not worker.is_alive()


def headers(service, *, post=False):
    result = {"Authorization": "Bearer " + TOKEN, "X-ABR-Workspace-Context": service.context}
    if post:
        result.update(Origin=service.origin, **{"Idempotency-Key": key(), "Content-Type": "application/json"})
    return result


def test_real_http_authentication_create_receipt_and_duplicate_header_rejection(server):
    httpd, service = server
    connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
    try:
        connection.request("GET", PREFIX + "/context")
        response = connection.getresponse(); assert response.status == 401; response.read()
        connection.request("POST", PREFIX + "/sessions", b'{"name":"live"}', headers(service, post=True))
        response = connection.getresponse(); assert response.status == 201
        receipt = json.loads(response.read())["data"]
        assert receipt["result"]["session_id"] == SESSION
        connection.request("GET", PREFIX + "/requests/" + key(), headers=headers(service))
        response = connection.getresponse(); assert response.status == 200
        assert json.loads(response.read())["data"] == receipt
        connection.putrequest("GET", PREFIX + "/context")
        connection.putheader("Authorization", "Bearer " + TOKEN)
        connection.putheader("Authorization", "Bearer " + TOKEN)
        connection.endheaders()
        response = connection.getresponse(); assert response.status == 401; response.read()
        assert service.manager.calls == [("create", "live")]
    finally:
        connection.close()


def test_real_body_drip_cannot_extend_the_whole_read_window(server, monkeypatch):
    from pbatch import workspace_control_http
    monkeypatch.setattr(workspace_control_http, "BODY_SECONDS", 0.08)
    httpd, service = server
    connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
    stopped = threading.Event()
    try:
        connection.putrequest("POST", PREFIX + "/sessions")
        for name, value in headers(service, post=True).items():
            connection.putheader(name, value)
        connection.putheader("Content-Length", "18"); connection.endheaders()
        def drip():
            for value in b'{"name":"slowly"} ':
                if stopped.wait(0.02):
                    return
                try:
                    connection.send(bytes([value]))
                except OSError:
                    return
        producer = threading.Thread(target=drip, daemon=True)
        started = time.monotonic(); producer.start()
        response = connection.getresponse()
        assert response.status == 408 and time.monotonic() - started < 1
        result = json.loads(response.read())
        assert result["invocation_started"] is False and service.manager.calls == []
    finally:
        stopped.set(); connection.close()
        if "producer" in locals():
            producer.join(timeout=2)
            assert not producer.is_alive()
