"""Real v1 HTTP batch ACK recovery across an owned session's confirmed close."""
import json

from pbatch.agent_session import AgentSession
from pbatch.hub_client import HubClient, HubError
from test_hub_integration import _Runtime, _until
from test_hub_session_creation_integration import fleet  # noqa: F401


def signature(events):
    return tuple(json.dumps(event, ensure_ascii=False, sort_keys=True,
                            separators=(",", ":"), allow_nan=False) for event in events)


class LostBatchTerminalAck(HubClient):
    """Explicit v1 opt-in; the real successful HTTP transaction precedes ACK loss."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.batches = []
        self.terminal_batches = 0
        self.lost_signature = ()
        self.lost_ids = ()

    def send_events(self, events, **kwargs):
        result = super().send_events(events, **kwargs)
        assert len(self.batches) < 8, "batch retry observation exceeded its bounded window"
        self.batches.append((signature(events), result))
        if any(event["kind"] == "turn.completed" for event in events):
            self.terminal_batches += 1
            if not self.lost_signature:
                self.lost_signature = signature(events)
                self.lost_ids = tuple(event["event_id"] for event in events)
                raise HubError("synthetic batch acknowledgement lost", code="hub_unavailable")
        return result


class ObservedRuntime(_Runtime):
    def __init__(self):
        super().__init__()
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        super().close()


def create_observed_gateway(create):
    runtimes = {}

    def factory(options):
        runtime = ObservedRuntime()
        session = AgentSession(runtime, options)
        runtimes[session.state["session_id"]] = runtime
        return session

    gateway = create("alpha", sessions=2, factory=factory, client_type=LostBatchTerminalAck)
    with gateway._session_lock:
        by_hub = {managed.hub_id: runtimes[local] for local, managed in gateway._sessions.items()}
    return gateway, by_hub


def close_without_replaying_events(user, session):
    request = user.close_session(session, idempotency_key="batch-close-after-lost-ack")
    # The real owned close worker polls/reports independently. Do not tick event
    # delivery until Hub confirms closure, so the replay genuinely crosses freeze.
    _until([], lambda: user.session_close_request(request["request_id"])["status"] == "closed")
    value = user.get_session(session)
    assert value["status"] == "closed" and value["frozen"] and not value["controllable"]


def test_batch_terminal_ack_loss_replays_after_close_without_fencing_other_session(fleet):
    user, create, gateways, _runtimes, store, _clock = fleet
    gateway, observed = create_observed_gateway(create)
    first, other = observed
    assert gateway._event_batch_version == 1
    turn = user.send_prompt(first, "batch completes exactly once", "batch-first")
    _until(gateways, lambda: user.get_turn(turn["turn_id"])["state"] == "completed")
    client = gateway.client
    assert client.terminal_batches == 1 and client.lost_ids
    pending = gateway._store.pending_events()
    assert tuple(row["event_id"] for row in pending) == client.lost_ids
    assert signature([row["body"] for row in pending]) == client.lost_signature
    history = user.session_events(first)
    assert [row["kind"] for row in history] == [
        "turn.queued", "turn.running", "message.completed", "turn.completed"]
    assert sum(row["kind"] == "turn.completed" for row in history) == 1
    assert {row["event_id"] for row in history} >= set(client.lost_ids)
    close_without_replaying_events(user, first)
    assert observed[first].close_calls == 1
    assert tuple(row["event_id"] for row in gateway._store.pending_events()) == client.lost_ids
    gateway.run_once()
    replay_signature, replay = client.batches[-1]
    assert replay_signature == client.lost_signature
    assert tuple(row["event_id"] for row in replay["events"]) == client.lost_ids
    assert all(row["duplicate"] is True for row in replay["events"])
    assert gateway._store.pending_events() == [] and gateway._fatal is None
    assert user.session_events(first) == history
    assert store.turn("team", turn["turn_id"])["state"] == "completed"
    second = user.send_prompt(other, "same instance still completes", "batch-other")
    _until(gateways, lambda: user.get_turn(second["turn_id"])["state"] == "completed")
    assert observed[first].prompts == ["batch completes exactly once"]
    assert observed[other].prompts == ["same instance still completes"]
    assert client.terminal_batches == 3 and gateway._fatal is None
    assert gateway._store.pending_events() == []
    assert sum(row["kind"] == "turn.completed" for row in user.session_events(other)) == 1
    assert observed[other].close_calls == 0
    gateway.close()
    assert all(runtime.close_calls == 1 for runtime in observed.values())
