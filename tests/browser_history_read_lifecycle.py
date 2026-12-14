"""Real Chrome request ordering; synthetic history and SDK only."""
import json
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
from playwright.sync_api import Error, expect

from browser_local_control import TOKEN, chrome, control_server
from browser_local_task_history import (card, check_pending, history_browser_scope,
    history_control, history_privacy, history_requests, open_control_history,
    read_result, retain_pending, wait_for_route)
from test_local_task_history import LITERAL, identity


@pytest.fixture
def view(chrome, history_control):
    context, page, errors, network, reads = open_control_history(chrome, history_control)
    page.locator('#wc-prompt').fill('preserved main instruction')
    page.locator('#wc-draft-files > summary').click()
    page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt',
        'mimeType': 'text/plain', 'buffer': b'preserved unrelated file preview'})
    expect(page.locator('#wc-draft-preview')).to_have_value('preserved unrelated file preview')
    observed, failed = [], []
    page.on('response', lambda response: observed.append((urlparse(response.url).path, response.status)))
    page.on('requestfailed', lambda request: failed.append((urlparse(request.url).path, request.failure)))
    value = SimpleNamespace(case=history_control, context=context, page=page,
        errors=errors, reads=reads, observed=observed, failed=failed)
    try:
        yield value
    finally:
        history_privacy(page, errors, reads)
        context.close()


def preserved(view):
    expect(view.page.locator('#wc-prompt')).to_have_value('preserved main instruction')
    expect(view.page.locator('#wc-draft-preview')).to_have_value('preserved unrelated file preview')
    expect(view.page.locator('#wc-session')).to_have_value(view.case.session_id)


def exact_result(view):
    expect(view.page.locator('#local-task-history-observation')).to_be_visible()
    expect(view.page.locator('#local-task-history-text')).to_have_text('EXACT-REPLY 1 ' + LITERAL)
    expect(view.page.locator('#local-task-history-title')).to_contain_text(identity(1)[1])


def quiet(view, bodies=1):
    assert len(history_requests(view.reads, bodies=True)) == bodies
    assert not any(row['method'] == 'POST' for row in view.case.fixture[4])
    assert all(runtime.prompts == [] for runtime in view.case.fixture[3])


class ExactRead:
    """Hold a real response, with no pending-route unroute or body replay."""

    def __init__(self, view, phase):
        self.view, self.phase = view, phase
        sid, jid = identity(1)
        self.body_path = '/api/workspace-history/sessions/' + sid + '/tasks/' + jid
        self.held, self.server = [], []
        self.cancelled = []
        self.seen_body = False
        view.page.on('requestfailed', self.failed)
        view.page.route('**/api/workspace-history/**', self.route)

    def failed(self, request):
        if self.held and request.url == self.held[0][0].request.url:
            self.cancelled.append(request.failure)

    def route(self, route):
        path = urlparse(route.request.url).path
        body = path == self.body_path
        closing = path == '/api/workspace-history/context' and self.seen_body
        if not body and not (closing and self.phase == 'closing' and not self.held):
            route.continue_()
            return
        response = route.fetch()
        assert response.status == 200
        data = response.json()['data']
        if body:
            assert data['task']['job_id'] == identity(1)[1]
            assert data['text'] == 'EXACT-REPLY 1 ' + LITERAL
            self.seen_body = True
        else:
            assert data['context'] == self.view.case.service.context
        self.server.append(('body' if body else 'closing', response.status))
        if self.phase == ('body' if body else 'closing') and not self.held:
            self.held.append((route, response))
        else:
            route.fulfill(response=response)

    def start(self):
        card(self.view.page).locator('.local-task-history-result').click()
        wait_for_route(self.view.page, self.held)
        assert self.server[-1] == (self.phase, 200)

    def release(self):
        route, response = self.held[0]
        try:
            route.fulfill(response=response)
        except Error:
            assert any(path == urlparse(route.request.url).path and failure == 'net::ERR_ABORTED'
                       for path, failure in self.view.failed)


@pytest.mark.parametrize('width', [1440, 390])
@pytest.mark.parametrize('phase', ['body', 'closing'])
def test_same_scope_ledger_refresh_preserves_explicit_exact_read(view, phase, width):
    view.page.set_viewport_size({'width': width, 'height': 1000 if width > 600 else 844})
    gate = ExactRead(view, phase)
    gate.start()
    history_count = len(history_requests(view.reads))
    view.page.evaluate('async () => { await refresh(true); stopPolling(); }')
    assert len(history_requests(view.reads)) == history_count
    preserved(view)
    quiet(view)
    gate.release()
    exact_result(view)
    expect(view.page.locator('.local-task-history-card')).to_have_count(3)
    preserved(view)
    quiet(view)
    assert all(status == 200 for _, status in gate.server)
    assert gate.cancelled == []


def invalidate(view, change):
    page = view.page
    if change == 'source':
        page.locator('#source').select_option(view.case.fixture[6]['source_id'])
    elif change == 'credential':
        page.locator('#token-form').evaluate('node => node.hidden = false')
        page.locator('#token-input').fill('different synthetic credential')
        page.locator('#token-form').evaluate('form => form.requestSubmit()')
    elif change == 'context':
        view.case.service.context = 'e' * 64
        page.locator('#local-task-history-refresh').evaluate("node => node.dispatchEvent(new Event('click'))")
    elif change == 'hidden':
        page.evaluate("""() => {
          Object.defineProperty(document,'hidden',{configurable:true,value:true});
          Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
          document.dispatchEvent(new Event('visibilitychange'));
        }""")
    elif change == 'pagehide':
        page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    elif change == 'clear':
        page.locator('#local-task-history-clear').evaluate("node => node.dispatchEvent(new Event('click'))")
    else:
        status = 401 if change == 'denied' else 503
        page.route('**/api/tasks**', lambda route: route.fulfill(status=status,
            content_type='application/json', body=json.dumps({'error': 'synthetic ledger refusal'})))
        page.route('**/api/task-browser?**', lambda route: route.fulfill(status=status,
            content_type='application/json', body=json.dumps({'error': 'synthetic ledger refusal'})))
        page.evaluate('async () => { await refresh(true); stopPolling(); }')


@pytest.mark.parametrize('phase', ['body', 'closing'])
@pytest.mark.parametrize('change', ['source', 'credential', 'context', 'denied',
                                  'unavailable', 'hidden', 'pagehide', 'clear'])
def test_real_invalidation_still_rejects_old_response(view, phase, change):
    gate = ExactRead(view, phase)
    gate.start()
    invalidate(view, change)
    wait_for_route(view.page, gate.cancelled)
    gate.release()
    expect(view.page.locator('#local-task-history-observation')).to_be_hidden()
    expect(view.page.locator('#local-task-history-text')).to_have_text('')
    assert not any(row['method'] == 'POST' for row in view.case.fixture[4])
    assert len(history_requests(view.reads, bodies=True)) == 1
    if change in {'context', 'clear'}:
        preserved(view)
    elif change == 'hidden':
        expect(view.page.locator('#wc-prompt')).to_have_value('preserved main instruction')
        expect(view.page.locator('#wc-session')).to_have_value(view.case.session_id)
        expect(view.page.locator('#wc-draft-preview')).to_have_value('')
        expect(view.page.locator('#wc-draft-preview-box')).to_be_hidden()
    elif change == 'pagehide':
        expect(view.page.locator('#wc-prompt')).to_have_value('')
        expect(view.page.locator('#wc-session')).to_have_value('')
        expect(view.page.locator('#wc-draft-preview')).to_have_value('')
        expect(view.page.locator('#wc-draft-preview-box')).to_be_hidden()


@pytest.mark.parametrize('phase', ['body', 'closing'])
def test_same_scope_refresh_keeps_original_uncertain_request(view, phase):
    overlay, retained = retain_pending(view.page)
    preview = view.page.locator('#wc-draft-preview').input_value()
    preview_hidden = view.page.locator('#wc-draft-preview-box').is_hidden()
    gate = ExactRead(view, phase)
    gate.start()
    original = [(row['key'], row['path']) for row in view.case.fixture[4] if row['method'] == 'POST']
    history_count = len(history_requests(view.reads))
    view.page.evaluate('async () => { await refresh(true); stopPolling(); }')
    assert len(history_requests(view.reads)) == history_count
    gate.release()
    exact_result(view)
    check_pending(view.page, view.case, overlay, retained)
    expect(view.page.locator('#wc-draft-preview')).to_have_value(preview)
    assert view.page.locator('#wc-draft-preview-box').is_hidden() == preview_hidden
    assert original == [(row['key'], row['path']) for row in view.case.fixture[4] if row['method'] == 'POST']
    assert len(history_requests(view.reads, bodies=True)) == 1


def test_real_store_error_is_503_and_requires_explicit_recovery(view, monkeypatch):
    from pbatch import local_task_history_io as reader, workspace_history_http as transport
    original_read, original_handle = reader.read_json, transport.handle
    injected, server = [], []
    target = view.case.service.store.directory / identity(1)[1] / 'terminal.json'

    def fail_exact(path, maximum, until):
        if path == target and not injected:
            injected.append('snapshot_read_oserror')
            raise OSError('synthetic exact snapshot failure')
        return original_read(path, maximum, until)

    def observe(handler):
        status, payload = original_handle(handler)
        if '/sessions/' in urlparse(handler.path).path:
            server.append((status, payload.get('error', {}).get('code')))
        return status, payload

    monkeypatch.setattr(reader, 'read_json', fail_exact)
    monkeypatch.setattr(transport, 'handle', observe)
    card(view.page).locator('.local-task-history-result').click()
    expect(view.page.locator('.local-task-history-card')).to_have_count(0)
    expect(view.page.locator('#local-task-history-observation')).to_be_hidden()
    expect(view.page.locator('#local-task-history-text')).to_have_text('')
    assert injected == ['snapshot_read_oserror'] and server == [(503, 'history_unavailable')]
    assert any('/sessions/' in path and status == 503 for path, status in view.observed)
    preserved(view)
    quiet(view)
    monkeypatch.setattr(reader, 'read_json', original_read)
    view.page.locator('#local-task-history-refresh').click()
    expect(view.page.locator('.local-task-history-card')).to_have_count(3)
    quiet(view)
    read_result(view.page)
    exact_result(view)
    preserved(view)
    quiet(view, 2)
    assert server == [(503, 'history_unavailable'), (200, None)]
