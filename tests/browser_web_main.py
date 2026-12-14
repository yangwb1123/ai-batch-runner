"""Real Chrome main workspace journey; owned synthetic ledgers/runtime only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket

import pytest
from playwright.sync_api import expect

from browser_task_browse import _open, _privacy, _row, chrome, task_browse_server
from browser_local_control import (
    _create, _open as _open_control, _privacy as _control_privacy, _send,
    _wait, control_server,
)


@pytest.fixture
def main_server(task_browse_server):
    fixture = task_browse_server
    extra = _row(301, 'unclassified recorded task')
    extra['status'] = 'future-unrecognized-state'
    cancelled = _row(302, 'explicit cancelled history record')
    cancelled['status'] = 'cancelled'
    with fixture[2].open('a') as handle:
        handle.write(json.dumps(extra) + '\n' + json.dumps(cancelled) + '\n')
    root = Path(os.environ['PBATCH_RUNTIME_HOME']) / 'runs'
    root.mkdir(mode=0o700, parents=True)
    (root / f'{os.getpid()}.json').write_text(json.dumps({
        'pid': os.getpid(), 'host': socket.gethostname(), 'repo': fixture[1].cwd,
        'status': 'running', 'mode': 'synthetic-main', 'session': 'owned-fixture',
        'argv': 'synthetic-private-argv-must-not-appear',
    }))
    return fixture


def _evidence(page, name):
    directory = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if directory:
        Path(directory).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(directory) / name), full_page=False)


def repeated_registry(route):
    response = route.fetch()
    value = response.json()
    owned = next(row for row in value['processes'] if row['session'] == 'owned-fixture')
    value['processes'].append(dict(owned, session='same-pid-second-registration'))
    route.fulfill(response=response, json=value)


@pytest.mark.parametrize('width', [1440, 390])
def test_instance_project_current_history_unknown_and_task_detail(chrome, main_server, width):
    context, page, errors = _open(chrome, main_server, width)
    posts = []
    page.on('request', lambda request: posts.append(request.url) if request.method == 'POST' else None)
    try:
        page.evaluate('stopPolling()')
        page.route('**/api/instances', repeated_registry)
        page.locator('#instances-open').click()
        expect(page.locator('#instance-workspaces article')).to_have_count(2)
        expect(page.locator('#instance-processes')).to_contain_text('owned-fixture')
        expect(page.locator('#instance-processes')).to_contain_text('same-pid-second-registration')
        assert 'synthetic-private-argv' not in page.locator('#workspace-instances').inner_text()
        expect(page.locator('#instance-processes')).to_contain_text('仅观察')
        _evidence(page, f'web-main-instances-{width}.png')
        card = page.locator('#instance-workspaces article').filter(has_text='current project')
        card.locator('.instance-history').click()
        expect(page.locator('#source')).to_have_value(main_server[3]['source_id'])
        expect(page.locator('#task-browser-position')).to_contain_text('/ 匹配 201')
        expect(page.locator('#task-browser-history')).to_have_attribute('aria-pressed', 'true')
        expect(page.locator('#tasks')).to_contain_text('cancelled')
        expect(page.locator('#tasks')).to_contain_text('failed')
        expect(page.locator('#tasks')).to_contain_text('succeeded')
        page.locator('#tasks tr button').first.evaluate('element => element.click()')
        expect(page.locator('#task-summary')).to_contain_text('explicit cancelled history record')
        expect(page.locator('#task-summary')).to_contain_text('cancelled')
        _evidence(page, f'web-main-history-detail-{width}.png')
        page.locator('#task-browser-next').click()
        expect(page.locator('#task-browser-position')).to_contain_text('51–100 / 匹配 201')
        page.locator('#task-browser-current').click()
        expect(page.locator('#task-browser-position')).to_contain_text('1–50 / 匹配 100')
        assert all('running' in row.inner_text() for row in page.locator('#tasks tr').all())
        assert page.locator('#workspace-control-box').evaluate('element => element.open')
        assert page.locator('#wc-sessions-overview').evaluate('element => element.open')
        page.locator('#task-browser-unknown').click()
        expect(page.locator('#tasks tr')).to_have_count(1)
        expect(page.locator('#task-browser-position')).to_contain_text('/ 匹配 1')
        page.locator('#tasks button').first.evaluate('element => element.click()')
        expect(page.locator('#task-summary')).to_contain_text('unclassified recorded task')
        expect(page.locator('#task-summary')).to_contain_text('future-unrecognized-state')
        page.locator('#task-browser-all').click()
        expect(page.locator('#task-browser-position')).to_contain_text('/ 匹配 302')
        assert posts == []
        _privacy(page, errors)
        _evidence(page, f'web-main-{width}.png')
    finally:
        context.close()


def test_instances_old_response_and_changed_credentials_cannot_publish(chrome, main_server):
    context, page, errors = _open(chrome, main_server, 1440)
    held = []
    try:
        page.evaluate('stopPolling()')
        page.route('**/api/instances', lambda route: held.append(route))
        page.locator('#instances-open').click()
        expect(page.locator('#instances-status')).to_contain_text('正在读取')
        assert len(held) == 1
        page.evaluate("viewHook('credential',{})")
        held[0].fulfill(status=200, json={'schema_version': 1, 'window_only': True,
            'workspaces': [{'source_id': main_server[3]['source_id'], 'name': 'STALE-INSTANCE',
                            'workspace': '', 'data_dir': '', 'observation': None}],
            'processes': [], 'coverage': {}, 'diagnostics': [],
            'complete_inventory': False, 'grants_execution': False})
        page.wait_for_timeout(80)
        expect(page.locator('#instance-workspaces article')).to_have_count(0)
        assert 'STALE-INSTANCE' not in page.locator('#workspace-instances').inner_text()
        assert errors == []
    finally:
        context.close()


def test_lifecycle_echo_mismatch_refuses_a_history_page(chrome, main_server):
    context, page, errors = _open(chrome, main_server, 1440)
    try:
        page.evaluate('stopPolling()')
        def mismatch(route):
            response = route.fetch()
            value = response.json()
            value['browse']['lifecycle'] = 'all'
            route.fulfill(response=response, json=value)
        page.route('**/api/task-browser?**', mismatch)
        page.locator('#task-browser-history').click()
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#error')).to_contain_text('生命周期')
        assert errors == []
    finally:
        context.close()


def test_primary_manage_entry_create_send_cancel_close(chrome, control_server):
    context, page, errors, network = _open_control(chrome, control_server)
    runtimes = control_server[3]
    try:
        page.locator('#workspace-control-box').evaluate('element => element.open = false')
        page.locator('#manage-current-project').click()
        assert page.locator('#workspace-control-box').evaluate('element => element.open')
        assert page.locator('#wc-sessions-overview').evaluate('element => element.open')
        _create(page, runtimes)
        _send(page, runtimes)
        page.locator('#wc-confirm-cancel').check()
        page.locator('#wc-cancel').click()
        _wait(lambda: bool(runtimes[0].interruptions))
        runtimes[0].emit('turn.interrupted', {'reason': 'synthetic main journey'})
        expect(page.locator('#wc-confirm-close')).to_be_enabled(timeout=10000)
        page.locator('#wc-confirm-close').check()
        page.locator('#wc-close').click()
        expect(page.locator('#wc-current')).to_contain_text('已关闭', timeout=10000)
        assert runtimes[0].close_calls == 1
        _control_privacy(page, errors, network)
    finally:
        context.close()


def test_instances_auth_failure_clears_instance_and_task_data(chrome, main_server):
    context, page, errors = _open(chrome, main_server, 1440)
    try:
        page.evaluate('stopPolling()')
        page.locator('#instances-open').click()
        expect(page.locator('#instance-workspaces article')).to_have_count(2)
        main_server[1].token = 'changed-synthetic-instance-token'
        page.locator('#instances-refresh').click()
        expect(page.locator('#connection')).to_contain_text('认证失败')
        expect(page.locator('#instance-workspaces article')).to_have_count(0)
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#token-form')).to_be_visible()
        assert errors == []
    finally:
        context.close()


def test_instance_read_failure_clears_old_rows_without_empty_success(chrome, main_server):
    context, page, errors = _open(chrome, main_server, 1440)
    try:
        page.evaluate('stopPolling()')
        page.locator('#instances-open').click()
        expect(page.locator('#instance-workspaces article')).to_have_count(2)
        page.route('**/api/instances', lambda route: route.fulfill(status=503, json={'error': 'unavailable'}))
        page.locator('#instances-refresh').click()
        expect(page.locator('#instances-status')).to_contain_text('实例读取不可用')
        expect(page.locator('#instance-workspaces article')).to_have_count(0)
        expect(page.locator('#instance-processes article')).to_have_count(0)
        expect(page.locator('#instances-status')).not_to_contain_text('已读取')
        expect(page.locator('#tasks tr')).to_have_count(50)
        assert errors == []
    finally:
        context.close()
