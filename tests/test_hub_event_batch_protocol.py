"""The batch wire domain cannot exceed the old single-event domain."""
import copy

import pytest

from pbatch.hub_event_batch_protocol import (
    batch_body, checked_ack, checked_batch, encode_json, pack_events,
)


def event(identity="one", text="fixture"):
    return {"event_id": identity, "session_id": "session", "turn_id": "turn",
            "kind": "message.delta", "payload": {"text": text}}


def wire(events):
    return {"instance_id": "alpha", "generation": 1, "events": events}


def test_old_single_exact_boundary_is_preserved():
    item = event()
    overhead = len(encode_json(dict(item, instance_id="alpha", generation=1))) - len("fixture")
    item["payload"]["text"] = "x" * (32768 - overhead)
    assert len(encode_json(dict(item, instance_id="alpha", generation=1))) == 32768
    assert checked_batch(wire([item])) == ("alpha", 1, [item])
    item["payload"]["text"] += "x"
    with pytest.raises(ValueError):
        checked_batch(wire([item]))


@pytest.mark.parametrize("generation", [True, "1", 0, -1, 10000000000])
def test_generation_has_no_coercion(generation):
    with pytest.raises(ValueError):
        checked_batch(dict(wire([event()]), generation=generation))


@pytest.mark.parametrize("change", ["empty", "count", "duplicate", "outer", "inner", "nan"])
def test_invalid_batch_cannot_become_partial_success(change):
    body = wire([event()])
    if change == "empty":
        body["events"] = []
    elif change == "count":
        body["events"] = [event(str(index)) for index in range(33)]
    elif change == "duplicate":
        body["events"] *= 2
    elif change == "outer":
        body["tenant"] = "foreign"
    elif change == "inner":
        body["events"][0]["generation"] = 1
    else:
        body["events"][0]["payload"]["number"] = float("nan")
    with pytest.raises(ValueError):
        checked_batch(body)


def test_utf8_prefix_counts_envelope_and_does_not_skip():
    items = [event(str(index), "界" * 7000) for index in range(4)]
    selected = pack_events(items, instance_id="alpha", generation=1)
    assert selected == items[:3]
    assert len(encode_json(wire(selected))) <= 65536
    assert len(encode_json(wire(items))) > 65536
    assert batch_body(selected, instance_id="alpha", generation=1) == wire(selected)
    broken = [event("bad", "x" * 32768), event("small")]
    with pytest.raises(ValueError):
        pack_events(broken, instance_id="alpha", generation=1)


def test_ack_binds_exact_order_identity_scope_and_unique_cursor():
    items = [event("one"), event("two")]
    ack = {"instance_id": "alpha", "generation": 1, "events": [
        {"event_id": "one", "cursor": 2, "duplicate": True, "turn_state": "running"},
        {"event_id": "two", "cursor": 9, "duplicate": False, "turn_state": "completed"}]}
    assert checked_ack(ack, items, instance_id="alpha", generation=1) == ack["events"]
    mutations = []
    for field, value in [("generation", True), ("instance_id", "other")]:
        mutations.append(dict(ack, **{field: value}))
    mutations.extend([dict(ack, events=ack["events"][:1]), dict(ack, events=ack["events"][::-1])])
    for field, value in [("cursor", True), ("cursor", 2), ("duplicate", 1), ("turn_state", "PASS"), ("turn_state", {})]:
        altered = copy.deepcopy(ack)
        altered["events"][1][field] = value
        mutations.append(altered)
    for altered in mutations:
        with pytest.raises(ValueError):
            checked_ack(altered, items, instance_id="alpha", generation=1)


def test_exact_outer_64k_budget_and_one_byte_overflow():
    items = [event(str(index), "x" * 21000) for index in range(3)]
    items[-1]["payload"]["text"] += "x" * (65536 - len(encode_json(wire(items))))
    assert len(encode_json(wire(items))) == 65536
    assert checked_batch(wire(items))[2] == items
    items[-1]["payload"]["text"] += "x"
    assert all(len(encode_json(dict(row, instance_id="alpha", generation=1))) <= 32768 for row in items)
    with pytest.raises(ValueError):
        checked_batch(wire(items))
    assert pack_events(items, instance_id="alpha", generation=1) == items[:2]
