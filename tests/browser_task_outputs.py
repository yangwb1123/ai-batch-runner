"""Actual Chrome declared-output journey with owned synthetic task files only."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re

import pytest
from playwright.sync_api import expect

from browser_task_browse import chrome
from test_task_outputs import BODY, REASON, TOKEN, output_case
from pbatch import task_sources


@pytest.fixture
def output_browser_case(output_case, tmp_path):
    case = output_case
    (case.workspace / 'second.md').write_text('second declared result')
    another = dict(case.row, task_id='other-task', task_brief='other output task',
                   outputs=['second.md'], ts='2026-11-16T00:01:00Z')
    case.ledger.write_text(json.dumps(case.row) + '\n' + json.dumps(another) + '\n')
    foreign_data, foreign_workspace = tmp_path / 'foreign-data', tmp_path / 'foreign-workspace'
    foreign_data.mkdir()
    foreign_workspace.mkdir()
    case.foreign = task_sources.register_source(task_sources.source(
        'foreign output project', str(foreign_data), str(foreign_workspace)))
    return case


def _open(chrome, case, width=1440):
    context = chrome.new_context(viewport={'width': width, 'height': 844 if width < 600 else 1000})
    page = context.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append((request.method, request.url)))
    page.goto(case.base + '/', wait_until='domcontentloaded')
    page.locator('#token-input').fill(TOKEN)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#tasks tr')).to_have_count(2)
    return context, page, errors, requests


def _select(page, title='historical output fixture', width=1440):
    rows = page.locator('#mobile-tasks article' if width < 600 else '#tasks tr')
    rows.filter(has_text=title).get_by_role('button').click()
    expect(page.locator('#task-summary')).to_contain_text(title)


def _preview(page):
    page.locator('#task-output-load').click()
    expect(page.locator('#task-output-list .task-output-open')).to_have_count(1)
    page.locator('#task-output-list .task-output-open').click()
    expect(page.locator('#task-output-content')).to_have_text(BODY)


def _body_reads(requests):
    return [(method, url) for method, url in requests
            if re.search(r'/api/task-outputs/tc-[a-f0-9]{32}/out-[a-f0-9]{32}(?:\?|$)', url)]


def _privacy(page, errors, requests):
    assert errors == []
    assert page.evaluate('window.outputExecuted') is None
    assert page.evaluate('localStorage.length === 0 && sessionStorage.length === 0')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert TOKEN not in page.url and all(method == 'GET' for method, _ in requests)


@pytest.mark.parametrize('width', [1440, 390])
def test_history_reason_explicit_result_and_ordinary_polling_snapshot(chrome, output_browser_case, width):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case, width)
    try:
        _select(page, width=width)
        expect(page.locator('#task-summary')).to_contain_text(REASON)
        expect(page.locator('#task-output-declarations')).to_contain_text('result.md')
        assert not any('/api/task-outputs/' in url for _, url in requests)
        _preview(page)
        assert len(_body_reads(requests)) == 1
        expect(page.locator('#task-output-preview-meta')).to_contain_text(hashlib.sha256(BODY.encode()).hexdigest())
        expect(page.locator('#task-output-preview-meta')).to_contain_text('未自动刷新')
        before = sum('/api/task-browser' in url for _, url in requests)
        page.wait_for_timeout(5400)
        assert sum('/api/task-browser' in url for _, url in requests) > before
        expect(page.locator('#task-output-content')).to_have_text(BODY)
        assert len(_body_reads(requests)) == 1
        directory = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
        if directory:
            Path(directory).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(directory) / f'task-output-result-{width}.png'), full_page=False)
        _privacy(page, errors, requests)
    finally:
        context.close()


@pytest.mark.parametrize('change', ['task', 'source', 'credential', 'hidden', 'pagehide', 'metadata'])
def test_context_changes_remove_old_result(chrome, output_browser_case, change):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    try:
        page.evaluate('stopPolling()')
        _select(page)
        _preview(page)
        if change == 'task':
            _select(page, 'other output task')
        elif change == 'source':
            page.locator('#source').select_option(case.foreign['source_id'])
            expect(page.locator('#tasks tr')).to_have_count(0)
        elif change == 'credential':
            page.locator('#token-form').evaluate('form => form.hidden = false')
            page.locator('#token-input').fill('changed-invalid-synthetic-token')
            page.locator('#token-form').evaluate('form => form.requestSubmit()')
            expect(page.locator('#connection')).to_contain_text('认证失败')
        elif change == 'hidden':
            page.evaluate("""() => {
              Object.defineProperty(document,'hidden',{configurable:true,value:true});
              Object.defineProperty(document,'visibilityState',{configurable:true,value:'hidden'});
              document.dispatchEvent(new Event('visibilitychange'));
            }""")
        elif change == 'pagehide':
            page.evaluate("window.dispatchEvent(new Event('pagehide'))")
        else:
            case.body.write_text('changed current result with a different size')
            page.evaluate('async () => await refresh(true)')
        expect(page.locator('#task-output-content')).to_have_text('')
        expect(page.locator('#task-output-preview')).to_be_hidden()
        assert len(_body_reads(requests)) == 1 and errors == []
    finally:
        context.close()


def test_late_preview_cannot_publish_after_task_switch(chrome, output_browser_case):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    held = []
    try:
        page.evaluate('stopPolling()')
        _select(page)
        page.locator('#task-output-load').click()
        expect(page.locator('#task-output-list .task-output-open')).to_be_enabled()
        page.route(re.compile(r'/api/task-outputs/tc-[a-f0-9]{32}/out-[a-f0-9]{32}\?'),
                   lambda route: held.append(route))
        page.locator('#task-output-list .task-output-open').click()
        page.wait_for_timeout(50)
        assert len(held) == 1
        _select(page, 'other output task')
        held[0].continue_()
        page.wait_for_timeout(80)
        expect(page.locator('#task-output-content')).to_have_text('')
        assert BODY not in page.locator('#task-outputs').inner_text()
        _privacy(page, errors, requests)
    finally:
        context.close()


@pytest.mark.parametrize('status,code', [(401, 'authorization_required'), (403, 'private_path'), (404, 'missing'),
    (409, 'output_changed'), (413, 'too_large'), (503, 'output_unavailable')])
def test_failed_explicit_reread_never_keeps_old_preview(chrome, output_browser_case, status, code):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    try:
        page.evaluate('stopPolling()')
        _select(page)
        _preview(page)
        page.route(re.compile(r'/api/task-outputs/tc-[a-f0-9]{32}/out-[a-f0-9]{32}\?'),
            lambda route: route.fulfill(status=status, json={'error': 'synthetic output refusal', 'code': code}))
        page.locator('#task-output-list .task-output-open').click()
        expect(page.locator('#task-output-content')).to_have_text('')
        expect(page.locator('#task-output-preview')).to_be_hidden()
        expect(page.locator('#task-output-status')).not_to_have_text('')
        assert len(_body_reads(requests)) == 2
        if status == 403:
            expect(page.locator('#connection')).to_contain_text('已连接')
            expect(page.locator('#tasks tr')).to_have_count(2)
        if status == 401:
            expect(page.locator('#connection')).to_contain_text('认证失败')
            expect(page.locator('#tasks tr')).to_have_count(0)
        _privacy(page, errors, requests)
    finally:
        context.close()


@pytest.mark.parametrize('field,value', [
    ('task_id', 'tc-' + '0' * 32), ('source_id', 'src-' + '0' * 24),
    ('ref', 'out-' + '0' * 32), ('revision', 'om-' + '0' * 64),
    ('sha256', '0' * 64), ('bytes', 1), ('content_kind', 'binary'),
])
def test_mismatched_preview_contract_cannot_replace_old_body(chrome, output_browser_case, field, value):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    try:
        page.evaluate('stopPolling()')
        _select(page)
        _preview(page)

        def mismatch(route):
            response = route.fetch()
            payload = response.json()
            payload[field] = value
            route.fulfill(response=response, json=payload)

        page.route(re.compile(r'/api/task-outputs/tc-[a-f0-9]{32}/out-[a-f0-9]{32}\?'), mismatch)
        page.locator('#task-output-list .task-output-open').click()
        expect(page.locator('#task-output-content')).to_have_text('')
        expect(page.locator('#task-output-preview')).to_be_hidden()
        assert len(_body_reads(requests)) == 2
        _privacy(page, errors, requests)
    finally:
        context.close()


def test_auxiliary_selection_then_task_is_readable_without_waiting_for_poll(chrome, output_browser_case):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    try:
        page.evaluate('stopPolling()')
        _select(page)
        _preview(page)
        page.evaluate("selected=''; clearIntentPanel()")
        expect(page.locator('#task-output-content')).to_have_text('')
        _select(page)
        expect(page.locator('#task-output-load')).to_be_enabled()
        _preview(page)
        assert len(_body_reads(requests)) == 2
        _privacy(page, errors, requests)
    finally:
        context.close()


def test_non_json_unauthorized_reply_still_revokes_old_result(chrome, output_browser_case):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    try:
        page.evaluate('stopPolling()')
        _select(page)
        _preview(page)
        page.route(re.compile(r'/api/task-outputs/tc-[a-f0-9]{32}/out-[a-f0-9]{32}\?'),
            lambda route: route.fulfill(status=401, content_type='text/html', body='<p>expired</p>'))
        page.locator('#task-output-list .task-output-open').click()
        expect(page.locator('#task-output-content')).to_have_text('')
        expect(page.locator('#connection')).to_contain_text('认证失败')
        expect(page.locator('#tasks tr')).to_have_count(0)
        _privacy(page, errors, requests)
    finally:
        context.close()


@pytest.mark.parametrize('mutation', ['extra_field', 'wrong_source'])
def test_mismatched_manifest_never_reuses_previous_preview(chrome, output_browser_case, mutation):
    case = output_browser_case
    context, page, errors, requests = _open(chrome, case)
    try:
        page.evaluate('stopPolling()')
        _select(page)
        _preview(page)

        def mismatch(route):
            response = route.fetch()
            payload = response.json()
            if mutation == 'extra_field':
                payload['unknown_field'] = 'must be rejected'
            else:
                payload['source_id'] = 'src-' + '0' * 24
            route.fulfill(response=response, json=payload)

        page.route(re.compile(r'/api/task-outputs/tc-[a-f0-9]{32}\?'), mismatch)
        page.locator('#task-output-load').click()
        expect(page.locator('#task-output-content')).to_have_text('')
        expect(page.locator('#task-output-list .task-output-open')).to_have_count(0)
        assert len(_body_reads(requests)) == 1
        _privacy(page, errors, requests)
    finally:
        context.close()
