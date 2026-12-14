"""Real Chrome current-service task views; only owned synthetic sessions."""
from collections import deque
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
from playwright.sync_api import expect

from browser_local_control import _lost_send, _open, _privacy, _wait, chrome, control_server
from test_owned_tasks import LITERAL


@pytest.fixture
def owned_browser(control_server):
    service = control_server[2]
    sessions = []
    for number in range(1, 3):
        result = service.execute('wc-' + format(number, '032x'), 'create', '',
            {'name': 'owned session ' + str(number) + ' ' + LITERAL})
        sid = result['result']['session_id']
        sessions.append(sid)
        item = service.manager._sessions[sid]
        rows = []
        for index in range(1, 65):
            state = {62: 'failed', 63: 'cancelled', 64: 'unknown'}.get(index, 'completed')
            rows.append({'job_id': 'job-' + format(index, '032x'), 'turn_id': 'turn-' + str(index),
                'created_at': f'2026-11-16T00:{index // 60:02}:{index % 60:02}Z',
                'completed_at': f'2026-11-16T00:{index // 60:02}:{index % 60:02}Z',
                'status': state, 'prompt': 'old prompt ' + str(number) + '/' + str(index),
                'text': f'EXACT-OLD-REPLY {number}/{index} ' + LITERAL, 'reason': 'recorded reason'})
        with item.lock:
            item.turns = deque(rows, maxlen=64)
    active = service.execute('wc-' + format(3, '032x'), 'send', sessions[0], {'prompt': 'seed owned active job'})
    _wait(lambda: service.detail(sessions[0])['active_job_id'] == active['result']['job_id'])
    return SimpleNamespace(fixture=control_server, sessions=sessions, old='job-' + format(1, '032x'),
                           active=active['result']['job_id'])


def _start(chrome, case, width=1440):
    context, page, errors, network = _open(chrome, case.fixture, width)
    assert page.locator('#owned-tasks-open').count() == 1, 'main navigation must expose current-service tasks'
    page.locator('#owned-tasks-open').click()
    expect(page.locator('#owned-tasks-list .owned-task-card')).to_have_count(129)
    page.evaluate('stopPolling()')
    return context, page, errors, network


def _card(page, session, job):
    return page.locator(f'.owned-task-card[data-session-id="{session}"][data-job-id="{job}"]')


def _result_reads(case):
    return [row for row in case.fixture[4] if re.fullmatch(
        r'/api/workspace-control/sessions/mb-[A-Za-z0-9_-]{8,80}(?:/tasks/job-[a-f0-9]{32})?', row['path'])]


def _read(page, case, session=None):
    sid = session or case.sessions[0]
    _card(page, sid, case.old).locator('.owned-task-result').click()
    expect(page.locator('#owned-task-text')).to_contain_text('EXACT-OLD-REPLY ' +
        ('1/1' if sid == case.sessions[0] else '2/1'))


def _checks(page, errors, network):
    _privacy(page, errors, network)
    assert page.evaluate('window.ownedTaskExecuted') is None


def _observation_labels(page):
    expect(page.locator('#owned-task-meta')).to_contain_text('摘录')
    expect(page.locator('#owned-task-meta')).to_contain_text('快照')
    expect(page.locator('#owned-task-meta')).to_contain_text('不是完整')


@pytest.mark.parametrize('width', [1440, 390])
def test_service_tasks_filter_search_exact_old_result_without_body_prefetch(chrome, owned_browser, width):
    case = owned_browser
    context, page, errors, network = _start(chrome, case, width)
    try:
        assert _result_reads(case) == []
        scope = page.locator('#owned-tasks-scope').text_content()
        assert case.fixture[2].context in scope and case.fixture[5]['source_id'] in scope
        assert case.fixture[2].manager.cwd in scope
        page.locator('#owned-tasks-filter').select_option('current')
        expect(page.locator('.owned-task-card')).to_have_count(1)
        page.locator('#owned-tasks-filter').select_option('history')
        expect(page.locator('.owned-task-card')).to_have_count(126)
        page.locator('#owned-tasks-filter').select_option('unknown')
        expect(page.locator('.owned-task-card')).to_have_count(2)
        page.locator('#owned-tasks-filter').select_option('all')
        page.locator('#owned-tasks-search').fill(case.old)
        expect(page.locator('.owned-task-card')).to_have_count(2)
        assert _result_reads(case) == []
        _read(page, case)
        assert len(_result_reads(case)) == 1
        expect(page.locator('#owned-task-text')).to_contain_text(LITERAL)
        _observation_labels(page)
        _read(page, case, case.sessions[1])
        assert len(_result_reads(case)) == 2
        assert all(row['method'] == 'GET' for row in case.fixture[4])
        directory = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
        if directory:
            Path(directory).mkdir(parents=True, exist_ok=True)
            page.locator('#owned-task-observation').scroll_into_view_if_needed()
            page.screenshot(path=str(Path(directory) / f'owned-task-result-{width}.png'), full_page=False)
        _checks(page, errors, network)
    finally:
        context.close()


@pytest.mark.parametrize('change', ['source', 'credential', 'context', 'metadata', 'hidden', 'pagehide'])
def test_private_result_clears_when_its_scope_or_admitted_row_changes(chrome, owned_browser, change):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    try:
        _read(page, case)
        if change == 'source':
            page.locator('#source').select_option(case.fixture[6]['source_id'])
        elif change == 'credential':
            page.locator('#token-form').evaluate('form => form.hidden = false')
            page.locator('#token-input').fill('changed-owned-task-token')
            page.locator('#token-form').evaluate('form => form.requestSubmit()')
        elif change == 'context':
            case.fixture[2].context = 'e' * 64
            page.locator('#owned-tasks-refresh').click()
        elif change == 'metadata':
            item = case.fixture[2].manager._sessions[case.sessions[0]]
            with item.lock:
                item.turns[0]['status'] = 'failed'
            page.locator('#owned-tasks-refresh').click()
        elif change == 'hidden':
            page.evaluate("""() => {
              Object.defineProperty(document,'hidden',{configurable:true,value:true});
              Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
              document.dispatchEvent(new Event('visibilitychange'));
            }""")
        else:
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        expect(page.locator('#owned-task-text')).to_have_text('')
        expect(page.locator('#owned-task-observation')).to_be_hidden()
        assert len(_result_reads(case)) == 1
        _checks(page, errors, network)
    finally:
        context.close()


def test_late_body_is_discarded_after_source_switch(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    held = []
    target = '**/api/workspace-control/sessions/' + case.sessions[0] + '/tasks/' + case.old
    try:
        page.route(target, lambda route: held.append(route))
        _card(page, case.sessions[0], case.old).locator('.owned-task-result').click()
        _wait(lambda: bool(held))
        response = held[0].fetch()
        body = response.json()
        page.locator('#source').select_option(case.fixture[6]['source_id'])
        held.pop().fulfill(response=response, json=body)
        page.wait_for_timeout(40)
        expect(page.locator('#owned-task-text')).to_have_text('')
        assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _checks(page, errors, network)
    finally:
        context.close()


def test_policy_rejection_clears_result_without_logging_out(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    target = '**/api/workspace-control/sessions/' + case.sessions[0] + '/tasks/' + case.old
    try:
        _read(page, case)
        page.route(target, lambda route: route.fulfill(status=403, json={
            'error': {'code': 'task_secret', 'message': 'task observation contains current access credential'}}))
        _card(page, case.sessions[0], case.old).locator('.owned-task-result').click()
        expect(page.locator('#owned-task-text')).to_have_text('')
        expect(page.locator('#token-form')).to_be_hidden()
        expect(page.locator('#tasks tr')).not_to_have_count(0)
        _checks(page, errors, network)
    finally:
        context.close()


def test_explicit_session_bridge_opens_current_management_without_post(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    try:
        _card(page, case.sessions[0], case.old).locator('.owned-task-session').click()
        expect(page.locator('#wc-session')).to_have_value(case.sessions[0])
        expect(page.locator('#wc-current')).to_contain_text(case.active)
        assert case.active != case.old
        expect(page.locator('#wc-confirm-cancel')).not_to_be_checked()
        assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _checks(page, errors, network)
    finally:
        context.close()


def test_draft_and_import_preview_prevent_bridge_switch_without_changing_content(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    try:
        _card(page, case.sessions[1], case.old).locator('.owned-task-session').click()
        expect(page.locator('#wc-session')).to_have_value(case.sessions[1])
        page.locator('#wc-prompt').fill('保留原草稿')
        page.locator('#wc-draft-files > summary').click()
        page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt', 'mimeType': 'text/plain',
                                                     'buffer': b'private retained preview'})
        expect(page.locator('#wc-draft-preview')).to_have_value('private retained preview')
        button = _card(page, case.sessions[0], case.old).locator('.owned-task-session')
        button.evaluate("node => node.dispatchEvent(new Event('click'))")
        expect(page.locator('#wc-session')).to_have_value(case.sessions[1])
        expect(page.locator('#wc-prompt')).to_have_value('保留原草稿')
        expect(page.locator('#wc-draft-preview')).to_have_value('private retained preview')
        _read(page, case)
        expect(page.locator('#wc-prompt')).to_have_value('保留原草稿')
        expect(page.locator('#wc-draft-preview')).to_have_value('private retained preview')
        assert not any(row['method'] == 'POST' for row in case.fixture[4])
        _checks(page, errors, network)
    finally:
        context.close()


def test_pending_send_remains_bound_while_viewing_task_and_bridge_is_refused(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    try:
        _card(page, case.sessions[1], case.old).locator('.owned-task-session').click()
        expect(page.locator('#wc-session')).to_have_value(case.sessions[1])
        overlay = _lost_send(page)
        page.locator('#wc-prompt').fill('original pending owned task instruction')
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        retained = page.locator('#wc-retained-body').text_content()
        original = json.loads(retained)
        assert original['target'] == case.sessions[1]
        _read(page, case)
        button = _card(page, case.sessions[0], case.old).locator('.owned-task-session')
        button.evaluate("node => node.dispatchEvent(new Event('click'))")
        expect(page.locator('#wc-session')).to_have_value(case.sessions[1])
        expect(page.locator('#wc-retained-body')).to_have_text(retained)
        expect(page.locator('#wc-send')).to_be_disabled()
        assert len(overlay['posts']) == 1
        assert overlay['posts'][0][1] == original['request_id']
        _checks(page, errors, network)
    finally:
        context.close()


def test_metadata_refresh_never_rereads_or_silently_updates_result_text(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    try:
        _read(page, case)
        item = case.fixture[2].manager._sessions[case.sessions[0]]
        with item.lock:
            item.turns[0]['text'] = 'UNREAD-CHANGED-BODY'
        page.locator('#owned-tasks-refresh').click()
        expect(page.locator('.owned-task-card')).to_have_count(129)
        assert len(_result_reads(case)) == 1
        assert 'UNREAD-CHANGED-BODY' not in page.locator('#owned-task-text').text_content()
        if page.locator('#owned-task-text').text_content():
            _observation_labels(page)
        _checks(page, errors, network)
    finally:
        context.close()


def test_readonly_service_explains_control_mode_without_creating_a_session(chrome, control_server):
    from browser_local_control import TOKEN
    control_server[1].workspace_control = None
    context = chrome.new_context(viewport={'width': 390, 'height': 844})
    page = context.new_page()
    errors, network = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: network.append(request.url))
    try:
        page.goto(control_server[0] + '/', wait_until='domcontentloaded')
        page.locator('#token-input').fill(TOKEN)
        page.locator('#token-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#tasks tr')).to_have_count(1)
        page.locator('#owned-tasks-open').click()
        expect(page.locator('#owned-tasks-note')).to_contain_text('--control')
        expect(page.locator('.owned-task-card')).to_have_count(0)
        assert control_server[3] == []
        assert not any(row['method'] == 'POST' for row in control_server[4])
        _checks(page, errors, network)
    finally:
        context.close()


def test_missing_browser_crypto_has_visible_reason_without_extra_control_reads(chrome, control_server):
    from browser_local_control import TOKEN
    context = chrome.new_context(viewport={'width': 390, 'height': 844})
    context.add_init_script("Object.defineProperty(globalThis,'crypto',{configurable:true,value:undefined})")
    page = context.new_page()
    errors, network = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: network.append(request.url))
    try:
        page.goto(control_server[0] + '/', wait_until='domcontentloaded')
        page.locator('#token-input').fill(TOKEN)
        page.locator('#token-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#tasks tr')).to_have_count(1)
        page.locator('#owned-tasks-open').click()
        expect(page.locator('#owned-tasks-note')).to_contain_text(re.compile('安全|能力|WebCrypto'))
        expect(page.locator('.owned-task-card')).to_have_count(0)
        expect(page.locator('#owned-task-observation')).to_be_hidden()
        calls = control_server[4]
        assert all(row['method'] == 'GET' and row['path'] == '/api/workspace-control/context' for row in calls)
        assert len(calls) <= 1 and control_server[3] == []
        _checks(page, errors, network)
    finally:
        context.close()


def test_result_context_change_clears_only_task_view_and_preserves_pending_request(chrome, owned_browser):
    case = owned_browser
    context, page, errors, network = _start(chrome, case)
    held = []
    target = '**/api/workspace-control/sessions/' + case.sessions[0] + '/tasks/' + case.old
    try:
        _card(page, case.sessions[1], case.old).locator('.owned-task-session').click()
        expect(page.locator('#wc-session')).to_have_value(case.sessions[1])
        overlay = _lost_send(page)
        page.locator('#wc-prompt').fill('preserve pending through unrelated task observation')
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        retained = page.locator('#wc-retained-body').text_content()
        page.route(target, lambda route: held.append(route))
        _card(page, case.sessions[0], case.old).locator('.owned-task-result').click()
        _wait(lambda: bool(held))
        response = held[0].fetch()
        case.fixture[2].context = 'e' * 64
        held.pop().fulfill(response=response)
        expect(page.locator('.owned-task-card')).to_have_count(0)
        expect(page.locator('#owned-task-observation')).to_be_hidden()
        expect(page.locator('#owned-task-text')).to_have_text('')
        expect(page.locator('#wc-session')).to_have_value(case.sessions[1])
        expect(page.locator('#wc-retained-body')).to_have_text(retained)
        expect(page.locator('#wc-send')).to_be_disabled()
        assert len(overlay['posts']) == 1
        _checks(page, errors, network)
    finally:
        context.close()
