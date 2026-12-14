"""Bounded event transport, preserving the legacy singleton acceptance domain."""
from __future__ import annotations

from .hub_event_batch_protocol import batch_body, checked_ack
from .hub_oauth_config import strict_json


def send_event(client, event, *, instance_id, generation):
    from .hub_client import MAX_EVENT_BYTES, _as_object, _encode_json
    payload = dict(event)
    payload.update(instance_id=instance_id, generation=generation)
    if len(_encode_json(payload)) > MAX_EVENT_BYTES:
        raise ValueError("hub event exceeds the 32 KiB Hub limit")
    return _as_object(client._request("POST", "/gateway/events", payload,
                                     accepted=(200, 201)), "event")


def send_events(client, events, *, instance_id, generation):
    from .hub_client import HubError
    body = batch_body(events, instance_id=instance_id, generation=generation)
    raw = client._request("POST", "/gateway/events/batch", body,
                          accepted=(200,), response_limit=65536, raw_response=True)
    value = _decode_ack(raw)
    try:
        checked_ack(value, events, instance_id=instance_id, generation=generation)
    except ValueError as error:
        raise HubError("invalid event batch acknowledgement", code="invalid_response") from error
    return value


def _decode_ack(raw):
    from .hub_client import HubError
    try:
        if not isinstance(raw, bytes) or len(raw) > 65536:
            raise ValueError('invalid bounded batch response')
        value = strict_json(raw)
        if not isinstance(value, dict) or set(value) != {'data'}:
            raise ValueError('invalid batch response envelope')
        return value['data']
    except (ValueError, UnicodeError, RecursionError) as error:
        raise HubError('invalid event batch JSON response', code='invalid_response') from error
