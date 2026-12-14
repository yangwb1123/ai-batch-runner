"""Real Chrome reply drafting with an owned synthetic AgentSession, never a provider."""
import json
import re

from playwright.sync_api import expect
import pytest

from browser_local_control import (
    TOKEN, _create, _lost_send, _open, _privacy, _screenshot, _wait, chrome, control_server,
)

REPLY = '已读终结回复 中文 Δ🙂 <script>window.replyExecuted=true</script>'


def _completed(page, fixture, text=REPLY):
    _origin, _server, service, runtimes, _requests, _source, _foreign = fixture
    session = _create(page, runtimes)
    page.locator('#wc-prompt').fill('PRIVATE ORIGINAL PROMPT')
    page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
    _wait(lambda: runtimes[0].prompts == ['PRIVATE ORIGINAL PROMPT'])
    runtimes[0].emit('message.completed', {'text': text})
    runtimes[0].emit('turn.completed')
    _wait(lambda: not service.detail(session)['active_job_id'])
    page.locator('#wc-refresh').click()
    expect(page.locator('#wc-latest-turn')).to_contain_text(text)
    expect(page.locator('#wc-send')).to_be_enabled()
    return session, service.detail(session)['turns'][-1]


def _prepare(page):
    button = page.locator('#wc-latest-turn .wc-reply-draft')
    expect(button).to_have_count(1)
    assert button.is_enabled(), 'the first accepted detail must enable its reply action'
    button.click()
    expect(page.locator('#wc-draft-preview-box')).to_be_visible()
    expect(page.locator('#wc-draft-preview-caption')).to_have_text('后续指令预览（可编辑）')
    return page.locator('#wc-draft-preview').input_value()


def _field(value, name):
    matched = re.search('"' + name + r'"\s*:\s*("(?:[^"\\]|\\.)*"|true|false)', value)
    assert matched, 'missing public reply metadata ' + name
    return json.loads(matched.group(1))


@pytest.mark.parametrize('width', [1440, 390])
def test_reply_preview_edit_latest_append_then_original_send(chrome, control_server, width):
    context, page, errors, network = _open(chrome, control_server, width)
    try:
        session, turn = _completed(page, control_server)
        requests, runtime = control_server[4], control_server[3][0]
        initial_posts = len([row for row in requests if row['method'] == 'POST'])
        page.locator('#wc-prompt').fill('original draft')
        value = _prepare(page)
        assert all(part in value for part in [session, turn['job_id'], turn['turn_id'], 'completed'])
        assert _field(value, 'reply_excerpt') == REPLY
        assert _field(value, 'source_text_truncated') is False
        assert _field(value, 'local_excerpt_truncated') is False
        assert 'PRIVATE ORIGINAL PROMPT' not in value
        expect(page.locator('#wc-prompt')).to_have_value('original draft')
        page.locator('#wc-draft-preview').fill('编辑后的后续目标与验收 Δ🙂')
        page.locator('#wc-prompt').fill('latest manual draft')
        page.locator('#wc-draft-preview').focus()
        page.locator('#wc-refresh').evaluate('button => button.click()')
        expect(page.locator('#wc-draft-apply')).to_be_enabled()
        expect(page.locator('#wc-draft-preview')).to_have_value('编辑后的后续目标与验收 Δ🙂')
        _screenshot(page, f'local-reply-draft-preview-{width}.png')
        page.locator('#wc-draft-apply').click()
        expected = 'latest manual draft\n\n编辑后的后续目标与验收 Δ🙂'
        expect(page.locator('#wc-prompt')).to_have_value(expected)
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        page.locator('#wc-draft-apply').evaluate('button => button.click()')
        expect(page.locator('#wc-prompt')).to_have_value(expected)
        assert len([row for row in requests if row['method'] == 'POST']) == initial_posts
        assert runtime.prompts == ['PRIVATE ORIGINAL PROMPT']
        assert page.evaluate('window.replyExecuted') is None
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        _wait(lambda: runtime.prompts == ['PRIVATE ORIGINAL PROMPT', expected])
        assert len([row for row in requests if row['method'] == 'POST']) == initial_posts + 1
        _privacy(page, errors, network)
    finally:
        context.close()


def _overlay(page, session):
    state = {'mutate': lambda row: row}

    def intercept(route):
        response = route.fetch()
        payload = response.json()
        payload['data'] = state['mutate'](payload['data'])
        route.fulfill(response=response, json=payload)

    page.route('**/api/workspace-control/sessions/' + session, intercept)
    return state


def _alter_turn(row, **changes):
    row['turns'][-1].update(changes)
    return row


def _refresh_preview(page):
    page.locator('#wc-refresh').evaluate('button => button.click()')
    expect(page.locator('#wc-access')).not_to_contain_text('正在重新核对')


def test_reply_reference_changes_or_leaves_visible_window_invalidate_preview(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    try:
        session, _turn = _completed(page, control_server)
        overlay = _overlay(page, session)
        original_posts = len([row for row in control_server[4] if row['method'] == 'POST'])
        page.locator('#wc-prompt').fill('keep main draft')
        for changes in [{'text': 'new reply'}, {'status': 'failed'}, {'reason': 'new reason'}, {'text_truncated': True}]:
            overlay['mutate'] = lambda row: row
            _refresh_preview(page)
            _prepare(page)
            page.locator('#wc-draft-preview').fill('edited private preview')
            overlay['mutate'] = lambda row, patch=changes: _alter_turn(row, **patch)
            _refresh_preview(page)
            expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
            expect(page.locator('#wc-prompt')).to_have_value('keep main draft')
        overlay['mutate'] = lambda row: row
        _refresh_preview(page)
        _prepare(page)
        overlay['mutate'] = lambda row: {**row, 'turns': [], 'coverage': {
            **row['coverage'], 'turns_returned': 0}}
        _refresh_preview(page)
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        assert len([row for row in control_server[4] if row['method'] == 'POST']) == original_posts
        _privacy(page, errors, network)
    finally:
        context.close()


@pytest.mark.parametrize('width', [1440, 390])
def test_reply_utf8_excerpt_limits_and_literal_unsafe_source_keep_current_draft(chrome, control_server, width):
    context, page, errors, network = _open(chrome, control_server, width)
    try:
        session, _turn = _completed(page, control_server)
        overlay = _overlay(page, session)
        overlay['mutate'] = lambda row: _alter_turn(row, text='界🙂' * 2300, text_truncated=True)
        _refresh_preview(page)
        value = _prepare(page)
        assert len(value.encode('utf-8')) <= 8192 and '\ufffd' not in value
        assert _field(value, 'source_text_truncated') is True
        assert _field(value, 'local_excerpt_truncated') is True
        page.locator('#wc-prompt').fill('retain original')
        page.locator('#wc-draft-preview').fill('界' * 2731)
        page.locator('#wc-draft-apply').click()
        expect(page.locator('#wc-prompt')).to_have_value('retain original')
        expect(page.locator('#wc-draft-preview')).to_have_value('界' * 2731)
        page.locator('#wc-prompt').fill('x' * 16380)
        page.locator('#wc-draft-preview').fill('addition')
        page.locator('#wc-draft-apply').click()
        expect(page.locator('#wc-prompt')).to_have_value('x' * 16380)
        expect(page.locator('#wc-draft-preview')).to_have_value('addition')
        page.locator('#wc-draft-discard').click()
        for bad in ['a\x00b', 'a\u202eb', '\ufeffreply', 'reply ' + TOKEN]:
            overlay['mutate'] = lambda row, text=bad: _alter_turn(row, text=text)
            _refresh_preview(page)
            action = page.locator('#wc-latest-turn .wc-reply-draft')
            if action.count():
                action.evaluate('button => button.click()')
            expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
            expect(page.locator('#wc-prompt')).to_have_value('x' * 16380)
        assert control_server[3][0].prompts == ['PRIVATE ORIGINAL PROMPT']
        assert page.evaluate('window.replyExecuted') is None
        _privacy(page, errors, network)
    finally:
        context.close()


def test_file_preview_and_reply_preview_share_one_explicit_editor(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    try:
        _completed(page, control_server)
        _prepare(page)
        page.locator('#wc-draft-file').set_input_files({
            'name': 'followup.txt', 'mimeType': 'text/plain', 'buffer': b'explicit file draft'})
        expect(page.locator('#wc-draft-preview')).to_have_value('explicit file draft')
        expect(page.locator('#wc-draft-preview-caption')).to_have_text('导入草稿预览（可编辑）')
        _prepare(page)
        page.locator('#wc-draft-discard').click()
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        expect(page.locator('#wc-prompt')).to_have_value('')
        assert control_server[3][0].prompts == ['PRIVATE ORIGINAL PROMPT']
        _privacy(page, errors, network)
    finally:
        context.close()


def test_unknown_submission_blocks_stale_reply_button_and_keeps_original_body(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    try:
        _completed(page, control_server)
        stale = page.locator('#wc-latest-turn .wc-reply-draft').element_handle()
        _prepare(page)
        overlay = _lost_send(page)
        page.locator('#wc-prompt').fill('original unknown instruction')
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        original = page.locator('#wc-retained-body').text_content()
        fixed = json.loads(original)
        assert fixed['body']['prompt'] == 'original unknown instruction'
        assert fixed['request_id'] == overlay['posts'][0][1]
        stale.evaluate('button => button.click()')
        page.locator('#wc-draft-apply').evaluate('button => button.click()')
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        assert len(overlay['posts']) == 1
        assert control_server[3][0].prompts == ['PRIVATE ORIGINAL PROMPT', 'original unknown instruction']
        _privacy(page, errors, network)
    finally:
        context.close()
