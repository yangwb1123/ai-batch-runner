"""The local Web launcher reuses operations policy and never puts secrets in argv."""
import os

import pytest


@pytest.fixture
def environment(tmp_path, monkeypatch):
    for name in ('PBATCH_OPS_TOKEN', 'PBATCH_OPS_TOKEN_FILE', 'PBATCH_HOME'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('PBATCH_RUNTIME_HOME', str(tmp_path / 'runtime'))
    return tmp_path


def test_web_launches_existing_readonly_page_with_current_context(environment, monkeypatch, capsys):
    from pbatch import ops_serve, web_cli
    calls = []
    monkeypatch.setattr(ops_serve, 'serve_main', lambda args, **kwargs: calls.append((args, kwargs)) or 0)
    assert web_cli.web_main(['--port', '0']) == 0
    args, supplied = calls[0]
    assert '--global' in args and '--include-current' in args and '--port=0' in args
    token = supplied['access_token']
    assert len(token) >= 32 and token not in repr(args) and token not in capsys.readouterr().out
    path = environment / 'config/pbatch/web/access-token'
    assert path.read_text().strip() == token and path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('kind', ['argument', 'environment_file', 'environment_token'])
def test_web_reuses_explicit_credentials_without_creating_default(environment, monkeypatch, capsys, kind):
    from pbatch import ops_serve, web_cli
    path = environment / 'private-token'; path.write_text('synthetic-private-token\n'); path.chmod(0o600)
    calls = []
    monkeypatch.setattr(ops_serve, 'serve_main', lambda args, **kwargs: calls.append((args, kwargs)) or 0)
    args = ['--token-file', str(path)] if kind == 'argument' else []
    if kind == 'environment_file': monkeypatch.setenv('PBATCH_OPS_TOKEN_FILE', str(path))
    if kind == 'environment_token': monkeypatch.setenv('PBATCH_OPS_TOKEN', 'synthetic-private-token')
    assert web_cli.web_main(args) == 0
    assert calls[0][1]['access_token'] == 'synthetic-private-token'
    assert 'synthetic-private-token' not in capsys.readouterr().out
    assert not (environment / 'config/pbatch/web/access-token').exists()


def test_explicit_token_file_wins_over_environment_token(environment, monkeypatch):
    from pbatch import ops_serve, web_cli
    path = environment / 'private-token'; path.write_text('explicit-token\n'); path.chmod(0o600)
    monkeypatch.setenv('PBATCH_OPS_TOKEN', 'environment-token')
    calls = []
    monkeypatch.setattr(ops_serve, 'serve_main', lambda args, **kwargs: calls.append(kwargs) or 0)
    web_cli.web_main(['--token-file', str(path)])
    assert calls[0]['access_token'] == 'explicit-token'


def test_web_registered_with_owner_and_description():
    from pbatch.cli import _SUBCOMMANDS
    from pbatch.tools import DESCRIPTIONS
    from pbatch.capabilities import build_registry
    assert _SUBCOMMANDS['web'] == 'web_cli:web_main' and DESCRIPTIONS['web']
    capability = next(row for row in build_registry() if row['id'] == 'web')
    assert capability['domain'] == 'ops' and capability['risk'] == 'medium'


def test_explicit_control_keeps_legacy_global_readonly_but_supplies_fixed_server_options(environment, monkeypatch):
    from pbatch import ops_serve, web_cli
    calls = []
    monkeypatch.setattr(ops_serve, 'serve_main', lambda args, **kwargs: calls.append((args, kwargs)) or 0)
    assert web_cli.web_main(['--control', '--agent', 'codex', '--runtime', 'codex',
                             '--model', 'configured-model', '--control-timeout', '120']) == 0
    args, values = calls[0]
    assert '--global' in args and '--include-current' in args and '--control' not in args
    assert '--agent=codex' in args and '--runtime=codex' in args
    assert '--model=configured-model' in args and '--control-timeout=120' in args
    assert values['workspace_control'] is True and values['public_origin'] == ''
    assert values['access_token'] not in repr(args)


@pytest.mark.parametrize('args', [['--port', '-1'], ['--port', '65536'],
                                ['--control-timeout', '0'], ['--public-origin', 'https://example.test']])
def test_invalid_web_options_fail_before_credential_creation(environment, args):
    from pbatch import web_cli
    with pytest.raises(SystemExit):
        web_cli.web_main(args)
    assert not (environment / 'config/pbatch/web/access-token').exists()


def test_include_current_is_explicit_and_never_enables_control():
    from pbatch.ops_serve import _serve_options, _serve_parser
    parser = _serve_parser()
    with pytest.raises(SystemExit):
        _serve_options(parser.parse_args(['--include-current']), parser)
    with pytest.raises(SystemExit):
        _serve_options(parser.parse_args(['--global', '--include-current', '--control']), parser)
