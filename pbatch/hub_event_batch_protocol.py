"""Pure bounded wire rules shared by Hub batch producers and consumers."""
from __future__ import annotations

import json

MAX_BATCH_EVENTS = 32
MAX_BATCH_BYTES = 65536
MAX_EVENT_BYTES = 32768
_EVENT_KEYS = {"event_id", "session_id", "turn_id", "kind", "payload"}
_STATES = {"", "queued", "running", "cancel_requested", "completed", "failed",
           "interrupted", "cancelled", "lost"}


def encode_json(value):
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise ValueError("batch value must be finite UTF-8 JSON") from error


def _text(value, maximum=256, *, empty=False):
    if (not isinstance(value, str) or len(value) > maximum or
            (not value and not empty) or value != value.strip() or
            any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("invalid batch identifier")
    return value


def _scope(instance_id, generation):
    _text(instance_id)
    if type(generation) is not int or not 1 <= generation <= 9999999999:
        raise ValueError("invalid batch generation")


def _event(value, instance_id, generation):
    if not isinstance(value, dict) or set(value) != _EVENT_KEYS:
        raise ValueError("invalid batch event fields")
    for key in ("event_id", "session_id"):
        _text(value[key])
    _text(value["turn_id"], empty=True)
    _text(value["kind"], 128)
    if not isinstance(value["payload"], dict):
        raise ValueError("batch payload must be an object")
    single = dict(value, instance_id=instance_id, generation=generation)
    canonical = {key: value[key] for key in ("session_id", "turn_id", "kind", "payload")}
    if any(len(encode_json(item)) > MAX_EVENT_BYTES for item in (value, single, canonical)):
        raise ValueError("batch event exceeds the existing single-event limit")


def checked_batch(body):
    if not isinstance(body, dict) or set(body) != {"instance_id", "generation", "events"}:
        raise ValueError("invalid batch envelope")
    instance, generation, events = body["instance_id"], body["generation"], body["events"]
    _scope(instance, generation)
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_BATCH_EVENTS:
        raise ValueError("batch requires between1 and32 events")
    seen = set()
    for event in events:
        _event(event, instance, generation)
        if event["event_id"] in seen:
            raise ValueError("duplicate batch event id")
        seen.add(event["event_id"])
    if len(encode_json(body)) > MAX_BATCH_BYTES:
        raise ValueError("batch exceeds the existing HTTP limit")
    return instance, generation, events


def batch_body(events, *, instance_id, generation):
    body = {"instance_id": instance_id, "generation": generation, "events": events}
    checked_batch(body)
    return body


def pack_events(events, *, instance_id, generation):
    _scope(instance_id, generation)
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_BATCH_EVENTS:
        raise ValueError("pack requires a bounded nonempty snapshot")
    selected, seen = [], set()
    for event in events:
        _event(event, instance_id, generation)
        if event["event_id"] in seen:
            raise ValueError("duplicate batch event id")
        trial = {"instance_id": instance_id, "generation": generation, "events": selected + [event]}
        if len(encode_json(trial)) > MAX_BATCH_BYTES:
            break
        selected.append(event)
        seen.add(event["event_id"])
    if not selected:
        raise ValueError("batch head cannot fit")
    return selected


def checked_ack(value, events, *, instance_id, generation):
    batch_body(events, instance_id=instance_id, generation=generation)
    if not isinstance(value, dict) or set(value) != {"instance_id", "generation", "events"}:
        raise ValueError("invalid batch acknowledgement envelope")
    _scope(value["instance_id"], value["generation"])
    if value["instance_id"] != instance_id or value["generation"] != generation:
        raise ValueError("batch acknowledgement scope changed")
    rows = value["events"]
    if not isinstance(rows, list) or len(rows) != len(events):
        raise ValueError("batch acknowledgement count changed")
    cursors = set()
    for original, row in zip(events, rows):
        if not isinstance(row, dict) or set(row) != {"event_id", "cursor", "duplicate", "turn_state"}:
            raise ValueError("invalid batch acknowledgement fields")
        if row["event_id"] != original["event_id"]:
            raise ValueError("batch acknowledgement order changed")
        cursor = row["cursor"]
        if type(cursor) is not int or not 1 <= cursor <= 9223372036854775807 or cursor in cursors:
            raise ValueError("invalid batch acknowledgement cursor")
        if (type(row["duplicate"]) is not bool or not isinstance(row["turn_state"], str)
                or row["turn_state"] not in _STATES):
            raise ValueError("invalid batch acknowledgement state")
        cursors.add(cursor)
    if len(encode_json(value)) > MAX_BATCH_BYTES:
        raise ValueError("batch acknowledgement exceeds limit")
    return rows
