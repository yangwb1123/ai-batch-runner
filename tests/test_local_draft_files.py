"""Bounded local-file state regressions; the Node DOM model is not Chrome acceptance."""
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from pbatch.task_center_control import CONTROL_MARKUP, CONTROL_SCRIPT


@pytest.mark.parametrize('mode', [
    'roundtrip', 'lf_notice', 'encoding', 'byte_limit', 'chunk_limit', 'deadline',
    'slow_open', 'preview_invalid', 'overflow', 'refresh_focus', 'unload', 'unknown',
    'late_session', 'late_source', 'late_epoch', 'late_credential', 'late_hidden',
    'late_pagehide', 'close_consent', 'closed_backup',
])
def test_local_draft_file_contract(mode):
    node = shutil.which('node')
    assert node, 'Node is required for this explicit frontend contract regression'
    ids = re.findall(r'id="([^"]+)"', CONTROL_MARKUP)
    assert 'wc-draft-files' in ids, 'local draft controls have not been implemented'
    payload = {'mode': mode, 'script': CONTROL_SCRIPT, 'ids': ids}
    fixture = Path(__file__).parent / 'fixtures/local_draft_files_browser.js'
    result = subprocess.run([node, str(fixture)], input=json.dumps(payload),
        capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = json.loads(result.stdout)
    assert observed['result'] == 'passed'
    assert observed['model_only'] is True
    assert observed['tokens_in_urls'] is False
