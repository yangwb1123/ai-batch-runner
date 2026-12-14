"""Independent read-only service; archived writer ids never confer control."""
from __future__ import annotations

import secrets
import re

from .local_task_history_schema import HistoryError


class WorkspaceHistory:
    def __init__(self, store):
        self.store = store
        self.cwd, self.source_id = store.cwd, store.source_id
        self.context = secrets.token_hex(32)
        self._closed = False

    def binding(self):
        if self._closed or not isinstance(self.context, str) or not re.fullmatch('[a-f0-9]{64}', self.context):
            raise HistoryError()
        store = self.store
        store.check_boundary()
        if self.cwd != store.cwd or self.source_id != store.source_id:
            raise HistoryError()
        return store, self.context, self.source_id, self.cwd

    def current(self, binding):
        try:
            current = self.binding()
        except HistoryError:
            current = None
        if self._closed or self.store is not binding[0] or current != binding:
            raise HistoryError("task history context changed", 409, "history_context_changed")

    @staticmethod
    def _envelope(binding, schema):
        _store, context, source_id, _cwd = binding
        return {"schema": schema, "context": context, "source_id": source_id,
                "window_only": True, "persistent": True, "grants_execution": False}

    def context_view(self, *, _binding=None):
        bound = self.binding() if _binding is None else _binding
        return {"schema": "abr.workspace-history-context.v1", "enabled": True,
                "context": bound[1], "source_id": bound[2], "workspace": bound[3],
                "grants_execution": False}

    def tasks(self, *, _binding=None, deadline=None):
        bound = self.binding() if _binding is None else _binding
        value = bound[0].catalog(deadline=deadline)
        self.current(bound)
        return {**self._envelope(bound, "abr.workspace-task-history.v1"), **value}

    def task_observation(self, session_id, job_id, *, _binding=None, deadline=None):
        bound = self.binding() if _binding is None else _binding
        value = bound[0].observation(session_id, job_id, deadline=deadline)
        self.current(bound)
        return {**self._envelope(bound, "abr.workspace-task-history.v1"), **value}

    def close(self):
        self._closed = True
