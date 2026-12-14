"""Bounded managed-session overview state tests; Node is not Chrome acceptance."""
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch.task_center_control import CONTROL_MARKUP, CONTROL_SCRIPT


@pytest.mark.parametrize('mode', [
    'initial', 'old_dom', 'empty', 'one', 'eight', 'statuses', 'active_states', 'literal', 'switch',
    'same_selected', 'same_reply', 'refresh_focus', 'status_focus', 'reading_switch',
    'removed', 'removed_reappears', 'moved_button', 'forged_option', 'duplicate_option', 'stale_navigation',
    'stale_context', 'stale_credential', 'stale_source', 'expired', 'hidden',
    'pagehide', 'over_limit', 'duplicate_session', 'read_failure',
    'writing', 'unknown_send', 'unknown_cancel', 'unknown_close',
])
def test_local_session_overview_contract(mode):
    node = shutil.which('node')
    assert node, 'Node is required for this explicit frontend contract regression'
    payload = {'mode': mode, 'script': CONTROL_SCRIPT,
               'ids': re.findall(r'id="([^"]+)"', CONTROL_MARKUP)}
    fixture = Path(__file__).parent / 'fixtures/local_session_overview_browser.js'
    result = subprocess.run([node, str(fixture)], input=json.dumps(payload),
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {'result': 'passed', 'model_only': True,
                                       'tokens_in_urls': False, 'mode': mode}
