"""Strict bounded records for observations of locally admitted Web jobs."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from .memory_records import redact

MAX_TASKS = 512
MAX_METADATA_BYTES = 8192
MAX_SNAPSHOT_BYTES = 32768
REPLY_BYTES = 16384
MAX_INPUT_BYTES = 64 * 1024
TERMINAL = {"completed", "failed", "cancelled"}
STATES = TERMINAL | {"queued", "running", "interrupting", "unknown"}
SESSION = re.compile(r"mb-[A-Za-z0-9_-]{8,80}")
JOB = re.compile(r"job-[a-f0-9]{32}")
SOURCE = re.compile(r"src-[a-f0-9]{24}")
WRITER = re.compile(r"wh-[a-f0-9]{32}")
ROW_FIELDS = {"session_id", "name", "job_id", "turn_id", "state", "recorded_state",
              "created_at", "completed_at", "recorded_at", "writer_id", "result_available"}
META_FIELDS = ROW_FIELDS | {"schema", "boundary_id", "snapshot", "snapshot_sha256"}
BODY_FIELDS = {"schema", "boundary_id", "session_id", "job_id", "writer_id", "turn_id",
               "recorded_state", "prompt_excerpt", "prompt_is_excerpt", "text",
               "text_truncated", "text_is_excerpt", "reason", "observed_at", "reply_byte_limit"}


class HistoryError(ValueError):
    def __init__(self, message="task history is unavailable", status=503,
                 code="history_unavailable", *, pre_admission=False, latch_fault=False):
        super().__init__(message)
        self.status, self.code, self.pre_admission = status, code, pre_admission
        self.latch_fault = latch_fault


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def text(value, maximum, *, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or len(value) > maximum or len(value.encode("utf-8")) > maximum:
        raise HistoryError()


def identity(value, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise HistoryError()


def clipped(value, maximum, sanitizer=None):
    if (not isinstance(value, str) or len(value) > MAX_INPUT_BYTES
            or len(value.encode("utf-8")) > MAX_INPUT_BYTES):
        raise HistoryError()
    value = redact(value)
    if sanitizer is not None:
        value = sanitizer(value)
    # Controls are display data, never terminal or JSON framing instructions.
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(c if ord(c) >= 32 or c in "\n\t" else " " for c in value)
    raw = value.encode("utf-8")
    return raw[:maximum].decode("utf-8", errors="ignore"), len(raw) > maximum


def encoded(value, maximum):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False,
                     sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > maximum:
        raise HistoryError()
    return raw


def digest(value):
    return hashlib.sha256(value).hexdigest()


def fit_snapshot(value):
    """Bound JSON escaping too, preserving code points and truthful clipping."""
    reply = value["text"]
    empty = {**value, "text": "", "text_truncated": False}
    budget = MAX_SNAPSHOT_BYTES - len(encoded(empty, MAX_SNAPSHOT_BYTES))
    used, kept = 0, []
    for character in reply:
        size = len(json.dumps(character, ensure_ascii=False).encode("utf-8")) - 2
        if used + size > budget:
            value.update(text="".join(kept), text_truncated=True)
            return
        kept.append(character)
        used += size


def validate_metadata(value, boundary_id, job_id=None):
    if not isinstance(value, dict) or set(value) != META_FIELDS:
        raise HistoryError()
    if value["schema"] != "abr.local-task-history-record.v1" or value["boundary_id"] != boundary_id:
        raise HistoryError()
    identity(value["session_id"], SESSION)
    identity(value["job_id"], JOB)
    identity(value["writer_id"], WRITER)
    for field, limit in [("name", 128), ("turn_id", 128), ("created_at", 64), ("recorded_at", 64)]:
        text(value[field], limit)
    text(value["completed_at"], 64, nullable=True)
    recorded = value["recorded_state"]
    if not isinstance(recorded, str) or recorded not in STATES:
        raise HistoryError()
    terminal = recorded in TERMINAL
    if (value["state"] != (recorded if terminal else "unknown")
            or type(value["result_available"]) is not bool or value["result_available"] != terminal
            or value["snapshot"] != ("terminal.json" if terminal else "queued.json")
            or (value["completed_at"] is not None) != terminal):
        raise HistoryError()
    if not isinstance(value["snapshot_sha256"], str) or not re.fullmatch("[a-f0-9]{64}", value["snapshot_sha256"]):
        raise HistoryError()
    if job_id is not None and value["job_id"] != job_id:
        raise HistoryError()
    encoded(value, MAX_METADATA_BYTES)
    return value


def validate_snapshot(value, metadata, boundary_id):
    if not isinstance(value, dict) or set(value) != BODY_FIELDS:
        raise HistoryError()
    if value["schema"] != "abr.local-task-history-snapshot.v1" or value["boundary_id"] != boundary_id:
        raise HistoryError()
    for key in ("session_id", "job_id", "writer_id", "turn_id", "recorded_state"):
        if value[key] != metadata[key]:
            raise HistoryError()
    for field, limit in [("prompt_excerpt", 1024), ("text", REPLY_BYTES), ("reason", 1024), ("observed_at", 64)]:
        text(value[field], limit)
    if (value["prompt_is_excerpt"] is not True or value["text_is_excerpt"] is not True
            or type(value["text_truncated"]) is not bool
            or type(value["reply_byte_limit"]) is not int or value["reply_byte_limit"] != REPLY_BYTES):
        raise HistoryError()
    if metadata["recorded_state"] not in TERMINAL and (value["text"] or value["reason"]):
        raise HistoryError()
    encoded(value, MAX_SNAPSHOT_BYTES)
    return value


def row(metadata):
    return {key: metadata[key] for key in ROW_FIELDS}
