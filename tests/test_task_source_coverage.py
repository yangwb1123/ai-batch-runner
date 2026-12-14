"""Source coverage delivered-script state tests; the Node DOM is not Chrome."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch import task_center, task_sources
from pbatch.task_center_query import TaskQuery
from pbatch.task_center_report import page_html
from test_task_goals import source


def _views(source):
    ledger = Path(source['data_dir']) / 'agents/ledger.jsonl'
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({'run_id': 'coverage-run', 'task_id': 'coverage-task',
        'status': 'succeeded', 'stage': 'implement', 'phase': 'execution',
        'ts': '2026-11-14T00:00:00Z', 'task_brief': 'coverage fixture task'}) + '\n')
    other = Path(source['workspace']).parent / 'empty-other'
    other.mkdir()
    foreign = task_sources.register_source(task_sources.source('EMPTY-OTHER', str(other)))
    original = task_center.browse(TaskQuery())
    original['sources'][0]['name'] = 'COVERAGE-LITERAL <img src=x onerror=unsafe()>'
    revised = copy.deepcopy(original)
    revised['sources'][0]['name'] = 'COVERAGE-NEWEST'
    filtered = task_center.browse(TaskQuery(source=foreign['source_id']))
    return original, revised, filtered


@pytest.mark.parametrize('mode', [
    'projection', 'switch', 'refresh_late', 'failure', 'denied', 'credential', 'hidden', 'pagehide',
    'array_source', 'array_feed', 'nonfinite', 'unicode', 'oversize', 'legacy', 'missing_encoder', 'missing_event',
])
def test_source_coverage_admitted_window_and_invalidation(source, mode):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for explicit delivered-script state model')
    html = page_html()
    payload = {'mode': mode, 'script': re.search(r'<script>(.*?)</script>', html, re.S).group(1),
               'ids': re.findall(r'id="([^"]+)"', html), 'views': _views(source)}
    fixture = Path(__file__).parent / 'fixtures/task_source_coverage_browser.js'
    result = subprocess.run([node, str(fixture)], input=json.dumps(payload), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['result'] == 'passed'
