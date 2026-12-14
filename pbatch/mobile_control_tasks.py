"""Finite observations of jobs belonging to the current mobile manager."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from itertools import islice
import re
import time

from .memory_records import redact
from .mobile_control import MAX_SESSIONS, MAX_TURNS, MAX_TURN_TEXT

SNAPSHOT_SECONDS = 2.0
MAX_TASKS = MAX_SESSIONS * (MAX_TURNS + 1)
REPLY_BYTES = 16384
JOB = re.compile(r"job-[a-f0-9]{32}")
SESSION = re.compile(r"mb-[A-Za-z0-9_-]{8,80}")
STATES = frozenset({"queued", "running", "interrupting", "completed",
                    "failed", "cancelled", "unknown"})
_ERRORS = {"task_not_found": (404, "task is outside the retained manager window"),
           "task_busy": (503, "owned task observation is busy; reload the window"),
           "invalid_task_snapshot": (500, "owned task snapshot is malformed")}


class OwnedTaskError(ValueError):
    def __init__(self, code):
        self.code = code
        self.status, message = _ERRORS[code]
        super().__init__(message)


def _invalid():
    raise OwnedTaskError("invalid_task_snapshot")


def _remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise OwnedTaskError("task_busy")
    return value


@contextmanager
def _locked(lock, deadline):
    if not lock.acquire(timeout=_remaining(deadline)):
        raise OwnedTaskError("task_busy")
    try:
        _remaining(deadline)
        yield
    finally:
        lock.release()


def _text(value, maximum, *, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or len(value) > maximum:
        _invalid()
    if len(value.encode("utf-8")) > maximum:
        _invalid()
    return value


def _snippet(value, maximum):
    if not isinstance(value, str) or len(value) > MAX_TURN_TEXT:
        _invalid()
    raw = redact(value).encode("utf-8")
    return raw[:maximum].decode("utf-8", errors="ignore"), len(raw) > maximum


def _identifier(value, pattern):
    value = _text(value, 128)
    if not pattern.fullmatch(value):
        _invalid()
    return value


def _state(value):
    value = _text(value, 128)
    return value if value in STATES else "unknown"


def _session(key, item):
    session_id = _identifier(item.session_id, SESSION)
    if key != session_id:
        _invalid()
    return session_id, _snippet(item.name, 512)[0]


def _active_row(session_id, name, job):
    if job.session_id != session_id:
        _invalid()
    return {"session_id": session_id, "name": name,
            "job_id": _identifier(job.job_id, JOB),
            "turn_id": _text(job.turn_id, 128), "state": _state(job.state),
            "created_at": _text(job.created_at, 128, nullable=True),
            "completed_at": None, "origin": "active"}


def _retained_row(session_id, name, turn):
    if not isinstance(turn, dict):
        _invalid()
    return {"session_id": session_id, "name": name,
            "job_id": _identifier(turn.get("job_id"), JOB),
            "turn_id": _text(turn.get("turn_id", ""), 128),
            "state": _state(turn.get("status", "unknown")),
            "created_at": _text(turn.get("created_at"), 128, nullable=True),
            "completed_at": _text(turn.get("completed_at"), 128, nullable=True),
            "origin": "retained_turn"}


def _rows(item, session_id, name, deadline):
    if not isinstance(item.turns, (deque, list, tuple)):
        _invalid()
    selected = list(islice(reversed(item.turns), MAX_TURNS))[::-1]
    rows = []
    if item.active_job is not None:
        rows.append((_active_row(session_id, name, item.active_job), item.active_job))
    for turn in selected:
        _remaining(deadline)
        rows.append((_retained_row(session_id, name, turn), turn))
    identities = [row["job_id"] for row, _record in rows]
    if len(identities) != len(set(identities)):
        _invalid()
    return rows


def _membership(manager, deadline):
    with _locked(manager._lock, deadline):
        if not isinstance(manager._sessions, dict) or len(manager._sessions) > MAX_SESSIONS:
            _invalid()
        retired = manager._retired_sessions
        if type(retired) is not int or not 0 <= retired <= 2 ** 53 - 1:
            _invalid()
        return tuple(manager._sessions.items()), retired


def _still_owned(manager, items, deadline, *, exact=False, retired=None):
    with _locked(manager._lock, deadline):
        if not isinstance(manager._sessions, dict):
            _invalid()
        present = all(manager._sessions.get(key) is item for key, item in items)
        if not present:
            raise OwnedTaskError("task_busy" if exact else "task_not_found")
        if exact and (len(manager._sessions) != len(items) or manager._retired_sessions != retired):
            raise OwnedTaskError("task_busy")


def _catalog(manager, deadline):
    items, retired = _membership(manager, deadline)
    rows = []
    for key, item in items:
        with _locked(item.lock, deadline):
            session_id, name = _session(key, item)
            rows.extend(row for row, _record in _rows(item, session_id, name, deadline))
    _still_owned(manager, items, deadline, exact=True, retired=retired)
    rows.sort(key=lambda row: (row["session_id"], row["job_id"]))
    rows.sort(key=lambda row: row["created_at"] or "", reverse=True)
    _remaining(deadline)
    return {"coverage": {"retained_sessions": len(items), "retired_sessions": retired,
            "session_limit": MAX_SESSIONS, "turns_per_session_limit": MAX_TURNS,
            "max_tasks": MAX_TASKS, "omitted_turns": None},
            "tasks": rows, "returned_count": len(rows)}


def _observation(row, record, item):
    if row["origin"] == "active":
        if not isinstance(record.result, dict):
            _invalid()
        prompt, text, reason = record.prompt_excerpt, item.active_text, record.result.get("reason", "")
    else:
        prompt, text, reason = (record.get(key, "") for key in ("prompt", "text", "reason"))
    body, truncated = _snippet(text, REPLY_BYTES)
    return {"task": row, "prompt_excerpt": _snippet(prompt, 1024)[0],
            "prompt_is_excerpt": True, "text": body, "text_truncated": truncated,
            "text_is_excerpt": True, "reason": _snippet(reason, 1024)[0],
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "reply_byte_limit": REPLY_BYTES}


def _observe(manager, session_id, job_id, deadline):
    items, _retired = _membership(manager, deadline)
    selected = [(key, item) for key, item in items if key == session_id]
    if not selected:
        raise OwnedTaskError("task_not_found")
    key, item = selected[0]
    with _locked(item.lock, deadline):
        actual, name = _session(key, item)
        rows = _rows(item, actual, name, deadline)
        matched = [(row, record) for row, record in rows if row["job_id"] == job_id]
        if not matched:
            raise OwnedTaskError("task_not_found")
        result = _observation(*matched[0], item)
    _still_owned(manager, selected, deadline)
    _remaining(deadline)
    return result


def _project(callback, *arguments):
    try:
        return callback(*arguments, time.monotonic() + SNAPSHOT_SECONDS)
    except OwnedTaskError:
        raise
    except Exception:
        raise OwnedTaskError("invalid_task_snapshot") from None


def tasks(manager):
    """Copy current membership, then obtain bounded per-item metadata only."""
    return _project(_catalog, manager)


def task_observation(manager, session_id, job_id):
    """Read only an exact retained or active job, never the manager job cache."""
    if (not isinstance(session_id, str) or not SESSION.fullmatch(session_id)
            or not isinstance(job_id, str) or not JOB.fullmatch(job_id)):
        raise OwnedTaskError("task_not_found")
    return _project(_observe, manager, session_id, job_id)
