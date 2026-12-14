"""Real authenticated HTTP for bounded current-service task observations."""
import json
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from pbatch import ops_serve
from pbatch.workspace_control import WorkspaceControl
from pbatch.workspace_control_http import handle
from test_owned_tasks import SCHEMA, SOURCE, TOKEN, manager_for, seed_session


@pytest.fixture
def owned_http(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager, turns=64)
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            requests.append(('GET', self.path))
            status, body = handle(self, 'GET', parsed.path, parse_qs(parsed.query))
            ops_serve._json_response(self, body, status)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    base = f'http://127.0.0.1:{server.server_port}'
    service = WorkspaceControl(manager, origin=base, source_id=SOURCE)
    server.workspace_control, server.workspace_token = service, TOKEN
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    thread.start()
    case = SimpleNamespace(base=base, server=server, service=service, manager=manager,
                           item=item, requests=requests, session_id=item.session_id)
    try:
        yield case
    finally:
        service.close()
        server.shutdown();server.server_close();thread.join(timeout=2)
        assert not thread.is_alive()


def get(case, suffix='/tasks', *, token=TOKEN, context=None):
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    headers['X-ABR-Workspace-Context'] = case.service.context if context is None else context
    request = urllib.request.Request(case.base + '/api/workspace-control' + suffix, headers=headers)
    try:
        stream = urllib.request.urlopen(request, timeout=5)
    except urllib.error.HTTPError as error:
        stream = error
    with stream:
        raw = stream.read(1024 * 1024 + 1)
        assert len(raw) <= 1024 * 1024
        return stream.status, json.loads(raw)


def test_current_service_task_catalog_is_available_only_as_bounded_metadata(owned_http):
    status, value = get(owned_http)
    assert status == 200, value
    catalog = value['data']
    assert catalog['schema'] == SCHEMA and catalog['source_id'] == SOURCE
    assert catalog['context'] == owned_http.service.context
    assert catalog['returned_count'] == 65
    assert catalog['persistent'] is False and catalog['grants_execution'] is False
    assert 'private' not in json.dumps(catalog)


CATALOG_FIELDS = {'schema', 'context', 'source_id', 'window_only', 'persistent', 'grants_execution',
                  'coverage', 'tasks', 'returned_count'}
OBSERVATION_FIELDS = {'schema', 'context', 'source_id', 'window_only', 'persistent', 'grants_execution',
    'task', 'prompt_excerpt', 'prompt_is_excerpt', 'text', 'text_truncated', 'text_is_excerpt',
    'reason', 'observed_at', 'reply_byte_limit'}


def result_path(case, job_id=None):
    return '/sessions/' + case.session_id + '/tasks/' + (job_id or case.item.turns[0]['job_id'])


def test_closed_catalog_and_exact_old_observation_contract(owned_http):
    status, envelope = get(owned_http)
    assert status == 200 and set(envelope) == {'data'}
    catalog = envelope['data']
    assert set(catalog) == CATALOG_FIELDS
    status, envelope = get(owned_http, result_path(owned_http))
    assert status == 200 and set(envelope) == {'data'}
    value = envelope['data']
    assert set(value) == OBSERVATION_FIELDS and value['schema'] == SCHEMA
    assert value['task']['job_id'] == owned_http.item.turns[0]['job_id']
    assert value['text'] == owned_http.item.turns[0]['text']
    assert value['persistent'] is False and value['grants_execution'] is False
    assert value['prompt_is_excerpt'] is True and value['text_is_excerpt'] is True


@pytest.mark.parametrize('suffix', ['/tasks?', '/tasks?source=foreign', '/tasks?path=/etc/passwd',
    '/tasks?token=secret', '/tasks/extra', '/sessions/mb-bad/tasks/job-bad'])
def test_new_reads_reject_queries_paths_and_extra_segments(owned_http, suffix):
    status, value = get(owned_http, suffix)
    assert status in {400, 404} and set(value) == {'error'}
    assert 'text' not in value and 'tasks' not in value


@pytest.mark.parametrize('token,context,status', [('', None, 401), ('wrong', None, 401),
                                                 (TOKEN, '0' * 64, 409)])
def test_new_task_reads_require_current_bearer_and_exact_context(owned_http, token, context, status):
    code, value = get(owned_http, token=token, context=context)
    assert code == status and 'data' not in value


@pytest.mark.parametrize('target', ['session', 'job'])
def test_foreign_or_retired_pair_is_missing_not_latest_result(owned_http, target):
    suffix = result_path(owned_http)
    if target == 'session':
        del owned_http.manager._sessions[owned_http.session_id]
    else:
        suffix = result_path(owned_http, 'job-' + 'f' * 32)
    status, value = get(owned_http, suffix)
    assert status == 404 and value['error']['code'] == 'task_not_found'
    assert 'data' not in value


@pytest.mark.parametrize('field', ['name', 'turn_id', 'created_at', 'prompt', 'text', 'reason'])
def test_current_bare_credential_is_rejected_in_any_returned_task_text(owned_http, field):
    if field == 'name':
        owned_http.item.name = TOKEN
    else:
        owned_http.item.turns[0][field] = TOKEN
    status, value = get(owned_http, result_path(owned_http))
    assert status == 403 and value['error']['code'] == 'task_secret'
    assert TOKEN not in json.dumps(value) and 'data' not in value
    if field in {'prompt', 'text', 'reason'}:
        status, catalog = get(owned_http)
        assert status == 200 and TOKEN not in json.dumps(catalog)


@pytest.mark.parametrize('change,status', [('token', 401), ('context', 409), ('service', 409),
    ('manager', 409), ('source', 409), ('cwd', 409)])
def test_closing_guard_blocks_changed_authority_before_any_body_is_returned(owned_http, monkeypatch, change, status):
    from concurrent.futures import ThreadPoolExecutor
    case = owned_http
    original_token, original_context = TOKEN, case.service.context
    entered, release = threading.Event(), threading.Event()
    original = case.manager.task_observation
    def held(*args):
        value = original(*args)
        entered.set();assert release.wait(3)
        return value
    monkeypatch.setattr(case.manager, 'task_observation', held)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(get, case, result_path(case), token=original_token, context=original_context)
        assert entered.wait(2)
        if change == 'token':
            case.server.workspace_token = 'changed-owned-task-token'
        elif change == 'context':
            case.service.context = 'e' * 64
        elif change == 'service':
            case.server.workspace_control = WorkspaceControl(case.manager, origin=case.base, source_id=SOURCE)
        elif change == 'manager':
            case.service.manager = manager_for(case.manager.cwd)
        elif change == 'source':
            case.service.source_id = 'src-' + 'e' * 24
        else:
            case.manager.cwd += '/changed-workspace'
        release.set()
        observed, body = future.result(timeout=4)
    assert observed == status and set(body) == {'error'}
    assert 'observed result' not in json.dumps(body) and 'data' not in body


@pytest.mark.parametrize('change', ['manager', 'source', 'cwd'])
def test_metadata_closing_guard_also_rejects_inplace_service_changes(owned_http, monkeypatch, change):
    from concurrent.futures import ThreadPoolExecutor
    case = owned_http
    entered, release = threading.Event(), threading.Event()
    original = case.manager.tasks
    def held():
        value = original();entered.set();assert release.wait(3);return value
    monkeypatch.setattr(case.manager, 'tasks', held)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(get, case)
        assert entered.wait(2)
        if change == 'manager':
            case.service.manager = manager_for(case.manager.cwd)
        elif change == 'source':
            case.service.source_id = 'src-' + 'e' * 24
        else:
            case.manager.cwd += '/changed'
        release.set();status, value = future.result(timeout=4)
    assert status == 409 and set(value) == {'error'}


def test_response_budget_fails_instead_of_sending_oversize_success(owned_http, monkeypatch):
    monkeypatch.setattr(owned_http.service, 'tasks', lambda **_binding: {'large': 'x' * (1024 * 1024)})
    status, value = get(owned_http)
    assert status == 413 and set(value) == {'error'}


def test_unicode_observation_is_encoded_without_loss(owned_http):
    text = '完整文本，换行与 emoji 🧭\n' * 400
    owned_http.item.turns[0]['text'] = text
    status, value = get(owned_http, result_path(owned_http))
    assert status == 200 and value['data']['text'] == text
    assert value['data']['text_truncated'] is False


def test_duplicate_bearer_header_is_rejected_for_new_reads(owned_http):
    import http.client
    parsed = urlparse(owned_http.base)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=4)
    try:
        connection.putrequest('GET', '/api/workspace-control/tasks')
        connection.putheader('Authorization', 'Bearer ' + TOKEN)
        connection.putheader('Authorization', 'Bearer ' + TOKEN)
        connection.putheader('X-ABR-Workspace-Context', owned_http.service.context)
        connection.endheaders();response = connection.getresponse()
        assert response.status == 401 and 'data' not in json.loads(response.read())
    finally:
        connection.close()


@pytest.mark.parametrize('target', ['catalog', 'observation'])
def test_credential_scan_uses_authenticated_bearer_despite_server_token_aba(owned_http, monkeypatch, target):
    case = owned_http
    phases = []
    def rotating_token(_server):
        alternate = len(phases) == 2
        phases.append('B' if alternate else 'A')
        return 'different-temporary-server-credential' if alternate else TOKEN
    monkeypatch.setattr(type(case.server), 'workspace_token', property(rotating_token), raising=False)
    if target == 'catalog':
        case.item.name = TOKEN
        suffix = '/tasks'
    else:
        case.item.turns[0]['text'] = TOKEN
        suffix = result_path(case)
    status, value = get(case, suffix, token=TOKEN)
    assert phases[:2] == ['A', 'A'], phases
    assert status == 403, {'status': status, 'server_token_read_phases': phases,
                          'returned_request_bearer': TOKEN in json.dumps(value)}
    assert value['error']['code'] == 'task_secret' and 'data' not in value
    assert TOKEN not in json.dumps(value)


@pytest.mark.parametrize('target', ['catalog', 'observation'])
def test_manager_aba_cannot_project_foreign_manager_under_original_context(owned_http, target, tmp_path):
    case = owned_http
    foreign_workspace = tmp_path / 'foreign-manager'
    foreign_workspace.mkdir()
    foreign = manager_for(foreign_workspace)
    foreign_item = seed_session(foreign, number=99, turns=1, active=False)
    marker = 'FOREIGN-MANAGER-OBSERVATION-MARKER'
    foreign_item.name = marker + '-NAME'
    foreign_item.turns[0]['text'] = marker + '-BODY'
    phases = []
    class SwitchingService(WorkspaceControl):
        @property
        def manager(self):
            other = len(phases) == 1
            phases.append('B' if other else 'A')
            return foreign if other else self._assigned_manager
        @manager.setter
        def manager(self, value):
            self._assigned_manager = value
    switching = SwitchingService(case.manager, origin=case.base, source_id=SOURCE)
    switching.context = case.service.context
    case.server.workspace_control = switching
    suffix = '/tasks' if target == 'catalog' else (
        '/sessions/' + foreign_item.session_id + '/tasks/' + foreign_item.turns[0]['job_id'])
    status, value = get(case, suffix, context=case.service.context)
    assert phases[0] == 'A', phases
    assert marker not in json.dumps(value), {'status': status, 'manager_read_phases': phases,
                                            'returned_foreign_marker': True}
    assert status in {200, 404, 409}, value
    if status == 200:
        assert target == 'catalog'
        assert {row['session_id'] for row in value['data']['tasks']} == {case.session_id}
    else:
        assert set(value) == {'error'}
