"""Durable local SDK history is evidence, never recovered execution authority."""
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from pbatch.agent_session import TurnResult
from pbatch import file_lock
from pbatch.mobile_control import MobileSessionManager
from test_mobile_control_identity import HeldSession

SOURCE = 'src-' + 'a' * 24
TOKEN = 'synthetic-history-token'
STAMP = '2026-11-16T00:00:00Z'
LITERAL = '<img src=x onerror="window.historyExecuted=true">'
ROW_FIELDS = {'session_id', 'name', 'job_id', 'turn_id', 'state', 'recorded_state',
              'created_at', 'completed_at', 'recorded_at', 'writer_id', 'result_available'}
OBS_FIELDS = {'task', 'prompt_excerpt', 'prompt_is_excerpt', 'text', 'text_truncated',
              'text_is_excerpt', 'reason', 'observed_at', 'reply_byte_limit'}


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    for key, suffix in [('PBATCH_RUNTIME_HOME', 'runtime'), ('XDG_CONFIG_HOME', 'config'),
                        ('XDG_CACHE_HOME', 'cache'), ('XDG_DATA_HOME', 'data')]:
        monkeypatch.setenv(key, str(tmp_path / suffix))
    monkeypatch.delenv('PBATCH_DATA_DIR', raising=False)
    monkeypatch.setenv('PBATCH_MEMORY_TENANT', 'synthetic-tenant')
    monkeypatch.setenv('PBATCH_MEMORY_SENSITIVITY', 'internal')


def store_for(workspace, source=SOURCE, **kwargs):
    module = import_module('pbatch.local_task_history_store')
    return module.LocalTaskHistory(str(workspace), source, **kwargs)


def identity(number):
    return 'mb-' + format(number, '032x'), 'job-' + format(number, '032x')


def record(store, number=1, state='completed', text=None):
    sid, jid = identity(number)
    store.admit(sid, 'fixture ' + str(number), jid, 'fixture prompt ' + str(number), STAMP)
    if state != 'queued':
        store.finish(sid, jid, 'turn-' + str(number), state,
                     text if text is not None else 'EXACT-REPLY ' + str(number) + ' ' + LITERAL,
                     'recorded reason', STAMP)
    return sid, jid


def unavailable(call, code='history_unavailable', status=503):
    with pytest.raises(ValueError) as failure:
        call()
    assert failure.value.code == code and failure.value.status == status


def tree_bytes(path):
    return {str(file.relative_to(path)): (file.read_bytes(), file.stat().st_mode & 0o777)
            for file in path.rglob('*') if file.is_file() and not file.is_symlink()}


class ScriptedSession(HeldSession):
    def __init__(self, options, terminal='completed'):
        super().__init__(options)
        self.terminal = terminal

    def event(self, kind, index=None, **changes):
        changes['turn_id'] = getattr(self, 'turn_identity', f'turn_{self.count}')
        return super().event(kind, index, **changes)

    def prompt(self, prompt, timeout=None):
        self.count += 1
        turn_id = getattr(self, 'turn_identity', f'turn_{self.count}')
        self.state.update(active_run_id=f'run_{self.count}', active_turn_id=turn_id)
        self.listener(self.event('turn.started'))
        self.listener(self.event('message.completed', payload={'text': 'SDK ' + LITERAL}))
        kind = {'completed': 'turn.completed', 'failed': 'turn.failed', 'cancelled': 'turn.interrupted'}[self.terminal]
        terminal = self.event(kind)
        self.listener(terminal)
        self.state.update(active_run_id='', active_turn_id='')
        return TurnResult(self.options.session_id, f'run_{self.count}', turn_id,
                          self.terminal, 'SDK ' + LITERAL, terminal)


def manager_for(workspace, store, terminal='completed'):
    sessions = []
    def factory(options):
        value = ScriptedSession(options, terminal)
        sessions.append(value)
        return value
    manager = MobileSessionManager(str(workspace), memory_mode='off',
                                   session_factory=factory, history_store=store)
    return manager, sessions


def wait_job(manager, job, states):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        value = manager.job(job['job_id'])
        if value['state'] in states:
            return value
        time.sleep(.01)
    pytest.fail('synthetic history lifecycle did not converge')


def test_history_store_exists_without_creating_storage(tmp_path):
    store = store_for(tmp_path)
    assert not store.directory.exists()
    assert store.catalog()['tasks'] == []
    assert not store.directory.exists()


@pytest.mark.parametrize('state', ['completed', 'failed', 'cancelled', 'queued'])
def test_exact_durable_record_and_metadata_schema(tmp_path, state):
    store = store_for(tmp_path)
    sid, jid = record(store, state=state)
    value = store.catalog()
    assert set(value) == {'coverage', 'tasks', 'returned_count'}
    assert value['coverage'] == {'max_tasks': 512, 'records': 1,
        'complete_inventory': False, 'preexisting_history': 'not_backfilled'}
    assert value['returned_count'] == 1
    row = value['tasks'][0]
    assert set(row) == ROW_FIELDS and row['session_id'] == sid and row['job_id'] == jid
    assert row['recorded_state'] == state and row['state'] == ('unknown' if state == 'queued' else state)
    assert row['writer_id'] == store.writer_id and row['recorded_at']
    assert row['result_available'] is (state != 'queued')
    result = store.observation(sid, jid)
    assert set(result) == OBS_FIELDS and result['task'] == row
    assert result['prompt_is_excerpt'] is True and result['text_is_excerpt'] is True
    assert result['reply_byte_limit'] == 16384 and result['text_truncated'] is False
    assert result['text'] == ('' if state == 'queued' else 'EXACT-REPLY 1 ' + LITERAL)


def test_catalog_never_opens_snapshot_bodies(tmp_path, monkeypatch):
    store = store_for(tmp_path)
    record(store)
    original = os.open
    def guarded(path, *args, **kwargs):
        assert Path(path).name not in {'queued.json', 'terminal.json'}, 'catalog opened a snapshot body'
        return original(path, *args, **kwargs)
    monkeypatch.setattr(os, 'open', guarded)
    assert store.catalog()['returned_count'] == 1


def test_exact_identity_has_no_latest_or_foreign_session_fallback(tmp_path):
    store = store_for(tmp_path)
    first = record(store, 1)
    second = record(store, 2)
    for sid, jid in [(first[0], second[1]), (second[0], first[1]), identity(9)]:
        unavailable(lambda: store.observation(sid, jid), 'history_not_found', 404)


def test_redaction_utf8_clipping_and_private_storage(tmp_path):
    store = store_for(tmp_path, sanitizer=lambda text: text.replace(TOKEN, '[REDACTED]'))
    sid, jid = identity(1)
    store.admit(sid, 'name token=name-secret', jid, 'password=prompt-secret ' + TOKEN + '界' * 500, STAMP)
    store.finish(sid, jid, 'turn', 'completed', 'api_key=reply-secret ' + TOKEN + '界' * 9000,
                 'token=reason-secret ' + '界' * 500, STAMP)
    result = store.observation(sid, jid)
    assert result['text_truncated'] is True and len(result['text'].encode()) <= 16384
    assert len(result['prompt_excerpt'].encode()) <= 1024 and len(result['reason'].encode()) <= 1024
    stored = tree_bytes(store.directory)
    combined = b''.join(value[0] for value in stored.values())
    for secret in [TOKEN, 'prompt-secret', 'reply-secret', 'reason-secret', 'name-secret']:
        assert secret.encode() not in combined
    assert '\ufffd' not in json.dumps(result, ensure_ascii=False)
    assert all(mode & 0o077 == 0 for _raw, mode in stored.values())


@pytest.mark.parametrize('boundary', ['cwd', 'source', 'tenant', 'sensitivity', 'runtime'])
def test_boundary_is_exact_even_when_runtime_root_is_shared(tmp_path, monkeypatch, boundary):
    monkeypatch.setenv('PBATCH_DATA_DIR', str(tmp_path / 'shared'))
    (tmp_path / 'pi-batch.yaml').write_text('memory: {}\n')
    workspace = tmp_path / 'one'; workspace.mkdir()
    store = store_for(workspace); record(store)
    other = tmp_path / 'two'; other.mkdir()
    if boundary == 'tenant': monkeypatch.setenv('PBATCH_MEMORY_TENANT', 'other-tenant')
    if boundary == 'sensitivity': monkeypatch.setenv('PBATCH_MEMORY_SENSITIVITY', 'secret')
    if boundary == 'runtime': monkeypatch.setenv('PBATCH_DATA_DIR', str(tmp_path / 'other-runtime'))
    reader = store_for(other if boundary == 'cwd' else workspace,
                       'src-' + 'b' * 24 if boundary == 'source' else SOURCE)
    assert reader.catalog()['tasks'] == []
    assert not reader.directory.exists()
    if boundary in {'tenant', 'sensitivity', 'runtime'}:
        unavailable(store.catalog)


def test_concurrent_writers_preserve_both_jobs_and_never_reclassify_queued(tmp_path):
    first, second = store_for(tmp_path), store_for(tmp_path)
    record(first, 1, 'queued')
    record(second, 2, 'failed')
    rows = first.catalog()['tasks']
    assert {row['job_id'] for row in rows} == {identity(1)[1], identity(2)[1]}
    assert {row['writer_id'] for row in rows} == {first.writer_id, second.writer_id}
    queued = next(row for row in second.catalog()['tasks'] if row['job_id'] == identity(1)[1])
    assert queued['recorded_state'] == 'queued' and queued['state'] == 'unknown'
    unavailable(lambda: second.finish(*identity(1), 'foreign-turn', 'completed', 'FORGED', '', STAMP))
    assert first.observation(*identity(1))['text'] == ''


@pytest.mark.parametrize('target', ['metadata.json', 'terminal.json'])
@pytest.mark.parametrize('damage', ['json', 'unknown_field', 'oversize', 'utf8'])
def test_bad_records_are_errors_and_reads_preserve_evidence(tmp_path, target, damage):
    store = store_for(tmp_path); sid, jid = record(store)
    path = store.directory / jid / target
    if damage == 'json': path.write_bytes(b'{"torn":')
    if damage == 'unknown_field':
        value = json.loads(path.read_text()); value['unrecognized'] = True
        path.write_text(json.dumps(value))
    if damage == 'oversize': path.write_bytes(b' ' * (8193 if target == 'metadata.json' else 32769))
    if damage == 'utf8': path.write_bytes(b'\xffinvalid')
    before = tree_bytes(store.directory)
    unavailable(store.catalog if target == 'metadata.json' else lambda: store.observation(sid, jid))
    assert tree_bytes(store.directory) == before


@pytest.mark.parametrize('unsafe', ['root_symlink', 'job_symlink', 'metadata_symlink', 'body_symlink', 'unknown_entry'])
def test_unsafe_archive_entries_never_become_empty_success(tmp_path, unsafe):
    store = store_for(tmp_path); sid, jid = record(store)
    target = tmp_path / 'outside'; target.mkdir()
    if unsafe == 'root_symlink':
        original = store.directory.with_name('saved'); store.directory.rename(original)
        store.directory.symlink_to(original, target_is_directory=True)
    elif unsafe == 'job_symlink':
        job = store.directory / jid; job.rename(target / jid); job.symlink_to(target / jid, target_is_directory=True)
    elif unsafe in {'metadata_symlink', 'body_symlink'}:
        file = store.directory / jid / ('metadata.json' if unsafe == 'metadata_symlink' else 'terminal.json')
        destination = target / file.name; file.rename(destination); file.symlink_to(destination)
    else:
        (store.directory / 'unexpected').write_text('untrusted')
    call = (lambda: store.observation(sid, jid)) if unsafe == 'body_symlink' else store.catalog
    unavailable(call)


def test_fifo_metadata_is_rejected_within_one_read_deadline(tmp_path):
    store = store_for(tmp_path); _sid, jid = record(store)
    path = store.directory / jid / 'metadata.json'; path.unlink(); os.mkfifo(path)
    errors = []
    def read():
        try: store.catalog()
        except ValueError as error: errors.append(error)
    worker = threading.Thread(target=read, daemon=True)
    started = time.monotonic(); worker.start(); worker.join(timeout=2.8)
    blocked = worker.is_alive()
    if blocked:
        descriptor = os.open(path, os.O_WRONLY | os.O_NONBLOCK); os.close(descriptor)
        worker.join(timeout=1)
    assert blocked is False and time.monotonic() - started < 2.8
    assert len(errors) == 1 and errors[0].code == 'history_unavailable'


def test_real_512_admission_limit_never_evicts_or_creates_513th_record(tmp_path):
    store = store_for(tmp_path)
    for number in range(1, 513): record(store, number, 'queued')
    before = tree_bytes(store.directory)
    unavailable(lambda: record(store, 513, 'queued'))
    assert store.catalog()['returned_count'] == 512 and tree_bytes(store.directory) == before
    manager, sessions = manager_for(tmp_path, store)
    try:
        sid = manager.create()['session_id']
        with pytest.raises(RuntimeError): manager.start_turn(sid, 'capacity must reject before invocation')
        assert sessions[0].count == 0 and manager.tasks()['tasks'] == []
    finally:
        manager.close()
    store.finish(*identity(1), 'turn-reserved', 'completed', 'already admitted result', '', STAMP)
    assert store.observation(*identity(1))['text'] == 'already admitted result'
    assert store.catalog()['returned_count'] == 512


def test_multiline_code_reply_retains_exact_newlines_and_tabs(tmp_path):
    store = store_for(tmp_path)
    text = '```python\ndef example():\n\treturn "界"\n```\n\nlast line\n'
    sid, jid = record(store, text=text)
    assert store.observation(sid, jid)['text'] == text


@pytest.mark.parametrize('field', ['prompt', 'text', 'reason'])
def test_raw_input_budget_applies_before_secret_redaction(tmp_path, field):
    store = store_for(tmp_path); sid, jid = identity(1)
    oversized = 'password=' + 's' * 65537
    if field == 'prompt':
        unavailable(lambda: store.admit(sid, 'fixture', jid, oversized, STAMP))
        assert store.catalog()['tasks'] == []
    else:
        record(store, state='queued')
        args = {'text': 'small body', 'reason': 'small reason', field: oversized}
        unavailable(lambda: store.finish(sid, jid, 'turn', 'completed', args['text'], args['reason'], STAMP))
        assert store.catalog()['tasks'][0]['result_available'] is False


def test_startup_credential_in_turn_identity_is_not_rewritten_or_persisted(tmp_path):
    store = store_for(tmp_path, sanitizer=lambda text: text.replace(TOKEN, '[REDACTED]'))
    manager, sessions = manager_for(tmp_path, store)
    try:
        sid = manager.create()['session_id']; sessions[0].turn_identity = TOKEN
        job = manager.start_turn(sid, 'credential identity fixture')
        result = wait_job(manager, job, {'unknown'})
        assert result['result']['history_saved'] is False
        assert store.catalog()['tasks'][0]['result_available'] is False
        assert TOKEN.encode() not in b''.join(raw for raw, _mode in tree_bytes(store.directory).values())
        assert sessions[0].count == 1
    finally:
        manager.close()


@pytest.mark.parametrize('terminal', ['completed', 'failed', 'cancelled'])
def test_sdk_lifecycle_saves_observed_terminal_once(tmp_path, terminal):
    store = store_for(tmp_path); manager, sessions = manager_for(tmp_path, store, terminal)
    try:
        sid = manager.create()['session_id']; job = manager.start_turn(sid, 'explicit fixture')
        assert wait_job(manager, job, {terminal})['state'] == terminal
        row = store.catalog()['tasks'][0]
        assert row['recorded_state'] == terminal and row['result_available'] is True
        assert store.observation(sid, job['job_id'])['text'] == 'SDK ' + LITERAL
        assert sessions[0].count == 1
    finally:
        manager.close()


def test_archive_keeps_exact_old_sdk_result_after_sixty_four_turn_window(tmp_path):
    store = store_for(tmp_path); manager, sessions = manager_for(tmp_path, store)
    try:
        sid = manager.create()['session_id']; jobs = []
        for number in range(65):
            job = manager.start_turn(sid, 'explicit synthetic turn ' + str(number))
            wait_job(manager, job, {'completed'}); jobs.append(job['job_id'])
        assert sessions[0].count == 65 and manager.tasks()['returned_count'] == 64
        with pytest.raises(ValueError) as missing:
            manager.task_observation(sid, jobs[0])
        assert missing.value.code == 'task_not_found'
        assert store.catalog()['returned_count'] == 65
        assert store.observation(sid, jobs[0])['text'] == 'SDK ' + LITERAL
    finally:
        manager.close()


def test_admission_write_failure_never_starts_or_tracks_a_provider_job(tmp_path, monkeypatch):
    store = store_for(tmp_path); manager, sessions = manager_for(tmp_path, store)
    def fail(*_args): raise OSError('synthetic disk failure unsafe/path')
    monkeypatch.setattr(store, 'admit', fail)
    try:
        sid = manager.create()['session_id']
        with pytest.raises(RuntimeError): manager.start_turn(sid, 'must not invoke')
        assert sessions[0].count == 0 and manager.detail(sid)['active_job_id'] == ''
        assert manager.tasks()['tasks'] == []
    finally:
        manager.close()


def test_transient_archive_lock_rejection_keeps_explicit_future_admission_available(tmp_path):
    store = store_for(tmp_path); record(store, state='queued')
    manager, sessions = manager_for(tmp_path, store)
    descriptor = os.open(store.directory / 'archive.lock', os.O_RDWR)
    try:
        sid = manager.create()['session_id']
        file_lock.flock(descriptor, file_lock.LOCK_EX | file_lock.LOCK_NB)
        with pytest.raises(RuntimeError) as failure:
            manager.start_turn(sid, 'busy must not start provider')
        assert failure.value.pre_admission is True and sessions[0].count == 0
        assert manager.detail(sid)['active_job_id'] == ''
        file_lock.flock(descriptor, file_lock.LOCK_UN)
        job = manager.start_turn(sid, 'new explicit admission after lock release')
        assert wait_job(manager, job, {'completed'})['state'] == 'completed'
        assert sessions[0].count == 1
    finally:
        os.close(descriptor); manager.close()


def test_terminal_write_failure_is_unknown_and_latched_without_replay(tmp_path, monkeypatch):
    store = store_for(tmp_path); manager, sessions = manager_for(tmp_path, store)
    def fail(*_args): raise OSError('synthetic terminal disk failure unsafe/path')
    monkeypatch.setattr(store, 'finish', fail)
    try:
        sid = manager.create()['session_id']; job = manager.start_turn(sid, 'exactly one invocation')
        result = wait_job(manager, job, {'unknown'})
        assert result['result']['history_saved'] is False and result['result']['observed_state'] == 'completed'
        assert 'unsafe/path' not in json.dumps(result)
        with pytest.raises(RuntimeError): manager.start_turn(sid, 'must not replay')
        assert sessions[0].count == 1
        row = store.catalog()['tasks'][0]
        assert row['state'] == 'unknown' and row['result_available'] is False
    finally:
        manager.close()


def test_queued_admission_returns_before_blocked_finish_and_job_read_is_bounded(tmp_path, monkeypatch):
    store = store_for(tmp_path); manager, sessions = manager_for(tmp_path, store)
    entered, release, returned = threading.Event(), threading.Event(), threading.Event()
    original = store.finish; results, errors = [], []
    def held(*args):
        entered.set()
        assert release.wait(10), 'test must release its owned terminal write'
        return original(*args)
    def send():
        try: results.append(manager.start_turn(sid, 'one bounded admission'))
        except Exception as error: errors.append(error)
        finally: returned.set()
    monkeypatch.setattr(store, 'finish', held)
    sid = manager.create()['session_id']; worker = threading.Thread(target=send, daemon=True)
    try:
        worker.start(); assert entered.wait(1)
        assert returned.wait(2.8), 'durable queued admission waited for terminal publication'
        assert not errors and results[0]['state'] == 'queued'
        started = time.monotonic()
        with pytest.raises(RuntimeError): manager.job(results[0]['job_id'])
        assert time.monotonic() - started < 2.8
        assert store.catalog()['tasks'][0]['result_available'] is False
    finally:
        release.set(); worker.join(timeout=3); manager.close()
        assert not worker.is_alive()
    assert sessions[0].count == 1


def test_catalog_uses_one_two_second_deadline_across_metadata_reads(tmp_path, monkeypatch):
    store = store_for(tmp_path); record(store, 1); record(store, 2)
    reader = import_module('pbatch.local_task_history_io'); original = reader.read_json
    def delayed(path, maximum, until):
        if Path(path).name == 'metadata.json': time.sleep(1.05)
        return original(path, maximum, until)
    monkeypatch.setattr(reader, 'read_json', delayed)
    started = time.monotonic(); unavailable(store.catalog)
    assert 2 <= time.monotonic() - started < 2.8


def test_observation_rechecks_metadata_after_reading_body(tmp_path, monkeypatch):
    store = store_for(tmp_path); sid, jid = record(store)
    reader = import_module('pbatch.local_task_history_io'); original = reader.read_json
    metadata = store.directory / jid / 'metadata.json'
    def replaced(path, maximum, until):
        result = original(path, maximum, until)
        if Path(path).name == 'terminal.json':
            value = json.loads(metadata.read_text()); value['recorded_at'] = '2026-11-17T00:00:00Z'
            metadata.write_text(json.dumps(value))
        return result
    monkeypatch.setattr(reader, 'read_json', replaced)
    unavailable(lambda: store.observation(sid, jid))


CHILD = '''
import json,sys
from test_local_task_history import store_for,manager_for,wait_job,record
from pbatch.mobile_control import MobileSessionManager
workspace,mode=sys.argv[1:]
store=store_for(workspace)
if mode=='write':
 for state in ['completed','failed','cancelled']:
  manager,sessions=manager_for(workspace,store,state)
  sid=manager.create(state)['session_id'];job=manager.start_turn(sid,'restart '+state)
  wait_job(manager,job,{state});manager.close()
 record(store,99,'queued')
 print(json.dumps({'records':store.catalog()['returned_count']}))
else:
 def forbidden(_options):raise AssertionError('reader started provider')
 manager=MobileSessionManager(workspace,session_factory=forbidden)
 rows=store.catalog()['tasks']
 result={'rows':rows,'texts':[store.observation(r['session_id'],r['job_id'])['text'] for r in rows],
         'managed':manager.owned_list(),'capacity':manager.capacity_view()['active_sessions']}
 manager.close();print(json.dumps(result))
'''


def child_history(workspace, mode):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(root), str(root / 'tests')]))
    process = subprocess.run([sys.executable, '-c', CHILD, str(workspace), mode],
        env=env, capture_output=True, text=True, timeout=15)
    assert process.returncode == 0, process.stdout + process.stderr
    return json.loads(process.stdout)


def test_fresh_process_restart_reads_all_terminal_states_and_pending_without_restoring_control(tmp_path):
    assert child_history(tmp_path, 'write') == {'records': 4}
    result = child_history(tmp_path, 'read')
    assert {row['state'] for row in result['rows']} == {'completed', 'failed', 'cancelled', 'unknown'}
    assert result['managed'] == [] and result['capacity'] == 0
    assert sum(text == 'SDK ' + LITERAL for text in result['texts']) == 3
    assert result['texts'].count('') == 1
