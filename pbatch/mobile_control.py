"""Bounded, authenticated control sessions for the mobile operations view.

The operations page is intentionally not a generic remote shell.  A control
session is created by the server with its configured workspace and agent; a
client can only select an exact server-issued session id and submit a bounded
prompt to that session.  Historical memory sessions remain read-only.
"""

from __future__ import annotations

import re
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import memory
from .agent_session import AgentSession, AgentSessionOptions, create_agent_session
from .mobile_control_events import (TERMINAL_STATES, bind_event, bind_result, bind_active_job,
                                    clip as _clip, safe_clip as _safe_clip,
                                    event_view as _event_view, event_text as _event_text)
from .tui_protocol import RuntimeEvent
from . import mobile_control_lifecycle as lifecycle
from .mobile_control_lifecycle import MobileControlConflict

MAX_SESSIONS = 8
MAX_PROMPT_BYTES = 16 * 1024
MAX_SESSION_NAME_BYTES = 128
MAX_EVENTS = 256
MAX_EVENT_VIEWS = 80
MAX_TURNS = 64
MAX_TURN_TEXT = 64 * 1024
MAX_JOBS = 256
_ID_RE = re.compile(r"^mb-[A-Za-z0-9_-]{8,80}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _checked_text(value: Any, label: str, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must not be empty")
    if len(value.encode("utf-8")) > maximum:
        raise ValueError(f"{label} exceeds {maximum} bytes")
    return value.strip()


def _session_id() -> str:
    return "mb-" + uuid.uuid4().hex


@dataclass
class _Job:
    job_id: str
    session_id: str
    prompt_excerpt: str
    created_at: str
    run_id: str = ""
    turn_id: str = ""
    state: str = "queued"
    result: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Managed:
    session_id: str
    name: str
    created_at: str
    session: Optional[AgentSession] = None
    status: str = "starting"
    error: str = ""
    active_job: Optional[_Job] = None
    events: deque = field(default_factory=lambda: deque(maxlen=MAX_EVENTS))
    turns: deque = field(default_factory=lambda: deque(maxlen=MAX_TURNS))
    active_text: str = ""
    active_turn_id: str = ""
    close_attempted: bool = False
    confirmed_closed: bool = False
    close_worker: Optional[threading.Thread] = field(default=None, repr=False)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


class MobileSessionManager:
    """Own bounded, exact-identity sessions exposed by ``ops serve``."""

    def __init__(self, cwd: str, *, agent: str = "", model: str = "",
                 provider: str = "", runtime: str = "auto", timeout: int = 900,
                 memory_mode: str = "auto", max_sessions: int = MAX_SESSIONS,
                 session_factory: Optional[Callable[..., AgentSession]] = None,
                 history_store=None):
        self.cwd = str(cwd)
        self.agent = str(agent)
        self.model = str(model)
        self.provider = str(provider)
        self.runtime = str(runtime or "auto")
        self.timeout = int(timeout)
        self.memory_mode = str(memory_mode or "auto")
        if self.timeout <= 0:
            raise ValueError("control timeout must be positive")
        if isinstance(max_sessions, bool) or not 1 <= int(max_sessions) <= MAX_SESSIONS:
            raise ValueError(f"max_sessions must be between 1 and {MAX_SESSIONS}")
        self.max_sessions = int(max_sessions)
        self._factory = session_factory or create_agent_session
        self._lock = threading.RLock()
        self._sessions: dict[str, _Managed] = {}
        self._jobs: dict[str, _Job] = {}
        self._job_order: deque[str] = deque()
        self._closed = False
        self._retired_sessions = 0
        self.history_store, self._history_fault = history_store, False

    def create(self, name: str = "") -> dict[str, Any]:
        if name == "":
            name = "mobile"
        else:
            name = _checked_text(name, "session name", MAX_SESSION_NAME_BYTES)
        item = _Managed(_session_id(), name, _now())
        lifecycle.reserve(self, item, MAX_SESSIONS)
        try:
            session = self._create_transport(item, name)
        except Exception as exc:
            with item.lock:
                item.status = "error"
                item.error = _safe_clip(exc, 1024)
            raise RuntimeError(f"cannot start control session: {item.error}") from exc
        self._admit_session(item, session)
        return self.detail(item.session_id)

    def _create_transport(self, item, name):
        options = AgentSessionOptions(cwd=self.cwd, agent=self.agent, model=self.model,
            provider=self.provider, memory_mode=self.memory_mode, timeout=self.timeout,
            session_name=name, session_id=item.session_id, workspace_id=self.cwd, runtime=self.runtime)
        session = self._factory(options)
        with item.lock:
            item.session = session
        try:
            session.subscribe(lambda event: self._observe(item, event))
        except Exception:
            with item.lock:
                item.close_attempted = True
            session.close()
            raise
        return session

    def _admit_session(self, item, session):
        with item.lock, self._lock:
            item.session = session
            closed = self._closed
            item.status = "closed" if closed else "idle"
        if closed:
            lifecycle.shutdown_item(item)
            raise RuntimeError("mobile control plane closed during session creation")

    def capacity_view(self) -> dict[str, Any]:
        return lifecycle.capacity(self, MAX_SESSIONS)

    def close_session(self, session_id: str, *, expected_last_job_id: str) -> dict[str, Any]:
        item = self._find(_checked_session_id(session_id))
        if item is None:
            raise KeyError("session not found")
        return lifecycle.close_session(self, item, expected_last_job_id)

    def owned_list(self) -> list[dict[str, Any]]:
        """Current manager membership only; no memory or filesystem discovery."""
        with self._lock:
            items = list(self._sessions.values())
        return [self._summary(item) for item in items]

    def tasks(self) -> dict[str, Any]:
        from .mobile_control_tasks import tasks
        return tasks(self)

    def task_observation(self, session_id: str, job_id: str) -> dict[str, Any]:
        from .mobile_control_tasks import task_observation
        return task_observation(self, session_id, job_id)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with self._lock:
            items = list(self._sessions.values())
        active = [self._summary(item) for item in items]
        historical = []
        try:
            historical = [_history_summary(row) for row in memory.recent(
                self.cwd, limit=limit) if str(row.get("session_id", ""))]
        except Exception:
            historical = []
        seen = {row["session_id"] for row in active}
        return active + [row for row in historical if row["session_id"] not in seen][:limit]

    def detail(self, session_id: str) -> dict[str, Any]:
        item = self._find(_checked_session_id(session_id))
        if item is None:
            raise KeyError("session not found")
        with item.lock:
            return self._detail_locked(item)

    def history_detail(self, session_id: str, max_bytes: int = 64 * 1024) -> dict[str, Any]:
        if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256:
            raise ValueError("invalid session id")
        if self._find(session_id) is not None:
            return self.detail(session_id)
        return historical_detail(self.cwd, session_id, max_bytes)

    def start_turn(self, session_id: str, prompt: str) -> dict[str, Any]:
        checked = _checked_session_id(session_id)
        prompt = _checked_text(prompt, "prompt", MAX_PROMPT_BYTES)
        item = self._find(checked)
        if item is None:
            raise KeyError("session is not a managed control session")
        with item.lock:
            if self._closed or item.session is None:
                raise MobileControlConflict("session is not available for control")
            if item.active_job is not None:
                raise MobileControlConflict("session already has an active turn")
            if item.status != "idle":
                raise MobileControlConflict("session is not available for control")
            job = _Job("job-" + uuid.uuid4().hex, checked,
                       _safe_clip(prompt, 240), _now())
            from .local_task_history_adapter import admit
            admit(self, item, job, prompt)
            item.active_job = job
            item.status = "running"
            item.active_text = ""
            item.active_turn_id = ""
            self._remember_job(job)
            session = item.session
            admitted = self._job_view(job)
        worker = threading.Thread(
            target=self._run_turn, args=(item, job, session, prompt),
            name=f"mobile-turn-{job.job_id[-8:]}", daemon=True)
        worker.start()
        return admitted  # Durable queued admission; completion is a separate observation.

    def cancel(self, session_id: str, *, expected_job_id: str = "") -> dict[str, Any]:
        item = self._find(_checked_session_id(session_id))
        if item is None:
            raise KeyError("session not found")
        with item.lock:
            job = item.active_job
            session = item.session
            if self._closed or job is None or session is None:
                raise MobileControlConflict("session has no active turn")
            if expected_job_id and job.job_id != expected_job_id:
                raise MobileControlConflict("active job changed; reload before requesting cancellation")
            if job.state == "interrupting":
                raise MobileControlConflict("cancellation already requested for this job")
            try:
                bind_active_job(item, self.cwd)
            except ValueError as exc:
                raise MobileControlConflict(str(exc)) from None
            job.state = "interrupting"
            try:
                session.abort()
            except Exception as exc:
                if item.active_job is job:
                    job.state = "running"
                raise RuntimeError(_safe_clip(exc, 1024)) from exc
            return self._job_view(job)

    def job(self, job_id: str) -> dict[str, Any]:
        checked = _checked_id(job_id, "job id", 128)
        with self._lock:
            job = self._jobs.get(checked)
            if job is None:
                raise KeyError("job not found")
            item = self._sessions.get(job.session_id)
        if item is not None:
            if not item.lock.acquire(timeout=2):
                raise MobileControlConflict("task observation is busy; outcome remains unconfirmed")
            try:
                return self._job_view(job)
            finally:
                item.lock.release()
        return self._job_view(job)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            items = list(self._sessions.values())
        for item in items:
            lifecycle.shutdown_item(item)

    def _run_turn(self, item: _Managed, job: _Job, session: AgentSession,
                  prompt: str) -> None:
        with item.lock:
            if self._closed or item.active_job is not job:
                return
            job.state = "running"
        try:
            if callable(getattr(session, "prompt_events", None)):
                self._run_stream(item, job, session, prompt)
            else:
                self._run_legacy_result(item, job, session, prompt)
        except TimeoutError as exc:
            with item.lock:
                if self._closed or item.active_job is not job:
                    return
                job.result = {"reason": _safe_clip(exc, 1024), "provider_continues": True}
                job.state = "running"
                item.error = "local wait expired; provider turn remains authoritative"
        except Exception as exc:
            with item.lock:
                if self._closed or item.active_job is not job:
                    return
                job.state = "failed"
                job.result = {"reason": _safe_clip(exc, 1024)}
                if item.active_job is job:
                    self._finish_job_locked(item, job)
                item.status = "error"
                item.error = _safe_clip(exc, 1024)

    def _run_stream(self, item, job, session, prompt):
        terminal = False
        for event in session.prompt_events(prompt, timeout=self.timeout):
            terminal = terminal or event.kind in TERMINAL_STATES
            with item.lock:
                if item.active_job is not job:
                    continue
                if not bind_event(item, event, self.cwd, trusted_stream=True):
                    raise ValueError("owned filtered stream identity mismatch")
                if event.kind in TERMINAL_STATES:
                    self._complete_event(item, event)
        if not terminal:
            raise RuntimeError("owned stream ended without a terminal event")

    def _run_legacy_result(self, item, job, session, prompt):
        outcome = session.prompt(prompt, timeout=self.timeout)
        with item.lock:
            if item.active_job is not job:
                return
            job.state = bind_result(item, job, outcome, self.cwd)
            job.result = {"text": _safe_clip(outcome.text, MAX_TURN_TEXT),
                          "reason": _safe_clip(outcome.reason, 1024)}
            self._finish_job_locked(item, job)

    def _observe(self, item: _Managed, event: RuntimeEvent) -> None:
        with item.lock:
            if not bind_event(item, event, self.cwd):
                return
            item.events.append(_event_view(event))
            if event.kind in {"turn.queued", "turn.started"}:
                item.active_turn_id = event.turn_id
                if item.active_job is not None:
                    item.active_job.turn_id = event.turn_id
                    item.active_job.state = "running"
            if event.kind in {"message.delta", "message.completed"}:
                text = _event_text(event)
                if event.kind == "message.completed":
                    item.active_text = _clip(text, MAX_TURN_TEXT)
                elif text:
                    item.active_text = _clip(item.active_text + text, MAX_TURN_TEXT)
            if event.kind in TERMINAL_STATES:
                self._complete_event(item, event)

    def _complete_event(self, item, event):
        job = item.active_job
        if job is not None:
            job.state = TERMINAL_STATES[event.kind]
            job.result = {"text": item.active_text,
                          "reason": _safe_clip(event.payload.get("reason", ""), 1024)}
            self._finish_job_locked(item, job)

    def _finish_job_locked(self, item: _Managed, job: _Job) -> None:
        if item.active_job is not job:
            return
        job.result.setdefault("text", item.active_text)
        job.result.setdefault("reason", "")
        completed_at = _now()
        from .local_task_history_adapter import finish
        finish(self, item, job, completed_at)
        item.turns.append({
            "job_id": job.job_id, "turn_id": job.turn_id,
            "created_at": job.created_at, "completed_at": completed_at,
            "status": job.state, "prompt": job.prompt_excerpt,
            "text": _safe_clip(job.result.get("text", ""), MAX_TURN_TEXT),
            "reason": _safe_clip(job.result.get("reason", ""), 1024),
        })
        item.active_job = None
        item.active_text = ""
        item.active_turn_id = ""
        if item.status != "closed":
            item.status = "error" if self._history_fault else "idle"
            item.error = "history publication unconfirmed" if self._history_fault else ""

    def _remember_job(self, job: _Job) -> None:
        with self._lock:
            self._jobs[job.job_id] = job
            self._job_order.append(job.job_id)
            while len(self._job_order) > MAX_JOBS:
                old = self._job_order.popleft()
                self._jobs.pop(old, None)

    def _find(self, session_id: str) -> Optional[_Managed]:
        with self._lock:
            return self._sessions.get(session_id)

    def _summary(self, item: _Managed) -> dict[str, Any]:
        with item.lock:
            job = item.active_job
            return {
                "session_id": item.session_id, "name": item.name,
                "created_at": item.created_at, "status": item.status,
                "managed": True, "controllable": item.status == "idle" and job is None,
                "active_job_id": job.job_id if job else "",
                "active_turn_id": job.turn_id if job else "",
                "active_job_state": job.state if job else "",
                "last_job_id": lifecycle.last_job_id(item),
                "can_close": not self._closed and lifecycle.can_close(item, self.cwd),
                "error": item.error,
            }

    def _detail_locked(self, item: _Managed) -> dict[str, Any]:
        result = self._summary(item)
        result.update({
            "events": list(item.events)[-MAX_EVENT_VIEWS:],
            "turns": list(item.turns)[-MAX_TURNS:],
            "active_text": _clip(item.active_text, 8192),
        })
        return result

    @staticmethod
    def _job_view(job: _Job) -> dict[str, Any]:
        return {
            "job_id": job.job_id, "session_id": job.session_id,
            "turn_id": job.turn_id, "state": job.state,
            "created_at": job.created_at, "prompt": job.prompt_excerpt,
            "result": dict(job.result),
        }


def _checked_id(value: Any, label: str, maximum: int) -> str:
    return _checked_text(value, label, maximum)


def _checked_session_id(value: Any) -> str:
    value = _checked_id(value, "session id", 96)
    if not _ID_RE.fullmatch(value):
        raise ValueError("invalid mobile session id")
    return value


def _history_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "session_id": str(row.get("session_id", "")),
        "name": str(row.get("session_name", "")),
        "created_at": str(row.get("ts", "")),
        "status": str(row.get("status", "")),
        "managed": False,
        "controllable": False,
        "prompt": _clip(row.get("prompt_excerpt", ""), 240),
        "message_count": row.get("message_count", 0),
    }


def historical_sessions(cwd: str, limit: int = 50) -> list[dict[str, Any]]:
    """Return only bounded, redacted local history; it is never controllable."""
    bounded = max(1, min(int(limit), 100))
    try:
        return [_history_summary(row) for row in memory.recent(cwd, bounded)
                if str(row.get("session_id", ""))]
    except Exception:
        return []


def historical_detail(cwd: str, session_id: str,
                      max_bytes: int = 64 * 1024) -> dict[str, Any]:
    """Read an exact local memory id through memory's path/scope checks."""
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 256:
        raise ValueError("invalid session id")
    return {
        "session_id": session_id,
        "managed": False,
        "controllable": False,
        "history": memory.read_session(
            session_id, cwd=cwd, max_bytes=min(max(1, int(max_bytes)), 64 * 1024),
            redact=True),
    }


__all__ = [
    "MAX_PROMPT_BYTES", "MobileSessionManager", "historical_detail",
    "historical_sessions",
]
