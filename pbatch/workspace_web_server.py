"""Bind the explicit local Web controller to one HTTP server and workspace."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from .mobile_control import MobileSessionManager


def _loopback(host: str) -> bool:
    if host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def control_origin(args, server, public_origin: str) -> str:
    from .workspace_control_origin import checked_origin
    scheme = 'https' if args.tls_cert else 'http'
    remote = not _loopback(args.host)
    if remote and not public_origin:
        raise ValueError('remote Web control requires an explicit --public-origin')
    host = '[' + args.host + ']' if ':' in args.host else args.host
    value = checked_origin(public_origin or f'{scheme}://{host}:{server.server_port}')
    parsed = urlsplit(value)
    if parsed.scheme != scheme:
        raise ValueError('--public-origin must match server TLS')
    if remote and (parsed.scheme != 'https' or not args.tls_cert or not args.tls_key):
        raise ValueError('remote Web control requires HTTPS and TLS credentials')
    return value


def attach(server, args, cwd: str, token: str, *, enabled: bool, public_origin: str = '') -> None:
    server.workspace_token = token
    server.workspace_control = None
    server.workspace_history = None
    if getattr(server, 'task_source', None) is not None:
        from .local_task_history_store import LocalTaskHistory
        from .workspace_history import WorkspaceHistory
        sanitizer = lambda value: value.replace(token, '[REDACTED]') if token else value
        store = LocalTaskHistory(cwd, server.task_source['source_id'], sanitizer=sanitizer)
        server.workspace_history = WorkspaceHistory(store)
    if not enabled:
        return
    if not args.global_tasks or not args.include_current or args.control:
        raise ValueError('Web control requires its own fixed-workspace global entry')
    origin = control_origin(args, server, public_origin)
    from .workspace_control import WorkspaceControl
    manager = MobileSessionManager(cwd, agent=args.agent, model=args.model,
        provider=args.provider, runtime=args.runtime, timeout=args.control_timeout,
        max_sessions=args.max_sessions)
    if server.workspace_history is not None:
        manager.history_store = server.workspace_history.store
    try:
        server.workspace_control = WorkspaceControl(manager, origin=origin,
            source_id=server.task_source['source_id'])
    except Exception:
        manager.close()
        raise
    server.workspace_origin = origin


def close(server) -> None:
    history = getattr(server, 'workspace_history', None)
    if history is not None:
        history.close()
        server.workspace_history = None
    service = getattr(server, 'workspace_control', None)
    if service is not None:
        service.close()
        server.workspace_control = None
