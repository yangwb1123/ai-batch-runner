"""Bounded receipts for explicit, fixed-workspace, manager-owned operations."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
import threading

from .mobile_control import MAX_PROMPT_BYTES, MAX_SESSION_NAME_BYTES, MobileControlConflict
from .workspace_control_origin import checked_origin

MAX_REQUESTS = 128
MAX_REPLY_BYTES = 16384
MAX_RESPONSE_BYTES = 1024 * 1024
KEY = re.compile(r"wc-[a-f0-9]{32}")
SESSION = re.compile(r"mb-[A-Za-z0-9_-]{8,80}")
JOB = re.compile(r"job-[a-f0-9]{32}")


class WorkspaceControlError(ValueError):
    def __init__(self, message, status=409, *, code="control_error", pre_admission=False):
        super().__init__(message)
        self.status = status
        self.code, self.pre_admission = code, pre_admission


def bounded(value):
    """Keep the entire wire response finite instead of publishing a partial success."""
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise WorkspaceControlError("workspace response budget exceeded", 413)
    return value


def _text(value, maximum, *, allow_empty=False):
    if not isinstance(value, str) or (not value.strip() and not (allow_empty and value == "")):
        raise WorkspaceControlError("workspace request requires bounded text", 400, code="invalid_request", pre_admission=True)
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise WorkspaceControlError("workspace request contains invalid Unicode", 400, code="invalid_request", pre_admission=True) from None
    if size > maximum:
        raise WorkspaceControlError("workspace request text budget exceeded", 413, code="invalid_request", pre_admission=True)
    return value


def _body(action, body):
    expected = {"create": "name", "send": "prompt", "cancel": "expected_job_id",
                "close": "expected_last_job_id"}.get(action)
    if expected is None or not isinstance(body, dict) or set(body) != {expected}:
        raise WorkspaceControlError("invalid workspace request fields", 400, code="invalid_request", pre_admission=True)
    limit = MAX_SESSION_NAME_BYTES if action == "create" else MAX_PROMPT_BYTES
    _text(body[expected], limit, allow_empty=action in {"create", "close"})
    if action in {"cancel", "close"} and body[expected] and not JOB.fullmatch(body[expected]):
        raise WorkspaceControlError("invalid expected job identity", 400, code="invalid_request", pre_admission=True)
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _clipped_reply(value):
    value = value if isinstance(value, str) else ""
    encoded = value.encode("utf-8")
    return encoded[:MAX_REPLY_BYTES].decode("utf-8", errors="ignore"), len(encoded) > MAX_REPLY_BYTES


class WorkspaceControl:
    def __init__(self, manager, *, origin, source_id):
        self.manager, self.origin, self.source_id = manager, checked_origin(origin), str(source_id)
        self.context = secrets.token_hex(32)
        self._lock = threading.RLock()
        self._records = {}
        self._fingerprints = {}
        self._closed = False

    def context_view(self):
        with self._lock:
            if self._closed:
                return {"enabled": False}
        manager = self.manager
        value = {"enabled": True, "context": self.context, "workspace": manager.cwd,
                        "source_id": self.source_id,
                        "configuration": {"agent": manager.agent, "model": manager.model,
                            "provider": manager.provider, "runtime": manager.runtime,
                            "timeout_seconds": manager.timeout},
                        "limits": {"prompt_bytes": MAX_PROMPT_BYTES, "sessions": manager.max_sessions,
                                   "requests": MAX_REQUESTS}}
        if callable(getattr(manager, "capacity_view", None)):
            value["capacity"] = manager.capacity_view()
        return bounded(value)

    def _open(self):
        if self._closed:
            raise WorkspaceControlError("workspace control service is closed", code="control_closed", pre_admission=True)

    def sessions(self):
        with self._lock:
            self._open()
        return bounded([self._summary(row) for row in self.manager.owned_list()])

    @staticmethod
    def _task_envelope(context, source_id):
        if (not isinstance(context, str) or not re.fullmatch(r"[a-f0-9]{64}", context)
                or not isinstance(source_id, str) or not re.fullmatch(r"src-[a-f0-9]{24}", source_id)):
            raise WorkspaceControlError("owned task context is malformed", 500, code="invalid_task_snapshot")
        return {"schema": "abr.workspace-tasks.v1", "context": context,
                "source_id": source_id, "window_only": True, "persistent": False,
                "grants_execution": False}

    def _task_projection(self, operation, *arguments, _binding=None):
        from .mobile_control_tasks import OwnedTaskError
        self._open()
        if _binding is None:
            manager, context, source_id = self.manager, self.context, self.source_id
        else:
            manager, values = _binding
            context, source_id = values[:2]
        envelope = self._task_envelope(context, source_id)
        try:
            projection = getattr(manager, operation)(*arguments)
        except OwnedTaskError as exc:
            raise WorkspaceControlError(str(exc), exc.status, code=exc.code) from None
        return bounded({**envelope, **projection})

    def tasks(self, *, _binding=None):
        return self._task_projection("tasks", _binding=_binding)

    def task_observation(self, session_id, job_id, *, _binding=None):
        return self._task_projection("task_observation", session_id, job_id, _binding=_binding)

    @staticmethod
    def _summary(row):
        fields = ("session_id", "name", "created_at", "status", "managed", "controllable",
                  "active_job_id", "active_turn_id", "active_job_state", "error")
        value = {key: row[key] for key in fields if key in row}
        value["active_job_state"] = row.get("active_job_state", "") if row.get("active_job_id") else ""
        if row.get("active_job_id") and value["active_job_state"] not in {"queued", "running", "interrupting"}:
            raise WorkspaceControlError("owned manager returned an invalid job state", 500)
        value["can_send"] = bool(row.get("managed") and row.get("controllable"))
        value["can_cancel"] = bool(row.get("managed") and row.get("active_job_id")
                                   and row.get("active_job_state") != "interrupting")
        if "last_job_id" in row:
            last = row["last_job_id"]
            if not isinstance(last, str) or last and not JOB.fullmatch(last):
                raise WorkspaceControlError("owned manager returned an invalid last job identity", 500)
            value["last_job_id"] = last
        value["can_close"] = row.get("can_close") is True and "last_job_id" in value
        return value

    def detail(self, session_id):
        with self._lock:
            self._open()
        if not isinstance(session_id, str) or not SESSION.fullmatch(session_id):
            raise WorkspaceControlError("invalid owned session identity", 400, code="invalid_request", pre_admission=True)
        try:
            raw = self.manager.detail(session_id)
        except KeyError:
            raise WorkspaceControlError("owned session not found", 404, code="session_unavailable", pre_admission=True) from None
        value = self._summary(raw)
        turns, events = raw.get("turns", []), raw.get("events", [])
        value.update(turns=[], events=copy.deepcopy(events[-20:]), active_text=raw.get("active_text", ""),
                     active_text_is_excerpt=True)
        for turn in turns[-10:]:
            row = {key: turn[key] for key in ("job_id", "turn_id", "created_at", "completed_at",
                                             "status", "prompt", "reason") if key in turn}
            row["text"], row["text_truncated"] = _clipped_reply(turn.get("text", ""))
            row["prompt_is_excerpt"] = True
            value["turns"].append(row)
        value["coverage"] = {"turns_returned": len(value["turns"]), "turns_available_in_manager_window": len(turns),
            "events_returned": len(value["events"]), "events_available_in_manager_window": len(events),
            "history_is_bounded": True, "reply_byte_limit": MAX_REPLY_BYTES}
        return bounded(value)

    def requests(self):
        with self._lock:
            self._open()
            return bounded(copy.deepcopy(list(self._records.values())[-20:]))

    def request(self, key):
        with self._lock:
            self._open()
            if key not in self._records:
                raise WorkspaceControlError("workspace request not found", 404)
            return copy.deepcopy(self._records[key])

    def _reserve(self, key, action, target, canonical):
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise WorkspaceControlError("invalid workspace idempotency key", 400, code="invalid_request", pre_admission=True)
        fingerprint = hashlib.sha256((action + "\0" + target + "\0" + canonical).encode()).hexdigest()
        with self._lock:
            self._open()
            if key in self._records:
                if self._fingerprints[key] != fingerprint:
                    raise WorkspaceControlError("workspace key already binds a different request", code="request_key_conflict")
                return copy.deepcopy(self._records[key])
            if len(self._records) >= MAX_REQUESTS:
                raise WorkspaceControlError("workspace request capacity reached; retained evidence was not removed", code="request_capacity", pre_admission=True)
            if action != "cancel" and len(self._records) >= MAX_REQUESTS - self.manager.max_sessions:
                raise WorkspaceControlError("ordinary request capacity reached; cancellation slots remain reserved", code="request_capacity", pre_admission=True)
            self._fingerprints[key] = fingerprint
            self._records[key] = {"request_id": key, "context": self.context, "action": action,
                "target": target, "body_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                "status": "pending", "http_status": 202, "result": {}, "error": ""}
            return None

    def _preflight(self, action, target, body):
        if action == "create":
            if target:
                raise WorkspaceControlError("create request cannot select a session", 400, code="invalid_request", pre_admission=True)
            return
        current = self.detail(target)
        if action == "send" and not current["can_send"]:
            raise WorkspaceControlError("owned session is not idle", code="session_conflict", pre_admission=True)
        if action == "cancel" and (not current["can_cancel"]
                or current.get("active_job_id") != body["expected_job_id"]):
            raise WorkspaceControlError("active job changed; reload before requesting cancellation", code="job_conflict", pre_admission=True)
        if action == "close":
            if not current["can_close"]:
                raise WorkspaceControlError("owned session cannot be closed as idle", code="session_conflict", pre_admission=True)
            if current.get("last_job_id") != body["expected_last_job_id"]:
                raise WorkspaceControlError("last job changed; reload before closing", code="job_conflict", pre_admission=True)

    def execute(self, key, action, target, body):
        canonical = _body(action, body)
        if not isinstance(target, str):
            raise WorkspaceControlError("invalid workspace target", 400)
        # A duplicate must reuse its receipt even if the original mutation changed current state.
        with self._lock:
            self._open()
            if not isinstance(key, str) or key not in self._records:
                self._preflight(action, target, body)
            previous = self._reserve(key, action, target, canonical)
        if previous is not None:
            return previous
        try:
            result, status = self._invoke(action, target, json.loads(canonical))
            update = {"status": "completed", "http_status": status, "result": result, "error": ""}
        except MobileControlConflict:
            update = {"status": "failed", "http_status": 409, "result": {},
                      "error": "workspace request rejected; inspect current owned session before any new action"}
        except Exception:
            update = {"status": "unknown", "http_status": 500, "result": {},
                      "error": "workspace operation outcome unknown; inspect the original request and owned session"}
        with self._lock:
            self._records[key].update(update)
            return bounded(copy.deepcopy(self._records[key]))

    def _invoke(self, action, target, body):
        if action == "create":
            row = self.manager.create(body["name"])
            return {key: row[key] for key in ("session_id", "managed", "status")}, 201
        if action == "close":
            row = self.manager.close_session(target, expected_last_job_id=body["expected_last_job_id"])
            return {key: row[key] for key in ("session_id", "status")}, 202
        if action == "send":
            row = self.manager.start_turn(target, body["prompt"])
        else:
            row = self.manager.cancel(target, expected_job_id=body["expected_job_id"])
        return {key: row[key] for key in ("session_id", "job_id", "turn_id", "state")}, 202

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.manager.close()
