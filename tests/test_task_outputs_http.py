"""Strict actual HTTP transport admission for explicitly selected task outputs."""
import http.client
import json
import re
from urllib.parse import urlencode, urlsplit

import pytest

from test_task_outputs import TOKEN, admitted_manifest, get_json, output_case, response


@pytest.mark.parametrize('query', [
    '', 'source=', 'source=unknown', 'source=a&source=b', 'file=/etc/passwd',
    'path=result.md', 'source=src-bad', 'token=secret', 'source=%FF', 'source=%ZZ',
    'source=%00', 'source', 'revision=om-' + 'a' * 64,
])
def test_manifest_rejects_invalid_or_path_bearing_queries(output_case, query):
    route = output_case.path + ('?' + query if query else '')
    status, value = get_json(output_case, route)
    assert status == 400, value
    assert 'outputs' not in value and set(value) == {'error', 'code'}


@pytest.mark.parametrize('token', ['', 'wrong'])
def test_current_bearer_is_required(output_case, token):
    route = output_case.path + '?' + urlencode({'source': output_case.source['source_id']})
    status, value = get_json(output_case, route, token=token)
    assert status == 401 and 'outputs' not in value


def test_global_scope_cannot_be_enabled_by_client(output_case):
    output_case.handler.global_tasks = False
    status, value = output_case.manifest()
    assert status == 404 and 'outputs' not in value


def test_duplicate_authorization_header_is_not_accepted(output_case):
    parsed = urlsplit(output_case.base)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.putrequest('GET', output_case.path + '?' + urlencode({'source': output_case.source['source_id']}))
        connection.putheader('Authorization', 'Bearer ' + TOKEN)
        connection.putheader('Authorization', 'Bearer ' + TOKEN)
        connection.endheaders()
        reply = connection.getresponse()
        assert reply.status == 401 and 'outputs' not in json.loads(reply.read())
    finally:
        connection.close()


@pytest.mark.parametrize('suffix', ['', 'revision=', 'revision=om-bad',
    'revision=om-' + 'a' * 64 + '&revision=om-' + 'b' * 64, 'file=/etc/passwd', 'token=secret'])
def test_preview_needs_exact_revision_without_coercion(output_case, suffix):
    manifest = admitted_manifest(output_case)
    route = output_case.path + '/' + manifest['outputs'][0]['ref'] + '?' + urlencode({'source': output_case.source['source_id']})
    if suffix:
        route += '&' + suffix
    status, value = get_json(output_case, route)
    assert status == 400, value
    assert 'text' not in value


def test_manifest_and_preview_shapes_are_closed_and_bounded(output_case):
    manifest = admitted_manifest(output_case)
    assert set(manifest) == {'schema', 'source_id', 'task_id', 'revision', 'window_only',
        'output_tracking', 'returned_count', 'omitted_count', 'outputs', 'limits', 'grants_execution'}
    assert re.fullmatch('om-[a-f0-9]{64}', manifest['revision'])
    assert manifest['limits'] == {'files': 16, 'file_bytes': 65536, 'timeout_seconds': 5, 'wire_bytes': 524288}
    row = manifest['outputs'][0]
    assert set(row) == {'ref', 'path', 'availability', 'bytes', 'previewable', 'validation'}
    assert re.fullmatch('out-[a-f0-9]{32}', row['ref'])
    status, preview = output_case.preview(manifest)
    assert status == 200
    assert set(preview) == {'schema', 'source_id', 'task_id', 'ref', 'revision', 'path',
        'observed_at', 'text', 'sha256', 'bytes', 'content_kind', 'truncated', 'validation', 'grants_execution'}


def test_output_manifest_read_cannot_create_agent_sessions(output_case):
    manifest = admitted_manifest(output_case)
    status, raw, _ = response(output_case, output_case.path, method='POST')
    assert status in {403, 404, 405}
    assert manifest['grants_execution'] is False and 'session_id' not in json.loads(raw)


def test_source_task_and_output_reference_cannot_be_substituted(output_case):
    manifest = admitted_manifest(output_case)
    valid_source = output_case.source['source_id']
    for task, ref, source in [
        ('tc-' + '0' * 32, manifest['outputs'][0]['ref'], valid_source),
        (output_case.task['task_id'], 'out-' + '0' * 32, valid_source),
        (output_case.task['task_id'], manifest['outputs'][0]['ref'], 'src-' + '0' * 24),
    ]:
        route = '/api/task-outputs/' + task + '/' + ref + '?' + urlencode({
            'source': source, 'revision': manifest['revision']})
        status, value = get_json(output_case, route)
        assert status == 404 and 'text' not in value


def test_client_fragment_or_extra_route_segments_are_not_read(output_case):
    parsed = urlsplit(output_case.base)
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=5)
    try:
        connection.request('GET', output_case.path + '?source=' + output_case.source['source_id'] + '#ignored',
                           headers={'Authorization': 'Bearer ' + TOKEN})
        reply = connection.getresponse()
        assert reply.status == 400 and 'outputs' not in json.loads(reply.read())
    finally:
        connection.close()


def test_corrupt_worker_utf8_is_not_repaired_into_success(output_case, tmp_path, monkeypatch):
    from pbatch import task_output_capture
    manifest = admitted_manifest(output_case)
    raw = json.dumps({'status': 200, 'body': manifest}, ensure_ascii=True,
                     separators=(',', ':')).encode('ascii')
    assert raw.count(b'result.md') == 1
    raw = raw.replace(b'result.md', b'result-\xff.md')
    script = tmp_path / 'owned-invalid-wire.py'
    script.write_text('import sys\nsys.stdout.buffer.write(' + repr(raw) + ')\n')
    monkeypatch.setattr(task_output_capture, '_capture_script', lambda: script)
    status, value = output_case.manifest()
    assert status == 503 and set(value) == {'error', 'code'}
    assert value['code'] == 'output_unavailable'


def test_four_owned_workers_are_bounded_and_fifth_is_not_queued(output_case, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import time
    from pbatch import task_output_capture
    manifest = admitted_manifest(output_case)
    markers = tmp_path / 'owned-worker-starts'
    markers.mkdir()
    script = tmp_path / 'owned-held-worker.py'
    script.write_text('import os,time\nfrom pathlib import Path\n'
        + '(Path(' + repr(str(markers)) + ')/str(os.getpid())).write_text("owned")\n'
        + 'time.sleep(30)\n')
    monkeypatch.setattr(task_output_capture, '_capture_script', lambda: script)
    with ThreadPoolExecutor(max_workers=4) as pool:
        held = [pool.submit(output_case.preview, manifest) for _ in range(4)]
        deadline = time.monotonic() + 3
        while len(list(markers.iterdir())) < 4 and time.monotonic() < deadline:
            time.sleep(.01)
        assert len(list(markers.iterdir())) == 4
        before = time.monotonic()
        status, value = output_case.preview(manifest)
        assert status == 429 and value['code'] == 'output_capacity'
        assert time.monotonic() - before < 1
        assert all(future.result(timeout=8)[0] == 504 for future in held)


@pytest.mark.parametrize('change,status', [
    ('token', 401), ('global', 404), ('source_replace', 409), ('source_inplace', 409),
])
def test_closing_authorization_is_rechecked_after_owned_body_capture(
        output_case, tmp_path, monkeypatch, change, status):
    from concurrent.futures import ThreadPoolExecutor
    import time
    from pbatch import task_output_capture
    from test_task_outputs import BODY
    case = output_case
    manifest = admitted_manifest(case)
    ready, release = tmp_path / 'captured-ready', tmp_path / 'release-worker'
    script = tmp_path / 'owned-held-after-capture.py'
    script.write_text('import builtins,json,time\nfrom pathlib import Path\n'
        'from pbatch.task_output_capture import main\noriginal=builtins.print\n'
        'def held(encoded,*args,**kwargs):\n'
        ' value=json.loads(encoded)\n'
        ' assert value["status"]==200 and value["body"]["text"]==' + repr(BODY) + '\n'
        ' Path(' + repr(str(ready)) + ').write_text("captured")\n'
        ' deadline=time.monotonic()+3.5\n'
        ' while not Path(' + repr(str(release)) + ').exists() and time.monotonic()<deadline: time.sleep(.01)\n'
        ' assert Path(' + repr(str(release)) + ').exists()\n'
        ' original(encoded,*args,**kwargs)\n'
        'builtins.print=held\nraise SystemExit(main())\n')
    monkeypatch.setattr(task_output_capture, '_capture_script', lambda: script)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(case.preview, manifest)
        deadline = time.monotonic() + 3
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert ready.read_text() == 'captured'
        if change == 'token':
            case.handler.token = 'rotated-synthetic-task-output-access'
        elif change == 'global':
            case.handler.global_tasks = False
        elif change == 'source_replace':
            case.server.task_source = dict(case.source, name='changed live source context')
        else:
            case.server.task_source['name'] = 'in-place changed live source context'
        release.write_text('return current worker result')
        actual, value = pending.result(timeout=8)
    assert actual == status, value
    assert 'text' not in value and BODY not in json.dumps(value, ensure_ascii=False)
