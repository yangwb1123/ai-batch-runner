"""Declared task outputs over real local HTTP; files are owned synthetic fixtures."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from pbatch import ops_serve, task_center, task_sources

TOKEN = 'synthetic-task-output-access'
BODY = 'Result <script>window.outputExecuted=true</script>\n完整结果，含失败证据。\n'
REASON = 'explicit fixture validation failed; inspect declared result'


class OutputCase:
    def __init__(self, workspace, data, source, ledger):
        self.workspace, self.data, self.source, self.ledger = workspace, data, source, ledger
        self.body = workspace / 'result.md'
        self.body.write_text(BODY, encoding='utf-8')
        self.row = {'run_id': 'output-run', 'task_id': 'output-task', 'attempt': 1,
            'phase': 'execution', 'stage': 'implement', 'status': 'failed',
            'ts': '2026-11-16T00:00:00Z', 'task_brief': 'historical output fixture',
            'reason': REASON, 'outputs': ['result.md']}
        self.write()
        self.task = task_center.snapshot(source_id=source['source_id'])['tasks'][0]
        self.path = '/api/task-outputs/' + self.task['task_id']

    def write(self, outputs=None):
        if outputs is not None:
            self.row['outputs'] = outputs
        self.ledger.write_text(json.dumps(self.row, ensure_ascii=False) + '\n', encoding='utf-8')

    def manifest(self):
        return get_json(self, self.path + '?' + urllib.parse.urlencode({'source': self.source['source_id']}))

    def preview(self, manifest, entry=None):
        entry = entry or manifest['outputs'][0]
        query = urllib.parse.urlencode({'source': self.source['source_id'], 'revision': manifest['revision']})
        return get_json(self, self.path + '/' + entry['ref'] + '?' + query)


@pytest.fixture
def output_case(tmp_path, monkeypatch):
    monkeypatch.setenv('PBATCH_RUNTIME_HOME', str(tmp_path / 'runtime-home'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    workspace, data = tmp_path / 'workspace', tmp_path / 'data'
    workspace.mkdir()
    (data / 'agents').mkdir(parents=True)
    source = task_sources.register_source(task_sources.source('output project', str(data), str(workspace)))
    case = OutputCase(workspace, data, source, data / 'agents/ledger.jsonl')
    requests = []

    class Handler(ops_serve.OpsHandler):
        global_tasks, token, control = True, TOKEN, None
        cwd, data_dir = str(workspace), str(data)

        def do_GET(self):
            requests.append(('GET', self.path))
            super().do_GET()

        def do_POST(self):
            requests.append(('POST', self.path))
            super().do_POST()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.task_source = source
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    case.base, case.handler, case.server = f'http://127.0.0.1:{server.server_port}', Handler, server
    case.requests = requests
    try:
        yield case
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def response(case, route, *, token=TOKEN, method='GET', headers=None):
    values = {'Authorization': 'Bearer ' + token} if token else {}
    values.update(headers or {})
    request = urllib.request.Request(case.base + route, headers=values, method=method,
                                     data=b'{}' if method == 'POST' else None)
    try:
        stream = urllib.request.urlopen(request, timeout=8)
    except urllib.error.HTTPError as error:
        stream = error
    with stream:
        raw = stream.read(524289)
        assert len(raw) <= 524288
        return stream.status, raw, dict(stream.headers)


def get_json(case, route, **kwargs):
    status, raw, headers = response(case, route, **kwargs)
    assert headers.get('Cache-Control') == 'no-store'
    return status, json.loads(raw)


def admitted_manifest(case):
    status, manifest = case.manifest()
    assert status == 200, manifest
    return manifest


def test_manifest_and_explicit_preview_preserve_literal_result_and_reason(output_case):
    case = output_case
    manifest = admitted_manifest(case)
    assert manifest['schema'] == 'abr.task-outputs.v1'
    assert manifest['task_id'] == case.task['task_id']
    assert manifest['source_id'] == case.source['source_id']
    assert manifest['window_only'] is True and manifest['grants_execution'] is False
    assert manifest['output_tracking'] is True and manifest['returned_count'] == 1
    assert manifest['omitted_count'] == 0 and len(manifest['outputs']) == 1
    entry = manifest['outputs'][0]
    assert entry['path'] == 'result.md' and entry['availability'] == 'available'
    assert entry['previewable'] is True and entry['validation'] == 'not_reverified'
    assert entry['bytes'] == len(BODY.encode())
    assert BODY not in json.dumps(manifest)
    status, preview = case.preview(manifest)
    assert status == 200, preview
    assert preview['text'] == BODY and preview['content_kind'] == 'text'
    assert preview['sha256'] == hashlib.sha256(BODY.encode()).hexdigest()
    assert preview['bytes'] == len(BODY.encode()) and preview['truncated'] is False
    assert preview['revision'] == manifest['revision'] and preview['ref'] == entry['ref']
    assert preview['validation'] == 'not_reverified' and preview['grants_execution'] is False
    assert preview['observed_at'] and all(method == 'GET' for method, _ in case.requests)


@pytest.mark.parametrize('content', [b'', b'x' * 65536, '界'.encode() * 21845, b'\xef\xbb\xbfresult'])
def test_empty_and_exact_byte_limit_are_current_file_observations(output_case, content):
    case = output_case
    case.body.write_bytes(content)
    manifest = admitted_manifest(case)
    status, preview = case.preview(manifest)
    assert status == 200, preview
    assert preview['text'].encode() == content and preview['bytes'] == len(content)
    assert preview['sha256'] == hashlib.sha256(content).hexdigest()
    assert preview['validation'] == 'not_reverified'


@pytest.mark.parametrize('content,status', [
    (b'x' * 65537, 413), (b'\xffinvalid UTF8', 415), (b'plain\x00binary', 415),
    (b'password=synthetic-private-value', 403),
    (TOKEN.encode(), 403),
    (b'-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----', 403),
])
def test_unavailable_content_never_returns_a_body(output_case, content, status):
    case = output_case
    case.body.write_bytes(content)
    manifest = admitted_manifest(case)
    code, value = case.preview(manifest)
    assert code == status, value
    assert set(value) == {'error', 'code'} and 'text' not in value
    assert 'synthetic-private-value' not in json.dumps(value)


@pytest.mark.parametrize('kind', ['missing', 'outside', 'symlink', 'ancestor', 'hardlink', 'fifo', 'private'])
def test_declaration_cannot_turn_into_unscoped_or_special_file_read(output_case, tmp_path, kind):
    case = output_case
    outside = tmp_path / 'outside.txt'
    outside.write_text('outside fixture must not be read')
    path, expected = 'missing.md', 'missing'
    if kind == 'outside':
        path, expected = str(outside), 'outside_registered_roots'
    elif kind == 'symlink':
        (case.workspace / 'link.md').symlink_to(outside)
        path, expected = 'link.md', 'unsafe_path'
    elif kind == 'ancestor':
        (case.workspace / 'linked').symlink_to(tmp_path, target_is_directory=True)
        path, expected = 'linked/outside.txt', 'unsafe_path'
    elif kind == 'hardlink':
        os.link(outside, case.workspace / 'linked.md')
        path, expected = 'linked.md', 'not_regular_file'
    elif kind == 'fifo':
        os.mkfifo(case.workspace / 'fifo.md')
        path, expected = 'fifo.md', 'not_regular_file'
    elif kind == 'private':
        (case.workspace / '.env').write_text('public-looking but private pathname')
        path, expected = '.env', 'private_path'
    case.write([path])
    manifest = admitted_manifest(case)
    entry = manifest['outputs'][0]
    assert entry['availability'] == expected and entry['previewable'] is False
    status, value = case.preview(manifest)
    assert status == (404 if kind == 'missing' else 403), value
    assert 'text' not in value and 'outside fixture' not in json.dumps(value)


@pytest.mark.parametrize('mutation', ['file', 'declaration', 'order', 'root', 'source'])
def test_old_revision_never_reads_changed_target(output_case, tmp_path, mutation):
    case = output_case
    (case.workspace / 'second.md').write_text('second current file')
    case.write(['result.md', 'second.md'])
    manifest = admitted_manifest(case)
    if mutation == 'file':
        case.body.write_text('changed current bytes')
    elif mutation == 'declaration':
        case.write(['second.md'])
    elif mutation == 'order':
        case.write(['second.md', 'result.md'])
    elif mutation == 'root':
        case.workspace.rename(tmp_path / 'old-workspace')
        case.workspace.mkdir()
        (case.workspace / 'result.md').write_text(BODY)
        (case.workspace / 'second.md').write_text('second current file')
    else:
        task_sources.unregister_source(case.source['source_id'])
        changed = task_sources.source('changed source definition', str(case.data), str(case.workspace))
        task_sources.register_source(changed)
    status, value = case.preview(manifest)
    assert status == 409, value
    assert 'text' not in value


def test_legacy_path_clipping_never_authorizes_its_existing_prefix(output_case):
    case = output_case
    prefix = '/'.join(['d' * 240] * 8) + '/' + 'f' * 120
    assert len(prefix) == 2048
    target = case.workspace / prefix
    target.parent.mkdir(parents=True)
    target.write_text('valid prefix content must never be opened')
    case.write([prefix + 'x'])
    projected = task_center.snapshot(source_id=case.source['source_id'])['tasks'][0]
    assert projected['artifacts'][0]['path'] == prefix
    manifest = admitted_manifest(case)
    assert manifest['outputs'][0]['previewable'] is False
    status, value = case.preview(manifest)
    assert status == 403 and 'text' not in value
    assert 'valid prefix content' not in json.dumps(value)


def test_normal_task_projection_still_never_reads_file_contents(output_case, monkeypatch):
    from pbatch import task_center_io
    case = output_case
    original = task_center_io._open_regular

    def observe(path):
        assert Path(path) != case.body
        return original(path)

    monkeypatch.setattr(task_center_io, '_open_regular', observe)
    task = task_center.snapshot(source_id=case.source['source_id'])['tasks'][0]
    assert task['analysis']['latest_reason'] == REASON
    assert BODY not in json.dumps(task, ensure_ascii=False)


def test_runtime_absolute_declaration_uses_registered_read_boundary(output_case):
    case = output_case
    output = case.data / 'reports/result.md'
    output.parent.mkdir()
    output.write_text('declared runtime result')
    case.write([str(output)])
    manifest = admitted_manifest(case)
    status, preview = case.preview(manifest)
    assert status == 200 and preview['text'] == 'declared runtime result'


def test_missing_workspace_does_not_guess_relative_runtime_paths(output_case):
    case = output_case
    task_sources.unregister_source(case.source['source_id'])
    case.source = task_sources.register_source(task_sources.source('no workspace', str(case.data)))
    case.server.task_source = case.source
    (case.data / 'result.md').write_text('runtime relative target must not be guessed')
    manifest = admitted_manifest(case)
    row = manifest['outputs'][0]
    assert row['availability'] == 'unresolved' and row['previewable'] is False
    status, value = case.preview(manifest)
    assert status == 503 and 'text' not in value


@pytest.mark.parametrize('outputs,tracked', [(None, False), ('result.md', False), ([], True)])
def test_untracked_and_known_empty_declarations_stay_distinct(output_case, outputs, tracked):
    case = output_case
    case.row['outputs'] = outputs
    case.write()
    manifest = admitted_manifest(case)
    assert manifest['output_tracking'] is tracked
    assert manifest['outputs'] == [] and manifest['returned_count'] == 0


def test_manifest_preserves_first_sixteen_and_discloses_omissions(output_case):
    case = output_case
    names = [f'result-{index:02}.txt' for index in range(20)]
    for name in names:
        (case.workspace / name).write_text(name)
    case.write(names)
    manifest = admitted_manifest(case)
    assert manifest['returned_count'] == 16 and manifest['omitted_count'] == 4
    assert [row['path'] for row in manifest['outputs']] == names[:16]
    status, preview = case.preview(manifest, manifest['outputs'][-1])
    assert status == 200 and preview['text'] == names[15]


def test_post_capture_file_mutation_is_not_delivered(output_case, monkeypatch):
    from pbatch import task_outputs
    case = output_case
    manifest = admitted_manifest(case)
    original = task_outputs.capture_files

    def mutate(*args, **kwargs):
        result = original(*args, **kwargs)
        case.body.write_text('changed after child capture')
        return result

    monkeypatch.setattr(task_outputs, 'capture_files', mutate)
    with pytest.raises(task_outputs.OutputError) as error:
        task_outputs.preview(case.task['task_id'], case.source['source_id'],
            manifest['outputs'][0]['ref'], manifest['revision'], preferred_source=case.source)
    assert error.value.code == 'output_changed' and error.value.status == 409


@pytest.mark.parametrize('action', ['sleep', 'overflow'])
def test_owned_capture_child_has_fixed_deadline_and_output_budget(output_case, tmp_path, monkeypatch, action):
    import time
    from pbatch import task_output_capture
    case = output_case
    manifest = admitted_manifest(case)
    script = tmp_path / 'owned-capture.py'
    script.write_text('import time\ntime.sleep(30)\n' if action == 'sleep'
                      else 'import sys\nsys.stdout.write("x" * 600000)\n')
    monkeypatch.setattr(task_output_capture, '_capture_script', lambda: script)
    start = time.monotonic()
    status, value = case.preview(manifest)
    elapsed = time.monotonic() - start
    assert status == (504 if action == 'sleep' else 503), value
    assert elapsed < 7.5 and 'text' not in value


def test_changed_ledger_during_capture_never_publishes_old_body(output_case, monkeypatch):
    from pbatch import task_outputs
    case = output_case
    manifest = admitted_manifest(case)
    original = task_outputs.capture_files

    def mutate(*args, **kwargs):
        result = original(*args, **kwargs)
        case.write(['not-the-original-result.md'])
        return result

    monkeypatch.setattr(task_outputs, 'capture_files', mutate)
    with pytest.raises(task_outputs.OutputError) as error:
        task_outputs.preview(case.task['task_id'], case.source['source_id'],
            manifest['outputs'][0]['ref'], manifest['revision'], preferred_source=case.source)
    assert error.value.code == 'output_changed' and error.value.status == 409


def test_selected_file_is_pinned_at_open_fd_during_directory_aba(output_case, monkeypatch):
    from pbatch import task_outputs
    case = output_case
    folder, replacement = case.workspace / 'results', case.workspace / 'replacement'
    folder.mkdir()
    replacement.mkdir()
    (folder / 'result.md').write_bytes(b'A' * 32)
    (replacement / 'result.md').write_bytes(b'B' * 32)
    case.write(['results/result.md'])
    manifest = admitted_manifest(case)
    original = task_outputs.capture_files

    def signature():
        value = (folder / 'result.md').stat()
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
                value.st_ctime_ns, value.st_nlink, value.st_mode)

    selected = signature()

    def swap(*args, **kwargs):
        saved = case.workspace / 'saved-original'
        folder.rename(saved)
        replacement.rename(folder)
        try:
            result = original(*args, **kwargs)
        finally:
            folder.rename(replacement)
            saved.rename(folder)
        assert signature() == selected
        return result

    monkeypatch.setattr(task_outputs, 'capture_files', swap)
    with pytest.raises(task_outputs.OutputError) as error:
        task_outputs.preview(case.task['task_id'], case.source['source_id'],
            manifest['outputs'][0]['ref'], manifest['revision'], preferred_source=case.source)
    assert error.value.status == 409 and error.value.code == 'output_changed'
