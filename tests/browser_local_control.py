"""Actual Chrome + local control HTTP + AgentSession; only provider is synthetic."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import shutil
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect, sync_playwright

from pbatch import config, ops_serve, task_sources
from pbatch.agent_session import AgentSession
from pbatch.mobile_control import MobileSessionManager
from pbatch.tui_protocol import RuntimeCapabilities, RuntimeEvent
from pbatch.tui_runtime import RuntimeInfo, RuntimeSession, TurnHandle

TOKEN = 'synthetic-local-control-browser-token'
TITLE = '现有账本任务 <script>window.ledgerExecuted = true</script>'
PROMPT = '明确的新指令 <img src=x onerror="window.promptExecuted=true">'


class HeldRuntime:
    """Real AgentSession identity/events; no process or external provider."""

    def __init__(self):
        self.queue = queue.Queue()
        self.prompts, self.interruptions = [], []
        self.sequence, self.handle = 0, None
        self.close_calls, self.close_gate = 0, None

    def initialize(self, request):
        return self.runtime_info()

    def runtime_info(self):
        return RuntimeInfo('browser-fixture', 1, RuntimeCapabilities(
            runtime='browser-fixture', capabilities={'interrupt': True}))

    def start_session(self, request):
        self.session = RuntimeSession(request.session_id, 'synthetic', request.workspace_id,
                                      '2026-11-13T00:00:00Z', 'ACTIVE')
        return self.session

    def start_turn(self, request):
        self.prompts.append(request.prompt)
        number = len(self.prompts)
        self.handle = TurnHandle(self.session.session_id, f'run-{number}', f'turn-{number}',
                                 'synthetic', '2026-11-13T00:00:00Z')
        self.emit('turn.started')
        return self.handle

    def emit(self, kind, payload=None):
        self.sequence += 1
        handle = self.handle
        self.queue.put(RuntimeEvent(event_id=f'evt_{self.sequence}', seq=self.sequence,
            occurred_at='2026-11-13T00:00:00Z', workspace_id=self.session.workspace_id,
            session_id=handle.session_id, run_id=handle.run_id, turn_id=handle.turn_id,
            actor_id='synthetic', kind=kind, payload=payload or {}))
        if kind in {'turn.completed', 'turn.interrupted'}:
            handle._done.set()

    def interrupt_turn(self, request):
        self.interruptions.append(request)

    def events(self):
        while True:
            event = self.queue.get()
            if event is None:
                return
            yield event

    def close(self):
        self.close_calls += 1
        if self.close_gate:
            assert self.close_gate.wait(5), 'synthetic close gate was not released'
        self.queue.put(None)


def _ledger(data):
    target = data / 'agents' / 'ledger.jsonl'
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({'run_id': 'old-run', 'task_id': 'old-task', 'attempt': 1,
        'stage': 'implement', 'phase': 'execution', 'status': 'succeeded',
        'ts': '2026-11-13T00:00:00Z', 'task_brief': TITLE}) + '\n')


def _handler(workspace, data, requests):
    from pbatch.workspace_control_http import PREFIX, handle

    class Handler(ops_serve.OpsHandler):
        global_tasks, token, control = True, TOKEN, None
        cwd, data_dir = str(workspace), str(data)

        def _workspace(self, method):
            parsed = urlparse(self.path)
            if not parsed.path.startswith(PREFIX + '/'):
                return False
            requests.append({'method': method, 'path': parsed.path,
                'key': self.headers.get('Idempotency-Key', ''),
                'authorization': self.headers.get('Authorization', '')})
            status, payload = handle(self, method, parsed.path, parse_qs(parsed.query))
            ops_serve._json_response(self, payload, status)
            return True

        def do_GET(self):
            if not self._workspace('GET'):
                super().do_GET()

        def do_POST(self):
            if not self._workspace('POST'):
                super().do_POST()

    return Handler


@pytest.fixture
def control_server(tmp_path, monkeypatch, request):
    from pbatch.workspace_control import WorkspaceControl

    monkeypatch.setenv('PBATCH_RUNTIME_HOME', str(tmp_path / 'runtime'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    data = config.data_dir(str(workspace))
    _ledger(data)
    source = task_sources.source('current project', str(data))
    (tmp_path / 'other').mkdir()
    foreign = task_sources.register_source(task_sources.source('other project', str(tmp_path / 'other')))
    runtimes, requests = [], []

    def create_session(options):
        runtime = HeldRuntime()
        runtimes.append(runtime)
        return AgentSession(runtime, options)

    manager = MobileSessionManager(str(workspace), agent='synthetic', model='fixture',
        provider='fixture', runtime='fixture', timeout=30, memory_mode='off',
        session_factory=create_session, max_sessions=getattr(request, 'param', 8))
    server = ThreadingHTTPServer(('127.0.0.1', 0), _handler(workspace, data, requests))
    origin = f'http://127.0.0.1:{server.server_port}'
    service = WorkspaceControl(manager, origin=origin, source_id=source['source_id'])
    server.workspace_control, server.workspace_token, server.task_source = service, TOKEN, source
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield origin, server, service, runtimes, requests, source, foreign
    finally:
        for runtime in runtimes:
            if runtime.handle and not runtime.handle._done.is_set():
                runtime.emit('turn.interrupted')
        service.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


@pytest.fixture
def chrome():
    executable = shutil.which('google-chrome') or shutil.which('chromium')
    assert executable, 'install Chrome/Chromium before running this explicit browser check'
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=executable, headless=True)
        yield browser
        browser.close()


def _open(chrome, fixture, width=1440):
    context = chrome.new_context(viewport={'width': width, 'height': 1000 if width > 600 else 844})
    page = context.new_page()
    errors, network = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: network.append(request.url))
    page.goto(fixture[0] + '/', wait_until='domcontentloaded')
    page.locator('#token-input').fill(TOKEN)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#wc-create')).to_be_enabled()
    return context, page, errors, network


def _create(page, runtimes):
    page.locator('#wc-name').fill('浏览器受管会话 <script>literal</script>')
    page.locator('#wc-create-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#wc-send')).to_be_enabled()
    assert len(runtimes) == 1 and runtimes[0].prompts == []
    return page.locator('#wc-session').input_value()


def _send(page, runtimes):
    page.locator('#wc-prompt').fill(PROMPT)
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#wc-confirm-cancel')).to_be_enabled()
    assert runtimes[0].prompts == [PROMPT]


def _wait(predicate):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.01)
    assert predicate(), 'synthetic runtime did not reach the requested state'


def _privacy(page, errors, network):
    assert errors == []
    assert all(TOKEN not in url and 'token=' not in url for url in network)
    assert page.evaluate('localStorage.length === 0 && sessionStorage.length === 0')
    assert page.evaluate('window.workspaceControl') is None
    assert page.evaluate('window.token') is None
    assert page.evaluate('window.promptExecuted || window.ledgerExecuted') is None
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1440, 390])
def test_real_chrome_create_send_literal_output_and_observed_cancel(chrome, control_server, width):
    context, page, errors, network = _open(chrome, control_server, width)
    _origin, _server, service, runtimes, _requests, _source, _foreign = control_server
    try:
        session = _create(page, runtimes)
        expect(page.locator('#wc-current')).not_to_contain_text('取消请求已提交')
        _send(page, runtimes)
        runtime = runtimes[0]
        runtime.emit('message.delta', {'text': '流式片段 <img src=x>'})
        _wait(lambda: '流式片段' in service.detail(session)['active_text'])
        page.locator('#wc-refresh').click()
        expect(page.locator('#wc-current')).to_contain_text('流式片段 <img src=x>')
        page.locator('#wc-confirm-cancel').check()
        page.locator('#wc-cancel').click()
        _wait(lambda: len(runtime.interruptions) == 1)
        expect(page.locator('#wc-feedback')).to_contain_text('等待执行者终态')
        expect(page.locator('#wc-cancel')).to_be_disabled()
        expect(page.locator('#wc-confirm-cancel')).not_to_be_checked()
        assert service.detail(session)['active_job_state'] == 'interrupting'
        runtime.emit('message.completed', {'text': '已记录回复 <script>literal</script>'})
        runtime.emit('turn.interrupted')
        _wait(lambda: not service.detail(session)['active_job_id'])
        page.locator('#wc-refresh').click()
        expect(page.locator('#wc-send')).to_be_enabled()
        expect(page.locator('#wc-current')).not_to_contain_text('取消请求已提交')
        expect(page.locator('#wc-turns')).to_contain_text('已记录取消终态')
        expect(page.locator('#wc-turns')).to_contain_text('已记录回复 <script>literal</script>')
        expect(page.locator('#wc-latest-turn')).to_be_visible()
        expect(page.locator('#wc-latest-turn')).to_contain_text('已记录取消终态')
        expect(page.locator('#wc-latest-turn')).to_contain_text('已记录回复 <script>literal</script>')
        expect(page.locator('#wc-feedback')).not_to_contain_text('等待执行者终态')
        _privacy(page, errors, network)
        _screenshot(page, f'workspace-control-{width}.png')
    finally:
        context.close()


def _lost_send(page):
    overlay = {'hide': True, 'posts': []}

    def turn(route):
        overlay['posts'].append((route.request.post_data, route.request.headers['idempotency-key']))
        if len(overlay['posts']) == 1:
            route.fetch()
            route.abort('failed')
        else:
            route.continue_()

    def receipt(route):
        if overlay['hide']:
            route.fulfill(status=404, content_type='application/json', body='{"error":"fixture hidden receipt"}')
        else:
            route.continue_()

    page.route('**/api/workspace-control/sessions/*/turn', turn)
    page.route('**/api/workspace-control/requests/wc-*', receipt)
    return overlay


def test_real_chrome_lost_response_retains_original_and_allows_exact_job_cancel(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    _origin, _server, service, runtimes, requests, _source, _foreign = control_server
    try:
        session = _create(page, runtimes)
        overlay = _lost_send(page)
        _send(page, runtimes)
        expect(page.locator('#wc-reconcile')).to_be_visible()
        expect(page.locator('#wc-retry')).to_be_enabled()
        expect(page.locator('#wc-create')).to_be_disabled()
        assert json.loads(page.locator('#wc-retained-body').text_content())['body']['prompt'] == PROMPT
        page.locator('#wc-confirm-cancel').check()
        page.locator('#wc-cancel').click()
        _wait(lambda: len(runtimes[0].interruptions) == 1)
        expect(page.locator('#wc-feedback')).to_contain_text('等待执行者终态')
        expect(page.locator('#wc-reconcile')).to_be_visible()
        page.locator('#wc-retry').click()
        expect(page.locator('#wc-reconcile')).to_be_hidden()
        assert len(overlay['posts']) == 2 and overlay['posts'][0] == overlay['posts'][1]
        assert runtimes[0].prompts == [PROMPT]
        assert service.detail(session)['active_job_state'] == 'interrupting'
        assert len([row for row in requests if row['method'] == 'POST']) == 4
        _privacy(page, errors, network)
    finally:
        context.close()


def test_real_chrome_source_filter_draft_bounds_epoch_and_auth_clear(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    _origin, server, service, runtimes, _requests, source, foreign = control_server
    try:
        _create(page, runtimes)
        value = '界' * 6000
        page.locator('#wc-prompt').fill(value)
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-problem')).to_contain_text('UTF-8 字节')
        assert page.locator('#wc-prompt').input_value() == value and runtimes[0].prompts == []
        page.locator('#source').select_option(foreign['source_id'])
        expect(page.locator('#wc-prompt')).to_have_value('')
        expect(page.locator('#wc-send')).to_be_disabled()
        page.locator('#source').select_option(source['source_id'])
        expect(page.locator('#wc-send')).to_be_enabled()
        _lost_send(page)
        _send(page, runtimes)
        expect(page.locator('#wc-retry')).to_be_enabled()
        service.context = 'e' * 64
        page.locator('#wc-refresh').click()
        expect(page.locator('#wc-retained-body')).to_have_text('')
        expect(page.locator('#wc-prompt')).to_have_value('')
        expect(page.locator('#wc-caption')).to_contain_text('未确认提交')
        server.workspace_token = 'revoked-synthetic-token'
        page.locator('#refresh').click()
        expect(page.locator('#wc-problem')).to_contain_text('认证失败')
        expect(page.locator('#wc-current')).to_have_text('')
        expect(page.locator('#wc-retained-body')).to_have_text('')
        _privacy(page, errors, network)
    finally:
        context.close()


def _screenshot(page, filename):
    directory = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if directory:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target / filename), full_page=True)


def test_real_chrome_late_create_keeps_selected_session_and_its_draft(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    _origin, _server, service, runtimes, _requests, _source, _foreign = control_server
    overlay = {'hide': True}

    def creation(route):
        if route.request.method != 'POST':
            route.continue_()
            return
        route.fetch()
        route.abort('failed')

    def receipt(route):
        if overlay['hide']:
            route.fulfill(status=404, content_type='application/json', body='{"error":"fixture hidden receipt"}')
        else:
            route.continue_()

    try:
        original = _create(page, runtimes)
        page.locator('#wc-prompt').fill('属于当前会话B的未发送指令')
        page.route('**/api/workspace-control/sessions', creation)
        page.route('**/api/workspace-control/requests/wc-*', receipt)
        page.locator('#wc-name').fill('新会话A')
        page.locator('#wc-create-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-lookup')).to_be_enabled()
        expect(page.locator('#wc-session option')).to_have_count(3)
        new = next(row['session_id'] for row in service.sessions() if row['session_id'] != original)
        overlay['hide'] = False
        page.locator('#wc-lookup').click()
        expect(page.locator('#wc-reconcile')).to_be_hidden()
        expect(page.locator('#wc-send')).to_be_enabled()
        expect(page.locator('#wc-session')).to_have_value(original)
        expect(page.locator('#wc-prompt')).to_have_value('属于当前会话B的未发送指令')
        expect(page.locator('#wc-current')).to_contain_text(original)
        expect(page.locator('#wc-feedback')).to_contain_text('保留当前查看与草稿')
        page.locator('#wc-session').select_option(new)
        expect(page.locator('#wc-current')).to_contain_text(new)
        expect(page.locator('#wc-prompt')).to_have_value('')
        assert len(runtimes) == 2 and all(runtime.prompts == [] for runtime in runtimes)
        _privacy(page, errors, network)
        page.locator('#wc-prompt').fill('pagehide must clear this private draft')
        page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}))")
        expect(page.locator('#wc-prompt')).to_have_value('')
        expect(page.locator('#wc-current')).to_have_text('')
        expect(page.locator('#wc-send')).to_be_disabled()
    finally:
        context.close()


@pytest.mark.parametrize('control_server', [1], indirect=True)
def test_real_chrome_idle_close_releases_only_after_cleanup_and_exports_retained_reply(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    _origin, _server, service, runtimes, _requests, _source, _foreign = control_server
    gate = threading.Event()
    try:
        session = _create(page, runtimes)
        expect(page.locator('#wc-create')).to_be_disabled()
        _send(page, runtimes)
        expect(page.locator('#wc-confirm-close')).to_be_disabled()
        runtime = runtimes[0]
        runtime.emit('message.completed', {'text': '保留的结果 <script>literal</script>'})
        runtime.emit('turn.completed')
        _wait(lambda: not service.detail(session)['active_job_id'])
        page.locator('#wc-refresh').click()
        expect(page.locator('#wc-confirm-close')).to_be_enabled()
        runtime.close_gate = gate
        page.locator('#wc-prompt').fill('未发送的私有关闭草稿')
        page.locator('#wc-confirm-close').check()
        expect(page.locator('#wc-close')).to_be_disabled()
        page.locator('#wc-discard-draft').check()
        page.locator('#wc-close').click()
        _wait(lambda: runtime.close_calls == 1)
        expect(page.locator('#wc-feedback')).to_contain_text('等待确认关闭')
        expect(page.locator('#wc-create')).to_be_disabled()
        assert service.detail(session)['status'] == 'closing'
        gate.set()
        _wait(lambda: service.detail(session)['status'] == 'closed')
        page.locator('#wc-refresh').click()
        expect(page.locator('#wc-create')).to_be_enabled()
        expect(page.locator('#wc-current')).to_contain_text('保留的结果 <script>literal</script>')
        expect(page.locator('#wc-send')).to_be_disabled()
        with page.expect_download() as download:
            page.locator('#wc-download').click()
        raw = Path(download.value.path()).read_text()
        saved = json.loads(raw)
        assert download.value.suggested_filename == f'abr-session-{session}.json'
        assert saved['session']['status'] == 'closed' and saved['turns'][-1]['text'] == '保留的结果 <script>literal</script>'
        assert saved['coverage']['history_is_bounded'] is True and saved['verification']['goal_acceptance'] == 'not_verified'
        assert all(secret not in raw for secret in [TOKEN, service.context, '未发送的私有关闭草稿', 'request_id', 'body_sha256'])
        _screenshot(page, 'local-idle-close-export.png')
        page.locator('#wc-create-form').evaluate('form => form.requestSubmit()')
        _wait(lambda: len(runtimes) == 2)
        assert runtime.close_calls == 1 and runtimes[1].prompts == []
        _privacy(page, errors, network)
    finally:
        gate.set()
        context.close()


def test_real_chrome_unknown_close_reads_original_without_second_close(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    _origin, _server, service, runtimes, requests, _source, _foreign = control_server
    overlay = {'hide': True}

    def closing(route):
        route.fetch()
        route.abort('failed')

    def receipt(route):
        if overlay['hide']:
            route.fulfill(status=404, content_type='application/json', body='{"error":"fixture hidden close receipt"}')
        else:
            route.continue_()

    try:
        session = _create(page, runtimes)
        page.route('**/api/workspace-control/sessions/*/close', closing)
        page.route('**/api/workspace-control/requests/wc-*', receipt)
        page.locator('#wc-confirm-close').check()
        page.locator('#wc-close').click()
        expect(page.locator('#wc-lookup')).to_be_enabled()
        expect(page.locator('#wc-retry')).to_be_disabled()
        expect(page.locator('#wc-create')).to_be_disabled()
        overlay['hide'] = False
        page.locator('#wc-lookup').click()
        expect(page.locator('#wc-reconcile')).to_be_hidden()
        _wait(lambda: service.detail(session)['status'] == 'closed')
        assert runtimes[0].close_calls == 1
        assert len([row for row in requests if row['method'] == 'POST' and row['path'].endswith('/close')]) == 1
        _privacy(page, errors, network)
    finally:
        context.close()
