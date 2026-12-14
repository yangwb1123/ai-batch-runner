"""Strict transport admission for the separate, read-only bounded task browser."""
import hmac
import re
from urllib.parse import parse_qsl, urlsplit

from .task_center import browse
from .task_center_query import TaskQuery, TaskQueryError, bounded

_FIELDS = {"source", "q", "status", "order", "limit", "offset", "revision", "lifecycle"}


def _authenticate(handler):
    if not handler.global_tasks:
        raise TaskQueryError("global task view is disabled", 404, "global_disabled")
    expected = handler.token
    if not isinstance(expected, str) or not expected:
        raise TaskQueryError("global task view requires an access token", 403, "authorization_required")
    values = handler.headers.get_all("Authorization", [])
    if (len(values) != 1 or not re.fullmatch(r"Bearer [\x21-\x7e]{1,4096}", values[0])
            or not expected.isascii() or not hmac.compare_digest(values[0][7:], expected)):
        raise TaskQueryError("task browser authorization required", 401, "authorization_required")


def _query(raw_path):
    if not raw_path.isascii() or len(raw_path) > 8192 or "#" in raw_path:
        raise TaskQueryError("invalid or oversized task query")
    raw = urlsplit(raw_path).query
    if re.search(r"%(?![a-fA-F0-9]{2})", raw):
        raise TaskQueryError("invalid task query percent encoding")
    try:
        fields = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                           encoding="utf-8", errors="strict", max_num_fields=len(_FIELDS)) if raw else []
    except (ValueError, UnicodeError):
        raise TaskQueryError("task query must use bounded strict UTF-8 fields") from None
    values = {}
    for key, value in fields:
        if key not in _FIELDS or key in values:
            raise TaskQueryError("unknown or duplicate task query field")
        values[key] = value
    for key in ("order", "revision", "limit", "offset"):
        if key in values and not values[key]:
            raise TaskQueryError("task query field must not be blank")
    for key in ("limit", "offset"):
        if key in values:
            if not re.fullmatch(r"[0-9]{1,6}", values[key]):
                raise TaskQueryError("task query numeric fields require bounded integers")
            values[key] = int(values[key])
    if "q" in values:
        values["search"] = values.pop("q")
    return TaskQuery(**values)


def handle(handler):
    try:
        _authenticate(handler)
        query = _query(handler.path)
        context = handler._task_context()
        return 200, bounded(browse(query, **context))
    except TaskQueryError as exc:
        return exc.status, {"error": str(exc), "code": exc.code}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return 503, {"error": "task evidence is currently unavailable", "code": "window_unavailable"}
