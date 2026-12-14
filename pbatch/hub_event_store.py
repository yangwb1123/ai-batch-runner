"""One event policy shared by legacy receipts and atomic bounded batches."""
from .hub_event_batch_protocol import checked_batch
from .hub_store_helpers import (
    MAX_EVENT_BYTES, _TURN_EVENT_STATES, HubStoreError, append_event_tx,
    apply_turn_event, bounded_text, canonical_json, check_session_owner,
    event_record, get_session, get_turn_for_session, identifier,
    require_live_generation, safe_object,
)


def prepare_event(body):
    if not isinstance(body, dict):
        raise ValueError("event body must be an object")
    value = {"event_id": identifier(body.get("event_id"), "event_id", 256),
             "session_id": identifier(body.get("session_id"), "session_id"),
             "turn_id": bounded_text(body.get("turn_id", ""), "turn_id", 256),
             "kind": identifier(body.get("kind"), "kind", 128),
             "payload": safe_object(body.get("payload", {}), MAX_EVENT_BYTES, "event payload")}
    if value["kind"] in _TURN_EVENT_STATES and not value["turn_id"]:
        raise ValueError("turn state events require turn_id")
    value["canonical"] = canonical_json({key: value[key] for key in (
        "session_id", "turn_id", "kind", "payload")})
    if len(value["canonical"].encode("utf-8")) > MAX_EVENT_BYTES:
        raise ValueError("event exceeds size limit")
    return value


def apply_event(connection, tenant, instance, generation, value, now):
    session = get_session(connection, tenant, value["session_id"])
    check_session_owner(session, instance, generation, allow_frozen=True)
    prior = connection.execute("SELECT * FROM hub_events WHERE tenant=? AND event_id=?",
                               (tenant, value["event_id"])).fetchone()
    if not prior and session["frozen"]:
        raise HubStoreError("session_read_only", "session no longer accepts new events")
    turn = (get_turn_for_session(connection, tenant, value["turn_id"], value["session_id"])
            if value["turn_id"] else None)
    if prior:
        if prior["canonical_json"] != value["canonical"]:
            raise HubStoreError("event_conflict", "event id has different content")
        return dict(event_record(prior, duplicate=True), turn_state=turn["status"] if turn else "")
    event = append_event_tx(connection, tenant, instance, generation, value["event_id"],
                            value["session_id"], value["turn_id"], value["kind"],
                            value["payload"], value["canonical"], now)
    if value["turn_id"] and value["kind"] in _TURN_EVENT_STATES:
        apply_turn_event(connection, tenant, value["turn_id"], value["kind"], now)
    turn = (get_turn_for_session(connection, tenant, value["turn_id"], value["session_id"])
            if value["turn_id"] else None)
    return dict(event, turn_state=turn["status"] if turn else "")


def append_one(hub, tenant, instance, generation, body):
    tenant, instance = identifier(tenant, "tenant"), identifier(instance, "instance")
    value = prepare_event(body)
    now = float(hub.clock())
    with hub._write() as connection:
        require_live_generation(connection, tenant, instance, generation, now, hub.offline_after)
        return apply_event(connection, tenant, instance, generation, value, now)


def append_many(hub, tenant, instance, generation, bodies):
    tenant, instance = identifier(tenant, "tenant"), identifier(instance, "instance")
    checked_batch({"instance_id": instance, "generation": generation, "events": bodies})
    values = [prepare_event(body) for body in bodies]
    with hub._write() as connection:
        now = float(hub.clock())
        require_live_generation(connection, tenant, instance, generation, now, hub.offline_after)
        return [apply_event(connection, tenant, instance, generation, value, now) for value in values]
