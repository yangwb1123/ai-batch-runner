"""The new Web controller is bound to one server without changing legacy global policy."""
from types import SimpleNamespace
import sys

import pytest

from pbatch import workspace_web_server as owner


def options(**updates):
    return SimpleNamespace(**{'host': '127.0.0.1', 'tls_cert': '', 'tls_key': '',
        'global_tasks': True, 'include_current': True, 'control': False,
        'agent': 'synthetic-agent', 'model': 'synthetic-model', 'provider': '',
        'runtime': 'legacy', 'control_timeout': 60, 'max_sessions': 2, **updates})


def test_readonly_server_does_not_construct_any_controller(tmp_path, monkeypatch):
    monkeypatch.setattr(owner, 'MobileSessionManager', lambda *a, **k: pytest.fail('controller not authorized'))
    server = SimpleNamespace(server_port=1234)
    owner.attach(server, options(), str(tmp_path), 'synthetic-token', enabled=False)
    assert server.workspace_token == 'synthetic-token' and server.workspace_control is None
    owner.close(server)


def test_legacy_embedded_server_has_no_new_control_api(monkeypatch):
    from pbatch import ops_serve
    captured = []
    monkeypatch.setattr(ops_serve, '_json_response', lambda *args: captured.append(args))
    handler = SimpleNamespace(server=SimpleNamespace(), token='synthetic-legacy-token')
    ops_serve.OpsHandler._workspace_request(handler, 'GET', '/api/workspace-control/context', {})
    assert captured == [(handler, {'error': {'code': 'route_not_found',
        'message': 'workspace control is not installed on this server'}}, 404)]


def test_control_owner_is_server_local_and_closed_without_touching_another_server(tmp_path, monkeypatch):
    class Service:
        def __init__(self, manager, *, origin, source_id):
            self.manager, self.origin, self.source_id = manager, origin, source_id
            self.closed = False

        def close(self):
            self.closed = True
            self.manager.close()

    monkeypatch.setitem(sys.modules, 'pbatch.workspace_control', SimpleNamespace(WorkspaceControl=Service))
    server = SimpleNamespace(server_port=2345, task_source={'source_id': 'src-fixed'})
    other = SimpleNamespace(workspace_control=None)
    owner.attach(server, options(), str(tmp_path), 'synthetic-token', enabled=True)
    controller = server.workspace_control
    assert controller.origin == 'http://127.0.0.1:2345' and controller.source_id == 'src-fixed'
    assert controller.manager.cwd == str(tmp_path) and controller.manager.runtime == 'legacy'
    assert controller.manager.model == 'synthetic-model' and controller.manager.max_sessions == 2
    owner.close(server)
    assert controller.closed and server.workspace_control is None
    assert other.workspace_control is None


@pytest.mark.parametrize('args,origin', [
    (options(host='0.0.0.0', tls_cert='cert', tls_key='key'), ''),
    (options(host='0.0.0.0'), 'http://example.test'),
    (options(), 'https://example.test'),
    (options(), 'http://user:secret@127.0.0.1:2345'),
    (options(), 'http://127.0.0.1:2345/path'),
    (options(), 'http://127.0.0.1:2345?token=x'),
    (options(), 'http://127.0.0.1:0'),
    (options(), 'http://control.example.test:2345'),
])
def test_ambiguous_or_unsafe_control_origin_is_rejected(args, origin):
    with pytest.raises(ValueError):
        owner.control_origin(args, SimpleNamespace(server_port=2345), origin)


def test_explicit_remote_control_origin_matches_the_tls_listener():
    args = options(host='0.0.0.0', tls_cert='cert', tls_key='key')
    assert owner.control_origin(args, SimpleNamespace(server_port=2345),
        'https://control.example.test:443/') == 'https://control.example.test'


def test_localhost_control_origin_is_a_supported_local_listener_name():
    assert owner.control_origin(options(host='localhost'), SimpleNamespace(server_port=2345), '') == 'http://localhost:2345'


def test_ipv6_origin_is_bracketed_without_claiming_listener_network_support():
    assert owner.control_origin(options(host='::1'), SimpleNamespace(server_port=2345), '') == 'http://[::1]:2345'


def test_new_mode_cannot_silently_bypass_old_global_control_guard(tmp_path):
    from pbatch.ops_serve import _serve_options, _serve_parser
    parser = _serve_parser()
    args = parser.parse_args(['--global', '--control'])
    with pytest.raises(SystemExit):
        _serve_options(args, parser, 'synthetic-token')
    server = SimpleNamespace(server_port=2345, task_source={'source_id': 'src-fixed'})
    with pytest.raises(ValueError):
        owner.attach(server, options(control=True), str(tmp_path), 'synthetic-token', enabled=True)
