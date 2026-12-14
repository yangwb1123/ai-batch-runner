"""Task-summary export state regression; Node DOM model is not browser acceptance."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch import task_center
from pbatch.task_center_query import TaskQuery
from pbatch.task_center_report import page_html
from test_task_goals import define, source


def _views(source):
    ledger = Path(source['data_dir']) / 'agents' / 'ledger.jsonl'
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({'run_id': 'export-run', 'task_id': 'export-task', 'attempt': 1,
        'stage': 'implement', 'phase': 'execution', 'status': 'succeeded', 'elapsed_ms': 0,
        'task_brief': 'EXPORT-LITERAL <script>not executed</script>',
        'ts': '2026-11-14T00:00:00Z', 'agent': 'synthetic', 'model': 'fixture-model'}) + '\n')
    define(source)
    original = task_center.browse(TaskQuery())
    revised = copy.deepcopy(original)
    revised['tasks'][0]['title'] = 'EXPORT-NEW-CURRENT'
    return original, revised


@pytest.mark.parametrize('mode', [
    'projection', 'legacy', 'array_row', 'anchor_error', 'forged_reference', 'auxiliary', 'refresh_late', 'source', 'query',
    'hidden', 'pagehide', 'expired', 'nonfinite', 'unicode', 'budget', 'credential_echo',
])
def test_task_export_current_record_and_projection_contract(source, mode):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for the explicit delivered-script state model')
    html = page_html()
    payload = {'mode': mode, 'script': re.search(r'<script>(.*?)</script>', html, re.S).group(1),
               'ids': re.findall(r'id="([^"]+)"', html), 'views': _views(source)}
    fixture = Path(__file__).parent / 'fixtures' / 'task_record_export_browser.js'
    result = subprocess.run([node, str(fixture)], input=json.dumps(payload), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['result'] == 'passed'
