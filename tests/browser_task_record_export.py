"""Real Chrome task-summary download; local temporary records, no real provider."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from browser_local_web import TOKEN, TITLE, existing_web
from browser_task_browse import chrome
from browser_local_control import (
    TOKEN as CONTROL_TOKEN, _create, _lost_send, _open as _control_page,
    _privacy as _control_privacy, control_server,
)

FETCH_OBSERVER = """() => {
  const original=window.fetch.bind(window);window.exportFetchCalls=[];
  window.fetch=(...args)=>{window.exportFetchCalls.push(typeof args[0]==='string'?args[0]:args[0].url);return original(...args)};
}"""


def _zero_record(fixture):
    ledger = fixture[1] / 'agents' / 'ledger.jsonl'
    with ledger.open('rb') as stream:
        raw = stream.read(65537)
    assert len(raw) <= 65536
    row = json.loads(raw)
    row.update(elapsed_ms=0, outputs=['/NOT-EXPORTED-ARTIFACT.txt'], private_unknown='NOT-EXPORTED-UNKNOWN')
    ledger.write_text(json.dumps(row) + '\n')


def _readonly_page(chrome, fixture, width):
    context = chrome.new_context(viewport={'width': width, 'height': 844 if width < 600 else 1000})
    page = context.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append((request.method, request.url))
            if '/api/' in request.url else None)
    page.goto(fixture[0], wait_until='domcontentloaded')
    page.locator('#token-input').fill(TOKEN)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#tasks tr')).to_have_count(1)
    expect(page.locator('#connection')).to_contain_text('已连接')
    page.evaluate('stopPolling()')
    page.evaluate(FETCH_OBSERVER)
    target = page.locator('#mobile-tasks') if width < 600 else page.locator('#tasks')
    target.get_by_role('button', name='详情', exact=width >= 600).click()
    expect(page.locator('#task-summary')).to_be_visible()
    return context, page, errors, requests


def _download(page):
    with page.expect_download() as observed:
        traffic = page.locator('#task-record-download').evaluate("""button => {
          const before=window.exportFetchCalls.length;button.click();
          return {before,after:window.exportFetchCalls.length};
        }""")
    assert traffic['before'] == traffic['after'], 'Summary download made an API request'
    download = observed.value
    assert download.suggested_filename.endswith('.json')
    with Path(download.path()).open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
    assert len(raw) <= 1024 * 1024
    return json.loads(raw.decode('utf-8')), raw


def _assert_record(value, expected, token):
    assert set(value) == {'schema', 'exported_at', 'task', 'window', 'coverage', 'verification'}
    assert value['schema'] == 'abr.task-summary-export.v1'
    row = value['task']
    assert set(row) == {'task_id', 'source_id', 'title', 'project', 'kind', 'run_id', 'local_task_id',
                        'status', 'phase', 'latest_step', 'elapsed_wall_seconds',
                        'recorded_execution_status', 'recorded_merge_status', 'goal_links', 'models'}
    for name in ['task_id', 'source_id', 'title', 'project', 'kind', 'run_id', 'local_task_id', 'status', 'phase']:
        assert row[name] == expected[name]
    assert row['latest_step'] == (expected['flow']['last_observed_stage'] or expected['phase'])
    assert row['elapsed_wall_seconds'] == expected['time']['elapsed_wall_seconds']
    assert row['recorded_execution_status'] == (expected.get('scheduling') or {}).get('execution_status')
    assert row['recorded_merge_status'] == expected['delivery'].get('merge_status')
    assert row['models'] == [{key: item.get(key) for key in ['agent', 'provider', 'model', 'thinking']}
                              for item in expected['llm']]
    assert value['verification']['goal_acceptance'] == 'not_verified'
    assert value['coverage']['record_is_projection'] is True
    assert value['coverage']['history_is_bounded'] is True
    assert value['coverage']['partial_window'] is expected['analysis']['partial_window']
    serialized = json.dumps(value, ensure_ascii=False)
    for secret in [token, '/NOT-EXPORTED-ARTIFACT.txt', 'NOT-EXPORTED-UNKNOWN']:
        assert secret not in serialized
    for key in ['artifacts', 'plan', 'observations', 'cost_detail', 'data_dir', 'request_search', 'search']:
        assert '"' + key + '":' not in serialized


def _screenshot(page, name):
    folder = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if folder:
        target = Path(folder)
        target.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target / name), full_page=False)


@pytest.mark.parametrize('width', [1440, 390])
def test_default_read_only_task_record_download(chrome, existing_web, width):
    _zero_record(existing_web)
    context, page, errors, requests = _readonly_page(chrome, existing_web, width)
    try:
        # This fixture starts the real `web` CLI without --control.
        response = context.request.get(existing_web[0] + 'api/workspace-control/context',
                                       headers={'Authorization': 'Bearer ' + TOKEN})
        assert response.status == 200 and response.json()['data']['enabled'] is False
        expect(page.get_by_role('button', name='导出当前任务摘要', exact=True)).to_have_count(1)
        expect(page.locator('#task-record-download')).to_be_enabled()
        expected = json.loads(page.locator('#detail').text_content())
        request_count = len(requests)
        value, raw = _download(page)
        page.wait_for_timeout(30)
        assert len(requests) == request_count, 'Read-only summary download made an API request'
        _assert_record(value, expected, TOKEN)
        assert value['task']['elapsed_wall_seconds'] == 0
        assert any(feed['available'] is False for feed in value['coverage']['source_feeds'])
        assert value['task']['models'][0]['thinking'] is None
        assert value['task']['title'] == TITLE
        expect(page.locator('#task-record-export-note')).to_contain_text('下载')
        assert page.evaluate('window.untrustedTask') is None
        assert errors == [] and all(method == 'GET' for method, _url in requests)
        assert TOKEN not in page.url and page.evaluate('localStorage.length === 0 && sessionStorage.length === 0')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        _screenshot(page, f'task-record-readonly-{width}.png')
    finally:
        context.close()


def test_refresh_and_query_invalidate_the_previous_download(chrome, existing_web):
    context, page, errors, _requests = _readonly_page(chrome, existing_web, 1440)
    held = []

    def pause_once(route):
        if not held:
            held.append(route)
        else:
            route.continue_()

    try:
        _download(page)
        page.route('**/api/task-browser?*', pause_once)
        page.locator('#refresh').evaluate('button => button.click()')
        expect(page.locator('#task-record-export')).to_be_hidden()
        expect(page.locator('#task-record-download')).to_be_disabled()
        page.wait_for_timeout(30)
        assert len(held) == 1
        held[0].continue_()
        expect(page.locator('#task-record-download')).to_be_enabled()
        page.unroute('**/api/task-browser?*', pause_once)
        page.locator('#task-browser-controls').evaluate('element => element.open = true')
        page.locator('#task-browser-query').fill('nonexistent export task')
        page.locator('#task-browser-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#task-record-export')).to_be_hidden()
        assert errors == []
    finally:
        context.close()


def test_unknown_sdk_submission_does_not_block_historical_record_export(chrome, control_server):
    context, page, errors, network = _control_page(chrome, control_server)
    try:
        page.evaluate('stopPolling()')
        page.evaluate(FETCH_OBSERVER)
        _create(page, control_server[3])
        _lost_send(page)
        prompt = 'PRIVATE-UNKNOWN-REQUEST-CONTENT'
        page.locator('#wc-prompt').fill(prompt)
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retained-body')).to_contain_text(prompt)
        expect(page.locator('#wc-retry')).to_be_enabled()
        original = page.locator('#wc-retained-body').text_content()
        record = json.loads(original)
        page.locator('#tasks tr button').first.click()
        expect(page.locator('#task-record-download')).to_be_enabled()
        expected = json.loads(page.locator('#detail').text_content())
        before = len([row for row in control_server[4] if row['method'] == 'POST'])
        value, raw = _download(page)
        _assert_record(value, expected, CONTROL_TOKEN)
        for secret in [prompt, record['request_id']]:
            assert secret not in raw.decode('utf-8')
        assert len([row for row in control_server[4] if row['method'] == 'POST']) == before
        assert control_server[3][0].prompts == [prompt]
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        expect(page.locator('#wc-prompt')).to_have_value(prompt)
        _control_privacy(page, errors, network)
    finally:
        context.close()
