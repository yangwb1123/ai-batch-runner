"""Real HTTP authenticated durable history with only synthetic local records."""
from http.server import ThreadingHTTPServer
import http.client
from importlib import import_module
import json
import os
from pathlib import Path
import threading
import urllib.error
import urllib.request

from pbatch import config, ops_serve, task_sources, workspace_web_server
from types import SimpleNamespace

import pytest

from test_local_task_history import (LITERAL, OBS_FIELDS, ROW_FIELDS, SOURCE, STAMP, TOKEN,
                                     identity, manager_for, record, store_for, tree_bytes, wait_job)

PREFIX = '/api/workspace-history'
ENVELOPE = {'schema', 'context', 'source_id', 'window_only', 'persistent', 'grants_execution'}


@pytest.fixture(autouse=True)
def isolated_http(tmp_path, monkeypatch):
    for key, suffix in [('PBATCH_RUNTIME_HOME', 'runtime'), ('XDG_CONFIG_HOME', 'config'),
                        ('XDG_CACHE_HOME', 'cache'), ('XDG_DATA_HOME', 'data')]:
        monkeypatch.setenv(key, str(tmp_path / suffix))
    monkeypatch.delenv('PBATCH_DATA_DIR', raising=False)
    monkeypatch.setenv('PBATCH_MEMORY_TENANT', 'synthetic-tenant')
    monkeypatch.setenv('PBATCH_MEMORY_SENSITIVITY', 'internal')


def start_server(workspace, *, attach=True):
    class Handler(ops_serve.OpsHandler):
        global_tasks, token, control = True, TOKEN, None
        cwd, data_dir = str(workspace), str(config.data_dir(str(workspace)))
        def log_message(self, *_args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.task_source = task_sources.source('current', Handler.data_dir, str(workspace))
    args = SimpleNamespace(global_tasks=True, include_current=True, control=False)
    if attach:
        workspace_web_server.attach(server, args, str(workspace), TOKEN, enabled=False)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    worker.start()
    return SimpleNamespace(base=f'http://127.0.0.1:{server.server_port}', server=server,
        worker=worker, handler=Handler, source=server.task_source, workspace=workspace,
        service=getattr(server, 'workspace_history', None))


def stop_server(case):
    workspace_web_server.close(case.server)
    case.server.shutdown(); case.server.server_close(); case.worker.join(timeout=3)
    assert not case.worker.is_alive()


@pytest.fixture
def history_http(tmp_path):
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    case = start_server(workspace)
    assert case.service is not None, 'new Web independently attaches history for read-only mode'
    for number, state in [(1, 'completed'), (2, 'failed'), (3, 'queued')]:
        record(case.service.store, number, state)
    try:
        yield case
    finally:
        stop_server(case)


def request(case, suffix='/tasks', *, token=TOKEN, context=None, method='GET', body=None):
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    value = case.service.context if context is None and case.service else context
    if value is not None: headers['X-ABR-Workspace-Context'] = value
    if '#' in suffix:
        connection = http.client.HTTPConnection('127.0.0.1', case.server.server_port, timeout=4)
        try:
            connection.request(method, PREFIX + suffix, body=body, headers=headers)
            stream = connection.getresponse()
            return stream.status, json.loads(stream.read(1024 * 1024 + 1))
        finally:
            connection.close()
    message = urllib.request.Request(case.base + PREFIX + suffix, method=method,
        headers=headers, data=body)
    try:
        stream = urllib.request.urlopen(message, timeout=4)
    except urllib.error.HTTPError as error:
        stream = error
    with stream:
        raw = stream.read(1024 * 1024 + 1)
        assert len(raw) <= 1024 * 1024
        if method in {'PUT', 'DELETE'} and stream.status == 501:
            return stream.status, {'unsupported_method': method}
        return stream.status, json.loads(raw)


def result_path(number=1):
    sid, jid = identity(number)
    return '/sessions/' + sid + '/tasks/' + jid

def test_default_readonly_web_has_independent_history_context(tmp_path, monkeypatch):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    monkeypatch.setattr(workspace_web_server, 'MobileSessionManager',
                        lambda *_a, **_k: pytest.fail('history read constructed an execution manager'))
    case = start_server(workspace)
    try:
        status, response = request(case, '/context')
        assert status == 200, response
        value = response['data']
        assert set(value) == {'schema', 'enabled', 'context', 'source_id', 'workspace', 'grants_execution'}
        assert value['schema'] == 'abr.workspace-history-context.v1' and value['enabled'] is True
        assert value['source_id'] == case.source['source_id'] and value['workspace'] == str(workspace)
        assert len(value['context']) == 64 and value['grants_execution'] is False
        assert case.server.workspace_control is None
        status, empty = request(case)
        assert status == 200 and empty['data']['tasks'] == []
        assert not config.data_dir(str(workspace)).exists()
    finally:
        stop_server(case)


def test_closed_history_wire_and_exact_old_observation(history_http):
    case = history_http; before = tree_bytes(config.data_dir(str(case.workspace)))
    status, value = request(case)
    assert status == 200 and set(value) == {'data'}
    catalog = value['data']
    assert set(catalog) == ENVELOPE | {'coverage', 'tasks', 'returned_count'}
    assert catalog['schema'] == 'abr.workspace-task-history.v1'
    assert catalog['persistent'] is True and catalog['window_only'] is True
    assert catalog['grants_execution'] is False and catalog['context'] == case.service.context
    assert catalog['source_id'] == case.source['source_id'] and catalog['returned_count'] == 3
    assert all(set(row) == ROW_FIELDS for row in catalog['tasks'])
    assert 'EXACT-REPLY' not in json.dumps(catalog) and 'fixture prompt' not in json.dumps(catalog)
    status, value = request(case, result_path())
    assert status == 200 and set(value['data']) == ENVELOPE | OBS_FIELDS
    assert value['data']['text'] == 'EXACT-REPLY 1 ' + LITERAL
    assert value['data']['task']['job_id'] == identity(1)[1]
    assert tree_bytes(config.data_dir(str(case.workspace))) == before


@pytest.mark.parametrize('suffix', ['/tasks', result_path(), '/context'])
@pytest.mark.parametrize('token', ['', 'wrong'])
def test_every_history_read_requires_current_bearer(history_http, suffix, token):
    status, value = request(history_http, suffix, token=token)
    assert status == 401 and 'data' not in value


@pytest.mark.parametrize('suffix', ['/tasks', result_path()])
@pytest.mark.parametrize('context', ['', 'e' * 64])
def test_metadata_and_body_require_exact_history_context(history_http, suffix, context):
    status, value = request(history_http, suffix, context=context)
    assert status in {400, 409} and 'data' not in value


@pytest.mark.parametrize('suffix', ['/tasks?', '/tasks?q=hello', '/tasks?source=foreign',
    '/tasks#fragment', '/sessions/../tasks', result_path() + '/extra', result_path() + '?x=1'])
def test_history_never_accepts_query_paths_or_extra_route_segments(history_http, suffix):
    status, value = request(history_http, suffix)
    assert status in {400, 404} and 'data' not in value


@pytest.mark.parametrize('method', ['POST', 'PUT', 'DELETE'])
def test_nonget_history_never_mutates_archive_or_constructs_control(history_http, method):
    case = history_http; before = tree_bytes(case.service.store.directory)
    status, _value = request(case, method=method, body=b'{}')
    assert status >= 400 and case.server.workspace_control is None
    assert tree_bytes(case.service.store.directory) == before


def test_foreign_exact_pair_never_reads_another_session_result(history_http):
    sid, _jid = identity(1); _other, jid = identity(2)
    status, value = request(history_http, '/sessions/' + sid + '/tasks/' + jid)
    assert status == 404 and value['error']['code'] == 'history_not_found'
    assert 'data' not in value


@pytest.mark.parametrize('change,status', [('token', 401), ('service', 409), ('store', 409),
    ('context', 409), ('source', 409), ('cwd', 409), ('runtime', 409), ('scope', 409)])
@pytest.mark.parametrize('target', ['catalog', 'observation'])
def test_closing_guard_rejects_changed_authority_for_metadata_and_body(history_http, monkeypatch, change, status, target):
    case = history_http; store = case.service.store
    original = getattr(store, target)
    def changed(*args, **kwargs):
        value = original(*args, **kwargs)
        if change == 'token': case.server.workspace_token = 'rotated-credential'
        if change == 'service': case.server.workspace_history = SimpleNamespace()
        if change == 'store': case.service.store = store_for(case.workspace, case.source['source_id'])
        if change == 'context': case.service.context = 'd' * 64
        if change == 'source': case.service.source_id = 'src-' + 'd' * 24
        if change == 'cwd': case.handler.cwd = str(case.workspace.parent / 'other')
        if change == 'runtime': monkeypatch.setenv('PBATCH_DATA_DIR', str(case.workspace.parent / 'other-runtime'))
        if change == 'scope': monkeypatch.setenv('PBATCH_MEMORY_TENANT', 'other-tenant')
        return value
    monkeypatch.setattr(store, target, changed)
    try:
        actual, value = request(case, '/tasks' if target == 'catalog' else result_path())
        assert actual == status, value
        assert 'data' not in value and 'EXACT-REPLY' not in json.dumps(value)
    finally:
        case.server.workspace_history = case.service


@pytest.mark.parametrize('target', ['catalog', 'observation'])
def test_scanner_pins_authenticated_request_bearer_despite_server_token_aba(history_http, monkeypatch, target):
    case = history_http
    method = 'tasks' if target == 'catalog' else 'task_observation'
    original = getattr(case.service, method)
    def injected(*args, **kwargs):
        value = original(*args, **kwargs)
        if target == 'catalog': value['tasks'][0]['name'] = TOKEN
        else: value['text'] = TOKEN
        return value
    monkeypatch.setattr(case.service, method, injected)
    phases = []
    def rotating(_server):
        alternate = len(phases) == 2
        phases.append('B' if alternate else 'A')
        return 'temporary-other-credential' if alternate else TOKEN
    monkeypatch.setattr(type(case.server), 'workspace_token', property(rotating), raising=False)
    status, value = request(case, '/tasks' if target == 'catalog' else result_path())
    assert phases[0] == 'A', phases
    assert status == 403, {'status': status, 'token_read_phases': phases}
    assert value['error']['code'] == 'history_secret' and TOKEN not in json.dumps(value)


@pytest.mark.parametrize('target', ['catalog', 'observation'])
def test_store_aba_cannot_read_foreign_archive_under_original_context(history_http, target, tmp_path):
    case = history_http; service_class = import_module('pbatch.workspace_history').WorkspaceHistory
    foreign_workspace = tmp_path / 'foreign'; foreign_workspace.mkdir()
    foreign = store_for(foreign_workspace, case.source['source_id'])
    record(foreign, 99, text='FOREIGN-ARCHIVE-BODY')
    phases = []
    class SwitchingService(service_class):
        @property
        def store(self):
            alternate = len(phases) == 3
            phases.append('B' if alternate else 'A')
            return foreign if alternate else self._assigned_store
        @store.setter
        def store(self, value):
            self._assigned_store = value
    switching = SwitchingService(case.service.store)
    switching.context = case.service.context; phases.clear()
    case.server.workspace_history = switching
    try:
        status, value = request(case, '/tasks' if target == 'catalog' else result_path(99))
        assert phases[0] == 'A', phases
        assert 'FOREIGN-ARCHIVE' not in json.dumps(value)
        assert status in {200, 404, 409, 503}, value
        if status == 200:
            assert target == 'catalog'
            assert {row['job_id'] for row in value['data']['tasks']} == {identity(n)[1] for n in (1, 2, 3)}
    finally:
        case.server.workspace_history = case.service


def test_two_live_readonly_services_share_history_without_shared_control_or_context(history_http):
    first = history_http; second = start_server(first.workspace)
    try:
        assert second.service.context != first.service.context
        record(second.service.store, 4, 'cancelled')
        for case in (first, second):
            status, value = request(case)
            assert status == 200 and value['data']['returned_count'] == 4
            assert case.server.workspace_control is None
            pending = next(row for row in value['data']['tasks'] if row['job_id'] == identity(3)[1])
            assert pending['state'] == 'unknown' and pending['recorded_state'] == 'queued'
        assert request(second, context=first.service.context)[0] == 409
        stop_server(second)
        assert request(first)[0] == 200
    finally:
        if second.worker.is_alive(): stop_server(second)


def test_duplicate_security_headers_are_rejected_before_history_read(history_http):
    case = history_http
    connection = http.client.HTTPConnection('127.0.0.1', case.server.server_port, timeout=3)
    try:
        connection.putrequest('GET', PREFIX + '/tasks')
        for _ in range(2): connection.putheader('Authorization', 'Bearer ' + TOKEN)
        connection.putheader('X-ABR-Workspace-Context', case.service.context)
        connection.endheaders(); response = connection.getresponse()
        assert response.status == 401 and 'data' not in json.loads(response.read())
    finally:
        connection.close()


@pytest.mark.parametrize('context', ['invalid', 'a' * 63, 'z' * 64, None])
def test_malformed_server_context_never_publishes_success(history_http, context):
    history_http.service.context = context
    status, value = request(history_http, '/context')
    assert status == 503 and value['error']['code'] == 'history_unavailable'
    assert 'data' not in value


def test_get_body_is_rejected_before_archive_read(history_http):
    status, value = request(history_http, body=b'{}')
    assert status == 400 and 'data' not in value


def test_legacy_server_without_task_source_does_not_gain_history_surface(tmp_path):
    case = start_server(tmp_path, attach=False)
    del case.server.task_source
    try:
        workspace_web_server.attach(case.server, SimpleNamespace(), str(tmp_path), TOKEN, enabled=False)
        status, value = request(case, '/context')
        assert status == 404 and value['error']['code'] == 'route_not_found'
        assert not config.data_dir(str(tmp_path)).exists()
    finally:
        stop_server(case)


def test_metadata_replace_followed_by_write_error_cannot_publish_a_saved_result(history_http, monkeypatch):
    from pbatch import task_state_io
    case = history_http; store = case.service.store
    manager, sessions = manager_for(case.workspace, store)
    original = task_state_io.atomic_write
    def uncertain(path, value):
        original(path, value)
        if Path(path).name == 'metadata.json' and value['result_available']:
            raise OSError('synthetic acknowledgement failure after metadata replacement')
    monkeypatch.setattr(task_state_io, 'atomic_write', uncertain)
    try:
        sid = manager.create()['session_id']; job = manager.start_turn(sid, 'never replay an unconfirmed publication')
        value = wait_job(manager, job, {'unknown'})
        assert value['result']['history_saved'] is False and value['result']['observed_state'] == 'completed'
        status, response = request(case)
        assert status == 503 and response['error']['code'] == 'history_unavailable' and 'data' not in response
        directory = store.directory / job['job_id']
        assert (directory / 'metadata.json').is_file() and (directory / 'terminal.json').is_file()
        with pytest.raises(RuntimeError): manager.start_turn(sid, 'must not replay')
        assert sessions[0].count == 1
    finally:
        manager.close()


@pytest.mark.parametrize('deadline', [True, False, float('nan'), float('inf'), -float('inf'), 'later', {}, []])
def test_public_catalog_rejects_invalid_deadline_without_archive_io(history_http, monkeypatch, deadline):
    reader = import_module('pbatch.local_task_history_io'); calls = []
    original = reader.os.scandir
    def observed(path):
        if Path(path) == history_http.service.store.directory: calls.append(str(path))
        return original(path)
    monkeypatch.setattr(reader.os, 'scandir', observed)
    from test_local_task_history import unavailable
    unavailable(lambda: history_http.service.store.catalog(deadline=deadline))
    assert calls == []


def test_public_catalog_future_deadline_cannot_extend_two_second_budget(history_http, monkeypatch):
    reader = import_module('pbatch.local_task_history_io'); clock = [100.0]
    original = reader.catalog
    def delayed(store, until):
        clock[0] = 103.0
        return original(store, until)
    monkeypatch.setattr(reader, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(reader, 'catalog', delayed)
    from test_local_task_history import unavailable
    unavailable(lambda: history_http.service.store.catalog(deadline=10000.0))


def test_public_catalog_rejects_a_publication_fault_discovered_during_the_read(history_http, monkeypatch):
    from pbatch import task_state_io
    from test_local_task_history import unavailable
    store = history_http.service.store; reader = import_module('pbatch.local_task_history_io')
    catalog, atomic = reader.catalog, task_state_io.atomic_write
    returned_states = []
    def uncertain(path, value):
        atomic(path, value)
        if Path(path).name == 'metadata.json' and value['result_available']:
            raise OSError('synthetic publication acknowledgement lost after replace')
    def interleaved(captured, until):
        unavailable(lambda: store.finish(*identity(3), 'turn-closing', 'completed', 'real persisted fixture', '', STAMP))
        values = catalog(captured, until)
        returned_states.append(next(row['state'] for row in values if row['job_id'] == identity(3)[1]))
        return values
    monkeypatch.setattr(task_state_io, 'atomic_write', uncertain)
    monkeypatch.setattr(reader, 'catalog', interleaved)
    assert store._fault is False and history_http.server.workspace_control is None
    unavailable(store.catalog)
    assert store._fault is True and returned_states == ['completed']
    directory = store.directory / identity(3)[1]
    assert (directory / 'metadata.json').is_file() and (directory / 'terminal.json').is_file()
