"""Negotiated ordered batch delivery; admission never starts provider work."""
from __future__ import annotations

import time
from types import FunctionType

from .hub_client import HubClient, HubError
from .hub_event_batch_protocol import checked_ack, pack_events
from .hub_gateway_protocol import field, is_fencing_error


def negotiated_version(record, client):
    if not isinstance(record, dict) or 'event_batch_version' not in record:
        return 0
    if type(record['event_batch_version']) is not int or record['event_batch_version'] != 1:
        raise RuntimeError('invalid Hub event batch version')
    if type(record.get('generation')) is not int or not 1 <= record['generation'] <= 9999999999:
        raise RuntimeError('invalid Hub event batch generation')
    if not callable(getattr(client, 'send_events', None)):
        raise RuntimeError('Hub event batch capability requires send_events')
    if isinstance(client, HubClient) and _method_owner(client, 'send_events') > _method_owner(client, 'send_event'):
        return 0
    return 1


def _method_owner(client, name):
    """Opaque caches cannot authorize batching; effective singleton shadows retain policy."""
    for rank, owner in enumerate(type(client).__mro__):
        if name not in owner.__dict__:
            continue
        definition = owner.__dict__[name]
        descriptor = type(definition)
        if hasattr(descriptor, '__get__') and (hasattr(descriptor, '__set__') or hasattr(descriptor, '__delete__')):
            return rank
        if name == 'send_events' and type(definition) not in (FunctionType, staticmethod, classmethod):
            return rank  # A nondata descriptor may have cached this value itself.
        break
    else:
        raise RuntimeError('Hub event transport method owner is unknown')
    namespace = HubClient.__dict__['__dict__'].__get__(client, type(client))
    return -1 if name in namespace else rank


def _prefix(gateway, rows, generation):
    selected = []
    with gateway._session_lock:
        if gateway._stop.is_set() or gateway.generation != generation:
            return selected
        for row in rows:
            body = row['body']
            if type(row['generation']) is not int or row['generation'] != generation:
                break
            if body.get('kind') == 'turn.running' and field(body, 'turn_id') in gateway._pending_starts:
                break
            selected.append(row)
    return selected


def _ack(gateway, records, generation):
    with gateway._session_lock:
        if gateway._stop.is_set() or gateway.generation != generation:
            return False
        try:
            gateway._store.mark_events_sent(records, generation=generation)
        except Exception as error:
            raise HubError('local event batch acknowledgement unavailable', code='local_ack_failed') from error
        return True


def _rejection(gateway, rows, generation, error, rejected):
    from .hub_gateway_delivery import DeliveryResult
    if is_fencing_error(error):
        if gateway._fence_and_stop(error, expected_generation=generation):
            raise error
        return DeliveryResult()
    with gateway._session_lock:
        if gateway._stop.is_set() or gateway.generation != generation:
            return DeliveryResult()
        known = error.status == 409 and error.code in {'session_read_only', 'turn_terminal'}
        isolating = gateway._batch_isolation_remaining > 0
        if known and not isolating:
            gateway._batch_isolation_remaining = len(rows)
            return DeliveryResult(blocked=True)
        if known and isolating and len(rows) == 1:
            disposition = rejected(gateway, rows[0], error)
            if disposition == 'obsolete':
                return DeliveryResult(1)
            if disposition == 'stopped':
                return DeliveryResult()
    return DeliveryResult(blocked=True)


def _deliver(gateway, rows, generation, rejected):
    from .hub_gateway_delivery import DeliveryResult
    events = [row['body'] for row in rows]
    try:
        value = gateway.client.send_events(events, instance_id=gateway.instance_id, generation=generation)
        try:
            records = checked_ack(value, events, instance_id=gateway.instance_id, generation=generation)
        except ValueError as error:
            raise HubError('invalid event batch acknowledgement', code='invalid_response') from error
        return DeliveryResult(len(rows)) if _ack(gateway, records, generation) else DeliveryResult()
    except HubError as error:
        return _rejection(gateway, rows, generation, error, rejected)


def flush_batches(gateway, rows, deadline, rejected):
    from .hub_gateway_delivery import DeliveryResult
    generation, advanced, submitted = gateway.generation, 0, 0
    while advanced < len(rows) and submitted < 32:
        eligible = _prefix(gateway, rows[advanced:], generation)
        if not eligible:
            return DeliveryResult(advanced, blocked=not gateway._stop.is_set())
        if gateway._batch_isolation_remaining:
            eligible = eligible[:1]
        try:
            events = pack_events([row['body'] for row in eligible], instance_id=gateway.instance_id, generation=generation)
        except ValueError:
            return DeliveryResult(advanced, blocked=True)
        selected = eligible[:len(events)]
        with gateway._session_lock:
            if gateway._stop.is_set() or gateway.generation != generation:
                return DeliveryResult(advanced)
            if time.monotonic() >= deadline:
                return DeliveryResult(advanced, budget_exhausted=True)
        submitted += len(selected)
        result = _deliver(gateway, selected, generation, rejected)
        advanced += result.advanced
        if result.blocked or not result.advanced:
            return DeliveryResult(advanced, blocked=result.blocked)
        with gateway._session_lock:
            if gateway._stop.is_set() or gateway.generation != generation:
                return DeliveryResult(advanced)
            gateway._batch_isolation_remaining = max(0, gateway._batch_isolation_remaining - result.advanced)
    return DeliveryResult(advanced, budget_exhausted=len(rows) == 32)
