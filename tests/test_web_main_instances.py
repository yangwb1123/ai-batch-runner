"""Local instance browsing uses recorded metadata without process-control authority."""
import http.client
import json
from pathlib import Path
import urllib.error
from urllib.parse import urlsplit

import pytest

from test_task_center_http import request, server


def test_instance_endpoint_exposes_admitted_sources_without_control(server):
    with request(server, '/api/instances') as response:
        value = json.loads(response.read())
        assert response.headers['Cache-Control'] == 'no-store'
    assert value['schema_version'] == 1 and value['window_only'] is True
    assert value['complete_inventory'] is False and value['grants_execution'] is False
    assert value['workspaces'][0]['name'] == 'custom'
    assert value['workspaces'][0]['observation'] is None
    assert len(value['workspaces']) <= 64 and len(value['processes']) <= 64
    assert all(row['controllable'] is False for row in value['processes'])


@pytest.mark.parametrize('suffix', ['?', '?source=custom', '?token=private-token',
                                    '?file=/etc/passwd', '#fragment'])
def test_instance_endpoint_rejects_client_scope_or_token_urls(server, suffix):
    url = urlsplit(server[0])
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=3)
    try:
        connection.request('GET', '/api/instances' + suffix,
                           headers={'Authorization': 'Bearer private-token'})
        assert connection.getresponse().status == 400
    finally:
        connection.close()


@pytest.mark.parametrize('token', ['', 'wrong'])
def test_instance_endpoint_requires_current_bearer(server, token):
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, '/api/instances', token=token)
    assert error.value.code == 401


def test_instance_endpoint_does_not_add_global_authority(server):
    server[1].global_tasks = False
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, '/api/instances')
    assert error.value.code == 404


def test_instance_endpoint_rejects_duplicate_authorization(server):
    url = urlsplit(server[0])
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=3)
    try:
        connection.putrequest('GET', '/api/instances')
        for _ in range(2):
            connection.putheader('Authorization', 'Bearer private-token')
        connection.endheaders()
        assert connection.getresponse().status == 401
    finally:
        connection.close()


def test_instance_projection_joins_only_declared_or_default_workspace_metadata(tmp_path, monkeypatch):
    from pbatch import task_center_instances as instances, task_sources
    from pbatch.user_dirs import project_runtime_dir
    monkeypatch.setenv('PBATCH_RUNTIME_HOME', str(tmp_path / 'runtime'))
    workspace = tmp_path / 'project'
    workspace.mkdir()
    default = task_sources.source('default', str(project_runtime_dir(str(workspace))))
    declared = task_sources.source('declared', str(tmp_path / 'custom'), str(workspace))
    foreign = task_sources.source('same basename', str(tmp_path / default['data_dir'].split('/')[-1]))
    sources = [default, declared, foreign]
    observation = {'workspace': Path(default['data_dir']).name, 'liveness': 'not_verified'}
    calls = []
    monkeypatch.setattr(instances, 'discover_sources', lambda **kw: (calls.append(kw) or sources, []))
    monkeypatch.setattr(instances, 'instance_rows', lambda: {'workspaces': [observation],
        'coverage': {'available': True}, 'unavailable': None})
    monkeypatch.setattr(instances, 'activity_snapshot', lambda: {'processes': [
        {'pid': 123, 'workspace': str(workspace), 'controllable': False},
        {'pid': 456, 'workspace': '/unregistered-project', 'controllable': False}],
        'coverage': [], 'diagnostics': []})
    value = instances.snapshot(preferred_source=declared)
    assert calls == [{'preferred_source': declared}]
    assert value['workspaces'][0]['observation'] == observation
    assert value['workspaces'][2]['observation'] is None
    assert value['processes'][0]['source_ids'] == [default['source_id'], declared['source_id']]
    assert value['processes'][1]['source_ids'] == []
    assert all(row['controllable'] is False for row in value['processes'])
    assert not (tmp_path / 'runtime').exists(), 'reading must not create runtime state'


def test_instance_http_evidence_failure_is_not_empty_success(server, monkeypatch):
    from pbatch import task_center_instances_http as transport
    def unavailable(**_kwargs):
        raise ValueError('private evidence body must not be exposed')
    monkeypatch.setattr(transport, 'snapshot', unavailable)
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, '/api/instances')
    value = json.loads(error.value.read())
    assert error.value.code == 503 and 'workspaces' not in value
    assert 'private evidence' not in str(value)


def test_instance_transport_does_not_parse_arbitrary_query_values(server, monkeypatch):
    from pbatch import ops_serve
    def unexpected(_query):
        pytest.fail('strict instance route must reject query without generic parsing')
    monkeypatch.setattr(ops_serve, 'parse_qs', unexpected)
    with request(server, '/api/instances') as response:
        assert response.status == 200
