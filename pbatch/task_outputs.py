"""Task-bound declaration catalogs and explicit current-byte observations."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib

from .hub_file_capture import capture_files
from .hub_file_snapshot_models import content_kind, validate_snapshot_file
from .task_center import _selected_sources
from .task_center_adapters import read_source
from .task_output_entries import digest, entry
from .task_output_protocol import LIMITS, MAX_OUTPUTS, SCHEMA, OutputError, error, request


def _window(value, preferred_source):
    sources, _notes = _selected_sources('', preferred_source)
    selected = [source for source in sources if source['source_id'] == value['source_id']]
    if len(selected) != 1:
        raise OutputError('task_not_found')
    source = selected[0]
    rows, coverage = read_source(source, with_output_declarations=True)
    rows = [row for row in rows if 'tc-' + row['key'] == value['task_id']]
    if not rows:
        if any(item['error'] for item in coverage):
            raise OutputError('output_unavailable')
        raise OutputError('task_not_found')
    return source, rows, coverage


def _declarations(rows):
    found, tracking = {}, False
    for row in rows:
        values = row.get('_output_declarations')
        if isinstance(values, list):
            tracking = True
            for value in values:
                found.setdefault(digest(value), value)
    return list(found.values()), tracking


def _material(value, preferred_source):
    source, rows, coverage = _window(value, preferred_source)
    values, tracking = _declarations(rows)
    entries = [entry(item, source, value['task_id']) for item in values[:MAX_OUTPUTS]]
    fingerprint = {'source': source, 'task_id': value['task_id'], 'coverage': coverage,
        'records': [[row['record_ref'], row.get('_output_declarations')] for row in rows],
        'entries': entries, 'declarations': values}
    revision = 'om-' + digest(fingerprint)
    manifest = {'schema': SCHEMA, 'source_id': value['source_id'], 'task_id': value['task_id'],
        'revision': revision, 'window_only': True, 'output_tracking': tracking,
        'returned_count': len(entries), 'omitted_count': max(0, len(values) - len(entries)),
        'outputs': [public for public, _private in entries], 'limits': dict(LIMITS),
        'grants_execution': False}
    return manifest, entries


def manifest(task_id, source_id, *, preferred_source=None):
    value = request({'task_id': task_id, 'source_id': source_id})
    return _material(value, preferred_source)[0]


def _refusal(availability):
    if availability in {'missing', 'too_large', 'private_path'}:
        raise OutputError(availability)
    if availability in {'outside_registered_roots', 'unsafe_path', 'not_regular_file', 'invalid_declaration'}:
        raise OutputError('unsafe_path')
    raise OutputError('output_unavailable')


def _captured(result, relative):
    if not isinstance(result, dict) or set(result) != {'files', 'unavailable'}:
        raise OutputError('output_unavailable')
    if result['unavailable']:
        missing = result['unavailable']
        if len(missing) != 1 or missing[0].get('path') != relative or result['files']:
            raise OutputError('output_unavailable')
        code = missing[0].get('code')
        if code == 'changed':
            raise OutputError('output_changed')
        raise OutputError(code if code in {'missing', 'too_large', 'secret_detected'} else 'output_unavailable')
    if not isinstance(result['files'], list) or len(result['files']) != 1:
        raise OutputError('output_unavailable')
    file = validate_snapshot_file(result['files'][0])
    if file['path'] != relative:
        raise OutputError('output_unavailable')
    raw = base64.b64decode(file['content_b64'], validate=True)
    if content_kind(raw) != 'text':
        raise OutputError('binary')
    return raw, file['sha256']


def preview(task_id, source_id, ref, revision, *, preferred_source=None):
    value = request({'task_id': task_id, 'source_id': source_id, 'ref': ref, 'revision': revision})
    current, entries = _material(value, preferred_source)
    if current['revision'] != revision:
        raise OutputError('output_changed')
    selected = [(public, private) for public, private in entries if public['ref'] == ref]
    if len(selected) != 1:
        raise OutputError('output_not_found')
    public, private = selected[0]
    if not public['previewable']:
        _refusal(public['availability'])
    result = capture_files(private['root'], [private['relative']], private['identity'],
                           expected_files={private['relative']: private['stat']})
    if _material(value, preferred_source)[0]['revision'] != revision:
        raise OutputError('output_changed')
    raw, content_hash = _captured(result, private['relative'])
    if len(raw) != public['bytes'] or hashlib.sha256(raw).hexdigest() != content_hash:
        raise OutputError('output_changed')
    return {'schema': SCHEMA, 'source_id': source_id, 'task_id': task_id, 'ref': ref,
        'revision': revision, 'path': public['path'], 'observed_at': datetime.now(timezone.utc).isoformat(),
        'text': raw.decode('utf-8'), 'sha256': content_hash, 'bytes': len(raw), 'content_kind': 'text',
        'truncated': False, 'validation': 'not_reverified', 'grants_execution': False}


def dispatch(value, preferred_source=None):
    try:
        value = request(value)
        if 'ref' in value:
            return 200, preview(**value, preferred_source=preferred_source)
        return 200, manifest(**value, preferred_source=preferred_source)
    except OutputError as exc:
        return error(exc.code)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
        return error('output_unavailable')
