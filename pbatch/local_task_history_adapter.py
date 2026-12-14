"""Lifecycle-bound history writes; required evidence cannot hide in listeners."""
from .mobile_control_lifecycle import MobileControlConflict


class HistoryAdmissionError(MobileControlConflict):
    status = 503
    code = "history_unavailable"
    pre_admission = True


def admit(manager, item, job, prompt):
    if manager._history_fault:
        raise HistoryAdmissionError("task history fault; inspect the original task before any further send")
    if manager.history_store is not None:
        try:
            manager.history_store.admit(item.session_id, item.name, job.job_id, prompt, job.created_at)
        except Exception as error:
            if getattr(error, 'latch_fault', True):
                manager._history_fault = True
            raise HistoryAdmissionError("task history admission rejected before execution") from None


def finish(manager, item, job, completed_at):
    if manager.history_store is None:
        return
    try:
        manager.history_store.finish(item.session_id, job.job_id, job.turn_id, job.state,
            job.result.get("text", ""), job.result.get("reason", ""), completed_at)
    except Exception:
        manager._history_fault = True
        job.result.update(history_saved=False, observed_state=job.state,
            reason="task outcome observed but history publication is unconfirmed; do not replay")
        job.state = "unknown"
