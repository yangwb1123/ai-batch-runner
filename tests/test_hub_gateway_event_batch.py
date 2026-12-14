"""Negotiated delivery preserves ownership, durable ACKs and the old start gate."""

import copy
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from pbatch.hub_client import HubError
from pbatch.hub_gateway import HubGateway
from pbatch.hub_gateway_store import GatewayStore
from test_hub_gateway import _FakeClient, _FakeSession, _command, _options, _wait_for
from test_hub_client_event_batch import ack, batch_http, event, legacy_bytes

MISSING = object()


class BatchClient(_FakeClient):
    def __init__(self, version=1):
        super().__init__()
        self.version, self.batches, self.remote = version, [], {}
        self.problem, self.corrupt = None, None

    def register_instance(self, **values):
        row = super().register_instance(**values)
        if self.version is not MISSING:
            row['event_batch_version'] = self.version
        return row

    def send_events(self, events, **values):
        self.batches.append(copy.deepcopy(events))
        if self.problem:
            problem = self.problem(events) if callable(self.problem) else self.problem
            if problem:
                raise problem
        result = ack(events)
        for record in result['events']:
            identity = record['event_id']
            record['duplicate'] = identity in self.remote
            self.remote.setdefault(identity, len(self.remote) + 1)
            record['cursor'] = self.remote[identity]
        if self.corrupt:
            self.corrupt(result)
        return result

    def send_event(self, event, **values):
        result = super().send_event(event, **values)
        self.remote.setdefault(event['event_id'], len(self.remote) + 1)
        return dict(result, cursor=str(self.remote[event['event_id']]))


@pytest.fixture
def batch_gateway(tmp_path):
    client = BatchClient()
    gateway = HubGateway(_options(tmp_path, instance_id='alpha', sessions=0), client=client)
    yield gateway, client
    gateway.close()


def enqueue(gateway, count=3, *, text='answer', generation=None):
    rows = [event(f'event-{index}', text) for index in range(count)]
    for row in rows:
        gateway._store.enqueue_event(event_id=row['event_id'], event=row,
            generation=gateway.generation if generation is None else generation)
    return rows


def test_negotiated_batch_delivers32_and_commits_all_local_acks_once(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway, 32)
    sql = []
    gateway._store._db.set_trace_callback(sql.append)
    result = gateway._flush_outbox()
    gateway._store._db.set_trace_callback(None)
    assert client.batches == [rows] and client.events == []
    assert result.advanced == 32 and result.budget_exhausted and not result.blocked
    assert gateway._store.pending_events() == []
    assert sum(line == 'COMMIT' for line in sql) == 1
    assert gateway._store._db.execute('PRAGMA synchronous').fetchone()[0] == 2


def test_missing_capability_uses_unchanged_legacy_before_any_batch_post(tmp_path):
    client = BatchClient(MISSING)
    with HubGateway(_options(tmp_path, instance_id='alpha', sessions=0), client=client) as gateway:
        rows = enqueue(gateway)
        assert gateway._flush_outbox().advanced == 3
        assert client.events == rows and client.batches == []


@pytest.mark.parametrize('version', [True, False, None, '1', 0, 2, 1.0, {}])
def test_present_bad_capability_fails_closed_before_generation_activation(tmp_path, version):
    with pytest.raises(RuntimeError, match='batch'):
        HubGateway(_options(tmp_path, instance_id='alpha', sessions=0), client=BatchClient(version))


def test_advertised_batch_requires_a_real_client_method(tmp_path):
    client = BatchClient()
    client.send_events = None
    with pytest.raises(RuntimeError, match='batch'):
        HubGateway(_options(tmp_path, sessions=0), client=client)


@pytest.mark.parametrize('corrupt', [
    lambda value: value['events'].pop(),
    lambda value: value['events'].reverse(),
    lambda value: value['events'][-1].update(cursor=True),
    lambda value: value['events'][-1].update(cursor=1),
    lambda value: value.update(generation=True),
    lambda value: value.update(instance_id='other'),
])
def test_custom_client_bad_ack_never_marks_any_row(batch_gateway, corrupt):
    gateway, client = batch_gateway
    rows = enqueue(gateway)
    client.corrupt = corrupt
    assert gateway._flush_outbox().blocked
    assert len(gateway._store.pending_events()) == 3 and client.events == []
    assert client.batches == [rows]


@pytest.mark.parametrize('code,status', [('hub_unavailable', 0), ('not_found', 404),
                                      ('unauthorized', 401)])
def test_unknown_negotiated_result_keeps_all_ids_without_downgrade(batch_gateway, code, status):
    gateway, client = batch_gateway
    rows = enqueue(gateway)
    client.problem = HubError('untrusted remote detail', code=code, status=status)
    assert gateway._flush_outbox().blocked
    assert [row['body'] for row in gateway._store.pending_events()] == rows
    assert client.events == [] and client.batches == [rows]


def test_local_ack_transaction_rolls_back_after_partial_update(batch_gateway):
    gateway, client = batch_gateway
    enqueue(gateway)
    gateway._store._db.execute("""CREATE TRIGGER refuse_second BEFORE UPDATE OF sent_cursor
        ON outbox WHEN NEW.event_id='event-1' BEGIN SELECT RAISE(ABORT,'synthetic'); END""")
    assert gateway._flush_outbox().blocked
    assert len(gateway._store.pending_events()) == 3
    gateway._store._db.execute('DROP TRIGGER refuse_second')
    assert gateway._flush_outbox().advanced == 3
    assert len(client.remote) == 3 and client.batches[0] == client.batches[1]


def test_stop_during_batch_http_ignores_late_reply_without_closed_store_access(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway)
    entered, release = threading.Event(), threading.Event()
    original = client.send_events

    def waiting(events, **values):
        entered.set()
        assert release.wait(5)
        return original(events, **values)

    client.send_events = waiting
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(gateway._flush_outbox)
            assert entered.wait(2)
            gateway.close()
            release.set()
            running.result(timeout=2)
        with pytest.raises(sqlite3.ProgrammingError):
            gateway._store.pending_events()
        reopened = GatewayStore(gateway.options.state_dir)
        try:
            assert [row['body'] for row in reopened.pending_events()] == rows
        finally:
            reopened.close()
    finally:
        release.set()


def test_running_start_permission_stays_on_dedicated_single_endpoint(tmp_path):
    client, session = BatchClient(), _FakeSession()
    with HubGateway(_options(tmp_path, instance_id='alpha'), client=client,
                    session_factory=lambda _options: session) as gateway:
        assert gateway._dispatch_command(_command(session))
        assert session.calls == 0 and client.batches == []
        gateway._retry_pending_start()
        _wait_for(lambda: session.calls == 1 and not gateway._turn_threads)
        assert client.events[0]['kind'] == 'turn.running'
        gateway._flush_outbox()
        assert client.batches and session.calls == 1 and gateway._store.pending_events() == []


def test_rejected_full_batch_defers_bounded_isolation_to_next_flush(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway, 32)
    client.problem = lambda events: (HubError('one frozen row', code='session_read_only', status=409)
                                    if any(row['event_id'] == 'event-1' for row in events) else None)
    assert gateway._flush_outbox().blocked
    assert client.batches == [rows] and len(gateway._store.pending_events()) == 32
    assert gateway._batch_isolation_remaining == 32 and client.remote == {}
    for _ in range(8):
        gateway._flush_outbox()
        if not gateway._store.pending_events():
            break
    assert gateway._store.pending_events() == [] and gateway._batch_isolation_remaining == 0
    assert all(len(batch) == 1 for batch in client.batches[1:])
    assert len(client.remote) == 31 and 'event-1' not in client.remote and client.events == []
    assert gateway._fatal is None


@pytest.mark.parametrize('kind,obsolete', [('turn.running', True), ('turn.completed', False)])
def test_terminal_rejection_isolates_only_the_exact_legacy_running_policy(batch_gateway, kind, obsolete):
    gateway, client = batch_gateway
    row = event()
    row['kind'] = kind
    gateway._store.enqueue_event(event_id=row['event_id'], event=row, generation=1)
    client.problem = HubError('terminal turn', code='turn_terminal', status=409)
    assert gateway._flush_outbox().blocked and len(gateway._store.pending_events()) == 1
    result = gateway._flush_outbox()
    assert bool(result.advanced) is obsolete
    assert bool(gateway._store.pending_events()) is not obsolete
    assert len(client.batches) == 2 and client.events == []


def test_fencing_batch_response_stops_the_gateway_without_classifying_neighbors(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway)
    client.problem = HubError('fenced', code='stale_generation', status=409)
    with pytest.raises(HubError):
        gateway._flush_outbox()
    assert gateway._fatal and gateway._stop.is_set()
    assert [row['body'] for row in gateway._store.pending_events()] == rows
    assert gateway._batch_isolation_remaining == 0


def test_generation_change_ignores_old_error_without_fencing_new_registration(batch_gateway):
    gateway, client = batch_gateway
    enqueue(gateway)

    def superseded(events, **values):
        gateway._generation = 2
        raise HubError('old reply', code='stale_generation', status=409)

    client.send_events = superseded
    gateway._flush_outbox()
    assert gateway._fatal is None and not gateway._stop.is_set()
    assert len(gateway._store.pending_events()) == 3


def test_generation_change_ignores_old_success_without_marking_rows(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway)

    def superseded(events, **values):
        gateway._generation = 2
        return ack(events)

    client.send_events = superseded
    gateway._flush_outbox()
    assert [row['body'] for row in gateway._store.pending_events()] == rows
    assert gateway._fatal is None


def test_pending_start_and_wrong_generation_are_continuous_prefix_barriers(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway)
    gateway._store._db.execute("UPDATE outbox SET generation=2 WHERE event_id='event-1'")
    gateway._store._db.commit()
    assert gateway._flush_outbox().advanced == 1
    assert client.batches == [[rows[0]]]
    assert len(gateway._store.pending_events()) == 2
    gateway._store._db.execute("UPDATE outbox SET generation=1 WHERE event_id='event-1'")
    gateway._store._db.execute("UPDATE outbox SET body=? WHERE event_id='event-1'",
        ('{"event_id":"event-1","session_id":"session-1","turn_id":"turn-1","kind":"turn.running","payload":{}}',))
    gateway._store._db.commit()
    gateway._pending_starts['turn-1'] = ('pending', None, 'pending')
    assert gateway._flush_outbox().blocked and len(client.batches) == 1
    gateway._pending_starts.clear()


def test_byte_limited_batches_keep_order_and_share32_attempt_snapshot(batch_gateway, monkeypatch):
    gateway, client = batch_gateway
    from pbatch import hub_gateway_batch, hub_gateway_delivery
    monkeypatch.setattr(hub_gateway_batch.time, 'monotonic', lambda: 1.0)
    monkeypatch.setattr(hub_gateway_delivery.time, 'monotonic', lambda: 1.0)
    rows = enqueue(gateway, 32, text='界' * 900)
    assert gateway._flush_outbox().advanced == 32
    assert len(client.batches) > 1
    assert [row for batch in client.batches for row in batch] == rows
    assert sum(map(len, client.batches)) == 32


def test_next_batch_does_not_reset_original_half_second_deadline(batch_gateway, monkeypatch):
    gateway, client = batch_gateway
    from pbatch import hub_gateway_batch
    now = [1.0]
    monkeypatch.setattr(hub_gateway_batch.time, 'monotonic', lambda: now[0])
    rows = enqueue(gateway, 32, text='界' * 900)
    original = client.send_events

    def slow(events, **values):
        value = original(events, **values)
        now[0] += .51
        return value

    client.send_events = slow
    result = gateway._flush_outbox()
    assert result.budget_exhausted and 0 < result.advanced < 32
    assert len(client.batches) == 1 and client.batches[0] == rows[:result.advanced]
    assert len(gateway._store.pending_events()) == 32 - result.advanced


def test_atomic_ack_rejects_existing_cursor_or_generation_conflict(batch_gateway):
    gateway, _client = batch_gateway
    rows = enqueue(gateway)
    records = ack(rows)['events']
    gateway._store.mark_event_sent('event-1', '99')
    with pytest.raises(ValueError):
        gateway._store.mark_events_sent(records, generation=1)
    assert gateway._store.outbox_event('event-0')['sent_cursor'] == ''
    with pytest.raises(ValueError):
        gateway._store.mark_events_sent(records, generation=True)
    assert gateway._store.outbox_event('event-2')['sent_cursor'] == ''


def test_remote_commit_lost_response_reuses_exact_ids_and_original_cursors(batch_gateway):
    gateway, client = batch_gateway
    rows = enqueue(gateway)

    def lose_reply(_value):
        client.corrupt = None
        raise HubError('response lost after durable remote append', code='hub_unavailable')

    client.corrupt = lose_reply
    assert gateway._flush_outbox().blocked and len(client.remote) == 3
    original = dict(client.remote)
    assert [row['body'] for row in gateway._store.pending_events()] == rows
    assert gateway._flush_outbox().advanced == 3
    assert client.remote == original and client.batches == [rows, rows] and client.events == []


def test_atomic_ack_rejects_superseded_store_generation(batch_gateway):
    gateway, _client = batch_gateway
    rows = enqueue(gateway)
    gateway._store.activate_generation(2, boot_id='same-owner', previous_boot_id='same-owner')
    with pytest.raises(ValueError):
        gateway._store.mark_events_sent(ack(rows)['events'], generation=1)
    assert len(gateway._store.pending_events()) == 3


def test_unknown_capability_constructor_cannot_be_ignored_to_execute_or_flush(tmp_path):
    client, factories = BatchClient(True), []
    gateway = HubGateway.__new__(HubGateway)
    with pytest.raises(RuntimeError, match='batch'):
        gateway.__init__(_options(tmp_path), client=client, session_factory=lambda options: factories.append(options))
    assert gateway._closed and gateway._stop.is_set() and factories == []
    with pytest.raises(RuntimeError, match='stopped'):
        gateway.start()
    with pytest.raises(RuntimeError, match='stopped'):
        gateway.run_once()
    assert client.events == [] and client.batches == []


def test_isolation_uses_the_next_original_half_second_window(batch_gateway, monkeypatch):
    gateway, client = batch_gateway
    from pbatch import hub_gateway_batch
    enqueue(gateway, 32)
    client.problem = HubError('atomic rejection', code='session_read_only', status=409)
    assert gateway._flush_outbox().blocked and len(client.batches) == 1
    now = [1.0]
    monkeypatch.setattr(hub_gateway_batch.time, 'monotonic', lambda: now[0])
    original = client.send_events

    def slow(events, **values):
        try:
            return original(events, **values)
        finally:
            now[0] += .26

    client.send_events = slow
    result = gateway._flush_outbox()
    assert result.advanced == 2 and result.budget_exhausted
    assert len(client.batches) == 3 and all(len(batch) == 1 for batch in client.batches[1:])
    assert gateway._batch_isolation_remaining == 30


def test_invalid_combined_wire_head_blocks_without_skipping_later_event(batch_gateway):
    gateway, client = batch_gateway
    row = event('oversized-head', '')
    row['payload']['text'] = 'x' * (32769 - len(legacy_bytes(row)))
    assert len(legacy_bytes(row)) == 32769
    gateway._store.enqueue_event(event_id=row['event_id'], event=row, generation=1)
    tail = event('later-valid')
    gateway._store.enqueue_event(event_id=tail['event_id'], event=tail, generation=1)
    assert gateway._flush_outbox().blocked
    assert [record['body'] for record in gateway._store.pending_events()] == [row, tail]
    assert client.batches == [] and client.events == []


def test_isolated_rejection_policy_holds_the_same_generation_lock(batch_gateway, monkeypatch):
    gateway, client = batch_gateway
    from pbatch import hub_gateway_delivery
    enqueue(gateway, 1)
    client.problem = HubError('frozen', code='session_read_only', status=409)
    assert gateway._flush_outbox().blocked
    original, acquired = hub_gateway_delivery._rejected_event, []

    def probe(owner, row, error):
        def competing_registration():
            entered = owner._session_lock.acquire(blocking=False)
            acquired.append(entered)
            if entered:
                owner._session_lock.release()
        thread = threading.Thread(target=competing_registration)
        thread.start()
        thread.join(timeout=2)
        assert not thread.is_alive()
        return original(owner, row, error)

    monkeypatch.setattr(hub_gateway_delivery, '_rejected_event', probe)
    assert gateway._flush_outbox().advanced == 1
    assert acquired == [False]


def test_registration_after_ack_keeps_the_new_isolation_window(batch_gateway, monkeypatch):
    gateway, _client = batch_gateway
    from pbatch import hub_gateway_batch
    enqueue(gateway)
    original = hub_gateway_batch._deliver

    def changed_after_ack(*args):
        result = original(*args)
        with gateway._session_lock:
            gateway._generation = 2
            gateway._batch_isolation_remaining = 7
        return result

    monkeypatch.setattr(hub_gateway_batch, '_deliver', changed_after_ack)
    assert gateway._flush_outbox().advanced == 3
    assert gateway._batch_isolation_remaining == 7


def test_fencing_abort_releases_owner_lock_for_runtime_event_callback(batch_gateway):
    gateway, client = batch_gateway
    from types import SimpleNamespace
    entered, blocked = threading.Event(), []

    def callback_abort():
        def event_listener():
            with gateway._session_lock:
                entered.set()
        thread = threading.Thread(target=event_listener)
        thread.start()
        blocked.append(not entered.wait(.2))
        thread.join(timeout=.2)

    gateway._sessions['synthetic'] = SimpleNamespace(close_started=False,
        session=SimpleNamespace(abort=callback_abort, close=lambda: None))
    enqueue(gateway)
    client.problem = HubError('fenced', code='stale_generation', status=409)
    with pytest.raises(HubError):
        gateway._flush_outbox()
    assert blocked == [False]


def test_late_old_fence_does_not_escape_run_once_and_refence_new_owner(batch_gateway, monkeypatch):
    gateway, client = batch_gateway
    enqueue(gateway)
    errors = []
    monkeypatch.setattr(gateway, '_handle_hub_error', errors.append)

    def old_response(_events, **_scope):
        gateway._generation = 2
        raise HubError('old owner reply', code='stale_generation', status=409)

    client.send_events = old_response
    gateway.run_once()
    assert errors == [] and gateway._fatal is None and not gateway._stop.is_set()
    assert len(gateway._store.pending_events()) == 3


def test_real_http_ambiguous409_never_enters_known_rejection_isolation(batch_gateway, batch_http):
    gateway, _fake = batch_gateway
    client, seen, mode = batch_http
    mode[0] = 'duplicate_error'
    gateway.client = client
    rows = enqueue(gateway)
    assert gateway._flush_outbox().blocked
    assert gateway._batch_isolation_remaining == 0 and len(seen) == 1
    assert [row['body'] for row in gateway._store.pending_events()] == rows
