"""Deterministic UI state regressions; Node VM is not real-browser acceptance."""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch.task_center_control import CONTROL_MARKUP, CONTROL_SCRIPT
from pbatch.task_center_report import page_html

FIXTURE = Path(__file__).parent / 'fixtures/workspace_control_browser.js'


@pytest.mark.parametrize('mode', ['readonly', 'capability', 'lifecycle', 'unknown_cancel',
                                  'retry', 'digest', 'source', 'budget', 'capacity', 'cross',
                                  'draft', 'epoch_read', 'epoch_lookup', 'createlate', 'createlate_b',
                                  'sameedit', 'pagehide', 'idle_notice', 'terminal_completed',
                                  'terminal_cancelled', 'terminal_failed', 'terminal_unknown',
                                  'terminal_truncated', 'terminal_empty', 'terminal_next_unknown',
                                  'terminal_next_rejected', 'close', 'close_unknown',
                                  'close_stale', 'close_rejected', 'retention', 'export',
                                  'export_epoch', 'close_draft_change', 'close_late',
                                  'close_cleanup_unknown', 'capacity_full', 'export_source',
                                  'export_capability', 'close_sameedit', 'capacity_mismatch',
                                  'export_metadata', 'export_scalar_budget', 'export_bad_utf8',
                                  'export_json_budget'])
def test_control_frontend_state_contract_in_bounded_dom_vm(mode):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is required for this explicit DOM model regression')
    payload = {'mode': mode, 'script': CONTROL_SCRIPT,
               'ids': re.findall(r'id="([^"]+)"', CONTROL_MARKUP)}
    result = subprocess.run([node, str(FIXTURE)], input=json.dumps(payload), text=True,
                            capture_output=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = json.loads(result.stdout)
    assert observed['result'] == 'passed'
    assert observed['token_in_urls'] is False


def test_control_panel_is_after_primary_tasks_and_retains_static_public_shell():
    html = page_html()
    assert html.index('id="mobile-tasks-view"') < html.index('id="workspace-control-box"')
    assert html.index('id="tasks"') < html.index('id="workspace-control-box"')
    assert '__CONTROL_' not in html
    assert "window.workspaceControl" not in html
    assert 'body_sha256' in html and 'expected_job_id' in html


def test_idle_close_and_bounded_export_have_explicit_local_controls():
    assert 'id="wc-confirm-close"' in CONTROL_MARKUP
    assert 'id="wc-discard-draft"' in CONTROL_MARKUP
    assert 'id="wc-download"' in CONTROL_MARKUP
