"""Actual Chrome local durable history; synthetic fixtures, no external provider."""
import json
import os
from pathlib import Path
import re
import time
from types import SimpleNamespace

import pytest
from playwright.sync_api import expect

from browser_local_control import (_lost_send, _open as control_open, _privacy,
                                   chrome, control_server)
from browser_local_web import existing_web, TOKEN
from test_local_task_history import LITERAL, identity, record, store_for
from test_local_task_history_http import start_server, stop_server


@pytest.fixture(autouse=True)
def history_browser_scope(monkeypatch):
    monkeypatch.setenv('PBATCH_MEMORY_TENANT', 'synthetic-tenant')
    monkeypatch.setenv('PBATCH_MEMORY_SENSITIVITY', 'internal')


@pytest.fixture
def history_page(tmp_path, monkeypatch):
    for key, suffix in [('PBATCH_RUNTIME_HOME', 'runtime'), ('XDG_CONFIG_HOME', 'config'),
                        ('XDG_CACHE_HOME', 'cache'), ('XDG_DATA_HOME', 'data')]:
        monkeypatch.setenv(key, str(tmp_path / suffix))
    monkeypatch.delenv('PBATCH_DATA_DIR', raising=False)
    workspace = tmp_path / 'workspace'; workspace.mkdir()
    first = start_server(workspace)
    for number, state in [(1, 'completed'), (2, 'failed'), (3, 'queued')]:
        record(first.service.store, number, state)
    old_context = first.service.context
    stop_server(first)
    case = start_server(workspace)
    assert case.service.context != old_context and case.server.workspace_control is None
    try:
        yield case
    finally:
        stop_server(case)


@pytest.fixture
def history_control(control_server):
    module = __import__('pbatch.workspace_history', fromlist=['WorkspaceHistory'])
    source, server = control_server[5], control_server[1]
    store = store_for(control_server[2].manager.cwd, source['source_id'])
    for number, state in [(1, 'completed'), (2, 'failed'), (3, 'queued')]: record(store, number, state)
    service = module.WorkspaceHistory(store)
    server.workspace_history = service
    session = control_server[2].execute('wc-' + '8' * 32, 'create', '', {'name': 'preserved control session'})
    try:
        yield SimpleNamespace(fixture=control_server, service=service,
                              session_id=session['result']['session_id'])
    finally:
        service.close(); server.workspace_history = None


def history_requests(network, *, bodies=False):
    return [row for row in network if (re.fullmatch(
        r'/api/workspace-history/sessions/mb-[A-Za-z0-9_-]{8,80}/tasks/job-[a-f0-9]{32}', row['path'])
        if bodies else row['path'].startswith('/api/workspace-history/'))]


def open_history(chrome, case, width=1440, no_crypto=False):
    context = chrome.new_context(viewport={'width': width, 'height': 1000 if width > 600 else 844})
    if no_crypto:
        context.add_init_script("Object.defineProperty(window,'crypto',{configurable:true,value:undefined})")
    page = context.new_page(); errors, network = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: network.append({'method': request.method,
        'path': __import__('urllib.parse', fromlist=['urlparse']).urlparse(request.url).path}))
    page.goto(case.base + '/', wait_until='domcontentloaded')
    page.locator('#token-input').fill('synthetic-history-token')
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#local-task-history')).to_have_count(1)
    page.locator('#local-task-history-refresh').click()
    expect(page.locator('.local-task-history-card')).to_have_count(3)
    page.evaluate('stopPolling()')
    return context, page, errors, network


def open_control_history(chrome, case):
    context, page, errors, network = control_open(chrome, case.fixture)
    reads = []
    page.on('request', lambda request: reads.append({'method': request.method,
        'path': __import__('urllib.parse', fromlist=['urlparse']).urlparse(request.url).path}))
    page.locator('#wc-session').select_option(case.session_id)
    page.locator('#local-task-history-refresh').click()
    expect(page.locator('.local-task-history-card')).to_have_count(3)
    page.evaluate('stopPolling()')
    return context, page, errors, network, reads


def card(page, number=1):
    sid, jid = identity(number)
    return page.locator(f'.local-task-history-card[data-session-id="{sid}"][data-job-id="{jid}"]')


def read_result(page, number=1):
    card(page, number).locator('.local-task-history-result').click()
    expect(page.locator('#local-task-history-observation')).to_be_visible()
    if number != 3:
        expect(page.locator('#local-task-history-text')).to_have_text('EXACT-REPLY ' + str(number) + ' ' + LITERAL)


def wait_for_route(page, held):
    until = time.monotonic() + 5
    while not held and time.monotonic() < until:
        page.wait_for_timeout(10)
    assert held, 'synthetic browser route did not arrive within five seconds'


def history_privacy(page, errors, network):
    assert not errors and page.evaluate('window.historyExecuted') is None
    assert page.evaluate('localStorage.length === 0 && sessionStorage.length === 0')
    assert not any(row['method'] != 'GET' for row in history_requests(network))
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_readonly_main_page_exposes_persistent_service_history(chrome, existing_web):
    context = chrome.new_context(viewport={'width': 1440, 'height': 1000})
    page = context.new_page()
    try:
        page.goto(existing_web[0], wait_until='domcontentloaded')
        page.locator('#token-input').fill(TOKEN)
        page.locator('#token-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#local-task-history')).to_have_count(1)
    finally:
        context.close()


@pytest.mark.parametrize('width', [1440, 390])
def test_restarted_readonly_history_filters_and_explicit_literal_result(chrome, history_page, width):
    context, page, errors, network = open_history(chrome, history_page, width)
    try:
        assert history_requests(network, bodies=True) == []
        page.locator('#local-task-history-filter').select_option('history')
        expect(page.locator('.local-task-history-card')).to_have_count(2)
        page.locator('#local-task-history-filter').select_option('unknown')
        expect(page.locator('.local-task-history-card')).to_have_count(1)
        page.locator('#local-task-history-filter').select_option('all')
        page.locator('#local-task-history-search').fill(identity(1)[1])
        expect(page.locator('.local-task-history-card')).to_have_count(1)
        assert history_requests(network, bodies=True) == []
        read_result(page)
        assert len(history_requests(network, bodies=True)) == 1
        assert page.locator('#local-task-history .owned-task-session').count() == 0
        assert page.locator('#local-task-history').get_by_role('button', name='发送', exact=True).count() == 0
        folder = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(folder) / f'local-task-history-{width}.png'), full_page=True)
        history_privacy(page, errors, network)
    finally:
        context.close()


@pytest.mark.parametrize('failure', [401, 403, 503])
def test_read_failure_clears_private_projection_and_never_prefetches(chrome, history_page, failure):
    context, page, errors, network = open_history(chrome, history_page)
    try:
        read_result(page)
        page.route('**/api/workspace-history/tasks', lambda route: route.fulfill(status=failure,
            content_type='application/json', body=json.dumps({'error': {'code': 'history_unavailable', 'message': 'fixture refusal'}})))
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        expect(page.locator('#local-task-history-observation')).to_be_hidden()
        assert len(history_requests(network, bodies=True)) == 1
        history_privacy(page, errors, network)
    finally:
        context.close()


@pytest.mark.parametrize('change', ['credential', 'context', 'hidden', 'pagehide'])
def test_private_result_is_cleared_when_scope_changes(chrome, history_page, change):
    context, page, errors, network = open_history(chrome, history_page)
    try:
        read_result(page)
        if change == 'credential':
            page.locator('#token-form').evaluate('form => form.hidden = false')
            page.locator('#token-input').fill('another-history-credential')
            page.locator('#token-form').evaluate('form => form.requestSubmit()')
        elif change == 'context':
            history_page.service.context = 'e' * 64
            page.locator('#local-task-history-refresh').click()
        elif change == 'hidden':
            page.evaluate("""() => {
              Object.defineProperty(document,'hidden',{configurable:true,value:true});
              Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
              document.dispatchEvent(new Event('visibilitychange'));
            }""")
        else:
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        expect(page.locator('#local-task-history-text')).to_have_text('')
        expect(page.locator('#local-task-history-observation')).to_be_hidden()
        assert len(history_requests(network, bodies=True)) == 1
        history_privacy(page, errors, network)
    finally:
        context.close()


def test_history_refresh_never_fetches_or_rewrites_observed_body(chrome, history_page):
    context, page, errors, network = open_history(chrome, history_page)
    try:
        read_result(page)
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('.local-task-history-card')).to_have_count(3)
        assert len(history_requests(network, bodies=True)) == 1
        page.locator('#local-task-history-clear').click()
        expect(page.locator('#local-task-history-text')).to_have_text('')
        history_privacy(page, errors, network)
    finally:
        context.close()


def test_history_reads_preserve_draft_preview_and_selected_control_session(chrome, history_control):
    case = history_control
    context, page, errors, network, reads = open_control_history(chrome, case)
    try:
        page.locator('#wc-prompt').fill('keep unrelated draft')
        page.locator('#wc-draft-files > summary').click()
        page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt', 'mimeType': 'text/plain',
                                                     'buffer': b'keep unrelated preview'})
        expect(page.locator('#wc-draft-preview')).to_have_value('keep unrelated preview')
        read_result(page)
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('#wc-session')).to_have_value(case.session_id)
        expect(page.locator('#wc-prompt')).to_have_value('keep unrelated draft')
        expect(page.locator('#wc-draft-preview')).to_have_value('keep unrelated preview')
        assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _privacy(page, errors, network); history_privacy(page, errors, reads)
    finally:
        context.close()


def retain_pending(page):
    overlay = _lost_send(page)
    page.locator('#wc-prompt').fill('original unresolved task history instruction')
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#wc-retry')).to_be_enabled()
    return overlay, page.locator('#wc-retained-body').text_content()


def check_pending(page, case, overlay, retained):
    expect(page.locator('#wc-session')).to_have_value(case.session_id)
    expect(page.locator('#wc-retained-body')).to_have_text(retained)
    expect(page.locator('#wc-send')).to_be_disabled()
    assert len(overlay['posts']) == 1


def test_history_401_is_namespace_only_and_preserves_pending_request(chrome, history_control):
    case = history_control
    context, page, errors, network, reads = open_control_history(chrome, case)
    try:
        overlay, retained = retain_pending(page)
        read_result(page)
        page.route('**/api/workspace-history/tasks', lambda route: route.fulfill(status=401,
            content_type='application/json', body='{"error":{"code":"authorization_required","message":"fixture"}}'))
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        count = len(history_requests(reads))
        page.locator('#local-task-history-refresh').evaluate("node => node.dispatchEvent(new Event('click'))")
        page.wait_for_timeout(100)
        assert len(history_requests(reads)) == count
        check_pending(page, case, overlay, retained)
        _privacy(page, errors, network); history_privacy(page, errors, reads)
    finally:
        context.close()


def test_late_history_result_checks_closing_context_without_clearing_pending(chrome, history_control):
    case = history_control
    context, page, errors, network, reads = open_control_history(chrome, case)
    held = []
    try:
        overlay, retained = retain_pending(page)
        sid, jid = identity(1)
        page.route('**/api/workspace-history/sessions/' + sid + '/tasks/' + jid, lambda route: held.append(route))
        card(page).locator('.local-task-history-result').click()
        wait_for_route(page, held)
        response = held[0].fetch()
        case.service.context = 'e' * 64
        held.pop().fulfill(response=response)
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        check_pending(page, case, overlay, retained)
        _privacy(page, errors, network); history_privacy(page, errors, reads)
    finally:
        context.close()


def test_source_change_discards_history_without_reading_another_source(chrome, history_control):
    case = history_control
    context, page, errors, network, reads = open_control_history(chrome, case)
    try:
        read_result(page)
        page.locator('#source').select_option(case.fixture[6]['source_id'])
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        assert len(history_requests(reads, bodies=True)) == 1
        assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _privacy(page, errors, network); history_privacy(page, errors, reads)
    finally:
        context.close()


@pytest.mark.parametrize('pending', [False, True])
def test_new_context_clears_old_catalog_before_new_tasks_return(chrome, history_control, pending):
    case = history_control
    context, page, errors, network, reads = open_control_history(chrome, case)
    held = []
    try:
        page.locator('#wc-prompt').fill('keep draft while history context changes')
        overlay, retained = retain_pending(page) if pending else (None, None)
        prompt = page.locator('#wc-prompt').input_value()
        read_result(page)
        old_context = case.service.context
        old_count = page.locator('#local-task-history-count').text_content()
        page.route('**/api/workspace-history/tasks', lambda route: held.append(route))
        case.service.context = 'e' * 64
        page.locator('#local-task-history-refresh').click()
        wait_for_route(page, held)
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        assert old_context not in page.locator('#local-task-history-scope').text_content()
        assert page.locator('#local-task-history-count').text_content() != old_count
        expect(page.locator('#wc-session')).to_have_value(case.session_id)
        expect(page.locator('#wc-prompt')).to_have_value(prompt)
        if pending: check_pending(page, case, overlay, retained)
        else: assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _privacy(page, errors, network); history_privacy(page, errors, reads)
    finally:
        context.close()


@pytest.mark.parametrize('number,field,bad', [(1, 'result_available', False), (3, 'result_available', True),
    (1, 'completed_at', None), (3, 'completed_at', '2026-11-16T00:00:00Z'),
    (1, 'created_at', None), (1, 'recorded_at', None)])
def test_semantically_invalid_metadata_never_remains_admitted(chrome, history_page, number, field, bad):
    context, page, errors, network = open_history(chrome, history_page)
    def invalid(route):
        response = route.fetch(); value = response.json()
        row = next(item for item in value['data']['tasks'] if item['job_id'] == identity(number)[1])
        row[field] = bad
        route.fulfill(response=response, body=json.dumps(value))
    try:
        read_result(page)
        page.route('**/api/workspace-history/tasks', invalid)
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        history_privacy(page, errors, network)
    finally:
        context.close()


def test_readonly_history_does_not_require_browser_execution_crypto(chrome, history_page):
    context, page, errors, network = open_history(chrome, history_page, no_crypto=True)
    try:
        read_result(page)
        assert len(history_requests(network, bodies=True)) == 1
        history_privacy(page, errors, network)
    finally:
        context.close()


def test_late_history_body_is_discarded_after_source_switch(chrome, history_control):
    case = history_control
    context, page, errors, network, reads = open_control_history(chrome, case)
    held = []
    try:
        sid, jid = identity(1)
        page.route('**/api/workspace-history/sessions/' + sid + '/tasks/' + jid, lambda route: held.append(route))
        card(page).locator('.local-task-history-result').click()
        wait_for_route(page, held); response = held[0].fetch()
        page.locator('#source').select_option(case.fixture[6]['source_id'])
        held.pop().fulfill(response=response)
        expect(page.locator('.local-task-history-card')).to_have_count(0)
        expect(page.locator('#local-task-history-text')).to_have_text('')
        expect(page.locator('#local-task-history-observation')).to_be_hidden()
        assert len(history_requests(reads, bodies=True)) == 1
        assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _privacy(page, errors, network); history_privacy(page, errors, reads)
    finally:
        context.close()
