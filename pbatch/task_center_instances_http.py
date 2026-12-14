"""Strict transport for local instance observation; never a process-control API."""
from .task_center_instances import snapshot
from .task_center_query import TaskQueryError, bounded
from .task_center_query_http import _authenticate


def handle(handler):
    try:
        _authenticate(handler)
        if handler.path != '/api/instances':
            raise TaskQueryError('instance observation does not accept query or fragment')
        return 200, bounded(snapshot(**handler._task_context()))
    except TaskQueryError as exc:
        return exc.status, {'error': str(exc), 'code': exc.code}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return 503, {'error': 'instance evidence is currently unavailable', 'code': 'window_unavailable'}
