"""Current-service task observations use exact owned in-memory identities."""
from collections import deque
import json

from pbatch.mobile_control import MobileSessionManager, _Job, _Managed

SCHEMA = 'abr.workspace-tasks.v1'
SOURCE = 'src-' + 'a' * 24
TOKEN = 'synthetic-owned-task-access'
LITERAL = '<script>window.ownedTaskExecuted=true</script>'


def seed_session(manager, number=1, turns=64, active=True):
    sid = 'mb-' + format(number, '032x')
    item = _Managed(sid, '会话 ' + str(number), '2026-11-16T00:00:00Z')
    item.status = 'running' if active else 'idle'
    for index in range(1, turns + 1):
        item.turns.append({'job_id': 'job-' + format(index, '032x'),
            'turn_id': 'turn-' + str(index), 'created_at': f'2026-11-16T00:{index // 60:02}:{index % 60:02}Z',
            'completed_at': f'2026-11-16T00:{index // 60:02}:{index % 60:02}Z',
            'status': 'completed', 'prompt': 'private prompt ' + str(index),
            'text': 'observed result ' + str(index) + ' ' + LITERAL, 'reason': ''})
    if active:
        item.active_job = _Job('job-' + format(65, '032x'), sid,
            'private active prompt', '2026-11-16T00:02:00Z',
            run_id='run-active', turn_id='turn-active', state='running')
        item.active_text = 'private active result'
        item.active_turn_id = 'turn-active'
    manager._sessions[sid] = item
    return item


def manager_for(workspace):
    def no_session(_options):
        raise AssertionError('metadata and observations must never start an AgentSession')
    return MobileSessionManager(str(workspace), memory_mode='off', session_factory=no_session)


def test_catalog_contains_each_retained_turn_and_active_job_from_all_sessions(tmp_path):
    manager = manager_for(tmp_path)
    for number in range(1, 9):
        seed_session(manager, number)
    value = manager.tasks()
    assert value['returned_count'] == len(value['tasks']) == 520
    assert len({(row['session_id'], row['job_id']) for row in value['tasks']}) == 520
    assert value['coverage'] == {'retained_sessions': 8, 'retired_sessions': 0,
        'session_limit': 8, 'turns_per_session_limit': 64, 'max_tasks': 520, 'omitted_turns': None}
    assert 'private' not in json.dumps(value)


ROW_FIELDS = {'session_id', 'name', 'job_id', 'turn_id', 'state', 'created_at', 'completed_at', 'origin'}
OBSERVATION_FIELDS = {'task', 'prompt_excerpt', 'prompt_is_excerpt', 'text', 'text_truncated',
                      'text_is_excerpt', 'reason', 'observed_at', 'reply_byte_limit'}


def test_metadata_never_accesses_prompt_reply_or_reason(tmp_path):
    class GuardedTurn(dict):
        def get(self, key, *args):
            if key in {'prompt', 'text', 'reason'}:
                raise AssertionError('metadata accessed private turn content')
            return super().get(key, *args)
        def __getitem__(self, key):
            if key in {'prompt', 'text', 'reason'}:
                raise AssertionError('metadata accessed private turn content')
            return super().__getitem__(key)
    class GuardedJob(_Job):
        def __getattribute__(self, key):
            if key in {'prompt_excerpt', 'result'}:
                raise AssertionError('metadata accessed private job content')
            return super().__getattribute__(key)
    class GuardedManaged(_Managed):
        def __getattribute__(self, key):
            if key == 'active_text':
                raise AssertionError('metadata accessed active reply')
            return super().__getattribute__(key)
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    item.turns = deque((GuardedTurn(row) for row in item.turns), maxlen=64)
    item.active_job.__class__, item.__class__ = GuardedJob, GuardedManaged
    assert manager.tasks()['returned_count'] == 65


def test_active_tasks_are_retained_without_job_dictionary_membership(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    manager._jobs.clear()
    values = manager.tasks()['tasks']
    assert set(values[0]) == ROW_FIELDS
    active = next(row for row in values if row['origin'] == 'active')
    assert active['job_id'] == item.active_job.job_id and active['completed_at'] is None
    assert active['state'] == 'running'
    assert manager.tasks() == manager.tasks()
    assert values[0]['created_at'] == '2026-11-16T00:02:00Z'


def test_exact_retained_result_beyond_detail_ten_turn_limit(tmp_path):
    from pbatch.workspace_control import WorkspaceControl
    manager = manager_for(tmp_path)
    item = seed_session(manager, active=False)
    service = WorkspaceControl(manager, origin='http://127.0.0.1:8731', source_id=SOURCE)
    oldest = item.turns[0]
    assert oldest['job_id'] not in {row['job_id'] for row in service.detail(item.session_id)['turns']}
    value = manager.task_observation(item.session_id, oldest['job_id'])
    assert set(value) == OBSERVATION_FIELDS and set(value['task']) == ROW_FIELDS
    assert value['task']['job_id'] == oldest['job_id'] and value['task']['origin'] == 'retained_turn'
    assert value['text'] == oldest['text'] and value['prompt_excerpt'] == oldest['prompt']
    assert value['prompt_is_excerpt'] is True and value['text_is_excerpt'] is True
    assert value['text_truncated'] is False and value['reply_byte_limit'] == 16384
    assert value['observed_at']


def test_active_observation_is_exact_and_retained_text_is_not_latest_fallback(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    item.active_job.result['reason'] = 'local wait expired; provider state remains authoritative'
    value = manager.task_observation(item.session_id, item.active_job.job_id)
    assert value['text'] == item.active_text and value['task']['origin'] == 'active'
    assert value['reason'] == item.active_job.result['reason']
    assert value['prompt_excerpt'] == item.active_job.prompt_excerpt
    old = manager.task_observation(item.session_id, item.turns[0]['job_id'])
    assert old['text'] == item.turns[0]['text'] and old['text'] != value['text']


def test_utf8_redaction_clipping_and_unknown_timestamps(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager, active=False)
    item.name = 'name token=fixture-secret ' + '界' * 500
    row = item.turns[0]
    row.update(prompt='api_key=prompt-secret ' + '界' * 1000,
               text='界' * 10000, reason='password=reason-secret ' + '界' * 1000,
               created_at=None, completed_at=None, status='future-status')
    metadata = next(task for task in manager.tasks()['tasks'] if task['job_id'] == row['job_id'])
    assert metadata['created_at'] is None and metadata['completed_at'] is None
    assert metadata['state'] == 'unknown' and len(metadata['name'].encode()) <= 512
    assert 'fixture-secret' not in metadata['name']
    value = manager.task_observation(item.session_id, row['job_id'])
    assert len(value['text'].encode()) <= 16384 and value['text_truncated'] is True
    assert len(value['prompt_excerpt'].encode()) <= 1024 and len(value['reason'].encode()) <= 1024
    assert 'prompt-secret' not in value['prompt_excerpt'] and 'reason-secret' not in value['reason']
    assert '\ufffd' not in json.dumps(value, ensure_ascii=False)


def assert_error(call, status, code):
    import pytest
    with pytest.raises(ValueError) as failure:
        call()
    assert failure.value.status == status and failure.value.code == code


def test_evicted_session_jobs_never_reappear_from_job_dictionary(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    manager._jobs[item.active_job.job_id] = item.active_job
    del manager._sessions[item.session_id]
    manager._retired_sessions = 1
    assert manager.tasks()['tasks'] == []
    assert manager.tasks()['coverage']['retired_sessions'] == 1
    assert_error(lambda: manager.task_observation(item.session_id, item.active_job.job_id), 404, 'task_not_found')


def test_foreign_pair_and_nonretained_job_have_no_latest_fallback(tmp_path):
    manager = manager_for(tmp_path)
    first = seed_session(manager, 1, turns=1, active=False)
    second = seed_session(manager, 2, turns=1, active=False)
    second.turns[0]['job_id'] = 'job-' + 'f' * 32
    for sid, jid in [(first.session_id, second.turns[0]['job_id']),
                     ('mb-' + 'f' * 32, first.turns[0]['job_id']),
                     (first.session_id, 'job-' + 'e' * 32)]:
        assert_error(lambda: manager.task_observation(sid, jid), 404, 'task_not_found')


def test_last_sixty_four_turns_are_the_window_and_omission_stays_unknown(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager, active=False)
    older = dict(item.turns[0], job_id='job-' + 'f' * 32)
    item.turns = [older, *item.turns]
    result = manager.tasks()
    assert result['returned_count'] == 64 and result['coverage']['omitted_turns'] is None
    assert older['job_id'] not in {row['job_id'] for row in result['tasks']}
    assert_error(lambda: manager.task_observation(item.session_id, older['job_id']), 404, 'task_not_found')


def test_malformed_metadata_is_an_error_not_empty_success(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    mutations = [('job_id', 'not-a-job'), ('created_at', 123), ('status', []), ('turn_id', True)]
    for key, bad in mutations:
        original = item.turns[0][key]
        item.turns[0][key] = bad
        try:
            assert_error(manager.tasks, 500, 'invalid_task_snapshot')
        finally:
            item.turns[0][key] = original
    item.turns.append(dict(item.turns[-1]))
    assert_error(manager.tasks, 500, 'invalid_task_snapshot')


def test_malformed_observation_and_nonunicode_text_are_rejected(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager, active=False)
    row = item.turns[0]
    for field, bad in [('prompt', {}), ('text', '\ud800'), ('reason', False)]:
        old = row[field]
        row[field] = bad
        try:
            assert_error(lambda: manager.task_observation(item.session_id, row['job_id']), 500, 'invalid_task_snapshot')
        finally:
            row[field] = old


def test_metadata_item_lock_is_acquired_after_registry_lock_is_released(tmp_path):
    import threading
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    original = item.lock
    class Probe:
        def acquire(self, *args, **kwargs):
            acquired = threading.Event()
            def probe():
                with manager._lock:
                    acquired.set()
            worker = threading.Thread(target=probe, daemon=True)
            worker.start()
            assert acquired.wait(.5), 'metadata held registry lock while waiting for item lock'
            worker.join(timeout=1)
            return original.acquire(*args, **kwargs)
        def release(self):
            original.release()
    item.lock = Probe()
    assert manager.tasks()['returned_count'] == 65


def test_all_snapshot_lock_waits_share_one_two_second_deadline(tmp_path):
    import threading
    import time
    manager = manager_for(tmp_path)
    first, second = seed_session(manager, 1), seed_session(manager, 2)
    entered_a, entered_b = threading.Event(), threading.Event()
    first_release, second_release = threading.Event(), threading.Event()
    def hold(lock, entered, release):
        with lock:
            entered.set();release.wait(4)
    workers = [threading.Thread(target=hold, args=args, daemon=True) for args in
               [(first.lock, entered_a, first_release), (second.lock, entered_b, second_release)]]
    for worker in workers:
        worker.start()
    assert entered_a.wait(1) and entered_b.wait(1)
    timer = threading.Timer(1.1, first_release.set);timer.start()
    started = time.monotonic()
    try:
        assert_error(manager.tasks, 503, 'task_busy')
        assert time.monotonic() - started < 2.65
    finally:
        first_release.set();second_release.set();timer.cancel()
        for worker in workers:
            worker.join(timeout=2)
            assert not worker.is_alive()


def test_each_active_state_and_empty_observation_remains_distinct(tmp_path):
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    for state in ['queued', 'running', 'interrupting']:
        item.active_job.state = state
        active = next(row for row in manager.tasks()['tasks'] if row['origin'] == 'active')
        assert active['state'] == state
    item.turns[0]['text'] = ''
    result = manager.task_observation(item.session_id, item.turns[0]['job_id'])
    assert result['text'] == '' and result['text_truncated'] is False
    assert result['task']['state'] == 'completed' and result['text_is_excerpt'] is True


def test_observation_registry_lock_wait_is_bounded_and_reported_busy(tmp_path):
    import threading
    import time
    manager = manager_for(tmp_path)
    item = seed_session(manager)
    entered, release = threading.Event(), threading.Event()
    def hold():
        with manager._lock:
            entered.set();release.wait(4)
    worker = threading.Thread(target=hold, daemon=True)
    worker.start();assert entered.wait(1)
    started = time.monotonic()
    try:
        assert_error(lambda: manager.task_observation(item.session_id, item.turns[0]['job_id']), 503, 'task_busy')
        assert time.monotonic() - started < 2.65
    finally:
        release.set();worker.join(timeout=2)
        assert not worker.is_alive()
