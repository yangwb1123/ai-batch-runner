"""Finite authenticated transport for the separate fixed-workspace controller."""
from __future__ import annotations

import hmac
import re
import time

from .hub_oauth_config import strict_json
from .workspace_control import KEY, SESSION, WorkspaceControlError, bounded

PREFIX = "/api/workspace-control"
MAX_BODY_BYTES = 20 * 1024
BODY_SECONDS = 10
_SECURITY_HEADERS = ("Authorization", "X-ABR-Workspace-Context", "Origin", "Idempotency-Key",
                     "Content-Length", "Content-Type", "Content-Encoding", "Transfer-Encoding")


def _error(message, status=400, code="invalid_request"):
    return WorkspaceControlError(message, status, code=code, pre_admission=True)


def _one(handler, name):
    values = handler.headers.get_all(name, [])
    if len(values) != 1:
        raise _error("one " + name + " header is required")
    return values[0]


def _authenticate(handler):
    values = handler.headers.get_all("Authorization", [])
    expected = getattr(handler.server, "workspace_token", "")
    if (len(values) != 1 or not isinstance(expected, str) or not expected
            or not re.fullmatch(r"Bearer [\x21-\x7e]{1,4096}", values[0])
            or not hmac.compare_digest(values[0][7:], expected)):
        raise WorkspaceControlError("workspace authorization required", 401, code="authorization_required")
    if any(len(handler.headers.get_all(name, [])) > 1 for name in _SECURITY_HEADERS):
        raise _error("duplicate workspace security header")
    return values[0][7:]


def _context(handler, service):
    value = _one(handler, "X-ABR-Workspace-Context")
    if not re.fullmatch(r"[a-f0-9]{64}", value) or not hmac.compare_digest(value, service.context):
        raise WorkspaceControlError("workspace control context changed", 409, code="context_changed")


def _read_body(handler, size, deadline):
    previous = handler.connection.gettimeout()
    chunks, count = [], 0
    try:
        while count < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("workspace body deadline exhausted")
            handler.connection.settimeout(remaining)
            chunk = handler.rfile.read1(min(8192, size - count))
            if not chunk:
                raise _error("workspace JSON body was truncated")
            chunks.append(chunk)
            count += len(chunk)
        if time.monotonic() >= deadline:
            raise TimeoutError("workspace body deadline exhausted")
        return b"".join(chunks)
    finally:
        handler.connection.settimeout(previous)


def _body(handler, deadline):
    length = _one(handler, "Content-Length")
    if not re.fullmatch(r"[0-9]{1,5}", length):
        raise _error("one bounded Content-Length is required")
    size = int(length)
    if not 2 <= size <= MAX_BODY_BYTES:
        raise _error("workspace JSON body must be 2..20480 bytes", 413)
    if handler.headers.get_all("Content-Encoding", []) or handler.headers.get_all("Transfer-Encoding", []):
        raise _error("workspace request encoding is unsupported")
    if _one(handler, "Content-Type").lower() not in {"application/json", "application/json; charset=utf-8"}:
        raise _error("workspace request requires UTF-8 JSON", 415)
    try:
        value = strict_json(_read_body(handler, size, deadline))
    except (UnicodeError, ValueError, RecursionError):
        raise _error("workspace request is not strict UTF-8 JSON") from None
    if not isinstance(value, dict):
        raise _error("workspace body must be an object")
    return value


def _route(method, path):
    if method == "GET" and path in {"/context", "/sessions", "/requests", "/tasks"}:
        return path[1:], ""
    match = re.fullmatch(r"/sessions/(mb-[A-Za-z0-9_-]{8,80})/tasks/(job-[a-f0-9]{32})", path)
    if method == "GET" and match:
        return "task_observation", (match[1], match[2])
    if method == "GET" and path.startswith("/requests/") and KEY.fullmatch(path[len("/requests/"):]):
        return "request", path[len("/requests/"):]
    if method == "GET" and path.startswith("/sessions/") and SESSION.fullmatch(path[len("/sessions/"):]):
        return "detail", path[len("/sessions/"):]
    if method == "POST" and path == "/sessions":
        return "create", ""
    match = re.fullmatch(r"/sessions/(mb-[A-Za-z0-9_-]{8,80})/(turn|cancel|close)", path)
    if method == "POST" and match:
        return "send" if match[2] == "turn" else match[2], match[1]
    raise _error("workspace control route not found", 404, "route_not_found")


def _read(service, action, target, *, task_binding=None):
    if action == "context":
        return service.context_view()
    if action == "sessions":
        return service.sessions()
    if action == "tasks":
        return service.tasks(_binding=task_binding)
    if action == "task_observation":
        return service.task_observation(*target, _binding=task_binding)
    if action == "detail":
        return service.detail(target)
    if action == "requests":
        return service.requests()
    return service.request(target)


def _task_boundary(handler, service):
    manager = service.manager
    declared_cwd = getattr(handler, "cwd", None)
    values = (service.context, service.source_id, manager.cwd, declared_cwd)
    if (not all(isinstance(value, str) and value for value in values[:3])
            or declared_cwd is not None and declared_cwd != manager.cwd):
        raise WorkspaceControlError("owned task workspace is malformed", 500, code="invalid_task_snapshot")
    return manager, values


def _task_current(handler, service, binding):
    _authenticate(handler)
    manager, values = binding
    if (getattr(handler.server, "workspace_control", None) is not service
            or service.manager is not manager or service._closed
            or (service.context, service.source_id, manager.cwd, getattr(handler, "cwd", None)) != values):
        raise WorkspaceControlError("owned task context changed during observation", 409, code="context_changed")
    _context(handler, service)


def _contains_token(value, token):
    if isinstance(value, str):
        return token in value
    if isinstance(value, dict):
        return any(_contains_token(item, token) for item in value.values())
    if isinstance(value, list):
        return any(_contains_token(item, token) for item in value)
    return False


def _task_read(handler, service, action, target, request_token):
    binding = _task_boundary(handler, service)
    payload = bounded({"data": _read(service, action, target, task_binding=binding)})
    _task_current(handler, service, binding)
    if _contains_token(payload, request_token):
        raise WorkspaceControlError("owned task contains the current access credential", 403, code="task_secret")
    _task_current(handler, service, binding)
    return 200, payload


def _read_response(handler, service, action, target, request_token):
    if action in {"tasks", "task_observation"}:
        return _task_read(handler, service, action, target, request_token)
    return 200, {"data": _read(service, action, target)}


def _write(handler, service, action, target, deadline):
    origin = _one(handler, "Origin")
    if not hmac.compare_digest(origin, service.origin):
        raise _error("workspace mutation origin mismatch", 403, "origin_mismatch")
    key = _one(handler, "Idempotency-Key")
    if not KEY.fullmatch(key):
        raise _error("invalid workspace idempotency key")
    body = _body(handler, deadline)
    _authenticate(handler)
    _context(handler, service)
    if getattr(handler.server, "workspace_control", None) is not service:
        raise WorkspaceControlError("workspace control service changed", 409, code="context_changed")
    receipt = service.execute(key, action, target, body)
    return receipt["http_status"], {"data": receipt}


def handle(handler, method, path, query):
    deadline, service, bound = time.monotonic() + BODY_SECONDS, None, False
    try:
        request_token = _authenticate(handler)
        if query or "?" in handler.path or "#" in handler.path:
            raise _error("workspace control does not accept query fields")
        if not path.startswith(PREFIX + "/"):
            raise _error("workspace control route not found", 404, "route_not_found")
        action, target = _route(method, path[len(PREFIX):])
        service = getattr(handler.server, "workspace_control", None)
        if method == "GET" and action == "context" and service is None:
            return 200, {"data": {"enabled": False}}
        if service is None:
            raise WorkspaceControlError("workspace control is disabled", 403, code="control_disabled")
        if action != "context":
            _context(handler, service)
            bound = True
        if method == "GET":
            status, payload = _read_response(handler, service, action, target, request_token)
        else:
            status, payload = _write(handler, service, action, target, deadline)
        return status, bounded(payload)
    except TimeoutError:
        error = _error("workspace body deadline exhausted", 408)
    except WorkspaceControlError as exc:
        error = exc
    except Exception:
        error = WorkspaceControlError("workspace operation outcome unavailable", 500, code="outcome_unavailable")
    if method == "POST":
        handler.close_connection = True
    payload = {"error": {"code": error.code, "message": str(error)}}
    if bound and error.pre_admission:
        payload.update(invocation_started=False, context=service.context)
    return error.status, payload
