"""Layout selection/refresh state; Node DOM model is not browser acceptance."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch import task_center
from pbatch.task_center_report import page_html
from test_task_goals import define, source
from test_task_intents import import_value, manifest, message


@pytest.mark.parametrize('mode', ['task_refresh', 'intent_refresh', 'legacy'])
def test_layout_selection_and_refresh_keep_shared_detail_ownership(source, mode):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for this explicit delivered-script model')
    ledger = Path(source['data_dir']) / 'agents' / 'ledger.jsonl'
    ledger.parent.mkdir(parents=True)
    ledger.write_text(json.dumps({'run_id': 'layout-run', 'task_id': 'layout-task', 'attempt': 1,
        'phase': 'execution', 'stage': 'implement', 'status': 'succeeded',
        'task_brief': 'LAYOUT-TASK-OLD', 'ts': '2026-11-14T00:00:00Z'}) + '\n')
    goal = define(source)
    import_value(source, goal, manifest(goal, [message(text='必须保留 LAYOUT-HISTORY-OLD。')]))
    original = task_center.snapshot()
    revised = copy.deepcopy(original)
    revised['tasks'][0]['title'] = 'LAYOUT-TASK-NEW'
    revised['intents'][0]['status'] = 'revoked'  # Existing stale analysis must be suppressed.
    html = page_html()
    script = re.search(r'<script>(.*?)</script>', html, re.S).group(1)
    payload = {'mode': mode, 'script': script, 'ids': re.findall(r'id="([^"]+)"', html),
               'views': [original, revised]}
    fixture = Path(__file__).parent / 'fixtures' / 'task_layout_browser.js'
    result = subprocess.run([node, str(fixture)], input=json.dumps(payload), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)['result'] == 'passed'
