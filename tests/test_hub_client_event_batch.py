"""Batch client bounds and exact receipt admission; transport is explicit here."""

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pbatch.hub_client import HubClient, HubError


def event(identity='event-1', text='answer'):
    return {'event_id': identity, 'session_id': 'session-1', 'turn_id': 'turn-1',
            'kind': 'message.delta', 'payload': {'text': text}}


def ack(events):
    return {'instance_id': 'alpha', 'generation': 1, 'events': [
        {'event_id': row['event_id'], 'cursor': index + 1, 'duplicate': False,
         'turn_state': 'running'} for index, row in enumerate(events)]}


@pytest.fixture
def transport(monkeypatch):
    client, calls = HubClient('http://127.0.0.1:8788', 'synthetic-token'), []

    def request(method, path, payload, **options):
        calls.append((method, path, copy.deepcopy(payload), options))
        return json.dumps({'data': ack(payload['events'])}).encode() if path.endswith('/batch') else {'cursor': '1'}

    monkeypatch.setattr(client, '_request', request)
    return client, calls


def test_client_batch_uses_one_bounded_endpoint_and_exact_receipt(transport):
    client, calls = transport
    events = [event('first'), event('second')]
    assert client.send_events(events, instance_id='alpha', generation=1) == ack(events)
    assert len(calls) == 1 and calls[0][:2] == ('POST', '/gateway/events/batch')
    assert calls[0][3] == {'accepted': (200,), 'response_limit': 65536, 'raw_response': True}
    assert calls[0][2] == {'instance_id': 'alpha', 'generation': 1, 'events': events}


@pytest.mark.parametrize('change', ['instance', 'generation', 'bool_generation', 'missing',
                                  'extra', 'order', 'duplicate_id', 'duplicate_cursor',
                                  'bool_cursor', 'zero_cursor', 'string_cursor', 'state',
                                  'duplicate_flag', 'extra_field', 'nested'])
def test_client_rejects_malformed_entire_ack_before_returning(monkeypatch, change):
    client = HubClient('http://127.0.0.1:8788', 'synthetic-token')
    events = [event('first'), event('second')]
    value = ack(events)
    if change == 'instance':
        value['instance_id'] = 'other'
    elif change == 'generation':
        value['generation'] = 2
    elif change == 'bool_generation':
        value['generation'] = True
    elif change == 'missing':
        value['events'].pop()
    elif change == 'extra':
        value['events'].append(dict(value['events'][0]))
    elif change == 'order':
        value['events'].reverse()
    elif change == 'duplicate_id':
        value['events'][1]['event_id'] = 'first'
    elif change == 'duplicate_cursor':
        value['events'][1]['cursor'] = 1
    elif change in {'bool_cursor', 'zero_cursor', 'string_cursor'}:
        value['events'][-1]['cursor'] = {'bool_cursor': True, 'zero_cursor': 0, 'string_cursor': '2'}[change]
    elif change == 'state':
        value['events'][-1]['turn_state'] = 'pretend-success'
    elif change == 'duplicate_flag':
        value['events'][-1]['duplicate'] = 1
    elif change == 'extra_field':
        value['events'][-1]['payload'] = {'text': 'must not be trusted'}
    else:
        value = {'wrapper': value}
    monkeypatch.setattr(client, '_request', lambda *_args, **_kwargs: json.dumps({'data': value}).encode())
    with pytest.raises(HubError) as caught:
        client.send_events(events, instance_id='alpha', generation=1)
    assert caught.value.code == 'invalid_response'


def legacy_bytes(row):
    return json.dumps(dict(row, instance_id='alpha', generation=1), ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False).encode()


def test_exact_legacy_combined_32k_boundary_remains_the_batch_domain(transport):
    client, calls = transport
    row = event(text='界' * 100)
    row['payload']['text'] += 'x' * (32768 - len(legacy_bytes(row)))
    assert len(legacy_bytes(row)) == 32768
    client.send_event(row, instance_id='alpha', generation=1)
    client.send_events([row], instance_id='alpha', generation=1)
    assert len(calls) == 2
    row['payload']['text'] += 'x'
    for method, data in [(client.send_event, row), (client.send_events, [row])]:
        with pytest.raises(ValueError):
            method(data, instance_id='alpha', generation=1)
    assert len(calls) == 2


@pytest.mark.parametrize('events,generation', [([], 1), ([event()] * 2, 1),
    ([event(str(i)) for i in range(33)], 1), ([event()], True),
    ([event(str(i), 'x' * 3000) for i in range(32)], 1)])
def test_client_refuses_bad_or_oversized_request_without_transport(transport, events, generation):
    client, calls = transport
    with pytest.raises(ValueError):
        client.send_events(events, instance_id='alpha', generation=generation)
    assert calls == []


@pytest.mark.parametrize('status,code', [(404, 'not_found'), (401, 'unauthorized'),
                                      (0, 'hub_unavailable')])
def test_client_unknown_batch_result_never_posts_to_legacy(monkeypatch, status, code):
    client, calls = HubClient('http://127.0.0.1:8788', 'synthetic-token'), []

    def request(*args, **kwargs):
        calls.append((args, kwargs))
        raise HubError('synthetic lost response', status=status, code=code)

    monkeypatch.setattr(client, '_request', request)
    with pytest.raises(HubError):
        client.send_events([event()], instance_id='alpha', generation=1)
    assert len(calls) == 1 and calls[0][0][1] == '/gateway/events/batch'


@pytest.fixture
def batch_http():
    seen, mode = [], ['valid']

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            seen.append((self.path, raw, self.headers.get('Authorization')))
            body = json.loads(raw)
            value = {'data': {'instance_id': 'alpha', 'generation': 1, 'event_batch_version': 1}} if self.path.endswith('/register') else {'data': ack(body['events'])}
            status = 200
            if mode[0] == 'missing':
                value['data']['events'].pop()
            elif mode[0] == 'not_found':
                value, status = {'error': {'code': 'not_found', 'message': 'unknown route'}}, 404
            elif mode[0] == 'large':
                value = {'data': 'x' * 65537}
            elif mode[0] == 'duplicate_error':
                value, status = {'error': {'code': 'session_read_only', 'message': 'do not classify'}}, 409
            elif mode[0] == 'lost':
                self.close_connection = True
                return
            raw = json.dumps(value).encode()
            if mode[0] == 'duplicate_data':
                raw = b'{"data":' + json.dumps(value['data']).encode() + b',"data":' + json.dumps(value['data']).encode() + b'}'
            elif mode[0] == 'duplicate_cursor':
                raw = raw.replace(b'"cursor": 2', b'"cursor": 1, "cursor": 2')
            elif mode[0] == 'duplicate_registration':
                raw = raw.replace(b'"event_batch_version": 1', b'"event_batch_version": false, "event_batch_version": 1')
            elif mode[0] == 'duplicate_error':
                raw = raw.replace(b'"code": "session_read_only"', b'"code": "turn_terminal", "code": "session_read_only"')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield HubClient(f'http://127.0.0.1:{server.server_port}', 'synthetic-http-token'), seen, mode
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


@pytest.mark.parametrize('mode', ['valid', 'missing', 'not_found', 'large', 'lost',
                                  'duplicate_data', 'duplicate_cursor'])
def test_real_http_batch_transport_validates_bounded_reply_and_never_falls_back(batch_http, mode):
    client, seen, selected = batch_http
    selected[0] = mode
    events = [event('first', '界'), event('second')]
    if mode == 'valid':
        assert client.send_events(events, instance_id='alpha', generation=1) == ack(events)
    else:
        with pytest.raises(HubError):
            client.send_events(events, instance_id='alpha', generation=1)
    assert len(seen) == 1 and seen[0][0] == '/api/v1/agent/gateway/events/batch'
    assert seen[0][2] == 'Bearer synthetic-http-token'
    assert json.loads(seen[0][1]) == {'instance_id': 'alpha', 'generation': 1, 'events': events}


@pytest.mark.parametrize('mode', ['duplicate_registration', 'duplicate_error'])
def test_real_http_duplicate_capability_or_business_error_remains_unknown(batch_http, mode):
    client, seen, selected = batch_http
    selected[0] = mode
    with pytest.raises(HubError) as caught:
        if mode == 'duplicate_registration':
            client.register_instance(instance_id='alpha', boot_id='synthetic-boot', name='fixture', project_id='fixture')
        else:
            client.send_events([event()], instance_id='alpha', generation=1)
    assert caught.value.code == 'invalid_response'
    if mode == 'duplicate_error':
        assert caught.value.status == 409
    assert len(seen) == 1


@pytest.mark.parametrize('raw', [b'{"data":1,"data":2}', b'{"data":NaN}',
    b'{"data":1e999}', b'{"data":"\xff"}', b'{"data":'+b'['*1200+b']'*1200+b'}'])
def test_common_json_boundary_rejects_ambiguous_nonfinite_and_recursive_responses(raw):
    from pbatch.hub_client import _decode_response, _raise_http_error
    with pytest.raises(HubError) as success:
        _decode_response(raw)
    assert success.value.code == 'invalid_response'
    error_raw = raw.replace(b'"data"', b'"error"')
    with pytest.raises(HubError) as error:
        _raise_http_error(409, error_raw)
    assert error.value.code == 'invalid_response' and error.value.status == 409
