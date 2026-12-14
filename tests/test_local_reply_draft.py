"""Reply quoting state regressions; the Node DOM model is not browser acceptance."""
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch.task_center_control import CONTROL_MARKUP, CONTROL_SCRIPT


@pytest.mark.parametrize('mode', [
    'quote', 'eligibility', 'latest_append', 'addition_limit', 'total_limit',
    'unicode_clip', 'literal', 'unsafe_source', 'unsafe_edit', 'credential',
    'refresh', 'reply_changes', 'window_drop', 'stale_session', 'stale_epoch',
    'stale_source', 'stale_credential', 'hidden', 'pagehide', 'read_failure',
    'invalid_source_encoding', 'leading_bom_source', 'unknown', 'file_interop', 'pending_file',
    'close_consent', 'explicit_send',
])
def test_local_reply_draft_contract(mode):
    node = shutil.which('node')
    assert node, 'Node is required for this explicit frontend contract regression'
    payload = {'mode': mode, 'script': CONTROL_SCRIPT,
               'ids': re.findall(r'id="([^"]+)"', CONTROL_MARKUP)}
    fixture = Path(__file__).parent / 'fixtures/local_reply_draft_browser.js'
    result = subprocess.run([node, str(fixture)], input=json.dumps(payload),
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = json.loads(result.stdout)
    assert observed == {'result': 'passed', 'model_only': True,
                        'tokens_in_urls': False, 'mode': mode}
