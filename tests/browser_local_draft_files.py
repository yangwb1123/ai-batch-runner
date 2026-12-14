"""Real Chrome local draft files; synthetic runtime only, never a real provider."""
import json
from pathlib import Path

import pytest
from playwright.sync_api import expect

from browser_local_control import (
    TOKEN, _create, _lost_send, _open, _privacy, _screenshot, _wait,
    chrome, control_server,
)


def _files(page):
    expect(page.locator('#wc-draft-files')).to_have_count(1)
    page.locator('#wc-draft-files > summary').click()


def _choose(page, raw, name='draft.txt'):
    page.locator('#wc-draft-file').set_input_files({'name': name, 'mimeType': 'text/plain', 'buffer': raw})


def _save(page):
    with page.expect_download() as observed:
        page.locator('#wc-draft-save').click()
    download = observed.value
    assert download.suggested_filename.endswith('.txt')
    return Path(download.path()).read_bytes()


def _cancel_leave(page):
    initial = page.url
    def dismiss(dialog):
        assert dialog.type == 'beforeunload'
        dialog.dismiss()
    page.once('dialog', dismiss)
    with page.expect_event('dialog', timeout=5000):
        page.evaluate("location.assign('about:blank')")
    assert page.url == initial


@pytest.mark.parametrize('width', [1440, 390])
def test_native_draft_download_preview_edit_latest_append_and_explicit_send(chrome, control_server, width):
    context, page, errors, network = _open(chrome, control_server, width)
    _origin, _server, service, runtimes, requests, _source, _foreign = control_server
    initial = '原草稿 <script>literal</script>\n中文 Δ🙂'
    imported = '文件目标\n<script>window.draftExecuted=true</script>\n<img src=https://probe.invalid/draft>\n中文 Δ🙂'
    edited = imported + '\n补充验收：只修改明确范围。'
    latest = '预览期间手工更新的原稿'
    try:
        session = _create(page, runtimes)
        _files(page)
        page.locator('#wc-prompt').fill(initial)
        assert _save(page) == initial.encode('utf-8')
        before = len([row for row in requests if row['method'] == 'POST'])
        _choose(page, imported.encode('utf-8'))
        expect(page.locator('#wc-draft-preview')).to_have_value(imported)
        expect(page.locator('#wc-prompt')).to_have_value(initial)
        page.locator('#wc-draft-preview').fill(edited)
        page.locator('#wc-prompt').fill(latest)
        page.locator('#wc-draft-preview').scroll_into_view_if_needed()
        _screenshot(page, f'local-draft-files-preview-{width}.png')
        _cancel_leave(page)
        expect(page.locator('#wc-prompt')).to_have_value(latest)
        expect(page.locator('#wc-draft-preview')).to_have_value(edited)
        page.locator('#wc-draft-apply').click()
        expected = latest + '\n\n' + edited
        expect(page.locator('#wc-prompt')).to_have_value(expected)
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        page.locator('#wc-draft-apply').evaluate('button => button.click()')
        expect(page.locator('#wc-prompt')).to_have_value(expected)
        assert _save(page) == expected.encode('utf-8')
        assert len([row for row in requests if row['method'] == 'POST']) == before
        assert runtimes[0].prompts == [] and page.evaluate('window.draftExecuted') is None
        assert not any('probe.invalid' in url for url in network)
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        _wait(lambda: runtimes[0].prompts == [expected])
        assert len([row for row in requests if row['method'] == 'POST']) == before + 1
        assert service.detail(session)['active_job_id']
        _screenshot(page, f'local-draft-files-{width}.png')
        _privacy(page, errors, network)
    finally:
        context.close()


def test_crlf_import_discloses_editor_lf_and_downloads_the_visible_preview(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    try:
        _files(page)
        _choose(page, '第一行\r\n第二行\r末行 Δ🙂'.encode('utf-8'))
        expect(page.locator('#wc-draft-note')).to_contain_text('LF')
        expect(page.locator('#wc-draft-preview')).to_have_value('第一行\n第二行\n末行 Δ🙂')
        page.locator('#wc-draft-apply').click()
        expect(page.locator('#wc-prompt')).to_have_value('第一行\n第二行\n末行 Δ🙂')
        assert _save(page) == '第一行\n第二行\n末行 Δ🙂'.encode('utf-8')
        assert control_server[3] == []
        _choose(page, b'\xef\xbb\xbfprompt')
        expect(page.locator('#wc-draft-note')).to_contain_text('BOM')
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        expect(page.locator('#wc-prompt')).to_have_value('第一行\n第二行\n末行 Δ🙂')
        _privacy(page, errors, network)
    finally:
        context.close()


def test_refresh_keeps_preview_focus_while_disabling_file_operations(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    held = []
    paused = {'active': True}
    def pause(route):
        if paused['active']: held.append(route)
        else: route.continue_()
    try:
        _files(page)
        _choose(page, b'editable draft')
        page.locator('#wc-draft-preview').fill('keep editing through refresh')
        page.locator('#wc-draft-preview').focus()
        page.route('**/api/workspace-control/context', pause)
        page.locator('#wc-refresh').evaluate('button => button.click()')
        expect(page.locator('#wc-access')).to_contain_text('正在重新核对')
        expect(page.locator('#wc-draft-preview')).to_have_value('keep editing through refresh')
        expect(page.locator('#wc-draft-save')).to_be_disabled()
        expect(page.locator('#wc-draft-file')).to_be_disabled()
        expect(page.locator('#wc-draft-apply')).to_be_disabled()
        assert page.locator('#wc-draft-preview').evaluate('element => document.activeElement === element')
        page.wait_for_timeout(30)
        assert len(held) == 1
        paused['active'] = False
        held.pop().continue_()
        expect(page.locator('#wc-draft-apply')).to_be_enabled()
        expect(page.locator('#wc-draft-preview')).to_have_value('keep editing through refresh')
        page.unroute('**/api/workspace-control/context', pause)
        page.locator('#source').select_option(control_server[6]['source_id'])
        expect(page.locator('#wc-draft-preview-box')).to_be_hidden()
        expect(page.locator('#wc-prompt')).to_have_value('')
        _privacy(page, errors, network)
    finally:
        context.close()


def test_unknown_write_keeps_original_body_and_key_and_blocks_draft_files(chrome, control_server):
    context, page, errors, network = _open(chrome, control_server)
    sent = []
    def observe(request):
        if request.method == 'POST' and request.url.endswith('/turn'):
            sent.append((request.post_data, request.headers.get('idempotency-key')))
    page.on('request', observe)
    try:
        _create(page, control_server[3])
        _files(page)
        _lost_send(page)
        page.locator('#wc-prompt').fill('original unknown instruction')
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        expect(page.locator('#wc-retained-body')).to_contain_text('original unknown instruction')
        original = page.locator('#wc-retained-body').text_content()
        recorded = json.loads(original)
        assert len(sent) == 1 and recorded['body'] == json.loads(sent[0][0])
        assert recorded['request_id'] == sent[0][1]
        expect(page.locator('#wc-draft-save')).to_be_disabled()
        expect(page.locator('#wc-draft-file')).to_be_disabled()
        expect(page.locator('#wc-draft-apply')).to_be_disabled()
        page.locator('#wc-draft-save').evaluate('button => button.click()')
        page.locator('#wc-refresh').click()
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        assert len(sent) == 1 and control_server[3][0].prompts == ['original unknown instruction']
        _privacy(page, errors, network)
    finally:
        context.close()
