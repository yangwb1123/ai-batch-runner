"""Exact-boundary durable Web job admission and bounded observed results."""
from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

from . import config
from .memory_policy import memory_scope
from .memory_records import redact
from .task_center_io import checked_path
from . import task_state_io
from . import local_task_history_io as reader
from .local_task_history_schema import (HistoryError, JOB, SESSION, SOURCE, TERMINAL,
    MAX_TASKS, MAX_METADATA_BYTES, MAX_SNAPSHOT_BYTES, REPLY_BYTES,
    clipped, digest, encoded, fit_snapshot, identity, now, row, text as checked_text,
    validate_metadata, validate_snapshot)


class LocalTaskHistory:
    def __init__(self, cwd, source_id, *, sanitizer=None):
        self.cwd = str(Path(cwd).resolve())
        self.source_id = source_id
        self.data_root = config.data_dir(self.cwd).resolve()
        self.scope = memory_scope(self.cwd)
        self.boundary = {"workspace": self.cwd, "source_id": source_id,
                         "runtime": str(self.data_root), "scope": self.scope}
        self.boundary_id = digest(encoded(self.boundary, 8192))
        self.directory = self.data_root / "web" / "task-history" / self.boundary_id
        self.writer_id = "wh-" + uuid.uuid4().hex
        self.sanitizer = sanitizer
        self._lock = threading.RLock()
        self._fault = False
        self._publication_started = False

    def check_boundary(self):
        identity(self.source_id, SOURCE)
        if (str(Path(self.cwd).resolve()) != self.cwd
                or config.data_dir(self.cwd).resolve() != self.data_root
                or memory_scope(self.cwd) != self.scope
                or self.boundary != {"workspace": self.cwd, "source_id": self.source_id,
                    "runtime": str(self.data_root), "scope": self.scope}
                or digest(encoded(self.boundary, 8192)) != self.boundary_id
                or self.directory != self.data_root / "web" / "task-history" / self.boundary_id):
            raise HistoryError()

    def _read(self, operation, *args, deadline=None):
        until = reader.deadline(deadline)
        try:
            self.check_boundary()
            if self._fault:
                raise HistoryError()
            captured = SimpleNamespace(directory=self.directory, boundary_id=self.boundary_id)
            value = operation(captured, *args, until)
            self.check_boundary()
            reader.remaining(until)
            if self._fault:
                raise HistoryError()
            return value
        except HistoryError:
            raise
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            raise HistoryError() from None

    def catalog(self, *, deadline=None):
        values = self._read(reader.catalog, deadline=deadline)
        return {"coverage": {"max_tasks": MAX_TASKS, "records": len(values),
            "complete_inventory": False, "preexisting_history": "not_backfilled"},
            "tasks": [row(value) for value in values], "returned_count": len(values)}

    def observation(self, session_id, job_id, *, deadline=None):
        identity(session_id, SESSION)
        identity(job_id, JOB)
        value, body = self._read(reader.observation, session_id, job_id, deadline=deadline)
        fields = ("prompt_excerpt", "prompt_is_excerpt", "text", "text_truncated",
                  "text_is_excerpt", "reason", "observed_at", "reply_byte_limit")
        return {"task": row(value), **{key: body[key] for key in fields}}

    def _directories(self):
        checked_path(self.directory)
        missing, current = [], self.directory
        while not current.exists():
            missing.append(current)
            current = current.parent
        for path in reversed(missing):
            path.mkdir(mode=0o700, exist_ok=True)
            checked_path(path)
            task_state_io._sync_directory(path.parent)

    def _write(self, operation, *args):
        until = reader.deadline()
        if not self._lock.acquire(timeout=reader.remaining(until)):
            raise HistoryError(pre_admission=True)
        try:
            self._publication_started = False
            self.check_boundary()
            if self._fault:
                raise HistoryError(latch_fault=True)
            self._directories()
            with task_state_io.locked(self.directory / "archive"):
                reader.remaining(until)
                operation(*args, until)
                self.check_boundary()
                reader.remaining(until)
        except Exception as error:
            uncertain = self._publication_started or getattr(error, 'latch_fault', False)
            self._fault = self._fault or uncertain
            raise HistoryError(pre_admission=True, latch_fault=uncertain) from None
        finally:
            self._lock.release()

    def admit(self, session_id, name, job_id, prompt, created_at):
        self._write(self._admit, session_id, name, job_id, prompt, created_at)

    def _admit(self, session_id, name, job_id, prompt, created_at, until):
        identity(session_id, SESSION)
        identity(job_id, JOB)
        values = reader.catalog(self, until)
        if len(values) >= MAX_TASKS:
            raise HistoryError()
        directory = self.directory / job_id
        if directory.exists() or directory.is_symlink():
            raise HistoryError()
        snapshot = {"schema": "abr.local-task-history-snapshot.v1", "boundary_id": self.boundary_id,
            "session_id": session_id, "job_id": job_id, "writer_id": self.writer_id,
            "turn_id": "", "recorded_state": "queued", "prompt_excerpt": clipped(prompt, 1024, self.sanitizer)[0],
            "prompt_is_excerpt": True, "text": "", "text_truncated": False, "text_is_excerpt": True,
            "reason": "", "observed_at": now(), "reply_byte_limit": REPLY_BYTES}
        metadata = {"schema": "abr.local-task-history-record.v1", "boundary_id": self.boundary_id,
            "session_id": session_id, "job_id": job_id, "name": clipped(name, 128, self.sanitizer)[0],
            "turn_id": "", "state": "unknown", "recorded_state": "queued", "created_at": created_at,
            "completed_at": None, "recorded_at": snapshot["observed_at"], "writer_id": self.writer_id,
            "result_available": False, "snapshot": "queued.json",
            "snapshot_sha256": digest(encoded(snapshot, MAX_SNAPSHOT_BYTES))}
        validate_metadata(metadata, self.boundary_id, job_id)
        validate_snapshot(snapshot, metadata, self.boundary_id)
        self._publication_safe(snapshot)
        self._publication_safe(metadata)
        self._publication_started = True
        directory.mkdir(mode=0o700)
        task_state_io._sync_directory(self.directory)
        self._publish(directory, snapshot, metadata)

    def finish(self, session_id, job_id, turn_id, state, text, reason, completed_at):
        self._write(self._finish, session_id, job_id, turn_id, state, text, reason, completed_at)

    def _finish(self, session_id, job_id, turn_id, state, text, reason, completed_at, until):
        identity(session_id, SESSION)
        identity(job_id, JOB)
        metadata, body = reader.observation(self, session_id, job_id, until)
        if metadata["writer_id"] != self.writer_id or metadata["recorded_state"] != "queued" or state not in TERMINAL:
            raise HistoryError()
        checked_text(turn_id, 128)
        reply, truncated = clipped(text, REPLY_BYTES, self.sanitizer)
        body.update(turn_id=turn_id, recorded_state=state, text=reply, text_truncated=truncated,
                    reason=clipped(reason, 1024, self.sanitizer)[0], observed_at=now())
        fit_snapshot(body)
        metadata.update(turn_id=turn_id, state=state, recorded_state=state, completed_at=completed_at,
            recorded_at=body["observed_at"], result_available=True, snapshot="terminal.json",
            snapshot_sha256=digest(encoded(body, MAX_SNAPSHOT_BYTES)))
        validate_metadata(metadata, self.boundary_id, job_id)
        validate_snapshot(body, metadata, self.boundary_id)
        self._publish(self.directory / job_id, body, metadata)

    def _publication_safe(self, value):
        if isinstance(value, str):
            if redact(value) != value or self.sanitizer is not None and self.sanitizer(value) != value:
                raise HistoryError()
        elif isinstance(value, dict):
            for item in value.values():
                self._publication_safe(item)

    def _publish(self, directory, snapshot, metadata):
        self._publication_safe(snapshot)
        self._publication_safe(metadata)
        encoded(snapshot, MAX_SNAPSHOT_BYTES)
        encoded(metadata, MAX_METADATA_BYTES)
        self._publication_started = True
        task_state_io.atomic_write(directory / metadata["snapshot"], snapshot)
        task_state_io.atomic_write(directory / "metadata.json", metadata)
