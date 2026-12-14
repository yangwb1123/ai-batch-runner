"""Actual Chrome task history with synthetic local records, never a provider."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from browser_local_web import TOKEN, existing_web
from browser_task_browse import chrome
from browser_local_control import (
    _create, _lost_send, _open as _control_open, _privacy as _control_privacy, control_server,
)

LITERAL = '<img src=x onerror="window.historyExecuted=true">'


def _agent_records(data):
    base = {'run_id': 'history-agent', 'task_id': 'agent-task', 'phase': 'execution',
            'status': 'succeeded', 'task_brief': 'HISTORY-AGENT ' + LITERAL}
    rows = [{**base, 'attempt': index, 'stage': f'OBSERVED-{index:02} ' + LITERAL,
             'ts': f'2026-11-14T00:00:{index:02}Z'} for index in range(40)]
    rows.append({**rows[-1], 'status': 'running', 'ts': '2026-11-14T00:00:38Z'})
    for attempt, stamp in [(0, 0), (1, None)]:
        rows.append({**base, 'run_id': 'history-epoch', 'task_id': 'epoch-task',
                     'task_brief': 'HISTORY-EPOCH', 'stage': f'epoch-{attempt}', 'attempt': attempt, 'ts': stamp})
    (data / 'agents/ledger.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows))


@pytest.fixture
def history_web(existing_web):
    data = existing_web[1]
    _agent_records(data)
    path = data / 'campaign/state.jsonl'
    path.parent.mkdir(parents=True)
    base = {'direction_id': 'history-direction', 'campaign': 'fixture', 'module': 'core',
            'direction': 'HISTORY-CAMPAIGN ' + LITERAL, 'run_id': 'campaign-run', 'round_id': 'round-one'}
    values = [('RUNNING', '1969-12-31T23:59:59Z'), ('QUEUED', None), ('PASSED', 1e15)]
    rows = [{**base, 'status': status, 'updated_at': stamp, 'stage': 'declared-campaign-stage'}
            for status, stamp in values]
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    return existing_web


def _open(chrome, fixture, width):
    context = chrome.new_context(viewport={'width': width, 'height': 844 if width < 600 else 1000})
    page = context.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append((request.method, request.url)))
    page.goto(fixture[0], wait_until='domcontentloaded')
    page.locator('#token-input').fill(TOKEN)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#tasks tr')).to_have_count(3)
    expect(page.locator('#connection')).to_contain_text('已连接')
    page.evaluate('stopPolling()')
    target = page.locator('#mobile-tasks article' if width < 600 else '#tasks tr').first
    initial = page.locator('#task-record-history').evaluate("""node => ({history_hidden:node.hidden,
      history_height:node.getBoundingClientRect().height,viewport:innerWidth,
      scrollWidth:document.documentElement.scrollWidth})""")
    initial['first_task_y'] = target.bounding_box()['y']
    if width < 600:
        initial['first_h3_y'] = target.locator('h3').bounding_box()['y']
    assert initial['history_hidden'] and initial['history_height'] == 0
    assert initial['scrollWidth'] <= initial['viewport']
    folder = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if folder:
        path = Path(folder) / f'synthetic-history-initial-{width}-{fixture[1].name}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        assert not path.exists()
        path.write_text(json.dumps(initial, indent=2) + '\n')
    return context, page, errors, requests


def _pick(page, width, title):
    rows = page.locator('#mobile-tasks article' if width < 600 else '#tasks tr')
    rows.filter(has_text=title).get_by_role('button', name='详情', exact=width >= 600).click()
    expect(page.locator('#task-summary')).to_be_visible()
    return json.loads(page.locator('#detail').text_content())


def _read_history(page, expected):
    panel = page.locator('#task-record-history')
    expect(panel).to_be_visible()
    if not panel.evaluate('node => node.open'):
        panel.locator('summary').click()
    actual = page.locator('#task-record-history-list > li').evaluate_all("""nodes => nodes.map(node =>
      ({ref:node.getAttribute('data-record-ref'),text:node.textContent}))""")
    assert [row['ref'] for row in actual] == [row['record_ref'] for row in expected['observations']]
    for rendered, recorded in zip(actual, expected['observations']):
        for key in ['feed', 'status', 'stage', 'phase', 'record_ref']:
            assert str(recorded[key]) in rendered['text']
        assert '尝试／序列标记（记录值）：' + str(recorded['attempt']) in rendered['text']
        if recorded['ts'] is None:
            assert '时间：未追踪' in rendered['text']
        elif recorded['ts'] == 0:
            assert '1970-01-01' in rendered['text'] and 'UTC' in rendered['text']
        elif recorded['ts'] < 0:
            assert '1969-12-31' in rendered['text']
        elif recorded['ts'] == 1e15:
            assert '1000000000000000 Unix 秒' in rendered['text'] and '日期不可' in rendered['text']
    note = page.locator('#task-record-history-note').text_content()
    for marker in ['32', '未返回数量未追踪', '去重', '返回顺序']:
        assert marker in note
    expect(page.locator('#task-record-history-list a')).to_have_count(0)
    return actual


def _export(page):
    with page.expect_download() as observed:
        page.locator('#task-record-download').click()
    with Path(observed.value.path()).open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    assert len(raw) <= 1024 * 1024
    value = json.loads(raw.decode('utf-8'))
    assert value['schema'] == 'abr.task-summary-export.v1'
    assert set(value) == {'schema', 'exported_at', 'task', 'window', 'coverage', 'verification'}
    assert 'observations' not in value['task']
    return value


def _screenshot(page, width, title):
    folder = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if folder:
        target = Path(folder)
        target.mkdir(parents=True, exist_ok=True)
        page.locator('#task-record-history > summary').evaluate("node => node.scrollIntoView({block:'start'})")
        page.screenshot(path=str(target / f'synthetic-history-{title}-{width}.png'), full_page=False)


@pytest.mark.parametrize('width', [1440, 390])
def test_readonly_task_recent_record_history(chrome, history_web, width):
    context, page, errors, requests = _open(chrome, history_web, width)
    try:
        response = context.request.get(history_web[0] + 'api/workspace-control/context',
                                       headers={'Authorization': 'Bearer ' + TOKEN})
        assert response.status == 200 and response.json()['data']['enabled'] is False
        assert errors == []
        _pick(page, width, 'HISTORY-AGENT')
        expect(page.locator('details#task-record-history')).to_have_count(1)
        assert page.locator('#task-record-history').evaluate('node => !node.open')
        expect(page.locator('#task-summary button')).to_have_count(1)
        for title in ['HISTORY-AGENT', 'HISTORY-EPOCH', 'HISTORY-CAMPAIGN']:
            expected = _pick(page, width, title)
            count = len(requests)
            actual = _read_history(page, expected)
            page.wait_for_timeout(30)
            assert len(requests) == count, 'History disclosure made an additional request'
            if title == 'HISTORY-AGENT':
                assert len(actual) == 32 and expected['observations'][0]['attempt'] == 8
                assert expected['observations'][-1]['attempt'] == 39
                assert 'OBSERVED-39' in actual[-1]['text'] and '记录状态：succeeded' in actual[-1]['text']
            if title == 'HISTORY-CAMPAIGN':
                assert all('round-one:campaign-run' in row['text'] for row in actual)
                assert '目标验收' not in ''.join(row['text'] for row in actual)
            assert _export(page)['task']['task_id'] == expected['task_id']
            _screenshot(page, width, title)
        assert page.evaluate('window.historyExecuted') is None
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert errors == [] and all(method == 'GET' for method, _url in requests)
    finally:
        context.close()


def test_history_refresh_hides_old_rows_and_preserves_fold_and_query_draft(chrome, history_web):
    context, page, errors, _requests = _open(chrome, history_web, 1440)
    held = []

    def pause_once(route):
        if not held:
            held.append(route)
        else:
            route.continue_()

    try:
        selected = _pick(page, 1440, 'HISTORY-AGENT')
        _read_history(page, selected)
        page.locator('#task-browser-controls').evaluate('node => node.open = true')
        page.locator('#task-browser-query').fill('unsent history filter draft')
        page.locator('#task-browser-query').focus()
        page.route('**/api/task-browser?*', pause_once)
        page.locator('#refresh').evaluate('button => button.click()')
        expect(page.locator('#task-record-history')).to_be_hidden()
        expect(page.locator('#task-record-history-list li')).to_have_count(0)
        page.wait_for_timeout(30)
        assert len(held) == 1
        held[0].continue_()
        expect(page.locator('#task-record-history-list li')).to_have_count(32)
        page.unroute('**/api/task-browser?*', pause_once)
        assert page.locator('#task-record-history').evaluate('node => node.open')
        assert page.locator('#task-browser-query').evaluate('node => document.activeElement === node')
        expect(page.locator('#task-browser-query')).to_have_value('unsent history filter draft')
        options = page.locator('#source option').evaluate_all('nodes => nodes.map(node => node.value)')
        source = next(value for value in options if value and value != selected['source_id'])
        page.locator('#source').select_option(source)
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#task-record-history')).to_be_hidden()
        expect(page.locator('#task-record-history-list li')).to_have_count(0)
        assert errors == []
    finally:
        context.close()


def test_history_reading_preserves_unknown_sdk_request_without_new_post(chrome, control_server):
    context, page, errors, network = _control_open(chrome, control_server)
    try:
        page.evaluate('stopPolling()')
        _create(page, control_server[3])
        overlay = _lost_send(page)
        prompt = 'HISTORY-PRIVATE-UNKNOWN-REQUEST'
        page.locator('#wc-prompt').fill(prompt)
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        original = page.locator('#wc-retained-body').text_content()
        record = json.loads(original)
        before = len([row for row in control_server[4] if row['method'] == 'POST'])
        page.locator('#tasks tr button').first.click()
        _read_history(page, json.loads(page.locator('#detail').text_content()))
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        expect(page.locator('#wc-prompt')).to_have_value(prompt)
        assert len([row for row in control_server[4] if row['method'] == 'POST']) == before
        assert overlay['posts'] == [(json.dumps(record['body'], separators=(',', ':')), record['request_id'])]
        assert control_server[3][0].prompts == [prompt]
        _control_privacy(page, errors, network)
    finally:
        context.close()
