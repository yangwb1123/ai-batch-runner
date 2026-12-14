"""Delivered task browser script in a DOM model, not browser acceptance."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch.task_center_browse import BROWSE_MARKUP
from pbatch.task_center_report import page_html

FIXTURE = Path(__file__).parent / 'fixtures/task_browse_browser.js'


@pytest.mark.parametrize('mode', ['pages', 'query', 'revision', 'late', 'source', 'auth',
                                  'pagehide', 'pagehide_pending', 'echo', 'budget', 'malformed', 'bytes', 'controller'])
def test_delivered_browser_query_page_and_privacy_contract_in_dom_model(mode):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is needed for this explicit DOM model regression')
    scripts = re.findall(r'<script>(.*?)</script>', page_html(), re.S)[:2]
    result = subprocess.run([node, str(FIXTURE)], input=json.dumps({'mode': mode, 'scripts': scripts,
        'ids': re.findall(r'id="([^"]+)"', BROWSE_MARKUP)}), text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = json.loads(result.stdout)
    assert observed['result'] == 'passed'
    assert all(row['method'] == 'GET' and row['authorization'] == 'Bearer fixture-token'
               and 'token=' not in row['path'] for row in observed['requests'])


def test_task_browse_shell_has_explicit_apply_and_bounded_page_sizes():
    html = page_html()
    assert '__BROWSE_' not in html
    for count in (25, 50, 100, 200):
        assert f'<option value="{count}"' in BROWSE_MARKUP
    assert 'type="search"' in BROWSE_MARKUP and 'autocomplete="off"' in BROWSE_MARKUP
    assert 'task-browser-previous' in html and 'task-browser-next' in html
