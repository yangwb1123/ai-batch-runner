"""Real Chrome task-first layout; synthetic records and runtimes only."""
from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

from browser_task_browse import _open, _privacy, _screenshot, chrome, task_browse_server
from browser_local_control import (
    _create, _lost_send, _open as _open_control, _privacy as _control_privacy, control_server,
)
from pbatch import task_sources
from test_task_goals import define
from test_task_intents import import_value, manifest, message


@pytest.fixture
def layout_server(task_browse_server):
    source = task_browse_server[3]
    task_sources.register_source(source)
    goal = define(source)
    intent = import_value(source, goal, manifest(goal, [message(
        text='目标：保留布局合成记录。必须保留当前草稿。下一步只读核对布局。')]))
    return task_browse_server, goal, intent


def _more(page):
    more = page.locator('#more-observations')
    if more.count():
        more.evaluate('element => element.open = true')


def test_selecting_intent_after_task_clears_the_prior_task_summary(layout_server, chrome):
    fixture, _goal, intent = layout_server
    context, page, errors = _open(chrome, fixture, 1440)
    try:
        # Isolate the explicit click from incidental polling; refresh has its own case.
        page.evaluate('stopPolling()')
        expect(page.locator('#intents button')).to_have_count(1)
        page.locator('#tasks tr button').first.click()
        expect(page.locator('#task-summary')).to_be_visible()
        expect(page.locator('#task-summary button')).to_have_count(1)
        _more(page)
        page.locator('#intents button').click()
        expect(page.locator('#intent-detail')).to_be_visible()
        assert json.loads(page.locator('#detail').text_content())['intent_id'] == intent['intent_id']
        expect(page.locator('#task-summary')).to_be_hidden(timeout=1000)
        expect(page.locator('#task-summary button')).to_have_count(0)
        _privacy(page, errors)
    finally:
        context.close()



@pytest.mark.parametrize('width', [1440, 390])
def test_primary_task_layout_navigation_and_native_observation_folding(layout_server, chrome, width):
    fixture, _goal, _intent = layout_server
    context, page, errors = _open(chrome, fixture, width)
    network = []
    page.on('request', lambda request: network.append(request)
            if '/api/' in request.url else None)
    try:
        expect(page.locator('#task-navigation')).to_have_attribute('aria-label', '工作台区域')
        expect(page.locator('#more-observations')).to_have_count(1)
        assert not page.locator('#more-observations').evaluate('element => element.open')
        assert not page.locator('#record-raw').evaluate('element => element.open')
        expect(page.locator('#attention-summary')).to_be_visible()
        assert page.locator('#attention-summary').evaluate("element => !element.closest('#more-observations')")
        assert page.evaluate("""() => {
          const task=document.getElementById('task-workspace'), detail=document.getElementById('record-details-panel');
          const control=document.getElementById('workspace-control-box'), more=document.getElementById('more-observations');
          return !!(task.compareDocumentPosition(detail)&Node.DOCUMENT_POSITION_FOLLOWING) &&
            !!(detail.compareDocumentPosition(control)&Node.DOCUMENT_POSITION_FOLLOWING) &&
            !!(control.compareDocumentPosition(more)&Node.DOCUMENT_POSITION_FOLLOWING) && !more.contains(detail);
        }""")
        if width == 390:
            assert page.locator('#mobile-tasks h3').first.bounding_box()['y'] < 500
        _screenshot(page, f'task-primary-initial-{width}.png', full_page=False)
        expect(page.locator('#wc-create')).to_be_enabled()
        page.locator('#wc-prompt').fill('keep this current workspace draft')
        # Isolate navigation's own traffic; periodic refresh is checked separately.
        page.evaluate('stopPolling()')
        before = len(network)
        for target in ['task-workspace', 'record-details-panel', 'workspace-control-box', 'more-observations']:
            page.locator('#task-navigation a[href="#' + target + '"]').click()
        summary = page.locator('#more-observations > summary')
        page.locator('#more-observations').evaluate('element => element.open = false')
        summary.focus()
        summary.press('Enter')
        assert page.locator('#more-observations').evaluate('element => element.open')
        summary.press('Space')
        assert not page.locator('#more-observations').evaluate('element => element.open')
        page.wait_for_timeout(50)
        assert len(network) == before
        expect(page.locator('#wc-prompt')).to_have_value('keep this current workspace draft')
        task_button = page.locator('#mobile-tasks .m-detail').first if width == 390 else page.locator('#tasks tr button').first
        task_button.click()
        expect(page.locator('#task-summary')).to_be_visible()
        assert page.locator('#task-summary').evaluate('element => document.activeElement === element')
        assert not page.locator('#record-raw').evaluate('element => element.open')
        assert page.locator('#task-summary').bounding_box()['y'] < 100
        _screenshot(page, f'task-primary-layout-{width}.png', full_page=False)
        _privacy(page, errors)
    finally:
        context.close()


def test_auxiliary_selection_refresh_keeps_folding_and_editor_focus(layout_server, chrome):
    fixture, goal, _intent = layout_server
    context, page, errors = _open(chrome, fixture, 1440)
    held = []
    def pause_first(route):
        if held:
            route.continue_()
        else:
            held.append(route)
    try:
        page.evaluate('stopPolling()')
        _more(page)
        page.locator('#goals button').click()
        assert json.loads(page.locator('#detail').text_content())['goal_id'] == goal['goal_key']
        assert page.locator('#record-raw').evaluate('element => element.open')
        assert page.locator('#record-details-panel').evaluate('element => document.activeElement === element')
        assert page.locator('#record-details-panel').bounding_box()['y'] < 100
        page.locator('#record-raw').evaluate('element => element.open = false')
        page.locator('#wc-prompt').fill('keep editing this exact current draft')
        page.locator('#wc-prompt').focus()
        page.evaluate("""() => {
          window.layoutScrolls=0;
          const original=Element.prototype.scrollIntoView;
          Element.prototype.scrollIntoView=function(...args){window.layoutScrolls++;return original.apply(this,args);};
        }""")
        page.route('**/api/task-browser**', pause_first)
        page.locator('#refresh').evaluate('element => element.click()')
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#goals tr')).to_have_count(0)
        assert page.locator('#wc-prompt').evaluate('element => document.activeElement === element')
        assert not page.locator('#record-raw').evaluate('element => element.open')
        assert page.locator('#more-observations').evaluate('element => element.open')
        assert page.evaluate('window.layoutScrolls') == 0
        assert len(held) == 1
        held[0].continue_()
        expect(page.locator('#tasks tr')).to_have_count(50)
        page.unroute('**/api/task-browser**', pause_first)
        expect(page.locator('#wc-prompt')).to_have_value('keep editing this exact current draft')
        assert page.locator('#wc-prompt').evaluate('element => document.activeElement === element')
        assert not page.locator('#record-raw').evaluate('element => element.open')
        assert page.locator('#more-observations').evaluate('element => element.open')
        assert page.evaluate('window.layoutScrolls') == 0
        assert json.loads(page.locator('#detail').text_content())['goal_id'] == goal['goal_key']
        _privacy(page, errors)
    finally:
        context.close()



def test_source_and_auth_changes_clear_selected_folded_record_bodies(layout_server, chrome):
    fixture, _goal, intent = layout_server
    context, page, errors = _open(chrome, fixture, 1440)
    try:
        page.evaluate('stopPolling()')
        _more(page)
        page.locator('#intents button').click()
        expect(page.locator('#intent-detail')).to_be_visible()
        assert json.loads(page.locator('#detail').text_content())['intent_id'] == intent['intent_id']
        page.locator('#record-raw').evaluate('element => element.open = false')
        page.locator('#wc-prompt').fill('clear this on an actual source change')
        page.locator('#source').select_option(fixture[4]['source_id'])
        expect(page.locator('#tasks tr')).to_have_count(1)
        expect(page.locator('#wc-prompt')).to_have_value('')
        expect(page.locator('#task-summary')).to_be_hidden()
        expect(page.locator('#intent-detail')).to_be_hidden()
        assert 'goal_key' not in page.locator('#detail').text_content()
        fixture[1].token = 'changed-synthetic-layout-token'
        page.locator('#refresh').click()
        expect(page.locator('#connection')).to_contain_text('认证失败')
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#goals tr')).to_have_count(0)
        expect(page.locator('#intents tr')).to_have_count(0)
        expect(page.locator('#detail')).to_contain_text('认证失败')
        _privacy(page, errors)
    finally:
        context.close()


def test_navigation_and_folding_preserve_unknown_submission_body_and_key(chrome, control_server):
    context, page, errors, network = _open_control(chrome, control_server)
    sent = []
    def observe(request):
        if request.method == 'POST':
            sent.append((request.url, request.post_data, request.headers.get('idempotency-key')))
    try:
        _create(page, control_server[3])
        page.on('request', observe)
        _lost_send(page)
        prompt = 'keep the exact uncertain instruction'
        page.locator('#wc-prompt').fill(prompt)
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retained-body')).to_contain_text(prompt)
        expect(page.locator('#wc-retry')).to_be_enabled()
        original = page.locator('#wc-retained-body').text_content()
        record = json.loads(original)
        assert len(sent) == 1 and record['body'] == json.loads(sent[0][1])
        assert record['request_id'] == sent[0][2]
        for target in ['more-observations', 'record-details-panel', 'workspace-control-box', 'task-workspace']:
            page.locator('#task-navigation a[href="#' + target + '"]').click()
        _more(page)
        page.locator('#record-raw').evaluate('element => element.open = true')
        page.locator('#record-raw > summary').click()
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        expect(page.locator('#wc-prompt')).to_have_value(prompt)
        assert len(sent) == 1 and control_server[3][0].prompts == [prompt]
        _control_privacy(page, errors, network)
    finally:
        context.close()
