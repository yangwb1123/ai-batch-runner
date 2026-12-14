"""Authenticated batch projection; no event receipt escapes before durable commit."""
from .hub_auth import GATEWAY_SCOPE
from .hub_errors import HubAccessError
from .hub_event_batch_protocol import checked_ack, checked_batch
from .hub_gateway_protocol import VISIBLE_EVENTS
from .memory_records import redact_content


def gateway(service, method, query, body, principal):
    if method != "POST":
        raise HubAccessError("method_not_allowed", "event batch requires POST", 405)
    if query:
        raise ValueError("event batch does not accept query parameters")
    instance, generation, events = checked_batch(body)
    if principal.kind != "gateway":
        raise HubAccessError("forbidden", "gateway access required")
    principal.require(GATEWAY_SCOPE, instance)
    if any(event["kind"] not in (VISIBLE_EVENTS - {"turn.started"}) | {"turn.running"}
           for event in events):
        raise ValueError("unsupported Gateway event kind")
    redacted = [dict(event, payload=redact_content(event["payload"])) for event in events]
    committed = service.store.append_events(principal.tenant_id, instance, generation, redacted)
    rows = [{key: event[key] for key in ("event_id", "cursor", "duplicate", "turn_state")}
            for event in committed]
    result = {"instance_id": instance, "generation": generation, "events": rows}
    checked_ack(result, events, instance_id=instance, generation=generation)
    return 200, {"data": result}
