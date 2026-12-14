"""Actual Chrome session overview on owned synthetic sessions; no external provider."""
import json

import pytest
from playwright.sync_api import expect

from browser_local_control import _lost_send, _open, _privacy, _screenshot, _wait, chrome, control_server


def _seed(fixture):
    service = fixture[2]
    result = []
    names = ['甲会话 <script>window.overviewExecuted=true</script>' + 'X' * 64, '乙会话']
    for number, name in enumerate(names, 1):
        receipt = service.execute('wc-' + format(number, '032x'), 'create', '', {'name': name})
        assert receipt['status'] == 'completed'
        result.append(receipt['result']['session_id'])
    _wait(lambda: len(service.sessions()) == 2 and all(row['status'] == 'idle' for row in service.sessions()))
    return result


def _overview(page, sessions):
    options = page.locator('#wc-session option').evaluate_all('rows => rows.map(row => row.value)')
    assert all(session in options for session in sessions), 'native select must first contain both valid sessions'
    expect(page.locator('#wc-sessions-overview')).to_have_count(1)
    assert page.locator('#wc-sessions-overview').evaluate('node => node.tagName') == 'DETAILS'
    if not page.locator('#wc-sessions-overview').evaluate('node => node.open'):
        page.locator('#wc-sessions-overview > summary').click()
    expect(page.locator('.wc-session-card')).to_have_count(2)


def _card(page, session):
    return page.locator('.wc-session-card').filter(has_text=session)


def _view(page, session):
    return _card(page, session).locator('.wc-session-view')


def _choose(page, session):
    assert _view(page, session).is_enabled(), 'first fresh overview card must be immediately usable'
    _view(page, session).click()
    expect(page.locator('#wc-current')).to_contain_text(session)
    expect(page.locator('#wc-access')).not_to_contain_text('正在重新核对')


@pytest.mark.parametrize('width', [1440, 390])
def test_current_service_overview_lists_without_prefetch_and_only_explicitly_views(chrome, control_server, width):
    sessions = _seed(control_server)
    context, page, errors, network = _open(chrome, control_server, width)
    try:
        assert page.locator('#wc-session').input_value() == ''
        assert not any('/sessions/mb-' in row['path'] for row in control_server[4])
        _overview(page, sessions)
        expect(_card(page, sessions[0])).to_contain_text('<script>window.overviewExecuted=true</script>')
        assert page.evaluate('window.overviewExecuted') is None
        _choose(page, sessions[0])
        page.locator('#wc-prompt').fill('只在明确切换时丢弃的草稿')
        page.locator('#wc-draft-files > summary').click()
        page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt', 'mimeType': 'text/plain', 'buffer': b'private file preview'})
        expect(page.locator('#wc-draft-preview')).to_have_value('private file preview')
        page.locator('#wc-confirm-close').check()
        page.locator('#wc-discard-draft').check()
        before = len(control_server[4])
        _view(page, sessions[0]).evaluate('button => button.click()')
        assert len(control_server[4]) == before
        expect(page.locator('#wc-prompt')).to_have_value('只在明确切换时丢弃的草稿')
        expect(page.locator('#wc-draft-preview')).to_have_value('private file preview')
        expect(page.locator('#wc-confirm-close')).to_be_checked()
        assert all(row['path'].endswith(sessions[0]) for row in control_server[4] if '/sessions/mb-' in row['path'])
        _choose(page, sessions[1])
        expect(page.locator('#wc-prompt')).to_have_value('')
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        expect(page.locator('#wc-confirm-close')).not_to_be_checked()
        _choose(page, sessions[0])
        observed = [row['path'].split('/')[-1] for row in control_server[4] if '/sessions/mb-' in row['path']]
        assert len(observed) >= 3 and set(observed) == set(sessions)
        assert not any(row['method'] == 'POST' for row in control_server[4])
        assert all(runtime.prompts == [] for runtime in control_server[3])
        assert page.locator('#wc-sessions-overview').evaluate('node => node.open')
        _screenshot(page, f'local-session-overview-{width}.png')
        _privacy(page, errors, network)
    finally:
        context.close()


@pytest.mark.parametrize('width', [1440, 390])
def test_summary_refresh_and_status_update_preserve_button_focus_editor_preview_and_fold(chrome, control_server, width):
    sessions = _seed(control_server)
    context, page, errors, network = _open(chrome, control_server, width)
    held, paused = [], {'active': True}

    def pause(route):
        if paused['active']:
            held.append(route)
        else:
            route.continue_()

    try:
        _overview(page, sessions)
        _choose(page, sessions[0])
        page.locator('#wc-prompt').fill('keep current editor')
        page.locator('#wc-draft-files > summary').click()
        page.locator('#wc-draft-file').set_input_files({'name': 'draft.txt', 'mimeType': 'text/plain', 'buffer': b'keep preview'})
        expect(page.locator('#wc-draft-preview')).to_have_value('keep preview')
        button = _view(page, sessions[1]).element_handle()
        button.focus()
        page.route('**/api/workspace-control/context', pause)
        page.locator('#wc-refresh').evaluate('button => button.click()')
        expect(page.locator('#wc-access')).to_contain_text('正在重新核对')
        assert button.is_enabled() and button.evaluate('node => document.activeElement === node')
        receipt = control_server[2].execute('wc-' + 'a' * 32, 'send', sessions[1], {'prompt': 'synthetic status change'})
        _wait(lambda: control_server[2].detail(sessions[1])['active_job_id'] == receipt['result']['job_id'])
        page.wait_for_timeout(30)
        assert len(held) == 1
        paused['active'] = False
        held.pop().continue_()
        expect(_card(page, sessions[1])).to_contain_text(receipt['result']['job_id'])
        expect(page.locator('#wc-access')).not_to_contain_text('正在重新核对')
        assert button.evaluate('node => document.activeElement === node && node.isConnected')
        expect(page.locator('#wc-prompt')).to_have_value('keep current editor')
        expect(page.locator('#wc-draft-preview')).to_have_value('keep preview')
        assert page.locator('#wc-sessions-overview').evaluate('node => node.open')
        assert not any(row['method'] == 'POST' for row in control_server[4])
        _privacy(page, errors, network)
    finally:
        context.close()


def test_click_during_detail_read_cancels_old_read_and_late_reply_cannot_replace_target(chrome, control_server):
    sessions = _seed(control_server)
    context, page, errors, network = _open(chrome, control_server)
    held = []
    try:
        _overview(page, sessions)
        _choose(page, sessions[0])
        page.route('**/api/workspace-control/sessions/' + sessions[0], lambda route: held.append(route))
        page.locator('#wc-refresh').evaluate('button => button.click()')
        expect(page.locator('#wc-access')).to_contain_text('正在重新核对')
        page.wait_for_timeout(30)
        assert len(held) == 1
        _choose(page, sessions[1])
        held.pop().fulfill(status=200, content_type='application/json',
                           body=json.dumps({'data': control_server[2].detail(sessions[0])}))
        page.wait_for_timeout(30)
        expect(page.locator('#wc-session')).to_have_value(sessions[1])
        expect(page.locator('#wc-current')).to_contain_text(sessions[1])
        assert not any(row['method'] == 'POST' for row in control_server[4])
        _privacy(page, errors, network)
    finally:
        context.close()


def test_unknown_send_allows_read_only_view_without_unlocking_or_retargeting_request(chrome, control_server):
    sessions = _seed(control_server)
    context, page, errors, network = _open(chrome, control_server)
    try:
        _overview(page, sessions)
        _choose(page, sessions[0])
        overlay = _lost_send(page)
        page.locator('#wc-prompt').fill('original retained instruction')
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        original = page.locator('#wc-retained-body').text_content()
        recorded = json.loads(original)
        assert recorded['target'] == sessions[0]
        assert recorded['request_id'] == overlay['posts'][0][1]
        assert recorded['body'] == json.loads(overlay['posts'][0][0])
        _choose(page, sessions[1])
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        expect(page.locator('#wc-send')).to_be_disabled()
        assert len(overlay['posts']) == 1
        assert control_server[3][0].prompts == ['original retained instruction']
        assert control_server[3][1].prompts == []
        _privacy(page, errors, network)
    finally:
        context.close()


def test_initial_empty_overview_is_bounded_and_does_not_choose_or_create(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    try:
        expect(page.locator('#wc-sessions-overview')).to_have_count(1)
        page.locator('#wc-sessions-overview > summary').click()
        expect(page.locator('.wc-session-card')).to_have_count(0)
        expect(page.locator('#wc-sessions-note')).not_to_be_empty()
        assert page.locator('#wc-session').input_value() == ''
        assert not control_server[3]
        assert not any('/sessions/mb-' in row['path'] or row['method'] == 'POST' for row in control_server[4])
        _privacy(page, errors, network)
    finally:
        context.close()
