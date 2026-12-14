"""Actual Chrome and read-only local web CLI; synthetic source files only."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect

from pbatch import config, task_sources
from browser_local_web import _server_url
from browser_task_browse import chrome
from browser_local_control import (
    TOKEN as CONTROL_TOKEN, _create, _lost_send, _open as _control_open,
    _privacy as _control_privacy, control_server,
)

TOKEN = 'synthetic-source-coverage-token'
NAME = '正常来源 <img src=x onerror="window.sourceExecuted=true">'


def _records(data):
    path = data / 'agents' / 'ledger.jsonl'
    path.parent.mkdir(parents=True)
    row = {'run_id': 'source-run', 'task_id': 'source-task', 'attempt': 1,
           'stage': 'implement', 'phase': 'execution', 'status': 'succeeded',
           'ts': '2026-11-14T00:00:00Z', 'task_brief': 'source coverage synthetic task'}
    path.write_text((json.dumps(row) + '\n') * 2)


def _sources(tmp_path):
    workspace = tmp_path / 'workspace <svg onload=window.pathExecuted=true>'
    workspace.mkdir()
    data = config.data_dir(str(workspace))
    _records(data)
    healthy = task_sources.register_source(task_sources.source(NAME, str(data), str(workspace)))
    empty, broken = tmp_path / 'empty-runtime', tmp_path / 'broken-runtime'
    empty.mkdir()
    (broken / 'agents').mkdir(parents=True)
    (broken / 'agents/ledger.jsonl').write_text('{broken}\n{"unfinished":')
    campaign = broken / 'campaign-is-directory'
    campaign.mkdir()
    (broken / 'tasks').mkdir()
    (broken / 'tasks/attempts.jsonl').write_text('{}\n' * 513)
    missing = task_sources.register_source(task_sources.source('空运行目录', str(empty)))
    damaged = task_sources.register_source(task_sources.source('损坏和不完整', str(broken),
                                                              campaign_state=str(campaign)))
    return workspace, (healthy, missing, damaged)


@pytest.fixture
def source_web(tmp_path, monkeypatch):
    monkeypatch.delenv('PBATCH_DATA_DIR', raising=False)
    for variable, directory in [('PBATCH_RUNTIME_HOME', 'runtime'), ('XDG_CONFIG_HOME', 'config'),
                                ('XDG_CACHE_HOME', 'cache')]:
        monkeypatch.setenv(variable, str(tmp_path / directory))
    workspace, sources = _sources(tmp_path)
    catalog = task_sources.catalog_path().read_bytes()
    token = tmp_path / 'access-token'
    token.write_text(TOKEN)
    token.chmod(0o600)
    root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ, PYTHONPATH=str(root))
    environment.pop('PBATCH_OPS_TOKEN', None)
    environment.pop('PBATCH_OPS_TOKEN_FILE', None)
    command = [sys.executable, '-u', str(root / 'pi-batch.py'), 'web', '--port', '0', '--token-file', str(token)]
    with (tmp_path / 'server.log').open('w+') as output:
        process = subprocess.Popen(command, cwd=workspace, env=environment,
                                   stdout=output, stderr=subprocess.STDOUT)
        try:
            yield _server_url(process, output), sources
            assert task_sources.catalog_path().read_bytes() == catalog
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def _open(chrome, fixture, width):
    context = chrome.new_context(viewport={'width': width, 'height': 844 if width < 600 else 1000})
    page = context.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: requests.append((request.method, request.url)))
    page.goto(fixture[0], wait_until='domcontentloaded')
    page.locator('#token-input').fill(TOKEN)
    page.locator('#token-form').evaluate('form => form.requestSubmit()')
    expect(page.locator('#tasks tr')).to_have_count(1)
    expect(page.locator('#connection')).to_contain_text('已连接')
    page.evaluate('stopPolling()')
    return context, page, errors, requests


def _card(page, source):
    return page.locator('#task-source-coverage-list article[data-source-id="' + source['source_id'] + '"]')


def _assert_cards(page, sources):
    healthy, empty, broken = [_card(page, source) for source in sources]
    expect(healthy).to_contain_text(NAME)
    for key in ['data_dir', 'workspace']:
        expect(healthy).to_contain_text(sources[0][key])
    agents = healthy.locator('[data-feed="agents"]')
    expect(agents).to_contain_text('已读取记录文件')
    expect(agents).to_contain_text('已读取记录数')
    expect(agents.get_by_text('已读取记录数，非任务数：2', exact=True)).to_have_count(1)
    expect(empty).to_contain_text('未声明')
    expect(empty.locator('[data-feed="agents"]')).to_contain_text('未发现记录文件')
    expect(empty.locator('[data-feed="agents"]').get_by_text('已读取记录数，非任务数：0', exact=True)).to_have_count(1)
    expect(broken.locator('[data-feed="campaign"]')).to_contain_text('读取错误')
    expect(broken.locator('[data-feed="campaign"]')).not_to_contain_text('未发现记录文件')
    expect(broken.locator('[data-feed="agents"]')).to_contain_text('末尾未完成记录：是')
    expect(broken.locator('[data-feed="agents"]')).to_contain_text('损坏')
    expect(broken.locator('[data-feed="attempts"]')).to_contain_text('截断')
    expect(page.locator('#task-source-coverage-list a')).to_have_count(0)


def _screenshot(page, width, stage):
    folder = os.environ.get('PBATCH_BROWSER_EVIDENCE_DIR')
    if folder:
        target = Path(folder)
        target.mkdir(parents=True, exist_ok=True)
        name = f'synthetic-coverage-{stage}-{width}'
        page.screenshot(path=str(target / (name + '.png')), full_page=False)
        metrics = page.evaluate("""() => ({viewport:innerWidth,scrollWidth:document.documentElement.scrollWidth,
          source:{width:document.querySelector('#source').getBoundingClientRect().width,
            clientWidth:document.querySelector('#source').clientWidth,scrollWidth:document.querySelector('#source').scrollWidth}})""")
        if stage == 'collapsed':
            task = page.locator('#mobile-tasks article' if width < 600 else '#tasks tr').first
            metrics['first_task_y'] = task.bounding_box()['y']
        metrics.update(synthetic=True, physical_phone=False)
        (target / (name + '.json')).write_text(json.dumps(metrics, indent=2) + '\n')


@pytest.mark.parametrize('width', [1440, 390])
def test_readonly_source_coverage_cards(chrome, source_web, width):
    context, page, errors, requests = _open(chrome, source_web, width)
    try:
        response = context.request.get(source_web[0] + 'api/workspace-control/context',
                                       headers={'Authorization': 'Bearer ' + TOKEN})
        assert response.status == 200 and response.json()['data']['enabled'] is False
        expect(page.locator('#source option')).to_have_count(4)
        assert errors == [] and all(method == 'GET' for method, _url in requests)
        expect(page.locator('#snapshot-metadata section#task-source-coverage')).to_have_count(1)
        assert page.locator('#snapshot-metadata').evaluate('node => !node.open')
        _screenshot(page, width, 'collapsed')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        count = len(requests)
        page.locator('#snapshot-metadata > summary').click()
        expect(page.locator('#task-source-coverage-list article')).to_have_count(3)
        _assert_cards(page, source_web[1])
        page.wait_for_timeout(30)
        assert len(requests) == count, 'Opening source coverage made an additional read'
        assert page.evaluate('window.sourceExecuted || window.pathExecuted') is None
        page.locator('#snapshot-metadata > summary').evaluate("node => node.scrollIntoView({block:'start'})")
        _screenshot(page, width, 'open')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        _card(page, source_web[1][2]).locator('[data-feed="agents"]').evaluate("node => node.scrollIntoView({block:'start'})")
        _screenshot(page, width, 'bad-records')
        _card(page, source_web[1][2]).locator('[data-feed="campaign"]').evaluate("node => node.scrollIntoView({block:'start'})")
        _screenshot(page, width, 'bad-read-error')
        _card(page, source_web[1][1]).get_by_role('button', name='查看此来源任务', exact=True).click()
        expect(page.locator('#source')).to_have_value(source_web[1][1]['source_id'])
        expect(page.locator('#tasks tr')).to_have_count(0)
        expect(page.locator('#task-source-coverage-list article')).to_have_count(1)
        expect(_card(page, source_web[1][1]).get_by_role('button', name='查看此来源任务')).to_be_disabled()
        observed = [parse_qs(urlparse(url).query) for _method, url in requests if '/api/task-browser?' in url]
        assert observed[-1]['source'] == [source_web[1][1]['source_id']]
        assert errors == [] and all(method == 'GET' for method, _url in requests)
    finally:
        context.close()


def test_source_cards_clear_during_refresh_and_keep_open_focus(chrome, source_web):
    context, page, errors, _requests = _open(chrome, source_web, 1440)
    held = []

    def pause_once(route):
        if not held:
            held.append(route)
        else:
            route.continue_()

    try:
        summary = page.locator('#snapshot-metadata > summary')
        summary.click()
        summary.focus()
        page.route('**/api/task-browser?*', pause_once)
        page.locator('#refresh').evaluate('button => button.click()')
        expect(page.locator('#task-source-coverage-list article')).to_have_count(0)
        assert page.locator('#snapshot-metadata').evaluate('node => node.open')
        page.wait_for_timeout(30)
        assert len(held) == 1
        held[0].continue_()
        expect(page.locator('#task-source-coverage-list article')).to_have_count(3)
        page.unroute('**/api/task-browser?*', pause_once)
        assert summary.evaluate('node => document.activeElement === node && node.parentElement.open')
        assert errors == []
    finally:
        context.close()


def test_source_filter_preserves_unknown_request_and_fixed_control_workspace(chrome, control_server):
    context, page, errors, network = _control_open(chrome, control_server)
    try:
        page.evaluate('stopPolling()')
        _create(page, control_server[3])
        overlay = _lost_send(page)
        prompt = 'SOURCE-COVERAGE-PRIVATE-UNKNOWN'
        page.locator('#wc-prompt').fill(prompt)
        page.locator('#wc-send-form').evaluate('form => form.requestSubmit()')
        expect(page.locator('#wc-retry')).to_be_enabled()
        original = page.locator('#wc-retained-body').text_content()
        record = json.loads(original)
        assert record['body']['prompt'] == prompt
        page.locator('#tasks tr button').first.click()
        expect(page.locator('#task-summary')).to_be_visible()
        page.locator('#snapshot-metadata > summary').click()
        fixed = control_server[2].context_view()
        posts = len([row for row in control_server[4] if row['method'] == 'POST'])
        _card(page, control_server[6]).get_by_role('button', name='查看此来源任务', exact=True).click()
        expect(page.locator('#source')).to_have_value(control_server[6]['source_id'])
        expect(page.locator('#task-summary')).to_be_hidden()
        expect(page.locator('#wc-prompt')).to_have_value('')
        expect(page.locator('#wc-send')).to_be_disabled()
        expect(page.locator('#wc-retained-body')).to_have_text('')
        assert control_server[2].context_view() == fixed
        page.locator('#source').select_option(control_server[5]['source_id'])
        expect(page.locator('#wc-retained-body')).to_have_text(original)
        expect(page.locator('#wc-prompt')).to_have_value('')
        assert overlay['posts'] == [(json.dumps(record['body'], separators=(',', ':')), record['request_id'])]
        assert len([row for row in control_server[4] if row['method'] == 'POST']) == posts
        assert control_server[3][0].prompts == [prompt]
        _control_privacy(page, errors, network)
        assert CONTROL_TOKEN not in page.url
    finally:
        context.close()
