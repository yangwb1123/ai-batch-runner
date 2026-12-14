"""Owned idle close admission, one-shot cleanup and bounded session retention."""
from __future__ import annotations

import re
import threading

from .agent_session import AgentSession


class MobileControlConflict(RuntimeError):
    """A known pre-execution ownership or lifecycle conflict."""


def last_job_id(item):
    return item.turns[-1]["job_id"] if item.turns else ""


def can_close(item, workspace):
    if (item.status != "idle" or item.active_job is not None or item.close_attempted
            or item.session is None or not callable(getattr(item.session, "close_idle", None))):
        return False
    try:
        state = item.session.state
        return (state.get("workspace_id") == workspace and state.get("session_id") == item.session_id
                and state.get("closed") is False and state.get("busy") is False
                and state.get("compacting") is False and state.get("active_run_id") == ""
                and state.get("active_turn_id") == "")
    except Exception:
        return False


def reserve(manager, item, retained_limit):
    with manager._lock:
        if manager._closed:
            raise MobileControlConflict("mobile control plane is closed")
        used = sum(not value.confirmed_closed for value in manager._sessions.values())
        if used >= manager.max_sessions:
            raise MobileControlConflict("mobile control session limit reached")
        if len(manager._sessions) >= retained_limit:
            retired = next((key for key, value in manager._sessions.items() if value.confirmed_closed), None)
            if retired is None:
                raise MobileControlConflict("retained session window is full")
            manager._sessions.pop(retired)
            manager._retired_sessions += 1
        manager._sessions[item.session_id] = item


def capacity(manager, retained_limit):
    with manager._lock:
        return {"active_sessions": sum(not value.confirmed_closed for value in manager._sessions.values()),
                "session_limit": manager.max_sessions, "retained_sessions": len(manager._sessions),
                "retained_limit": retained_limit, "retired_sessions": manager._retired_sessions}


def close_session(manager, item, expected_last_job_id):
    with item.lock:
        if (not isinstance(expected_last_job_id, str) or expected_last_job_id and
                not re.fullmatch(r"job-[a-f0-9]{32}", expected_last_job_id)):
            raise MobileControlConflict("invalid last job identity")
        if manager._closed or not can_close(item, manager.cwd):
            raise MobileControlConflict("session is not available for idle closure")
        if last_job_id(item) != expected_last_job_id:
            raise MobileControlConflict("last job changed; reload before closing")
        worker = threading.Thread(target=_close_owned, args=(manager, item),
                                  name="mobile-idle-close", daemon=True)
        item.close_worker = worker
        item.status, item.close_attempted = "closing", True
        try:
            worker.start()
        except Exception:
            item.status, item.error = "close_unknown", "idle session cleanup outcome unknown"
            if worker.ident is None and not worker.is_alive():
                item.close_attempted = False  # No SDK invocation; final owner shutdown still owes first cleanup.
            raise
    return {"session_id": item.session_id, "status": "closing"}


def _close_owned(manager, item):
    # Synchronize with admission/start publication, then release the item before SDK cleanup/join.
    with item.lock:
        session = item.session
    try:
        session.close_idle(expected_session_id=item.session_id, expected_workspace_id=manager.cwd)
    except Exception:
        with item.lock:
            item.status, item.error = "close_unknown", "idle session cleanup outcome unknown"
        if manager._closed:
            _cleanup_unclaimed(item, threading.current_thread())
        return
    with item.lock, manager._lock:
        item.status, item.error = "closed", ""
        item.confirmed_closed = True
        item.session = None


def shutdown_item(item):
    """Never repeat an individual cleanup attempt, including an unknown outcome."""
    with item.lock:
        if item.close_attempted:
            worker, session = item.close_worker, None
        else:
            worker, session = None, item.session
            if item.status != "close_unknown":
                item.status = "closed"
            if session is not None:
                item.close_attempted = True
    if worker is not None:
        _drain_worker(item, worker)
    if session is None:
        return
    try:
        session.close()
    except Exception:
        pass


def _drain_worker(item, worker):
    if worker.ident is not None and worker is not threading.current_thread():
        worker.join(timeout=1.0)
    if worker.is_alive():
        with item.lock:
            if item.status == "closing":
                item.status, item.error = "close_unknown", "idle session cleanup is still unconfirmed"
    else:
        _cleanup_unclaimed(item, worker)


def _cleanup_unclaimed(item, worker):
    """Final owner shutdown only: closed=False is negative proof, never successful cleanup proof."""
    with item.lock:
        session = item.session
        if item.close_worker is not worker or item.status != "close_unknown" or type(session) is not AgentSession:
            return
        if session.state.get("closed") is not False:
            return
        item.close_worker = None  # Atomically reserve the sole first legacy cleanup across shutdown/late worker.
    try:
        session.close()
    except Exception:
        pass
