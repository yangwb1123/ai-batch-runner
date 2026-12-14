"""Real Chrome catalog lifecycle; virtual-time deadlines are not performance claims."""
import json
import time
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
from playwright.sync_api import Error, expect

from browser_local_control import TOKEN as CONTROL_TOKEN, chrome, control_server
from browser_local_task_history import (card, history_browser_scope, history_control,
    history_page, history_privacy, history_requests, read_result, wait_for_route)
from test_local_task_history import TOKEN as HISTORY_TOKEN, identity, record


@pytest.fixture
def virtual_clock():
    return False


def login(page, base, token):
    page.goto(base + '/', wait_until='domcontentloaded')
    page.locator('#token-input').fill(token)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    until = time.monotonic() + 5
    while not page.evaluate('!busy && connected && !authBlocked') and time.monotonic() < until:
        page.wait_for_timeout(10)
    assert page.evaluate('!busy && connected && !authBlocked')
    page.evaluate('stopPolling()')
    expect(page.locator('#local-task-history-refresh')).to_be_enabled()


def control_draft(view):
    page = view.page
    expect(page.locator('#wc-create')).to_be_enabled()
    page.locator('#wc-session').select_option(view.case.session_id)
    expect(page.locator('#wc-send')).to_be_enabled()
    page.locator('#wc-prompt').fill('preserved catalog main draft')
    page.locator('#wc-draft-files > summary').click()
    page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt',
        'mimeType': 'text/plain', 'buffer': b'preserved catalog file preview'})
    expect(page.locator('#wc-draft-preview')).to_have_value(view.preview)


@pytest.fixture(params=['readonly', 'control'])
def view(request, chrome, tmp_path, virtual_clock):
    from pbatch import task_sources
    mode = request.param
    case = request.getfixturevalue('history_page' if mode == 'readonly' else 'history_control')
    context = chrome.new_context(viewport={'width': 1440, 'height': 1000})
    page = context.new_page()
    if virtual_clock:
        page.clock.install(time='2026-11-18T00:00:00Z')
    errors, reads, failed, responses = [], [], [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda req: reads.append({'method': req.method, 'path': urlparse(req.url).path}))
    page.on('response', lambda res: responses.append((urlparse(res.url).path, res.status)))
    page.on('requestfailed', lambda req: failed.append((urlparse(req.url).path, req.failure)))
    if mode == 'readonly':
        folder = tmp_path / 'catalog-foreign'; folder.mkdir()
        foreign = task_sources.register_source(task_sources.source('catalog foreign', str(folder)))
        base, token = case.base, HISTORY_TOKEN
    else:
        foreign, base, token = case.fixture[6], case.fixture[0], CONTROL_TOKEN
    value = SimpleNamespace(mode=mode, case=case, context=context, page=page, reads=reads,
        failed=failed, responses=responses, foreign=foreign, preview='preserved catalog file preview')
    login(page, base, token)
    if mode == 'control':
        control_draft(value)
    if virtual_clock:
        page.clock.pause_at('2026-11-18T00:01:00Z')
    assert history_requests(reads) == []
    try:
        yield value
    finally:
        history_privacy(page, errors, reads)
        context.close()


def preserved(view):
    if view.mode == 'control':
        expect(view.page.locator('#wc-prompt')).to_have_value('preserved catalog main draft')
        expect(view.page.locator('#wc-session')).to_have_value(view.case.session_id)
        expect(view.page.locator('#wc-draft-preview')).to_have_value(view.preview)


def quiet(view, bodies=0):
    assert len(history_requests(view.reads, bodies=True)) == bodies
    assert not any(row['method'] != 'GET' for row in view.reads)
    if view.mode == 'control':
        assert all(runtime.prompts == [] for runtime in view.case.fixture[3])
    else:
        assert view.case.server.workspace_control is None


def catalog(view, count=3):
    expect(view.page.locator('.local-task-history-card')).to_have_count(count)
    for number in range(1, count + 1):
        expect(card(view.page, number)).to_have_count(1)
    expect(view.page.locator('#local-task-history-search')).to_be_enabled()
    expect(view.page.locator('#local-task-history-count')).to_contain_text(str(count) + ' / 512')


class CatalogRead:
    """Fetch actual finite metadata200, then hold only its browser delivery."""

    def __init__(self, view, phase):
        self.view, self.phase = view, phase
        self.held, self.cancelled, self.server = [], [], []
        self.contexts, self.received_contexts, self.hold_status = 0, 0, None
        view.page.on('requestfailed', self.failed)
        view.page.on('response', self.response)
        view.page.route('**/api/workspace-history/**', self.route)

    def failed(self, request):
        if self.held and request.url == self.held[0][0].request.url:
            self.cancelled.append(request.failure)

    def response(self, response):
        path = urlparse(response.url).path
        if path == '/api/workspace-history/context':
            self.received_contexts += 1
            phase = 'initial' if self.received_contexts == 1 else 'closing'
        elif path == '/api/workspace-history/tasks':
            phase = 'tasks'
        else:
            return
        self.server.append((phase, response.status))

    def route(self, route):
        path = urlparse(route.request.url).path
        if path.endswith('/context'):
            self.contexts += 1
            phase = 'initial' if self.contexts == 1 else 'closing'
        elif path == '/api/workspace-history/tasks':
            phase = 'tasks'
        else:
            route.continue_()
            return
        if phase != self.phase or self.held:
            route.continue_()
            return
        response = route.fetch()
        assert response.status == 200
        data = response.json()['data']
        assert data['source_id'] == self.view.case.service.source_id
        if phase == 'tasks':
            assert data['returned_count'] == len(data['tasks'])
        else:
            assert data['workspace'] == self.view.case.service.cwd
        self.hold_status = (phase, response.status)
        self.held.append((route, response))

    def start(self):
        self.view.page.locator('#local-task-history-refresh').click()
        wait_for_route(self.view.page, self.held)
        assert self.hold_status == (self.phase, 200)
        expect(self.view.page.locator('#local-task-history-search')).to_be_disabled()

    def release(self):
        try:
            self.held[0][0].fulfill(response=self.held[0][1])
        except Error:
            assert 'net::ERR_ABORTED' in self.cancelled


def ledger_twice(view, gate):
    before = len(history_requests(view.reads))
    for _ in range(2):
        view.page.evaluate('async () => { await refresh(true); stopPolling(); }')
        assert len(history_requests(view.reads)) == before
        assert gate.cancelled == []


@pytest.mark.parametrize('phase', ['initial', 'tasks', 'closing'])
def test_cold_catalog_survives_same_identity_ledger_refresh(view, phase):
    if phase == 'tasks':
        view.page.set_viewport_size({'width': 390, 'height': 844})
    gate = CatalogRead(view, phase)
    gate.start()
    ledger_twice(view, gate)
    preserved(view)
    quiet(view)
    gate.release()
    catalog(view)
    preserved(view)
    quiet(view)
    assert len(history_requests(view.reads)) == 3
    assert gate.server == [('initial', 200), ('tasks', 200), ('closing', 200)]
    assert gate.cancelled == []


def test_recheck_keeps_snapshot_and_edited_history_preview_not_ready(view):
    view.page.locator('#local-task-history-refresh').click()
    catalog(view)
    read_result(view.page)
    expect(view.page.locator('#local-task-history-refresh')).to_be_enabled()
    if view.mode == 'control':
        view.page.locator('#wc-draft-discard').click()
        view.page.locator('#local-task-history-draft').click()
        view.preview = 'edited historical follow-up during catalog recheck'
        view.page.locator('#wc-draft-preview').fill(view.preview)
    original = view.page.locator('#local-task-history-text').text_content()
    gate = CatalogRead(view, 'tasks')
    gate.start()
    if view.mode == 'control':
        expect(view.page.locator('#wc-draft-apply')).to_be_disabled()
    ledger_twice(view, gate)
    expect(view.page.locator('#local-task-history-text')).to_have_text(original)
    preserved(view)
    gate.release()
    catalog(view)
    preserved(view)
    quiet(view, 1)
    expect(view.page.locator('#local-task-history-text')).to_have_text(original)
    if view.mode == 'control':
        expect(view.page.locator('#wc-draft-apply')).to_be_enabled()


@pytest.mark.parametrize('virtual_clock', [True])
def test_original_fifteen_second_catalog_deadline_is_not_restarted(view, virtual_clock):
    gate = CatalogRead(view, 'tasks')
    gate.start()
    view.page.clock.run_for(14000)
    ledger_twice(view, gate)
    view.page.clock.run_for(1001)
    wait_for_route(view.page, gate.cancelled)
    expect(view.page.locator('.local-task-history-card')).to_have_count(0)
    gate.release()
    expect(view.page.locator('.local-task-history-card')).to_have_count(0)
    expect(view.page.locator('#local-task-history-search')).to_be_disabled()
    quiet(view)


def invalidate(view, change):
    page = view.page
    if change == 'source':
        page.locator('#source').select_option(view.foreign['source_id'])
    elif change == 'credential':
        page.locator('#token-form').evaluate('node => node.hidden = false')
        page.locator('#token-input').fill('different catalog credential')
        page.locator('#token-form').evaluate('form => form.requestSubmit()')
    elif change == 'context':
        view.case.service.context = 'e' * 64
        page.locator('#owned-tasks-open').click()
    elif change == 'hidden':
        page.evaluate("""() => {
          Object.defineProperty(document,'hidden',{configurable:true,value:true});
          Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
          document.dispatchEvent(new Event('visibilitychange'));
        }""")
    elif change == 'pagehide':
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    else:
        status = 401 if change == 'denied' else 503
        page.route('**/api/task-browser?**', lambda route: route.fulfill(status=status,
            content_type='application/json', body=json.dumps({'error': 'synthetic catalog ledger refusal'})))
        page.evaluate('async () => { await refresh(true); stopPolling(); }')


@pytest.mark.parametrize('change', ['source', 'credential', 'context', 'denied',
                                  'unavailable', 'hidden', 'pagehide'])
def test_real_invalidation_rejects_held_old_catalog(view, change):
    gate = CatalogRead(view, 'tasks')
    gate.start()
    invalidate(view, change)
    wait_for_route(view.page, gate.cancelled)
    gate.release()
    expect(view.page.locator('#local-task-history-observation')).to_be_hidden()
    expect(view.page.locator('#local-task-history-text')).to_have_text('')
    if change == 'context':
        catalog(view)
        expect(view.page.locator('#local-task-history-scope')).to_contain_text('e' * 64)
        preserved(view)
    else:
        expect(view.page.locator('.local-task-history-card')).to_have_count(0)
    quiet(view)


@pytest.mark.parametrize('phase', ['initial', 'tasks', 'closing'])
def test_explicit_navigation_supersedes_old_catalog_transaction(view, phase):
    gate = CatalogRead(view, phase)
    gate.start()
    record(view.case.service.store, 4)
    view.page.locator('#owned-tasks-open').click()
    wait_for_route(view.page, gate.cancelled)
    catalog(view, 4)
    gate.release()
    catalog(view, 4)
    preserved(view)
    quiet(view)


def test_actual_metadata_oserror_fails_closed_and_explicitly_recovers(view, monkeypatch):
    from pbatch import local_task_history_io as reader, workspace_history_http as transport
    view.page.locator('#local-task-history-refresh').click()
    catalog(view)
    read_result(view.page)
    expect(view.page.locator('#local-task-history-refresh')).to_be_enabled()
    original_read, original_handle = reader.read_json, transport.handle
    target = view.case.service.store.directory / identity(1)[1] / 'metadata.json'
    injected, server = [], []

    def fail_exact(path, maximum, until):
        if path == target and not injected:
            injected.append('metadata_oserror')
            raise OSError('synthetic catalog metadata failure')
        return original_read(path, maximum, until)

    def observe(handler):
        status, payload = original_handle(handler)
        if urlparse(handler.path).path == '/api/workspace-history/tasks':
            server.append((status, payload.get('error', {}).get('code')))
        return status, payload

    monkeypatch.setattr(reader, 'read_json', fail_exact)
    monkeypatch.setattr(transport, 'handle', observe)
    view.page.locator('#local-task-history-refresh').click()
    expect(view.page.locator('.local-task-history-card')).to_have_count(0)
    expect(view.page.locator('#local-task-history-scope')).to_have_text('')
    expect(view.page.locator('#local-task-history-text')).to_have_text('')
    assert injected == ['metadata_oserror'] and server == [(503, 'history_unavailable')]
    assert ('/api/workspace-history/tasks', 503) in view.responses
    preserved(view)
    quiet(view, 1)
    monkeypatch.setattr(reader, 'read_json', original_read)
    view.page.locator('#local-task-history-refresh').click()
    catalog(view)
    expect(view.page.locator('#local-task-history-observation')).to_be_hidden()
    preserved(view)
    quiet(view, 1)
    assert server == [(503, 'history_unavailable'), (200, None)]
