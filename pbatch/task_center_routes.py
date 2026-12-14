"""Finite read-only task projections, before legacy permissive query parsing."""


def serve_projection(handler, path, respond):
    if path == '/api/workspace-history' or path.startswith('/api/workspace-history/'):
        from . import workspace_history_http as transport
    elif getattr(handler, 'command', 'GET') != 'GET':
        return False
    elif path == '/api/task-browser':
        from . import task_center_query_http as transport
    elif path == '/api/instances':
        from . import task_center_instances_http as transport
    elif path == '/api/task-outputs' or path.startswith('/api/task-outputs/'):
        from . import task_outputs_http as transport
    else:
        return False
    status, payload = transport.handle(handler)
    respond(handler, payload, status)
    return True
