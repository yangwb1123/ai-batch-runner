"""Current/history grouping is a browse classification, never liveness or acceptance."""
import json
import urllib.error

import pytest

from pbatch import task_center
from pbatch.task_center_query import TaskQuery, TaskQueryError
from test_task_center import agent_row, ledger, source
from test_task_center_http import request, server


def _records(source):
    states = ['queued', 'running', 'retrying', 'succeeded', 'failed', 'cancelled',
              'interrupted', 'unknown', 'novel-provider-state']
    ledger(source, [agent_row(run_id=f'run-{i}', task_id=f'task-{i}',
        status=state, task_brief='same searchable title', ts=1000 + i)
        for i, state in enumerate(states)])
    return states


def test_record_state_groups_filter_before_pagination_and_keep_unknown_separate(source):
    states = _records(source)
    expected = {'all': len(states), 'current': 3, 'history': 4, 'unknown': 2}
    for scope in expected:
        result = task_center.browse(TaskQuery(lifecycle=scope, limit=1))
        assert result['browse']['lifecycle'] == scope
        assert result['browse']['lifecycle_counts'] == expected
        assert result['browse']['matched_count'] == expected[scope]
        assert len(result['tasks']) == 1
        assert result['tasks'][0]['capabilities']['control'] is False
    assert {row['status'] for row in task_center.browse(TaskQuery(lifecycle='history'))['tasks']} == {
        'succeeded', 'failed', 'cancelled', 'interrupted'}


def test_group_counts_are_full_selected_source_window_not_filtered_page(source):
    _records(source)
    result = task_center.browse(TaskQuery(lifecycle='history', status='failed', search='searchable', limit=1))
    assert result['browse']['matched_count'] == 1
    assert result['browse']['lifecycle_counts'] == {'all': 9, 'current': 3, 'history': 4, 'unknown': 2}
    assert result['tasks'][0]['status'] == 'failed'


def test_switching_lifecycle_invalidates_old_page_revision(source):
    _records(source)
    first = task_center.browse(TaskQuery(limit=1))
    with pytest.raises(TaskQueryError) as error:
        task_center.browse(TaskQuery(lifecycle='history', limit=1, offset=1,
                                    revision=first['browse']['window_revision']))
    assert error.value.status == 409 and error.value.code == 'window_changed'


@pytest.mark.parametrize('value', ['', 'CURRENT', 'finished', None, True, [], 1])
def test_unknown_lifecycle_filter_fails_before_any_evidence_read(value, monkeypatch):
    monkeypatch.setattr(task_center, 'discover_sources', lambda **_: pytest.fail('unexpected read'))
    with pytest.raises(TaskQueryError):
        TaskQuery(lifecycle=value)


@pytest.mark.parametrize('query', ['lifecycle=', 'lifecycle=CURRENT', 'lifecycle=history&lifecycle=all'])
def test_http_rejects_invalid_lifecycle_queries(server, query):
    with pytest.raises(urllib.error.HTTPError) as error:
        request(server, '/api/task-browser?' + query)
    assert error.value.code == 400


def test_http_supports_history_without_rewriting_record_status(server):
    with request(server, '/api/task-browser?lifecycle=history') as response:
        result = json.loads(response.read())
    assert result['browse']['lifecycle'] == 'history'
    assert result['browse']['lifecycle_counts'] == {'all': 1, 'current': 0, 'history': 1, 'unknown': 0}
    assert result['tasks'][0]['status'] == 'succeeded'


@pytest.mark.parametrize('state,expected', [
    ('SELECTED', 'current'), ('QUEUED', 'current'), ('RUNNING', 'current'),
    ('EXECUTION_COMPLETED', 'current'), ('PASSED', 'history'), ('MERGED', 'history'),
    ('PIPELINE_FAILED', 'history'), ('GATE_REJECTED', 'history'), ('VALIDATION_FAILED', 'history'),
    ('MERGE_BLOCKED', 'current'), ('BUDGET_BLOCKED', 'current'),
    ('PROVIDER_BREAKER_PAUSED', 'current'), ('RECOVERY_BLOCKED', 'current'),
    ('unknown', 'unknown'), ('lost', 'unknown'), ('success someday', 'unknown')])
def test_campaign_record_groups_are_explicit_and_do_not_guess_prose(state, expected):
    from pbatch.task_browse_lifecycle import classify
    assert classify(state) == expected
