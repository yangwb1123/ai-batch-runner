"""Explicit Chrome UI checks; local Hub/TLS, synthetic issuer or UI API responses.

Never real Snaplink/FRP/production acceptance. Run alongside browser_hub_web.py.
"""
import json
import os
from pathlib import Path
import shutil
from urllib.parse import quote

import pytest
from playwright.sync_api import expect, sync_playwright

from browser_hub_web import browser_hub
from test_hub_auth import signed
from test_hub_web import web_env


@pytest.fixture
def ui(browser_hub):
    origin, _ = browser_hub
    errors = []
    executable = shutil.which('google-chrome') or shutil.which('chromium')
    assert executable, 'Chrome is required; this smoke does not silently skip'
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=executable, headless=True, chromium_sandbox=True)
        context = browser.new_context(ignore_https_errors=True, viewport={'width': 1440, 'height': 1000})
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(type(error).__name__))
        page.on('console', lambda message: errors.append(message.text[:240])
                if message.type == 'error' and 'Content Security Policy' in message.text else None)
        yield page, context, origin, errors
        context.close()
        browser.close()
    assert not errors, errors


def screenshot(page, name, tmp_path):
    target = Path(os.environ.get('PBATCH_WEB_BROWSER_ARTIFACTS', str(tmp_path)))
    target.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(target / name), full_page=True)


def test_iris_styles_theme_keyboard_and_login_state_under_actual_csp(ui, tmp_path):
    page, _, origin, errors = ui
    page.goto(origin)
    expect(page.locator('#notice')).to_contain_text('当前数据不可用')
    expect(page.locator('h1')).to_contain_text('工作台')
    expect(page.locator('[data-iris-card]')).to_be_visible()
    assert page.locator('[data-iris-icon]').count() >= 8
    expect(page.locator('body')).to_have_css('background-color', 'rgb(245, 246, 250)')
    page.keyboard.press('Tab')
    expect(page.locator('.skip-link')).to_be_focused()
    page.keyboard.press('Enter')
    expect(page.locator('main')).to_be_focused()
    page.get_by_role('button', name='切换深色主题').click()
    expect(page.locator('body')).to_have_css('background-color', 'rgb(20, 23, 34)')
    page.get_by_role('button', name='切换浅色主题').click()
    expect(page.locator('body')).to_have_css('background-color', 'rgb(245, 246, 250)')
    assert page.locator('input[type=password]').count() == 0
    assert not errors
    screenshot(page, 'abr-desktop-login.png', tmp_path)


def synthetic_data(route, mode):
    instances = [{'instance_id': 'alpha', 'name': '本地研发实例', 'project_id': 'abr', 'online': True, 'last_seen': 1700000000}]
    sessions = [{'session_id': 'session-1', 'instance_id': 'alpha', 'name': '<script>untrusted</script>', 'status': 'idle', 'updated_at': 1700000000}]
    status = 403 if mode['value'] == 'forbidden' and '/sessions?' in route.request.url else 200
    rows = instances if '/instances?' in route.request.url else sessions
    if mode['value'] == 'long':
        instances[0]['name'] = '超长名称' * 200
        instances[0]['project_id'] = 'project/' * 80
    if mode['value'] == 'empty':
        rows = []
    body = {'error': {'code': 'forbidden'}} if status == 403 else {'data': rows}
    route.fulfill(status=status, content_type='application/json', body=json.dumps(body))


def test_window_filter_text_safety_and_partial_failure_cleanup(ui, tmp_path):
    page, context, origin, _ = ui
    mode = {'value': 'ready'}
    context.route(origin + '/web/api/**', lambda route: synthetic_data(route, mode))
    page.goto(origin)
    expect(page.locator('#notice')).to_contain_text('已读取授权窗口')
    expect(page.locator('#sessions')).to_contain_text('<script>untrusted</script>')
    assert page.locator('#sessions script').count() == 0
    screenshot(page, 'abr-desktop-window.png', tmp_path)
    page.get_by_role('button', name='授权实例', exact=True).click()
    page.get_by_role('searchbox', name='筛选已读取窗口').fill('not-present')
    expect(page.locator('#instances')).to_contain_text('没有匹配的实例')
    page.get_by_role('searchbox', name='筛选已读取窗口').fill('alpha')
    expect(page.locator('#instances')).to_contain_text('alpha')
    mode['value'] = 'forbidden'
    page.locator('#refresh').click()
    expect(page.locator('#notice')).to_contain_text('当前数据不可用')
    expect(page.locator('#instances')).to_contain_text('实例数据尚不可用')
    assert 'alpha' not in page.locator('#instances').inner_text()
    mode['value'] = 'empty'
    page.locator('#refresh').click()
    expect(page.locator('#notice')).to_contain_text('实例 0，会话 0')
    expect(page.locator('#instances')).to_contain_text('没有匹配的实例')
    page.get_by_role('searchbox', name='筛选已读取窗口').fill('')
    expect(page.locator('#instances')).to_contain_text('授权窗口暂无实例')
    expect(page.locator('#notice')).not_to_contain_text('当前数据不可用')


@pytest.mark.parametrize('mode', ['empty', 'long'])
def test_mobile_navigation_no_document_overflow_and_real_empty_state(ui, tmp_path, mode):
    page, context, origin, _ = ui
    context.route(origin + '/web/api/**', lambda route: synthetic_data(route, {'value': mode}))
    page.set_viewport_size({'width': 375, 'height': 900})
    page.goto(origin)
    expect(page.locator('#notice')).to_contain_text('已读取授权窗口')
    assert page.locator('html').evaluate('(element) => element.scrollWidth <= window.innerWidth')
    for name in ('工作台', '授权实例', '会话记录'):
        page.get_by_role('button', name=name, exact=True).click()
        expect(page.locator('h1')).to_contain_text(name)
    page.get_by_role('button', name='工作台', exact=True).click()
    assert page.locator('html').evaluate('(element) => element.scrollWidth <= window.innerWidth')
    if mode == 'empty':
        expect(page.locator('h2#read-title')).to_contain_text('登录已验证')
    else:
        expect(page.locator('#instances')).to_contain_text('alpha')
        assert len(page.locator('#instances .record-meta').inner_text()) == 256
    screenshot(page, 'abr-mobile-' + mode + '.png', tmp_path)


OVERVIEW_ENTRIES = (
    ('本机任务', '查看本机任务'),
    ('Agent 任务', '管理 Agent 任务'),
    ('授权实例', '查看授权实例'),
    ('会话记录', '查看会话记录'),
)


def overview_fixture_records(route):
    instances = '/instances?' in route.request.url
    rows = []
    for index in range(12):
        if instances:
            rows.append({'instance_id': f'instance-{index:02d}', 'name': '较长的实例名称 ' * 20,
                         'project_id': 'overview-project', 'online': True, 'last_seen': 1700000000})
        else:
            rows.append({'session_id': f'session-{index:02d}', 'instance_id': f'instance-{index:02d}',
                         'name': '较长的会话名称 ' * 20, 'status': 'idle', 'updated_at': 1700000000})
    route.fulfill(status=200, content_type='application/json', body=json.dumps({'data': rows}))


def browser_rect(locator):
    return locator.evaluate('element => { const r = element.getBoundingClientRect(); return r.toJSON() }')


def assert_overview_grid(cards, columns):
    rows = [cards[start:start + columns] for start in range(0, len(cards), columns)]
    for row in rows:
        assert all(abs(card['top'] - row[0]['top']) <= 1 for card in row), row
        assert all(left['right'] <= right['left'] + 1 for left, right in zip(row, row[1:])), row
    if len(rows) == 2:
        assert max(card['bottom'] for card in rows[0]) <= rows[1][0]['top'] + 1, rows
        assert all(abs(top['left'] - bottom['left']) <= 1 for top, bottom in zip(*rows)), rows


def assert_overview_bounds(page, view, cards, title, mobile):
    main = browser_rect(view)
    viewport = page.evaluate('() => ({width: innerWidth, height: innerHeight, scroll: scrollY})')
    assert viewport['scroll'] == 0 and view.evaluate('element => element.scrollTop') == 0
    assert 0 <= main['top'] < main['bottom'] <= viewport['height'] + 1, main
    if mobile:
        bar = browser_rect(page.get_by_role('complementary', name='工作台侧栏', exact=True))
        assert main['bottom'] <= bar['top'] + 1 and bar['bottom'] <= viewport['height'] + 1, (main, bar)
    for rect in [*cards, title]:
        assert rect['width'] > 0 and rect['height'] > 0, rect
        assert max(0, main['left']) <= rect['left'] + 1, (rect, main)
        assert rect['right'] <= min(main['right'], viewport['width']) + 1, (rect, main)
        assert main['top'] <= rect['top'] + 1 and rect['bottom'] <= main['bottom'] + 1, (rect, main)
    assert max(card['bottom'] for card in cards) <= title['top'] + 1, (cards, title)


def assert_overview_scrolls_inside_main(page, view):
    assert page.evaluate('() => document.scrollingElement.scrollHeight <= innerHeight + 1')
    assert view.evaluate('element => element.scrollHeight > element.clientHeight')
    view.evaluate("element => element.scrollTo({top: element.scrollHeight, behavior: 'instant'})")
    assert view.evaluate('element => element.scrollTop > 0')
    assert page.evaluate('() => scrollY === 0 && document.scrollingElement.scrollHeight <= innerHeight + 1')
    view.evaluate("element => element.scrollTo({top: 0, behavior: 'instant'})")


@pytest.mark.parametrize(('width', 'height', 'columns'), [(1440, 760, 4), (390, 667, 2), (320, 480, 2)])
def test_overview_launch_cards_and_hub_heading_fit_before_internal_scroll(ui, tmp_path, width, height, columns):
    page, context, origin, _ = ui
    for kind in ('instances', 'sessions'):
        context.route(origin + f'/web/api/{kind}?*', overview_fixture_records)
    page.set_viewport_size({'width': width, 'height': height})
    page.goto(origin)
    expect(page.locator('#notice')).to_contain_text('已读取授权窗口')
    launch = page.get_by_role('region', name='任务入口', exact=True)
    expect(launch.get_by_role('article')).to_have_count(4, timeout=2500)
    view = page.locator('main.main-view')
    cards = [launch.get_by_role('article').filter(has=page.get_by_role('heading', name=heading, exact=True))
             for heading, _ in OVERVIEW_ENTRIES]
    title = view.get_by_role('heading', name='Hub 授权记录', exact=True)
    rects = [browser_rect(card) for card in cards]
    assert_overview_grid(rects, columns)
    assert_overview_bounds(page, view, rects, browser_rect(title), columns == 2)
    screenshot(page, f'abr-overview-launch-{width}x{height}.png', tmp_path)
    assert_overview_scrolls_inside_main(page, view)

    navigation = page.get_by_role('navigation', name='工作台导航', exact=True)
    for card, (heading, action) in zip(cards, OVERVIEW_ENTRIES):
        card.get_by_role('button', name=action, exact=True).click()
        expect(page.get_by_role('heading', name=heading, level=1, exact=True)).to_be_visible()
        navigation.get_by_role('button', name='工作台', exact=True).click()
        expect(page.get_by_role('heading', name='工作台', level=1, exact=True)).to_be_visible()


def test_workbench_history_restores_bare_root_and_top_without_losing_subpage_anchors(ui):
    page, context, origin, _ = ui
    for kind in ('instances', 'sessions'):
        context.route(origin + f'/web/api/{kind}?*', overview_fixture_records)
    page.set_viewport_size({'width': 390, 'height': 667})
    page.goto(origin)
    root = origin + '/'
    expect(page).to_have_url(root)
    overview = page.get_by_role('heading', name='工作台', level=1, exact=True)
    sessions = page.get_by_role('heading', name='会话记录', level=1, exact=True)
    view = page.locator('main.main-view')
    navigation = page.get_by_role('navigation', name='工作台导航', exact=True)
    workbench = navigation.get_by_role('button', name='工作台', exact=True)
    expect(overview).to_be_visible()
    page.get_by_role('button', name='查看会话记录', exact=True).click()
    expect(page).to_have_url(root + '#sessions')
    expect(sessions).to_be_visible()

    page.go_back()
    expect(page).to_have_url(root)
    expect(overview).to_be_visible(timeout=2500)
    expect(view).to_have_js_property('scrollTop', 0)
    page.go_forward()
    expect(page).to_have_url(root + '#sessions')
    expect(sessions).to_be_visible()
    page.locator('.skip-link').focus()
    page.keyboard.press('Enter')
    expect(page).to_have_url(root + '#main')
    expect(page.locator('main')).to_be_focused()
    expect(sessions).to_be_visible()
    page.evaluate("location.hash = '#account'")
    expect(page).to_have_url(root + '#account')
    expect(sessions).to_be_visible()

    workbench.click()
    expect(overview).to_be_visible()
    expect(page.locator('#notice')).to_contain_text('已读取授权窗口')
    view.evaluate("element => element.scrollTo({top: element.scrollHeight, behavior: 'instant'})")
    assert view.evaluate('element => element.scrollTop > 0')
    workbench.click()
    expect(view).to_have_js_property('scrollTop', 0, timeout=2500)


def test_session_row_links_use_exact_encodable_metadata_ids(ui):
    page, context, origin, _ = ui
    names = [('public 会话%42', 'Encodable session'), ('legacy/session', 'Legacy slash'),
             ('legacy-\ud800', 'Legacy invalid Unicode')]
    sessions = [{'session_id': session, 'instance_id': 'alpha', 'name': name, 'status': 'idle', 'updated_at': 1700000000}
                for session, name in names]
    context.route(origin + '/web/api/instances?*', lambda route: synthetic_data(route, {'value': 'ready'}))
    context.route(origin + '/web/api/sessions?*', lambda route: route.fulfill(
        status=200, content_type='application/json', body=json.dumps({'data': sessions})))

    page.goto(origin)
    table = page.get_by_role('region', name='会话记录表格', exact=True)
    for _, name in names:
        expect(table.get_by_text(name, exact=True)).to_be_visible()
    link = table.get_by_role('link', name='打开任务记录 ' + names[0][0], exact=True)
    expect(table.get_by_role('link')).to_have_count(1)
    expect(link).to_have_attribute('href', '#tasks/' + quote(names[0][0], safe=''))
