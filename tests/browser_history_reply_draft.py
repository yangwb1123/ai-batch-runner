"""Real Chrome history-to-draft fencing; only owned synthetic SDK providers."""
import json
import os
from pathlib import Path
import re
import time
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from browser_local_control import TOKEN, _open, chrome, control_server
from browser_local_task_history import (card, history_browser_scope, history_control,
    history_page, wait_for_route)
from test_local_task_history import LITERAL, identity, record

BUTTON = '#local-task-history-draft'
PREVIEW = '#wc-draft-preview'


def opened(chrome, case, width=1440):
    context, page, errors, urls = _open(chrome, case.fixture, width)
    traffic = []
    page.on('request', lambda req: traffic.append((req.method, urlparse(req.url).path, req.post_data)))
    page.locator('#wc-session').select_option(case.session_id)
    page.locator('#local-task-history-refresh').click()
    expect(page.locator('.local-task-history-card')).to_have_count(3)
    expect(page.locator('#wc-refresh')).to_be_enabled()
    page.evaluate('stopPolling()')
    return SimpleNamespace(context=context, page=page, errors=errors, urls=urls, traffic=traffic, case=case)


@pytest.fixture
def view(chrome, history_control, request):
    value = opened(chrome, history_control, getattr(request, 'param', 1440))
    try:
        yield value
        assert value.errors == []
        assert value.page.evaluate('window.historyExecuted') is None
        assert value.page.evaluate('window.historyDraftExecuted') is None
        assert value.page.evaluate('localStorage.length === 0 && sessionStorage.length === 0')
        assert value.page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert all(url.startswith(value.case.fixture[0] + '/') and TOKEN not in url for url in value.urls)
    finally:
        value.context.close()


def read(view, number=1):
    card(view.page, number).locator('.local-task-history-result').click()
    expect(view.page.locator('#local-task-history-observation')).to_be_visible()


def stage(view):
    expect(view.page.locator(BUTTON)).to_have_count(1)
    expect(view.page.locator(BUTTON)).to_be_enabled()
    before = len(view.traffic)
    view.page.locator(BUTTON).click()
    expect(view.page.locator('#wc-draft-preview-box')).to_be_visible()
    assert len(view.traffic) == before, 'staging fetched or submitted data'
    return view.page.locator(PREVIEW).input_value()


def field(value, name):
    found = re.search('"' + name + r'"\s*:\s*("(?:[^"\\]|\\.)*"|true|false)', value)
    assert found, 'missing public quotation field ' + name
    return json.loads(found.group(1))


def overlay(view, mutate):
    sid, jid = identity(1)
    def handler(route):
        response = route.fetch(); payload = response.json(); mutate(payload['data'])
        route.fulfill(response=response, body=json.dumps(payload))
    view.page.route('**/api/workspace-history/sessions/' + sid + '/tasks/' + jid, handler)


def complete_current(view):
    page, fixture = view.page, view.case.fixture
    page.locator('#wc-prompt').fill('explicit synthetic current task')
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    runtime = fixture[3][0]
    wait_for_route(page, runtime.prompts)
    runtime.emit('message.completed', {'text': 'current owned reply'})
    runtime.emit('turn.completed')
    until(view, lambda: not fixture[2].detail(view.case.session_id)['active_job_id'])
    page.locator('#wc-refresh').click()
    expect(page.locator('#wc-latest-turn .wc-reply-draft')).to_be_enabled()


def until(view, predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline: view.page.wait_for_timeout(10)
    assert predicate(), 'owned fixture did not converge within five seconds'


@pytest.mark.parametrize('view', [1440, 390], indirect=True)
def test_history_result_can_stage_an_explicit_followup_preview(view):
    page, case = view.page, view.case
    read(view)
    assert case.service.context != case.fixture[2].context
    assert case.session_id != identity(1)[0]
    page.locator('#wc-prompt').fill('original draft')
    page.locator('#wc-name').fill('preserved session name')
    page.locator('#wc-confirm-close').check(); page.locator('#wc-discard-draft').check()
    page.locator('#local-task-history-text').evaluate('node => node.textContent="FORGED DOM RESULT"')
    value = stage(view)
    for name, expected in [('session_id', identity(1)[0]), ('job_id', identity(1)[1]),
        ('turn_id', 'turn-1'), ('recorded_status', 'completed'), ('source_id', case.fixture[5]['source_id'])]:
        assert field(value, name) == expected
    assert field(value, 'writer_id') == case.service.store.writer_id
    assert field(value, 'reply_excerpt') == 'EXACT-REPLY 1 ' + LITERAL
    assert field(value, 'source_text_truncated') is False and field(value, 'local_excerpt_truncated') is False
    for private in ['fixture prompt 1', 'recorded reason', TOKEN, case.service.context, case.fixture[2].context]:
        assert private not in value
    expect(page.locator('#wc-prompt')).to_have_value('original draft')
    expect(page.locator('#wc-name')).to_have_value('preserved session name')
    expect(page.locator('#wc-session')).to_have_value(case.session_id)
    expect(page.locator('#wc-confirm-close')).to_be_checked()
    expect(page.locator('#wc-discard-draft')).to_be_checked()
    expect(page.locator('#wc-confirm-cancel')).not_to_be_checked()
    page.locator(PREVIEW).fill('reviewed new goal\n\t范围与验收🙂')
    page.locator('#wc-prompt').fill('latest manual draft')
    page.locator('#wc-confirm-close').check(); page.locator('#wc-discard-draft').check()
    before = len(view.traffic); page.locator('#wc-draft-apply').click()
    expected = 'latest manual draft\n\nreviewed new goal\n\t范围与验收🙂'
    expect(page.locator('#wc-prompt')).to_have_value(expected)
    expect(page.locator('#wc-confirm-close')).not_to_be_checked()
    expect(page.locator('#wc-discard-draft')).not_to_be_checked()
    page.locator('#wc-draft-apply').evaluate('node => node.click()')
    expect(page.locator('#wc-prompt')).to_have_value(expected)
    assert len(view.traffic) == before and case.fixture[3][0].prompts == []
    folder = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f'history-reply-draft-{page.viewport_size["width"]}.png'), full_page=True)
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    wait_for_route(page, case.fixture[3][0].prompts)
    assert case.fixture[3][0].prompts == [expected]
    posts = [row for row in view.traffic if row[0] == 'POST']
    assert len(posts) == 1 and '/sessions/' + case.session_id + '/turn' in posts[0][1]


def test_no_selected_session_can_prepare_then_use_original_create_and_send(view):
    page = view.page
    page.locator('#wc-session').select_option('')
    expect(page.locator('#wc-refresh')).to_be_enabled()
    read(view); stage(view)
    page.locator(PREVIEW).fill('new task after explicit creation')
    page.locator('#wc-draft-apply').click()
    expect(page.locator('#wc-session')).to_have_value('')
    expect(page.locator('#wc-prompt')).to_have_value('new task after explicit creation')
    assert not any(row[0] == 'POST' for row in view.traffic)
    page.locator('#wc-name').fill('explicit new live session')
    page.locator('#wc-create-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#wc-send')).to_be_enabled()
    selected = page.locator('#wc-session').input_value()
    assert selected and selected not in {view.case.session_id, identity(1)[0]}
    expect(page.locator('#wc-prompt')).to_have_value('new task after explicit creation')
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    wait_for_route(page, view.case.fixture[3][-1].prompts)
    assert view.case.fixture[3][-1].prompts == ['new task after explicit creation']
    assert [row[1] for row in view.traffic if row[0] == 'POST'] == [
        '/api/workspace-control/sessions', '/api/workspace-control/sessions/' + selected + '/turn']


def test_explicit_staging_reopens_the_folded_controller(view):
    read(view)
    view.page.locator('#workspace-control-box').evaluate('node => node.open=false')
    stage(view)
    assert view.page.locator('#workspace-control-box').evaluate('node => node.open')


@pytest.mark.parametrize('state', ['completed', 'failed', 'cancelled'])
def test_all_durable_terminal_states_with_real_text_can_be_quoted(view, state):
    record(view.case.service.store, 4, state)
    view.page.locator('#local-task-history-refresh').click()
    expect(view.page.locator('.local-task-history-card')).to_have_count(4)
    read(view, 4); value = stage(view)
    assert field(value, 'recorded_status') == state
    assert field(value, 'reply_excerpt') == 'EXACT-REPLY 4 ' + LITERAL


@pytest.mark.parametrize('text', [None, '', ' \n\t'])
def test_unknown_or_empty_result_never_quotes_dom_placeholder(view, text):
    if text is None: number = 3
    else:
        record(view.case.service.store, 4, text=text); number = 4
        view.page.locator('#local-task-history-refresh').click()
        expect(view.page.locator('.local-task-history-card')).to_have_count(4)
    read(view, number)
    view.page.locator('#local-task-history-text').evaluate('node => node.textContent="FORGED DOM RESULT"')
    expect(view.page.locator(BUTTON)).to_be_disabled()
    view.page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(view.page.locator('#wc-draft-preview-box')).to_be_hidden()
    expect(view.page.locator('#wc-prompt')).to_have_value('')


@pytest.mark.parametrize('kind', ['file', 'reply', 'history'])
def test_existing_preview_is_preserved_and_blocks_history_staging(view, kind):
    page = view.page
    if kind == 'reply': complete_current(view)
    read(view)
    if kind == 'file':
        page.locator('#wc-draft-files > summary').click()
        page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt', 'mimeType': 'text/plain', 'buffer': b'file preview'})
    elif kind == 'reply': page.locator('#wc-latest-turn .wc-reply-draft').click()
    else: stage(view)
    page.locator(PREVIEW).fill('edited existing preview')
    page.locator('#wc-prompt').fill('keep main draft')
    before = len(view.traffic)
    page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(page.locator(PREVIEW)).to_have_value('edited existing preview')
    expect(page.locator('#wc-prompt')).to_have_value('keep main draft')
    assert len(view.traffic) == before
    page.locator('#local-task-history-clear').click()
    if kind == 'history': expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
    else: expect(page.locator(PREVIEW)).to_have_value('edited existing preview')


def test_file_read_in_progress_keeps_ownership_of_the_preview(view):
    page = view.page; read(view)
    page.evaluate('''() => {File.prototype.stream=function(){return new ReadableStream({start(controller){
      window.releaseHistoryDraftFile=()=>{controller.enqueue(new TextEncoder().encode('held file preview'));controller.close();};}});};}''')
    page.locator('#wc-draft-files > summary').click()
    page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt', 'mimeType': 'text/plain', 'buffer': b'held file preview'})
    page.wait_for_function('() => typeof window.releaseHistoryDraftFile === "function"')
    page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
    page.evaluate('releaseHistoryDraftFile()')
    expect(page.locator(PREVIEW)).to_have_value('held file preview')


@pytest.mark.parametrize('which', ['history', 'control'])
def test_same_scope_recheck_pauses_apply_and_preserves_edited_preview(view, which):
    page = view.page; read(view); stage(view); page.locator(PREVIEW).fill('keep edited preview')
    held = []; paused = [True]
    path = '**/api/workspace-history/tasks' if which == 'history' else '**/api/workspace-control/context'
    def hold(route):
        if paused[0]: held.append(route)
        else: route.continue_()
    page.route(path, hold)
    page.locator('#local-task-history-refresh' if which == 'history' else '#wc-refresh').click()
    wait_for_route(page, held)
    expect(page.locator(PREVIEW)).to_have_value('keep edited preview')
    expect(page.locator('#wc-draft-apply')).to_be_disabled()
    paused[0] = False
    held.pop().continue_()
    expect(page.locator('#wc-draft-apply')).to_be_enabled()
    expect(page.locator(PREVIEW)).to_have_value('keep edited preview')


def settle_changed_controller(view):
    page = view.page
    page.locator('#wc-refresh').click()
    expect(page.locator('#wc-session')).to_have_value('')
    page.locator('#wc-refresh').click()
    expect(page.locator('#wc-create')).to_be_enabled()
    page.locator('#wc-session').select_option(view.case.session_id)
    expect(page.locator('#wc-send')).to_be_enabled()


def test_virtual_age_pauses_both_scopes_without_discarding_edited_preview(view):
    page = view.page; read(view); stage(view); page.locator(PREVIEW).fill('keep through virtual stale age')
    page.evaluate('''() => {const original=performance.now.bind(performance);
      Object.defineProperty(performance,'now',{configurable:true,value:()=>original()+16000});}''')
    page.locator(PREVIEW).dispatch_event('input')
    expect(page.locator(PREVIEW)).to_have_value('keep through virtual stale age')
    expect(page.locator('#wc-draft-apply')).to_be_disabled()
    page.locator('#wc-refresh').click()
    expect(page.locator('#wc-refresh')).to_be_enabled()
    page.locator('#local-task-history-refresh').click()
    expect(page.locator('#wc-draft-apply')).to_be_enabled()
    expect(page.locator(PREVIEW)).to_have_value('keep through virtual stale age')


@pytest.mark.parametrize('change', ['clear', 'reread', 'context', 'metadata', 'auth'])
def test_known_history_invalidation_revokes_only_derived_preview(view, change):
    page = view.page; read(view); page.locator('#wc-prompt').fill('keep main draft'); stage(view)
    page.locator(PREVIEW).fill('private derived preview')
    if change == 'clear': page.locator('#local-task-history-clear').click()
    elif change == 'reread': read(view, 2)
    else:
        held = []
        def changed(route):
            if change == 'auth':
                route.fulfill(status=401, content_type='application/json', body='{"error":{"code":"authorization_required","message":"fixture"}}')
            else:
                response = route.fetch(); data = response.json()
                next(row for row in data['data']['tasks'] if row['job_id'] == identity(1)[1])['recorded_at'] = 'changed fixture time'
                route.fulfill(response=response, json=data)
        if change == 'context':
            view.case.service.context = 'e' * 64
            page.route('**/api/workspace-history/tasks', lambda route: held.append(route))
        if change in {'metadata', 'auth'}: page.route('**/api/workspace-history/tasks', changed)
        page.locator('#local-task-history-refresh').click()
        if change == 'context': wait_for_route(page, held)
    expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
    expect(page.locator('#wc-prompt')).to_have_value('keep main draft')
    expect(page.locator('#wc-session')).to_have_value(view.case.session_id)
    if change == 'context': held.pop().abort('failed')


@pytest.mark.parametrize('where', ['source_id', 'workspace', 'credential', 'equal_context', 'malformed_context'])
def test_cross_scope_reference_cannot_stage_into_current_controller(view, where):
    page = view.page; read(view)
    if where == 'credential':
        page.evaluate("token='another-synthetic-credential'; localTaskHistory.sync()")
    elif where == 'equal_context':
        view.case.service.context = view.case.fixture[2].context
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('.local-task-history-card')).to_have_count(3)
        read(view)
    elif where == 'malformed_context':
        def malformed(route):
            headers = dict(route.request.headers)
            headers['x-abr-workspace-context'] = view.case.fixture[2].context
            response = route.fetch(headers=headers); payload = response.json()
            if urlparse(route.request.url).path.endswith('/context'): payload['data']['context'] = 'not-a-64hex-context'
            route.fulfill(response=response, json=payload)
        page.route('**/api/workspace-control/**', malformed)
        settle_changed_controller(view)
    else:
        def changed(route):
            response = route.fetch(); payload = response.json()
            payload['data'][where] = 'src-' + 'b' * 24 if where == 'source_id' else '/synthetic/other-workspace'
            route.fulfill(response=response, json=payload)
        page.route('**/api/workspace-control/context', changed)
        settle_changed_controller(view)
    page.locator('#wc-prompt').fill('keep scoped draft')
    before = len(view.traffic)
    page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
    expect(page.locator('#wc-prompt')).to_have_value('keep scoped draft')
    assert len(view.traffic) == before


def test_utf8_json_escaping_flags_and_exact_edited_limits(view):
    page = view.page
    raw = ('界🙂"\\\n\t' * 900)
    overlay(view, lambda value: value.update(text=raw, text_truncated=True))
    read(view); value = stage(view)
    assert len(value.encode()) <= 8192 and '\ufffd' not in value
    assert field(value, 'source_text_truncated') is True and field(value, 'local_excerpt_truncated') is True
    assert raw.startswith(field(value, 'reply_excerpt')) and field(value, 'reply_excerpt')
    page.locator('#wc-prompt').fill('retain original')
    for invalid in ['界' * 2731, 'x' * 8193, '\ufeffedited', 'x\x00y', 'x\u202ey', TOKEN]:
        page.locator(PREVIEW).fill(invalid); page.locator('#wc-draft-apply').click()
        expect(page.locator('#wc-prompt')).to_have_value('retain original')
        expect(page.locator(PREVIEW)).to_have_value(invalid)
    page.locator(PREVIEW).evaluate("node => {node.value='\\ud800';node.dispatchEvent(new Event('input'));}")
    page.locator('#wc-draft-apply').click()
    expect(page.locator('#wc-prompt')).to_have_value('retain original')
    assert page.locator(PREVIEW).evaluate('node => node.value.charCodeAt(0)===0xd800')
    page.locator('#wc-prompt').fill('x' * 8191); page.locator(PREVIEW).fill('y' * 8192)
    page.locator('#wc-draft-apply').click(); expect(page.locator('#wc-prompt')).to_have_value('x' * 8191)
    page.locator('#wc-prompt').fill('x' * 8190); page.locator('#wc-draft-apply').click()
    expect(page.locator('#wc-prompt')).to_have_value('x' * 8190 + '\n\n' + 'y' * 8192)


@pytest.mark.parametrize('bad', ['\ufeffreply', 'x\x00y', 'x\u202ey', TOKEN, '\ud800'])
def test_unsafe_source_does_not_replace_a_main_draft(view, bad):
    overlay(view, lambda value: value.update(text=bad))
    view.page.locator('#wc-prompt').fill('preserved safe main')
    card(view.page).locator('.local-task-history-result').click()
    view.page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(view.page.locator('#wc-draft-preview-box')).to_be_hidden()
    expect(view.page.locator('#wc-prompt')).to_have_value('preserved safe main')


@pytest.mark.parametrize('scope', ['history', 'control'])
def test_bound_private_context_in_source_is_not_quoted(view, scope):
    page = view.page
    context = view.case.service.context if scope == 'history' else view.case.fixture[2].context
    overlay(view, lambda value: value.update(text='synthetic source contains ' + context))
    page.locator('#wc-prompt').fill('preserve main before refusal')
    read(view)
    page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
    expect(page.locator('#wc-prompt')).to_have_value('preserve main before refusal')
    assert context not in page.locator('#local-task-history-draft-note').text_content()


@pytest.mark.parametrize('scope', ['history', 'control'])
def test_bound_private_context_in_edited_history_preview_blocks_apply(view, scope):
    page = view.page; read(view); stage(view)
    context = view.case.service.context if scope == 'history' else view.case.fixture[2].context
    page.locator('#wc-prompt').fill('preserve main before apply refusal')
    edited = 'explicit edited addition contains ' + context
    page.locator(PREVIEW).fill(edited); page.locator('#wc-draft-apply').click()
    expect(page.locator('#wc-prompt')).to_have_value('preserve main before apply refusal')
    expect(page.locator(PREVIEW)).to_have_value(edited)
    assert context not in page.locator('#wc-draft-note').text_content()


def test_unrelated_hex_text_remains_ordinary_draft_data(view):
    page = view.page; read(view); stage(view)
    ordinary = 'ordinary recorded hash ' + 'c' * 64
    assert all('c' * 64 != value for value in [view.case.service.context, view.case.fixture[2].context])
    page.locator(PREVIEW).fill(ordinary); page.locator('#wc-draft-apply').click()
    expect(page.locator('#wc-prompt')).to_have_value(ordinary)


@pytest.mark.parametrize('kind', ['send', 'cancel', 'close'])
def test_unresolved_operation_keeps_history_preview_and_original_request(view, kind):
    page, case = view.page, view.case
    if kind == 'cancel':
        case.fixture[2].execute('wc-' + '7' * 32, 'send', case.session_id, {'prompt': 'owned pending cancel fixture'})
        wait_for_route(page, case.fixture[3][0].prompts)
        page.locator('#wc-refresh').click(); expect(page.locator('#wc-cancel')).not_to_be_enabled()
    read(view); stage(view); page.locator(PREVIEW).fill('preserved while unresolved')
    posts = []
    def lost(route):
        posts.append((route.request.url, route.request.headers['idempotency-key'], route.request.post_data))
        if kind != 'close': route.fetch()
        route.abort('failed')
    page.route('**/api/workspace-control/requests/wc-*', lambda route: route.fulfill(status=404, content_type='application/json', body='{"error":"fixture hidden receipt"}'))
    suffix = {'send': 'turn', 'cancel': 'cancel', 'close': 'close'}[kind]
    page.route('**/api/workspace-control/sessions/*/' + suffix, lost)
    if kind == 'send':
        page.locator('#wc-prompt').fill('original unknown instruction'); page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    elif kind == 'cancel': page.locator('#wc-confirm-cancel').check(); page.locator('#wc-cancel').click()
    else: page.locator('#wc-confirm-close').check(); page.locator('#wc-close').click()
    target = '#wc-cancel-retained-body' if kind == 'cancel' else '#wc-retained-body'
    expect(page.locator(target)).to_contain_text('wc-')
    retained = page.locator(target).text_content(); original = json.loads(retained)
    assert len(posts) == 1 and original['request_id'] == posts[0][1] and original['target'] == case.session_id
    expect(page.locator(PREVIEW)).to_have_value('preserved while unresolved')
    expect(page.locator('#wc-draft-apply')).to_be_disabled()
    page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    page.locator('#wc-draft-apply').evaluate('node => node.click()')
    expect(page.locator(target)).to_have_text(retained)
    expect(page.locator(PREVIEW)).to_have_value('preserved while unresolved')
    assert len(posts) == 1


def test_write_in_progress_pauses_apply_without_discarding_history_preview(view):
    page = view.page; read(view); stage(view); page.locator(PREVIEW).fill('keep during admitted write')
    page.locator('#wc-prompt').fill('one original write body'); held = []
    page.route('**/api/workspace-control/sessions/*/turn', lambda route: held.append(route))
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    wait_for_route(page, held)
    expect(page.locator(PREVIEW)).to_have_value('keep during admitted write')
    expect(page.locator('#wc-draft-apply')).to_be_disabled()
    page.locator(BUTTON).evaluate('node => node.dispatchEvent(new Event("click"))')
    expect(page.locator(PREVIEW)).to_have_value('keep during admitted write')
    assert view.case.fixture[3][0].prompts == []
    held.pop().abort('failed')


@pytest.mark.parametrize('mode', ['readonly', 'no_crypto'])
def test_readonly_or_missing_crypto_explains_unavailable_bridge(chrome, request, mode):
    case = request.getfixturevalue('history_page' if mode == 'readonly' else 'history_control')
    context = chrome.new_context()
    if mode == 'no_crypto': context.add_init_script("Object.defineProperty(window,'crypto',{configurable:true,value:undefined})")
    page = context.new_page(); calls = []
    page.on('request', lambda req: calls.append((req.method, urlparse(req.url).path)))
    try:
        page.goto(case.base + '/' if mode == 'readonly' else case.fixture[0] + '/', wait_until='domcontentloaded')
        page.locator('#token-input').fill('synthetic-history-token' if mode == 'readonly' else TOKEN)
        page.locator('#token-form').evaluate('form => form.requestSubmit()')
        page.locator('#local-task-history-refresh').click()
        expect(page.locator('.local-task-history-card')).to_have_count(3)
        card(page).locator('.local-task-history-result').click()
        expect(page.locator('#local-task-history-text')).to_contain_text('EXACT-REPLY 1')
        expect(page.locator(BUTTON)).to_be_disabled()
        assert page.locator('#local-task-history-draft-note').text_content().strip()
        assert not any(method == 'POST' for method, _path in calls)
    finally:
        context.close()
