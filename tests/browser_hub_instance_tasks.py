"""Actual Chrome instance to task/history flow; synthetic issuer/provider only."""
import re

import pytest
from playwright.sync_api import expect

from browser_hub_web_support import controlled_hub, task_page, create_task, send_prompt
from browser_hub_web_metadata import metadata_hub, metadata_page
from browser_hub_web_catalog import catalog, task_rows, seed_catalog
from browser_hub_web_follow import browser_posts
from browser_hub_web_history import finish_prompt
from test_hub_auth import signed
from test_hub_web import web_env
from test_hub_task_sessions import turn


def recorded_turn(store, row, state, key):
    with store._write() as connection:
        connection.execute('UPDATE hub_sessions SET controllable=1 WHERE session_id=?', (row['session_id'],))
    turn(store, row, state, key)
    with store._write() as connection:
        connection.execute('UPDATE hub_sessions SET controllable=0 WHERE session_id=?', (row['session_id'],))


def open_instance(page, instance):
    page.get_by_role('button', name='授权实例', exact=True).click()
    page.get_by_role('button', name='查看实例任务 ' + instance, exact=True).click()


@pytest.mark.parametrize('task_page', [(1440, 1000), (390, 844)], indirect=True)
def test_instance_opens_its_tasks_and_history_preserving_current_draft(task_page, web_env):
    page, _, store, runtimes = task_page
    selected = create_task(page, store, 'keep-current-draft')
    draft = 'private draft retained while browsing another instance'
    page.get_by_label('发送下一条指令').fill(draft)
    records = seed_catalog(store, web_env[1], names=['recorded-failure', 'recorded-success', 'never-started'])
    for row, state in zip(records, ['failed', 'completed']):
        recorded_turn(store, row, state, 'history-' + state)
    writes = []
    page.on('request', lambda request: writes.append(request.url) if request.method == 'POST' else None)
    open_instance(page, 'catalog')
    expect(catalog(page).get_by_label('项目实例', exact=True)).to_have_value('catalog')
    expect(task_rows(page).get_by_role('button')).to_have_count(3)
    expect(page.get_by_label('发送下一条指令')).to_have_value(draft)
    page.get_by_role('navigation', name='任务与历史').get_by_role('button', name='历史任务', exact=True).click()
    expect(task_rows(page).get_by_role('button')).to_have_count(2)
    expect(task_rows(page)).to_contain_text('recorded-failure')
    expect(task_rows(page)).to_contain_text('recorded-success')
    expect(task_rows(page)).not_to_contain_text('never-started')
    page.get_by_role('navigation', name='任务与历史').get_by_role('button', name='当前任务', exact=True).click()
    expect(task_rows(page).get_by_role('button')).to_have_count(0)
    expect(page.get_by_label('发送下一条指令')).to_have_value(draft)
    assert page.url.endswith('#tasks/' + selected)
    assert writes == [] and runtimes[0].prompts == []


@pytest.mark.parametrize('metadata_page', [(1440, 1000), (390, 844)], indirect=True)
def test_instance_without_task_authority_only_opens_its_metadata(metadata_page):
    page, _, _, _, _, requests = metadata_page
    open_instance(page, 'alpha')
    panel = page.get_by_role('region', name='Hub 会话元数据', exact=True)
    expect(panel).to_contain_text('alpha')
    expect(panel).to_contain_text('当前实例')
    assert page.get_by_label('任务对话', exact=True).count() == 0
    assert page.get_by_role('button', name='发送指令', exact=True).count() == 0
    allowed = {'/web/api/access', '/web/api/instances', '/web/api/sessions'}
    assert all(method == 'GET' and path in allowed for method, path in requests)


def test_offline_instance_history_is_readable_without_executing(task_page, web_env):
    page, _, store, runtimes = task_page
    records = seed_catalog(store, web_env[1], names=['offline-history'])
    recorded_turn(store, records[0], 'failed', 'offline-failed')
    with store._write() as connection:
        connection.execute("UPDATE hub_instances SET last_seen=0 WHERE instance_id='catalog'")
    writes = []
    page.on('request', lambda request: writes.append(request.url) if request.method == 'POST' else None)
    open_instance(page, 'catalog')
    page.get_by_role('navigation', name='任务与历史').get_by_role('button', name='历史任务', exact=True).click()
    expect(task_rows(page)).to_contain_text('offline-history')
    task_rows(page).get_by_role('button', name='offline-history', exact=True).click()
    expect(page).to_have_url(re.compile(r'#tasks/' + records[0]['session_id'] + '$'))
    expect(page.get_by_label('任务对话', exact=True)).to_contain_text('执行失败')
    expect(page.get_by_label('任务对话', exact=True)).to_contain_text('[REDACTED]')
    assert 'private-prompt' not in page.get_by_label('任务对话', exact=True).inner_text()
    expect(page.get_by_role('button', name='发送指令', exact=True)).to_be_disabled()
    page.get_by_label('发送下一条指令').fill('offline draft stays in this browser')
    expect(page.get_by_role('button', name='发送指令', exact=True)).to_be_disabled()
    assert writes == [] and runtimes == []


def test_instance_navigation_preserves_unknown_submission_and_does_not_queue_filter(task_page, web_env):
    page, context, store, runtimes = task_page
    selected = create_task(page, store, 'uncertain-instance-navigation')
    seed_catalog(store, web_env[1], names=['other-instance'])
    pattern = '**/web/api/sessions/' + selected + '/turns'
    sent = []

    def lose_response(route):
        sent.append((route.request.post_data, route.request.headers.get('idempotency-key')))
        response = route.fetch()
        assert response.status == 202
        route.abort('failed')

    context.route(pattern, lose_response)
    send_prompt(page, store, runtimes, selected, 'execute this exact instruction once')
    expect(page.get_by_role('alert').filter(has_text='提交结果未知')).to_be_visible()
    open_instance(page, 'catalog')
    expect(page.get_by_role('status').filter(has_text='先前提交结果未知')).to_be_visible()
    expect(catalog(page).get_by_label('项目实例', exact=True)).to_have_value('')
    expect(page.get_by_role('navigation', name='任务与历史').get_by_role('button', name='历史任务', exact=True)).to_be_disabled()
    expect(page.get_by_label('发送下一条指令')).to_have_value('execute this exact instruction once')
    assert len(sent) == 1 and runtimes[0].prompts == ['execute this exact instruction once']
    context.unroute(pattern, lose_response)


def open_session_record(page, name, session, turn, reply, other_reply):
    table = page.get_by_role('region', name='会话记录表格', exact=True)
    row = table.get_by_role('row').filter(has=page.get_by_text(name, exact=True))
    expect(row).to_contain_text(session)
    link = row.get_by_role('link', name=f'打开任务记录 {session}', exact=True)
    expect(link).to_have_attribute('href', f'#tasks/{session}', timeout=2500)
    expect(link).to_have_text('打开任务记录')
    link.click()
    expect(page).to_have_url(re.compile(rf'#tasks/{re.escape(session)}$'))
    details = page.locator('.task-detail-heading').get_by_role('heading', name=name, exact=True)
    expect(details).to_be_visible()
    conversation = page.get_by_label('任务对话', exact=True)
    expect(conversation).to_contain_text(turn)
    expect(conversation).to_contain_text(reply)
    expect(conversation).not_to_contain_text(other_reply)


@pytest.mark.parametrize('task_page', [(1440, 760), (390, 667)], indirect=True)
def test_open_exact_sessions_from_overview_and_directory_then_back(task_page):
    page, _, store, runtimes = task_page
    first_name, second_name = 'overview-source-session', 'directory-source-session'
    first_reply, second_reply = 'Actual reply tied to the overview session', 'Actual reply tied to the directory session'
    first = create_task(page, store, first_name)
    first_turn = finish_prompt(page, store, runtimes, first, 'instruction for the overview session', first_reply)
    second = create_task(page, store, second_name)
    second_turn = finish_prompt(page, store, runtimes, second, 'instruction for the directory session', second_reply)
    writes = browser_posts(page)

    page.get_by_role('navigation', name='工作台导航', exact=True).get_by_role('button', name='工作台', exact=True).click()
    overview = page.get_by_role('heading', name='工作台', level=1, exact=True)
    expect(overview).to_be_visible()
    overview_url = page.url
    expect(page.get_by_role('navigation', name='会话记录分页', exact=True)).to_have_count(0)
    open_session_record(page, first_name, first, first_turn, first_reply, second_reply)
    expect(page.get_by_role('button', name='返回会话列表', exact=True)).to_have_count(0)
    page.go_back()
    expect(page).to_have_url(overview_url)
    expect(overview).to_be_visible()

    page.get_by_role('button', name='查看会话记录', exact=True).click()
    directory = page.get_by_role('heading', name='会话记录', level=1, exact=True)
    expect(directory).to_be_visible()
    directory_url = page.url
    open_session_record(page, second_name, second, second_turn, second_reply, first_reply)
    page.go_back()
    expect(page).to_have_url(directory_url)
    expect(directory).to_be_visible()
    expect(page.get_by_role('region', name='会话记录表格', exact=True)).to_contain_text(second_name)
    assert writes == [] and [len(runtime.prompts) for runtime in runtimes] == [1, 1]


def directory_links(table):
    return table.get_by_role('link', name=re.compile(r'^打开任务记录 '))


def position_directory_link(table, store, records):
    links = directory_links(table)
    expect(links).to_have_count(20)
    href = links.nth(12).get_attribute('href')
    session = href.removeprefix('#tasks/')
    record = next(row for row in records if row['session_id'] == session)
    recorded_turn(store, record, 'completed', 'session-return-record')
    link = table.get_by_role('link', name=f'打开任务记录 {session}', exact=True)
    assert link.evaluate('element => element.getBoundingClientRect().top > innerHeight')
    link.evaluate("""element => {
      element.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
      const main = element.closest('main');
      const scroller = /^(auto|scroll)$/.test(getComputedStyle(main).overflowY) ? main : document.scrollingElement;
      scroller.scrollBy({top: -80, behavior: 'instant'});
    }""")
    expect(link).to_be_in_viewport()
    return record, link, link.bounding_box()['y']


def browser_filter_storage(page):
    return page.evaluate('() => [Object.entries(localStorage), Object.entries(sessionStorage)]')


def return_from_session_task(page, task_url, return_mode):
    if return_mode == 'back':
        page.go_back()
        return

    page.get_by_role('tab', name='轮次记录', exact=True).click()
    rounds = page.get_by_role('list', name='轮次记录', exact=True)
    rounds.get_by_role('button', name=re.compile(r'^查看轮次 ')).click()
    expect(page).to_have_url(re.compile(re.escape(task_url) + r'/turns/[^/]+$'))
    length = page.evaluate('history.length')
    with page.expect_response(lambda response: response.request.method == 'GET' and response.status == 200
                              and response.url.split('?', 1)[0].endswith('/web/api/sessions')):
        page.get_by_role('button', name='返回会话列表', exact=True).click(timeout=2500)
    assert page.evaluate('history.length') == length + 1


def set_fixture_session_status(store, records, status):
    with store._write() as conn:
        conn.executemany('UPDATE hub_sessions SET status=? WHERE tenant=? AND session_id=?',
                         [(status, row['tenant'], row['session_id']) for row in records])


def seed_session_filter_directory(store, auth, term):
    records = seed_catalog(store, auth, names=[f'{term}-{index:02d}' for index in range(64)] + ['unrelated-entry'])
    before_selection = sorted(records[:-1], key=lambda row: row['session_id'])[:20]
    set_fixture_session_status(store, before_selection, 'failed')
    generations = {row['instance_id']: row['generation'] for row in store.instances('team')}
    for instance, status, suffix in [('alpha', 'idle', 'other-instance'), ('catalog', 'failed', 'other-status')]:
        store.upsert_session('team', instance, generations[instance], {
            'local_session_id': f'filter-{suffix}', 'name': f'{term}-{suffix}',
            'project_id': 'session-filter-project', 'status': status, 'controllable': False,
        })
    return records, before_selection


def expect_session_matches(page, matched):
    expect(page.get_by_text(f'匹配 {matched} / 67 条会话', exact=True)).to_be_visible()


def apply_session_directory_filters(page, search, term):
    instance = page.get_by_label('筛选会话实例', exact=True)
    status = page.get_by_label('筛选会话状态', exact=True)
    expect(instance).to_be_enabled(timeout=2500)
    defaults = (instance.input_value(), status.input_value())
    search.fill(term)
    expect_session_matches(page, 66)
    instance.select_option(label='catalog')
    expect_session_matches(page, 65)
    status.select_option(label='空闲')
    expect_session_matches(page, 44)
    return instance, status, defaults


def exercise_directory_paging(pager, table, search, term):
    previous = pager.get_by_role('button', name='上一页', exact=True)
    following = pager.get_by_role('button', name='下一页', exact=True)
    expect(pager).to_contain_text('第 1 / 3 页')
    expect(previous).to_be_disabled()
    assert pager.bounding_box()['y'] < table.bounding_box()['y']
    following.click()
    expect(pager).to_contain_text('第 2 / 3 页')
    expect(directory_links(table)).to_have_count(20)
    following.click()
    expect(pager).to_contain_text('第 3 / 3 页')
    expect(directory_links(table)).to_have_count(4)
    expect(following).to_be_disabled()
    previous.click()
    expect(pager).to_contain_text('第 2 / 3 页')
    search.fill(term + '-')
    expect(pager).to_contain_text('第 1 / 3 页')
    search.fill(term)
    following.click()
    expect(pager).to_contain_text('第 2 / 3 页')


def filtered_directory_page(page, table, search, term):
    pager = page.get_by_role('navigation', name='会话记录分页', exact=True)
    expect(pager).to_be_visible(timeout=2500)
    expect_session_matches(page, 67)
    expect(directory_links(table)).to_have_count(20)
    reads = []

    def observe(request):
        if '/web/api/' in request.url:
            reads.append(request.url)

    page.on('request', observe)
    try:
        filters = apply_session_directory_filters(page, search, term)
        exercise_directory_paging(pager, table, search, term)
        assert reads == []
        return pager, filters
    finally:
        page.remove_listener('request', observe)


@pytest.mark.parametrize('task_page', [(1440, 760), (390, 667)], indirect=True)
@pytest.mark.parametrize('return_mode', ['back', 'button'])
def test_sessions_return_restores_filter_exact_link_focus_and_viewport(task_page, web_env, return_mode):
    page, _, store, runtimes = task_page
    term = 'session-return-search'
    records, before_selection = seed_session_filter_directory(store, web_env[1], term)
    writes = browser_posts(page)
    nav = page.get_by_role('navigation', name='工作台导航', exact=True)
    directory = nav.get_by_role('button', name='会话记录', exact=True)
    directory.click()
    heading = page.get_by_role('heading', name='会话记录', level=1, exact=True)
    expect(heading).to_be_visible()
    directory_url, storage = page.url, browser_filter_storage(page)
    search = page.get_by_role('searchbox', name='筛选已读取窗口', exact=True)
    table = page.get_by_role('region', name='会话记录表格', exact=True)
    pager, (instance, status, defaults) = filtered_directory_page(page, table, search, term)
    expect(page).to_have_url(directory_url)
    record, link, original_y = position_directory_link(table, store, records)

    link.click()
    task_url = directory_url.split('#', 1)[0] + '#tasks/' + record['session_id']
    expect(page).to_have_url(task_url)
    expect(page.locator('.task-detail-heading').get_by_role('heading', name=record['name'], exact=True)).to_be_visible()
    expect(page.get_by_label('任务对话', exact=True)).to_contain_text('执行完成')
    assert browser_filter_storage(page) == storage
    # These records all precede the selected session in the authorized directory's ID order.
    set_fixture_session_status(store, before_selection, 'idle')
    return_from_session_task(page, task_url, return_mode)
    expect(page).to_have_url(directory_url)
    expect(heading).to_be_visible()
    expect(search).to_have_value(term, timeout=2500)
    expect(instance.locator('option:checked')).to_have_text('catalog')
    expect(status.locator('option:checked')).to_have_text('空闲')
    expect_session_matches(page, 64)
    expect(pager).to_contain_text('第 3 / 4 页')
    expect(directory_links(table)).to_have_count(20)
    expect(link).to_be_focused()
    assert abs(link.bounding_box()['y'] - original_y) <= 24
    assert browser_filter_storage(page) == storage

    link.click()
    expect(page).to_have_url(task_url)
    directory.click()
    expect(heading).to_be_visible()
    expect(search).to_have_value('')
    expect(instance).to_have_value(defaults[0])
    expect(status).to_have_value(defaults[1])
    expect_session_matches(page, 67)
    expect(pager).to_contain_text('第 1 / 4 页')
    assert writes == [] and runtimes == []
