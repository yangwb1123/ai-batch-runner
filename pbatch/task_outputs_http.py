"""Strict authenticated reads of task identities and server-owned output refs."""
import json
import re
from urllib.parse import parse_qsl, urlsplit

from .task_center_query import TaskQueryError
from .task_center_query_http import _authenticate
from .task_output_capture import MAX_MANIFEST_BYTES, execute
from .task_output_protocol import OutputError, error, request


def _query(raw):
    if not raw.isascii() or len(raw) > 4096 or '#' in raw or re.search(r'%(?![a-fA-F0-9]{2})', raw):
        raise OutputError('invalid_query')
    parts = urlsplit(raw)
    route = re.fullmatch(r'/api/task-outputs/(tc-[a-f0-9]{32})(?:/(out-[a-f0-9]{32}))?', parts.path)
    if not route:
        raise OutputError('invalid_query')
    fields = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True,
                       encoding='utf-8', errors='strict', max_num_fields=2)
    values = dict(fields)
    expected = {'source', 'revision'} if route[2] else {'source'}
    if len(values) != len(fields) or set(values) != expected:
        raise OutputError('invalid_query')
    result = {'task_id': route[1], 'source_id': values['source']}
    if route[2]:
        result.update(ref=route[2], revision=values['revision'])
    return request(result)


def _context(handler):
    try:
        context = handler._task_context()
        if not isinstance(context, dict) or set(context) - {'preferred_source'}:
            raise ValueError('invalid output observation context')
        encoded = json.dumps(context, ensure_ascii=True, sort_keys=True,
                             separators=(',', ':'), allow_nan=False)
        if len(encoded.encode('ascii')) > MAX_MANIFEST_BYTES:
            raise ValueError('output observation context exceeds its budget')
        return encoded, json.loads(encoded)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise OutputError('output_unavailable') from None


def handle(handler):
    try:
        _authenticate(handler)
        value = _query(handler.path)
        binding, context = _context(handler)
        status, payload = execute(value, **context)
        _authenticate(handler)
        if _context(handler)[0] != binding:
            return error('output_changed')
        if (status == 200 and 'ref' in value and handler.token
                and handler.token in payload['text']):
            return error('secret_detected')
        return status, payload
    except TaskQueryError as exc:
        return exc.status, {'error': str(exc), 'code': exc.code}
    except OutputError as exc:
        return error(exc.code)
    except (ValueError, TypeError, UnicodeError):
        return error('invalid_query')
    except (OSError, KeyError, RuntimeError):
        return error('output_unavailable')
