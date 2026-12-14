"""Real Chrome + local bounded task API; synthetic records, no task execution."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright

from pbatch import config, ops_serve, task_sources
from pbatch.mobile_control import MobileSessionManager
from pbatch.workspace_control import WorkspaceControl

TOKEN = 'synthetic-task-browse-browser-token'
MARKUP = '<script>window.untrustedBrowse=true</script>'


def _row(index, title=None):
    stamp = datetime(2026, 11, 13, tzinfo=timezone.utc) + timedelta(seconds=index)
    return {'ts': stamp.isoformat(), 'run_id': f'browse-run-{index:03}',
        'task_id': f'browse-task-{index:03}', 'attempt': 1, 'stage': 'implement',
        'phase': 'execution', 'status': ('succeeded', 'failed', 'running')[index % 3],
        'task_brief': title or f'needle-{index:03} Straße {MARKUP}',
        'agent': 'synthetic', 'model': 'fixture-model', 'provider': 'fixture'}


def _ledger(data, count, title=None):
    path = data / 'agents' / 'ledger.jsonl'
    path.parent.mkdir(parents=True)
    path.write_text(''.join(json.dumps(_row(index, title), ensure_ascii=False) + '\n'
                            for index in range(count)))
    return path


def _handler(workspace, data, requests):
    class Handler(ops_serve.OpsHandler):
        global_tasks, token, control = True, TOKEN, None
        cwd, data_dir = str(workspace), str(data)

        def do_GET(self):
            if self.path.startswith('/api/'):
                requests.append(self.path)
            super().do_GET()

    return Handler


@pytest.fixture
def task_browse_server(tmp_path, monkeypatch):
    monkeypatch.setenv('PBATCH_RUNTIME_HOME', str(tmp_path / 'runtime'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    data = config.data_dir(str(workspace))
    ledger = _ledger(data, 300)
    source = task_sources.source('current project', str(data), str(workspace))
    other = tmp_path / 'other-data'
    _ledger(other, 1, 'other project record')
    foreign = task_sources.register_source(task_sources.source('other project', str(other)))
    requests = []
    handler = _handler(workspace, data, requests)
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    origin = f'http://127.0.0.1:{server.server_port}'

    def no_session(options):
        raise AssertionError('This read-only fixture must never create an AgentSession')

    manager = MobileSessionManager(str(workspace), agent='synthetic-no-execute',
        runtime='legacy', memory_mode='off', session_factory=no_session)
    server.workspace_control = WorkspaceControl(manager, origin=origin, source_id=source['source_id'])
    server.workspace_token, server.task_source = TOKEN, source
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield origin, handler, ledger, source, foreign, requests
    finally:
        server.workspace_control.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


@pytest.fixture
def chrome():
    executable = shutil.which('google-chrome') or shutil.which('chromium')
    assert executable, 'install Chrome/Chromium before this explicit real-browser check'
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=executable, headless=True)
        yield browser
        browser.close()


def _open(chrome, fixture, width):
    context = chrome.new_context(viewport={'width': width, 'height': 844 if width < 600 else 1000})
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(fixture[0] + '/', wait_until='domcontentloaded')
    page.locator('#token-input').fill(TOKEN)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#tasks tr')).to_have_count(50)
    expect(page.locator('#mobile-tasks article')).to_have_count(50)
    expect(page.locator('#wc-prompt')).to_be_enabled()
    return context, page, errors


def _apply(page, query='', *, status='', order='newest', limit=50):
    page.locator('#task-browser-controls').evaluate('element => element.open = true')
    page.locator('#task-browser-query').fill(query)
    page.locator('#task-browser-status').select_option(status)
    page.locator('#task-browser-order').select_option(order)
    page.locator('#task-browser-limit').select_option(str(limit))
    page.locator('#task-browser-form').evaluate('form => form.requestSubmit()')


def _privacy(page, errors):
    assert errors == []
    assert page.evaluate('window.untrustedBrowse') is None
    assert page.evaluate('window.token') is None
    assert page.evaluate('localStorage.length === 0 && sessionStorage.length === 0')
    assert not urlparse(page.url).query
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('width', [1440, 390])
def test_real_browser_pages_search_old_candidate_status_empty_and_preserved_instruction(chrome, task_browse_server, width):
    context, page, errors = _open(chrome, task_browse_server, width)
    origin, _handler, _ledger_path, source, _foreign, requests = task_browse_server
    try:
        expect(page.locator('#task-browser-position')).to_contain_text('窗口观察 301，未返回 251')
        if width == 390:
            title = page.locator('#mobile-tasks h3').first
            _screenshot(page, 'task-browse-first-390.png', full_page=False)
            _layout_file(page)
            assert title.bounding_box()['y'] < 500, _layout(page)
            expect(page.locator('#mobile-warning-summary')).to_contain_text('17 项需关注')
            assert not page.locator('#mobile-warning-details').evaluate('element => element.open')
            assert page.locator('#mobile-warnings').text_content().count('needle-') == 17
            assert page.locator('#mobile-tasks .m-warn').count() == 17
        page.locator('#wc-prompt').fill('保留当前项目尚未发送的指令')
        page.locator('#task-browser-next').click()
        expect(page.locator('#task-browser-position')).to_contain_text('51–100')
        expect(page.locator('#tasks')).to_contain_text('needle-249')
        _apply(page, 'needle-000', order='oldest', limit=25)
        expect(page.locator('#tasks tr')).to_have_count(1)
        expect(page.locator('#mobile-tasks article')).to_have_count(1)
        expect(page.locator('#tasks')).to_contain_text(MARKUP)
        page.locator('#tasks tr button').first.evaluate('element => element.click()')
        expect(page.locator('#task-summary')).to_be_visible()
        expect(page.locator('#task-summary')).to_contain_text('needle-000')
        task_id = json.loads(page.locator('#detail').text_content())['task_id']
        detail = context.request.get(origin + '/api/tasks/' + task_id + '?source=' + source['source_id'],
                                     headers={'Authorization': 'Bearer ' + TOKEN})
        assert detail.status == 200 and detail.json()['task_id'] == task_id
        _apply(page, 'STRASSE', status='running', limit=25)
        expect(page.locator('#tasks tr')).to_have_count(25)
        expect(page.locator('#task-browser-position')).to_contain_text('/ 匹配 100')
        assert all('running' in row.inner_text() for row in page.locator('#tasks tr').all())
        _apply(page, 'no matching synthetic task')
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#task-browser-empty')).to_be_visible()
        page.locator('#task-browser-empty-reset').click()
        expect(page.locator('#tasks tr')).to_have_count(50)
        expect(page.locator('#wc-prompt')).to_have_value('保留当前项目尚未发送的指令')
        assert any(path.startswith('/api/task-browser?') for path in requests)
        assert not any(path.startswith('/api/tasks?') for path in requests)
        _privacy(page, errors)
        _screenshot(page, f'task-browse-{width}.png')
    finally:
        context.close()


def _wait(predicate, page):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if predicate():
            return
        page.wait_for_timeout(10)
    assert predicate(), 'controlled browser response was not held'


def _delay_query(page):
    held = {}

    def intercept(route):
        query = parse_qs(urlparse(route.request.url).query).get('q', [''])[0]
        if query == 'needle-000':
            held['response'], held['route'] = route.fetch(), route
        else:
            route.continue_()

    page.route('**/api/task-browser?*', intercept)
    return held


def test_real_browser_window_change_late_query_source_and_auth_fences(chrome, task_browse_server):
    context, page, errors = _open(chrome, task_browse_server, 390)
    _origin, handler, ledger, source, foreign, _requests = task_browse_server
    try:
        page.locator('#task-browser-next').click()
        expect(page.locator('#task-browser-position')).to_contain_text('51–100')
        with ledger.open('a') as target:
            target.write(json.dumps(_row(300), ensure_ascii=False) + '\n')
        page.locator('#refresh').click()
        expect(page.locator('#task-browser-notice')).to_contain_text('已回到首页')
        expect(page.locator('#task-browser-position')).to_contain_text('1–50')
        held = _delay_query(page)
        _apply(page, 'needle-000')
        _wait(lambda: 'route' in held, page)
        expect(page.locator('#tasks tr')).to_have_count(0)
        _apply(page, 'needle-001')
        expect(page.locator('#tasks tr')).to_have_count(1)
        expect(page.locator('#tasks')).to_contain_text('needle-001')
        try:
            held['route'].fulfill(response=held['response'])
        except PlaywrightError as error:
            assert 'handled' in str(error) or 'closed' in str(error) or 'canceled' in str(error)
        expect(page.locator('#tasks')).to_contain_text('needle-001')
        page.locator('#source').select_option(foreign['source_id'])
        expect(page.locator('#tasks tr')).to_have_count(0)
        page.locator('#task-browser-reset').click()
        expect(page.locator('#tasks')).to_contain_text('other project record')
        expect(page.locator('#wc-prompt')).to_be_disabled()
        page.locator('#source').select_option(source['source_id'])
        expect(page.locator('#tasks tr')).to_have_count(50)
        page.locator('#task-browser-query').fill('private unsubmitted search')
        handler.token = 'synthetic-revoked-browse-token'
        page.locator('#refresh').click()
        expect(page.locator('#connection')).to_contain_text('认证失败')
        expect(page.locator('#task-browser-query')).to_have_value('')
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#task-browser-next')).to_be_disabled()
        _privacy(page, errors)
    finally:
        context.close()


def test_real_browser_unapplied_query_survives_refresh_and_pagehide_clears(chrome, task_browse_server):
    context, page, errors = _open(chrome, task_browse_server, 1440)
    try:
        page.locator('#task-browser-controls').evaluate('element => element.open = true')
        page.locator('#task-browser-query').fill('unapplied private draft')
        page.locator('#refresh').click()
        expect(page.locator('#tasks tr')).to_have_count(50)
        expect(page.locator('#task-browser-query')).to_have_value('unapplied private draft')
        expect(page.locator('#task-browser-applied')).to_contain_text('草稿尚未应用')
        page.evaluate("dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}))")
        expect(page.locator('#task-browser-query')).to_have_value('')
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#mobile-tasks article')).to_have_count(0)
        _privacy(page, errors)
    finally:
        context.close()


def _layout_file(page):
    directory = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if directory:
        (Path(directory) / 'task-browse-geometry-390.json').write_text(json.dumps(_layout(page), ensure_ascii=False, indent=2))


def _layout(page):
    return page.evaluate("""() => Array.from(document.querySelectorAll(
      'body>h1,body>p,body>label,body>button,body>span,#connection-panel,#snapshot-metadata,'+
      '#task-browser-controls,#task-browser-page,#mobile-tasks-heading,#mobile-note,#mobile-warning-details'))
      .map(node => { const r=node.getBoundingClientRect(), c=getComputedStyle(node);
        return {id:node.id||node.tagName,top:r.y,height:r.height,margin:c.margin,padding:c.padding,
          font:c.fontSize,text:node.textContent.slice(0,100)}; }).filter(row=>row.height>0)""")


def _screenshot(page, filename, *, full_page=True):
    directory = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if directory:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target / filename), full_page=full_page)
