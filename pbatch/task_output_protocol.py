"""Closed local output observations; content integrity is not task acceptance."""
import hashlib
import re

SCHEMA = 'abr.task-outputs.v1'
MAX_OUTPUTS = 16
MAX_FILE_BYTES = 64 * 1024
MAX_WIRE_BYTES = 512 * 1024
CAPTURE_SECONDS = 5.0
LIMITS = {'files': MAX_OUTPUTS, 'file_bytes': MAX_FILE_BYTES,
          'timeout_seconds': 5, 'wire_bytes': MAX_WIRE_BYTES}
PATTERNS = {'task_id': r'tc-[a-f0-9]{32}', 'source_id': r'src-[a-f0-9]{24}',
            'ref': r'out-[a-f0-9]{32}', 'revision': r'om-[a-f0-9]{64}'}
AVAILABILITY = frozenset({'available', 'missing', 'outside_registered_roots', 'unsafe_path',
    'private_path', 'not_regular_file', 'too_large', 'unresolved', 'invalid_declaration', 'unavailable'})
ERRORS = {
    'invalid_query': (400, 'invalid task output query'),
    'authorization_required': (401, 'task output authorization required'),
    'unsafe_path': (403, 'declared output path is unsafe'),
    'private_path': (403, 'declared output path is private'),
    'secret_detected': (403, 'output contains a recognized credential'),
    'task_not_found': (404, 'task is outside the admitted source window'),
    'output_not_found': (404, 'output reference is outside the declared window'),
    'missing': (404, 'declared output is missing'),
    'output_changed': (409, 'output observation changed; reload its declarations'),
    'too_large': (413, 'output exceeds the 64 KiB preview limit'),
    'binary': (415, 'output is not UTF-8 text'),
    'output_capacity': (429, 'task output observation capacity exhausted'),
    'read_timeout': (504, 'task output observation deadline exhausted'),
    'output_unavailable': (503, 'task output observation is unavailable'),
}


class OutputError(ValueError):
    def __init__(self, code):
        self.code = code
        self.status, message = ERRORS[code]
        super().__init__(message)


def error(code):
    status, message = ERRORS[code]
    return status, {'error': message, 'code': code}


def identifier(value, kind):
    if not isinstance(value, str) or not re.fullmatch(PATTERNS[kind], value):
        raise OutputError('invalid_query')
    return value


def request(value):
    if not isinstance(value, dict) or set(value) not in (
            {'task_id', 'source_id'}, {'task_id', 'source_id', 'ref', 'revision'}):
        raise OutputError('invalid_query')
    return {key: identifier(item, key) for key, item in value.items()}


def _integer(value, maximum=2 ** 53 - 1):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError('invalid output count')


def _text(value, maximum):
    if not isinstance(value, str) or len(value.encode('utf-8')) > maximum:
        raise ValueError('invalid output text')


def _base(body, value):
    if (body['schema'] != SCHEMA or body['grants_execution'] is not False
            or body['source_id'] != value['source_id'] or body['task_id'] != value['task_id']):
        raise ValueError('output response identity mismatch')
    identifier(body['revision'], 'revision')


def _output(row):
    if not isinstance(row, dict) or set(row) != {
            'ref', 'path', 'availability', 'bytes', 'previewable', 'validation'}:
        raise ValueError('invalid output entry')
    identifier(row['ref'], 'ref'); _text(row['path'], 2048)
    if (row['availability'] not in AVAILABILITY or row['validation'] != 'not_reverified'
            or type(row['previewable']) is not bool
            or row['previewable'] != (row['availability'] == 'available')):
        raise ValueError('invalid output availability')
    if row['bytes'] is not None:
        _integer(row['bytes'])
    if row['previewable']:
        _integer(row['bytes'], MAX_FILE_BYTES)


def validate_manifest(body, value):
    if not isinstance(body, dict) or set(body) != {'schema', 'source_id', 'task_id', 'revision',
            'window_only', 'output_tracking', 'returned_count', 'omitted_count', 'outputs',
            'limits', 'grants_execution'}:
        raise ValueError('invalid output manifest')
    _base(body, value)
    if (body['window_only'] is not True or type(body['output_tracking']) is not bool
            or body['limits'] != LIMITS or not isinstance(body['outputs'], list)):
        raise ValueError('invalid output manifest limits')
    _integer(body['returned_count'], MAX_OUTPUTS); _integer(body['omitted_count'])
    if len(body['outputs']) != body['returned_count']:
        raise ValueError('invalid output manifest count')
    for row in body['outputs']:
        _output(row)
    if len({row['ref'] for row in body['outputs']}) != len(body['outputs']):
        raise ValueError('duplicate output reference')


def validate_preview(body, value):
    if not isinstance(body, dict) or set(body) != {'schema', 'source_id', 'task_id', 'ref',
            'revision', 'path', 'observed_at', 'text', 'sha256', 'bytes', 'content_kind',
            'truncated', 'validation', 'grants_execution'}:
        raise ValueError('invalid output preview')
    _base(body, value)
    if (body['ref'] != value['ref'] or body['revision'] != value['revision']
            or body['content_kind'] != 'text' or body['truncated'] is not False
            or body['validation'] != 'not_reverified'):
        raise ValueError('invalid output preview binding')
    _text(body['path'], 2048); _text(body['observed_at'], 64)
    _text(body['text'], MAX_FILE_BYTES); _integer(body['bytes'], MAX_FILE_BYTES)
    raw = body['text'].encode('utf-8')
    if len(raw) != body['bytes'] or hashlib.sha256(raw).hexdigest() != body['sha256']:
        raise ValueError('invalid output preview integrity')
