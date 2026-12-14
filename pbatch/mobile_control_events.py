"""Bounded event projection and authoritative identity policy for owned mobile jobs."""
from __future__ import annotations

from .agent_session import TurnResult
from .memory_records import redact_content

TERMINAL_STATES = {"turn.completed": "completed", "turn.failed": "failed", "turn.interrupted": "cancelled"}


def clip(value, maximum):
    text = str(value or "")
    return text if len(text) <= maximum else text[:max(0, maximum - 1)] + "…"


def safe_clip(value, maximum):
    return clip(redact_content(str(value or "")), maximum)


def event_view(event):
    payload = redact_content(dict(event.payload))
    if event.kind in {"message.delta", "message.completed", "command.output"}:
        projected = {"text": clip(payload.get("text", ""), 2048)}
    else:
        names = ("state", "status", "reason", "category", "name", "title", "exit_code", "success",
                 "stage", "task", "completed_stages", "next_stage_index", "verdict")
        projected = {key: clip(value, 512) if isinstance(value, str) else value
                     for key, value in payload.items() if key in names
                     and (value is None or isinstance(value, (str, int, float, bool)))}
    return {"kind": str(event.kind), "occurred_at": clip(event.occurred_at, 64),
            "run_id": clip(event.run_id, 128), "turn_id": clip(event.turn_id, 128),
            "actor_id": clip(event.actor_id, 128), "payload": projected}


def event_text(event):
    value = event.payload.get("text", "")
    return redact_content(value) if isinstance(value, str) else ""


def bind_event(item, event, workspace, *, trusted_stream=False):
    """Only the public filtered stream or the active owner snapshot can establish a job identity."""
    job, session = item.active_job, item.session
    if job is None or session is None:
        return False
    if event.workspace_id != workspace or event.session_id != item.session_id:
        return False
    if job.turn_id:
        return event.run_id == job.run_id and event.turn_id == job.turn_id
    if trusted_stream:
        identity = (event.run_id, event.turn_id)
    else:
        identity = active_identity(item, workspace)
    if not all(isinstance(value, str) and value for value in identity):
        return False
    if (event.run_id, event.turn_id) != identity:
        return False
    job.run_id, job.turn_id = identity
    return True


def active_identity(item, workspace):
    try:
        state = item.session.state
    except Exception:
        return ("", "")
    if state.get("workspace_id") != workspace or state.get("session_id") != item.session_id:
        return ("", "")
    return state.get("active_run_id"), state.get("active_turn_id")


def bind_active_job(item, workspace):
    identity = active_identity(item, workspace)
    job = item.active_job
    if job is None or not all(isinstance(value, str) and value for value in identity):
        raise ValueError("active job identity is not synchronized; reload before cancellation")
    if job.turn_id and (job.run_id, job.turn_id) != identity:
        raise ValueError("active job identity changed; reload before cancellation")
    job.run_id, job.turn_id = identity


def bind_result(item, job, outcome, workspace):
    """A directly returned TurnResult is authoritative when the runtime emitted no start event."""
    if not isinstance(outcome, TurnResult):
        raise ValueError("owned session did not return an authoritative terminal result")
    event = outcome.terminal_event
    identity = (outcome.run_id, outcome.turn_id)
    if (outcome.session_id != item.session_id or event.workspace_id != workspace
            or event.session_id != item.session_id or (event.run_id, event.turn_id) != identity
            or not all(isinstance(value, str) and value for value in identity)
            or event.kind not in TERMINAL_STATES):
        raise ValueError("owned session terminal identity mismatch")
    if job.turn_id and (job.run_id, job.turn_id) != identity:
        raise ValueError("owned session terminal result changed job identity")
    job.run_id, job.turn_id = identity
    return TERMINAL_STATES[event.kind]
