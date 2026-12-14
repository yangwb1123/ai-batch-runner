"""Real Chrome/TLS metadata-only task entry; synthetic issuer, no provider or live account."""
from dataclasses import replace
import os
from pathlib import Path
import re
import shutil
import threading
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

from pbatch.hub_http import HubHTTPServer
from pbatch.hub_store import HubStore
from pbatch.hub_web import HubWeb
from browser_hub_web import issuer_page, local_tls
from test_hub_auth import signed
from test_hub_web import web_env
from test_hub_web_read_grants import readers

SESSION_QUERY = 'existing Hub session'
NAME = f'<script>{SESSION_QUERY}</script>'
REPLACEMENT = 'NEWLY-AUTHORIZED-SESSION'


@pytest.fixture
def metadata_hub(tmp_path, web_env, signed, request):
    old, auth, transport, settings, _ = web_env
    old.close()
    mode = getattr(request, 'param', 'read_only')
    if mode == 'metadata_policy':
        auth = readers(signed[2])
        settings['web']['control'] = True
    if mode == 'paged':
        auth.grants[0] = replace(auth.grants[0], instances=frozenset({'alpha', 'gamma'}))
    store = HubStore(tmp_path / 'metadata.sqlite3')
    sessions = {}
    for instance, name in [('alpha', NAME), ('private-beta', 'PRIVATE-UNAUTHORIZED-SESSION'), ('gamma', REPLACEMENT)]:
        registered = store.register_instance('team', instance, {'boot_id': 'metadata-' + instance})
        session = {'local_session_id': 'existing', 'name': name, 'project_id': 'existing-project', 'status': 'idle'}
        row = store.upsert_session('team', instance, registered['generation'], session)
        sessions[instance] = row['session_id']
        if mode == 'paged' and instance in {'alpha', 'gamma'}:
            for index in range(20):
                store.upsert_session('team', instance, registered['generation'], {
                    **session, 'local_session_id': f'copy-{index}', 'name': f'{name} {index}'})
    server = HubHTTPServer(('127.0.0.1', 0), store, auth, tls_context=local_tls(tmp_path))
    origin = f'https://127.0.0.1:{server.server_port}'
    settings['web']['public_origin'], settings['allowed_origins'] = origin, [origin]
    server.web = HubWeb(settings, auth, transport=transport)
    server.allowed_origins = frozenset([origin])
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield origin, server, sessions['alpha']
    finally:
        server.shutdown(); server.server_close(); server.web.close()
        worker.join(timeout=5)
        assert not worker.is_alive()
        store.close()


@pytest.fixture
def metadata_page(metadata_hub, request, tmp_path):
    origin, server, session = metadata_hub
    width, height = getattr(request, 'param', (1440, 1000))
    executable = shutil.which('google-chrome') or shutil.which('chromium')
    assert executable, 'Chrome is required for this explicit browser check'
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=executable, headless=True, chromium_sandbox=True)
        context = browser.new_context(ignore_https_errors=True, viewport={'width': width, 'height': height})
        context.route('https://identity.test/**', issuer_page)
        page, errors, requests = context.new_page(), [], []
        page.on('pageerror', lambda error: errors.append(type(error).__name__))
        page.on('console', lambda item: errors.append('CSP rejection')
                if item.type == 'error' and 'Content Security Policy' in item.text else None)
        page.on('request', lambda item: requests.append((item.method, urlsplit(item.url).path))
                if '/web/api/' in item.url else None)
        try:
            page.goto(origin)
            page.get_by_role('button', name='使用 Snaplink 登录').click()
            page.get_by_role('button', name='Synthetic issuer approval').click()
            page.get_by_role('button', name='Agent 任务', exact=True).click()
            yield page, context, origin, server, session, requests
            assert not errors
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        finally:
            target = Path(os.environ.get('PBATCH_WEB_BROWSER_ARTIFACTS', str(tmp_path)))
            target.mkdir(parents=True, exist_ok=True)
            name = re.sub(r'[^a-zA-Z0-9_-]', '_', request.node.name)
            page.screenshot(path=str(target / f'{name}-{width}.png'), full_page=True)
            context.close(); browser.close()


@pytest.mark.parametrize('metadata_hub', ['read_only', 'metadata_policy'], indirect=True)
@pytest.mark.parametrize('metadata_page', [(1440, 1000), (390, 844)], indirect=True)
def test_existing_metadata_is_visible_without_task_content_or_controls(metadata_page):
    page, context, origin, _, session, requests = metadata_page
    panel = page.get_by_role('region', name='Hub 会话元数据', exact=True)
    expect(panel).to_contain_text(NAME)
    expect(panel).to_contain_text('existing-project')
    expect(panel).to_contain_text('当前窗口最多 100 条')
    expect(panel).to_contain_text('abr web')
    assert panel.locator('script').count() == 0
    assert 'PRIVATE-UNAUTHORIZED-SESSION' not in page.locator('body').inner_text()
    for label in ['新建任务', '发送指令', '请求取消活动轮次']:
        assert page.get_by_role('button', name=label, exact=True).count() == 0
    assert page.get_by_label('任务对话', exact=True).count() == 0
    page.goto(origin + '/#tasks/' + session)
    expect(panel).to_contain_text('当前链接指向任务详情')
    expect(panel).to_contain_text(NAME)
    assert page.get_by_label('任务对话', exact=True).count() == 0
    allowed = {'/web/api/access', '/web/api/instances', '/web/api/sessions'}
    assert requests and all(method == 'GET' and path in allowed for method, path in requests)
    assert context.request.get(origin + '/web/api/sessions/' + session).status == 403
    assert context.request.get(origin + '/web/api/task-sessions').status == 403


@pytest.mark.parametrize('metadata_hub', ['read_only', 'metadata_policy'], indirect=True)
@pytest.mark.parametrize(('view_name', 'metadata_page'), [
    pytest.param('工作台', (1440, 1000), id='overview-desktop'),
    pytest.param('会话记录', (390, 844), id='sessions-mobile'),
], indirect=['metadata_page'])
def test_metadata_session_row_opens_exact_task_record_without_content_requests(metadata_page, view_name):
    page, _, origin, _, session, _ = metadata_page
    navigation = page.get_by_role('navigation', name='工作台导航', exact=True)
    navigation.get_by_role('button', name=view_name, exact=True).click()
    expect(page.get_by_role('heading', name=view_name, level=1, exact=True)).to_be_visible()
    table = page.get_by_role('region', name='会话记录表格', exact=True)
    row = table.get_by_role('row').filter(has_text=NAME)
    link = row.get_by_role('link', name=f'打开任务记录 {session}', exact=True)
    target = f'#tasks/{session}'
    expect(link).to_be_visible(timeout=2500)
    expect(link).to_have_text('打开任务记录')
    expect(link).to_have_attribute('href', target)
    expect(table.get_by_role('link', name=re.compile(r'^打开任务记录 '))).to_have_count(1)
    expect(table).not_to_contain_text('PRIVATE-UNAUTHORIZED-SESSION')

    requests = []
    page.on('request', lambda item: requests.append((item.method, urlsplit(item.url).path))
            if item.url.startswith(origin + '/') else None)
    link.click()
    expect(page).to_have_url(origin + '/' + target)
    panel = page.get_by_role('region', name='Hub 会话元数据', exact=True)
    expect(panel).to_contain_text('当前链接指向任务详情')
    expect(panel).to_contain_text('仅查看元数据')
    expect(panel).to_contain_text(NAME)
    expect(panel).not_to_contain_text('PRIVATE-UNAUTHORIZED-SESSION')
    expect(page.get_by_label('任务对话', exact=True)).to_have_count(0)
    allowed = {'/web/api/access', '/web/api/instances', '/web/api/sessions'}
    assert all(method == 'GET' and path in allowed for method, path in requests), requests


def hold_session_directory_on_return(page, origin, return_to_list):
    held = []

    def hold_return_read(route):
        if page.url.endswith('/#sessions'):
            held.append(route)
        else:
            route.continue_()

    page.route(origin + '/web/api/sessions?*', hold_return_read)
    with page.expect_request(lambda item: urlsplit(item.url).path == '/web/api/sessions'):
        return_to_list()
    return held


def open_session_from_second_page(page):
    paging = page.get_by_role('navigation', name='会话记录分页', exact=True)
    links = page.get_by_role('link', name=re.compile(r'^打开任务记录 '))
    expect(paging).to_contain_text('第 1 / 2 页', timeout=2500)
    expect(links).to_have_count(20)
    paging.get_by_role('button', name='下一页', exact=True).click()
    expect(paging).to_contain_text('第 2 / 2 页')
    expect(links).to_have_count(1)
    target = links.get_attribute('href')
    assert target and re.fullmatch(r'#tasks/[^/]+', target)
    links.click()
    return target


@pytest.mark.parametrize('metadata_hub', ['paged'], indirect=True)
@pytest.mark.parametrize('return_method', ['browser-back', 'return-button'])
def test_browser_back_drops_filter_and_old_session_when_metadata_grant_changes(metadata_page, return_method):
    page, _, origin, server, _, _ = metadata_page
    page.get_by_role('button', name='会话记录', exact=True).click()
    requests = []
    page.on('request', lambda item: requests.append((item.method, urlsplit(item.url).path))
            if item.url.startswith(origin + '/') else None)
    search = page.get_by_role('searchbox', name='筛选已读取窗口', exact=True)
    search.fill(SESSION_QUERY)
    instance_filter = page.get_by_role('combobox', name='筛选会话实例', exact=True)
    state_filter = page.get_by_role('combobox', name='筛选会话状态', exact=True)
    default_instance = instance_filter.input_value(timeout=2500)
    default_state = state_filter.input_value()
    instance_filter.select_option(label='alpha')
    state_filter.select_option(label='空闲')
    target = open_session_from_second_page(page)
    expect(page).to_have_url(origin + '/' + target)
    panel = page.get_by_role('region', name='Hub 会话元数据', exact=True)
    expect(panel).to_contain_text('当前链接指向任务详情')
    expect(panel).to_contain_text(NAME)
    expect(panel.locator('tbody tr')).to_have_count(42)
    expect(panel.get_by_role('navigation', name='会话记录分页', exact=True)).to_have_count(0)
    expect(page.get_by_label('任务对话', exact=True)).to_have_count(0)

    server.auth.grants[0] = replace(server.auth.grants[0], instances=frozenset({'gamma'}))
    return_button = page.get_by_role('button', name='返回会话列表', exact=True)
    held = hold_session_directory_on_return(page, origin, return_button.click if return_method == 'return-button' else page.go_back)
    expect(page).to_have_url(origin + '/#sessions')
    expect(search).to_have_value('')
    expect(page.locator(f'a[href="{target}"]')).to_have_count(0)
    assert held, 'return must wait for a fresh session directory read'
    for route in held:
        route.continue_()

    table = page.get_by_role('region', name='会话记录表格', exact=True)
    expect(table).to_contain_text(REPLACEMENT)
    expect(table).not_to_contain_text(SESSION_QUERY)
    expect(table).not_to_contain_text('PRIVATE-UNAUTHORIZED-SESSION')
    expect(table.locator(f'a[href="{target}"]')).to_have_count(0)
    expect(page.get_by_role('navigation', name='会话记录分页', exact=True)).to_contain_text('第 1 / 2 页')
    expect(search).to_have_value('')
    expect(instance_filter).to_have_value(default_instance)
    expect(instance_filter.get_by_role('option', name='alpha', exact=True, include_hidden=True)).to_have_count(0)
    expect(state_filter).to_have_value(default_state)
    expect(table.locator('a:focus')).to_have_count(0)
    assert all(method == 'GET' and path in {'/web/api/access', '/web/api/instances', '/web/api/sessions'}
               for method, path in requests), requests


@pytest.mark.parametrize('metadata_hub', ['read_only', 'metadata_policy'], indirect=True)
def test_revocation_clears_the_existing_metadata_window(metadata_page):
    page, _, _, server, _, _ = metadata_page
    panel = page.get_by_role('region', name='Hub 会话元数据', exact=True)
    expect(panel).to_contain_text(NAME)
    server.auth.grants.clear()
    server.auth.web_read_grants.clear()
    page.get_by_role('button', name='刷新任务现场', exact=True).click()
    expect(panel).to_have_count(0)
    expect(page.locator('body')).not_to_contain_text(NAME)
