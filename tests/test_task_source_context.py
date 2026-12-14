"""A local Web context stays inside the shared bounded source projection."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from pbatch import task_center, task_sources


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setenv('PBATCH_RUNTIME_HOME', str(tmp_path / 'home'))
    workspace = tmp_path / 'project'; workspace.mkdir()
    runtime = tmp_path / 'current'; (runtime / 'agents').mkdir(parents=True)
    (runtime / 'agents/ledger.jsonl').write_text(json.dumps({
        'ts': '2026-11-10T09:00:00Z', 'agent': 'codex', 'status': 'succeeded',
        'attempt': 1, 'task_brief': 'existing task', 'outputs': [], 'elapsed_ms': 10,
        'exit_code': 0}) + '\n')
    preferred = task_sources.source('current', str(runtime), str(workspace))
    for index in range(80):
        (tmp_path / 'home/projects' / f'test-{index:03}').mkdir(parents=True)
    return preferred


def test_current_context_is_included_without_catalog_write_or_larger_window(context):
    before, _ = task_sources.discover_sources()
    assert len(before) == 64 and context['source_id'] not in {row['source_id'] for row in before}
    rows, notes = task_sources.discover_sources(preferred_source=context)
    assert len(rows) == 64 and rows[0] == context and notes
    assert not task_sources.catalog_path().exists()
    view = task_center.snapshot(preferred_source=context)
    task = next(row for row in view['tasks'] if row['source_id'] == context['source_id'])
    assert task['title'] == 'existing task'
    assert task_center.detail(task['task_id'], preferred_source=context) == task


def test_current_context_reports_registered_source_observation_omission(context, tmp_path):
    registered = []
    for index in range(64):
        directory = tmp_path / f'registered-{index}'; directory.mkdir()
        item = task_sources.source(f'registered-{index}', str(directory))
        registered.append(item); task_sources.register_source(item)
    catalog = task_sources.catalog_path().read_bytes()
    rows, notes = task_sources.discover_sources(preferred_source=context)
    assert len(rows) == 64 and rows[0] == context
    assert len(set(row['source_id'] for row in rows).intersection(item['source_id'] for item in registered)) == 63
    assert any('registered' in note and 'omitted' in note for note in notes)
    assert task_sources.catalog_path().read_bytes() == catalog


def test_registered_current_source_keeps_its_exact_definition(context):
    item = dict(context, name='operator alias')
    task_sources.register_source(item)
    rows, _ = task_sources.discover_sources(preferred_source=context)
    assert rows[0] == item


def test_http_task_list_and_detail_share_fixed_context_and_have_no_control(context, monkeypatch):
    from pbatch.ops_serve import OpsHandler
    monkeypatch.setattr(OpsHandler, 'token', 'synthetic-token')
    monkeypatch.setattr(OpsHandler, 'global_tasks', True)
    monkeypatch.setattr(OpsHandler, 'control', None)
    server = ThreadingHTTPServer(('127.0.0.1', 0), OpsHandler)
    server.task_source = context
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    origin = f'http://127.0.0.1:{server.server_port}'
    def request(path, method='GET'):
        req = urllib.request.Request(origin + path, method=method,
            headers={'Authorization': 'Bearer synthetic-token'})
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.loads(response.read(1024 * 1024))
    try:
        view = request('/api/tasks')
        task = next(row for row in view['tasks'] if row['source_id'] == context['source_id'])
        assert request('/api/tasks/' + task['task_id']) == task
        assert request('/api/tasks?source=unknown')['tasks'] == []
        with pytest.raises(urllib.error.HTTPError) as error:
            request('/api/sessions', method='POST')
        assert error.value.code == 403
        assert not task_sources.catalog_path().exists()
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)
