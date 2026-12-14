"""Delivered history script state tests; the Node DOM model is not Chrome."""
from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch import task_center, task_sources
from pbatch.task_center_query import TaskQuery
from pbatch.task_center_report import page_html
from test_task_goals import define, source


def _views(source):
    ledger = Path(source['data_dir']) / 'agents/ledger.jsonl'
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({'run_id': 'history-run', 'task_id': 'history-task',
        'status': 'succeeded', 'stage': 'implement', 'phase': 'execution',
        'ts': '2026-11-14T00:00:00Z', 'task_brief': 'history fixture task'}) + '\n')
    other = Path(source['workspace']).parent / 'other-history'
    other.mkdir()
    task_sources.register_source(task_sources.source('other history', str(other)))
    define(source)
    original = task_center.browse(TaskQuery())
    revised = copy.deepcopy(original)
    revised['tasks'][0]['title'] = 'HISTORY-NEW-CURRENT'
    return original, revised


@pytest.mark.parametrize('mode', [
    'projection', 'missing', 'empty', 'oversize', 'forged', 'auxiliary', 'refresh_late',
    'source', 'query', 'credential', 'hidden', 'pagehide', 'expired', 'no_download',
    'dom_error', 'legacy', 'defensive_projector',
])
def test_history_uses_current_admitted_task_and_bounded_projection(source, mode):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for explicit delivered-script state model')
    html = page_html()
    module = importlib.import_module('pbatch.task_center_history_view')
    payload = {'mode': mode, 'script': re.search(r'<script>(.*?)</script>', html, re.S).group(1),
               'history_script': module.HISTORY_SCRIPT, 'ids': re.findall(r'id="([^"]+)"', html),
               'views': _views(source)}
    result = subprocess.run([node, str(Path(__file__).parent / 'fixtures/task_record_history_browser.js')],
                            input=json.dumps(payload), text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['result'] == 'passed'
