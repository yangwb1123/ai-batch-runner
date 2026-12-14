"""Real bounded HTTP batch route and old-client compatibility."""
import json

import pytest

from test_hub_http import hub, publish, send, event


def body(session, turn, generation):
    return {"instance_id": "alpha", "generation": generation, "events": [
        {"event_id": "batch-text", "session_id": session, "turn_id": turn,
         "kind": "message.completed", "payload": {"text": "credential=synthetic-value"}},
        {"event_id": "batch-end", "session_id": session, "turn_id": turn,
         "kind": "turn.completed", "payload": {}}]}


def setup_turn(call):
    session, generation = publish(call)
    turn = send(call, session)[1]["data"]["turn_id"]
    event(call, session, turn, generation, kind="turn.running", event_id="running")
    return session, turn, generation


def test_register_advertises_http_only_and_batch_returns_compact_receipt(hub):
    call, store, _ = hub
    session, turn, generation = setup_turn(call)
    response = call("/gateway/register", method="POST", token="alpha",
                    body={"instance_id": "alpha", "boot_id": "boot-alpha"})
    assert response[1]["data"]["event_batch_version"] == 1
    assert "event_batch_version" not in repr(store.instances("team")[0])
    status, value, _ = call("/gateway/events/batch", method="POST", token="alpha",
                            body=body(session, turn, generation))
    assert status == 200, value
    assert set(value["data"]) == {"instance_id", "generation", "events"}
    assert [row["event_id"] for row in value["data"]["events"]] == ["batch-text", "batch-end"]
    assert all(set(row) == {"event_id", "cursor", "duplicate", "turn_state"} for row in value["data"]["events"])
    assert "synthetic-value" not in repr(value)
    prior = call("/gateway/events", method="POST", token="alpha", body={
        **body(session, turn, generation)["events"][0], "instance_id": "alpha", "generation": generation})
    assert prior[0] == 200 and prior[1]["data"]["duplicate"] is True
    assert prior[1]["data"]["cursor"] == value["data"]["events"][0]["cursor"]


@pytest.mark.parametrize("failure,status", [("user", 403), ("tenant", 403), ("instance", 403),
                                            ("query", 400), ("field", 400), ("kind", 400)])
def test_batch_rejects_unauthorized_and_invalid_requests(hub, failure, status):
    call, store, _ = hub
    session, turn, generation = setup_turn(call)
    request, token, path = body(session, turn, generation), "alpha", "/gateway/events/batch"
    if failure == "user":
        token = "alice"
    elif failure == "tenant":
        token = "outsider"
    elif failure == "instance":
        request["instance_id"] = "beta"
    elif failure == "query":
        path += "?ignored="
    elif failure == "field":
        request["events"][1]["instance_id"] = "alpha"
    else:
        request["events"][1]["kind"] = "notice"
    assert call(path, method="POST", token=token, body=request)[0] == status
    assert len(store.events("team", session)) == 2


def test_actual_http_body_cap_stays_exactly_64k(hub):
    call, store, _ = hub
    session, turn, generation = setup_turn(call)
    request = body(session, turn, generation)
    request["events"] = [dict(request["events"][0], event_id=str(index), payload={"text": "x" * 21000})
                         for index in range(3)]
    request["events"][-1]["payload"]["text"] += "x" * (65536 - len(json.dumps(request).encode()))
    assert len(json.dumps(request).encode()) == 65536
    assert call("/gateway/events/batch", method="POST", token="alpha", body=request)[0] == 200
    request["events"][-1]["payload"]["text"] += "x"
    assert call("/gateway/events/batch", method="POST", token="alpha", body=request)[0] == 413
    assert len(store.events("team", session)) == 5


def test_registration_request_cannot_set_batch_capability(hub):
    call, store, _ = hub
    request = {"instance_id": "alpha", "boot_id": "boot-alpha", "event_batch_version": True}
    assert call("/gateway/register", method="POST", token="alpha", body=request)[0] == 400
    assert store.instances("team") == []
