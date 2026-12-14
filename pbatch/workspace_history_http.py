"""Authenticated finite GET transport for durable local task observations."""
from __future__ import annotations

import hmac
import re
import time
from urllib.parse import urlsplit

from .local_task_history_schema import HistoryError
from .workspace_control import WorkspaceControlError, bounded
from .workspace_control_http import _authenticate, _contains_token

PREFIX = "/api/workspace-history"


def _error(message="invalid history request", status=400, code="invalid_request"):
    return HistoryError(message, status, code)


def _route(handler):
    parsed = urlsplit(handler.path)
    if (handler.command != "GET" or "?" in handler.path or "#" in handler.path
            or handler.headers.get_all("Content-Length", [])
            or handler.headers.get_all("Transfer-Encoding", [])):
        raise _error()
    if parsed.path in {PREFIX + "/context", PREFIX + "/tasks"}:
        return parsed.path[len(PREFIX) + 1:], ()
    match = re.fullmatch(PREFIX + r"/sessions/(mb-[A-Za-z0-9_-]{8,80})/tasks/(job-[a-f0-9]{32})", parsed.path)
    if match:
        return "task_observation", (match[1], match[2])
    raise _error("history route not found", 404, "route_not_found")


def _context(handler, binding):
    values = handler.headers.get_all("X-ABR-Workspace-Context", [])
    if len(values) != 1:
        raise _error()
    if not re.fullmatch("[a-f0-9]{64}", values[0]) or not hmac.compare_digest(values[0], binding[1]):
        raise _error("task history context changed", 409, "history_context_changed")


def _current(handler, service, binding, action):
    _authenticate(handler)
    if (getattr(handler.server, "workspace_history", None) is not service
            or getattr(handler, "cwd", binding[3]) != binding[3]
            or getattr(handler.server, "task_source", {}).get("source_id") != binding[2]):
        raise _error("task history context changed", 409, "history_context_changed")
    service.current(binding)
    if action != "context":
        _context(handler, binding)


def handle(handler):
    until = time.monotonic() + 2
    try:
        service = getattr(handler.server, "workspace_history", None)
        if service is None:
            raise _error("history route not found", 404, "route_not_found")
        token = _authenticate(handler)
        action, arguments = _route(handler)
        binding = service.binding()
        _current(handler, service, binding, action)
        if action == "context":
            value = service.context_view(_binding=binding)
        else:
            value = getattr(service, action)(*arguments, _binding=binding, deadline=until)
        payload = bounded({"data": value})
        if _contains_token(payload, token):
            raise _error("history observation contains an access credential", 403, "history_secret")
        _current(handler, service, binding, action)
        if time.monotonic() >= until:
            raise HistoryError()
        return 200, payload
    except (HistoryError, WorkspaceControlError) as error:
        return error.status, {"error": {"code": error.code, "message": str(error)}}
    except Exception:
        return 503, {"error": {"code": "history_unavailable", "message": "task history is unavailable"}}
