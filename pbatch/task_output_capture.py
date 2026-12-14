"""One bounded, owned worker covers declaration metadata and explicit body reads."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time

from .file_capture_process import capture_script
from .hub_oauth_config import strict_json
from .launcher import package_source_dir, script_argv
from .process_exec import run_bounded
from .task_output_protocol import (CAPTURE_SECONDS, ERRORS, MAX_WIRE_BYTES, error,
                                   request, validate_manifest, validate_preview)

MANIFEST_ENV = 'PBATCH_TASK_OUTPUT_MANIFEST'
MAX_MANIFEST_BYTES = 16384
_slots = threading.BoundedSemaphore(4)
_ENV_KEYS = {'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ',
    'SYSTEMROOT', 'WINDIR', 'TMPDIR', 'TMP', 'TEMP', 'PBATCH_HOME', 'PBATCH_RUNTIME_HOME',
    'CODEX_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_RUNTIME_DIR'}


def _capture_script():
    return capture_script('preview-task-outputs.py')


def _environment(value, preferred_source):
    payload = json.dumps({'request': value, 'preferred_source': preferred_source},
                         ensure_ascii=True, separators=(',', ':'), allow_nan=False)
    if len(payload.encode('ascii')) > MAX_MANIFEST_BYTES:
        raise ValueError('task output context exceeds its budget')
    environment = {key: value for key, value in os.environ.items() if key in _ENV_KEYS}
    environment.update(PYTHONPATH=str(package_source_dir().parent), **{MANIFEST_ENV: payload})
    return environment


def _response(raw, value):
    if not isinstance(raw, str) or not raw.isascii():
        raise ValueError('invalid output worker encoding')
    result = strict_json(raw.encode('ascii'))
    if not isinstance(result, dict) or set(result) != {'status', 'body'}:
        raise ValueError('invalid output worker response')
    status, body = result['status'], result['body']
    if type(status) is not int:
        raise ValueError('invalid output worker status')
    if status == 200:
        (validate_preview if 'ref' in value else validate_manifest)(body, value)
    elif (not isinstance(body, dict) or set(body) != {'error', 'code'}
            or body['code'] not in ERRORS or error(body['code']) != (status, body)):
        raise ValueError('invalid output worker failure')
    return status, body


def execute(value, *, preferred_source=None):
    started = time.monotonic()
    value = request(value)
    if not _slots.acquire(blocking=False):
        return error('output_capacity')
    try:
        environment = _environment(value, preferred_source)
        command = script_argv(str(_capture_script()))
        remaining = CAPTURE_SECONDS - (time.monotonic() - started)
        if remaining <= 0:
            return error('read_timeout')
        result = run_bounded(command, str(Path(sys.executable).parent), remaining,
                             MAX_WIRE_BYTES, False, 'task output observation', env=environment)
        if not result.ok:
            return error('read_timeout' if result.timed_out else 'output_unavailable')
        response = _response(result.stdout, value)
        return error('read_timeout') if time.monotonic() - started > CAPTURE_SECONDS else response
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
        return error('output_unavailable')
    finally:
        _slots.release()


def main():
    try:
        raw = os.environ.get(MANIFEST_ENV, '')
        if len(raw.encode('utf-8')) > MAX_MANIFEST_BYTES:
            return 2
        value = strict_json(raw.encode('utf-8'))
        if not isinstance(value, dict) or set(value) != {'request', 'preferred_source'}:
            return 2
        from .task_outputs import dispatch
        status, body = dispatch(value['request'], value['preferred_source'])
        encoded = json.dumps({'status': status, 'body': body}, ensure_ascii=True,
                             separators=(',', ':'), allow_nan=False)
        if len(encoded.encode('ascii')) > MAX_WIRE_BYTES:
            return 2
        print(encoded)
        return 0
    except Exception:
        return 2
