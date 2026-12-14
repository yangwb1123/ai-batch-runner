"""History is a query over recorded terminal facts, never a control grant."""
import pytest

from pbatch.hub_errors import HubAccessError
from test_hub_task_sessions import page, session, task_store, turn


@pytest.mark.parametrize('terminal', ['completed', 'failed', 'cancelled', 'interrupted', 'lost'])
def test_history_lists_all_recorded_terminal_outcomes(task_store, terminal):
    row = session(task_store, 'history-' + terminal)
    turn(task_store, row, terminal, 'recorded')
    commands_before = task_store.commands('team', 'alpha', 1)
    result = page(task_store, {'state': 'history'})[1]
    assert [item['session_id'] for item in result['data']] == [row['session_id']]
    assert result['data'][0]['latest_turn']['state'] == terminal
    assert task_store.commands('team', 'alpha', 1) == commands_before


@pytest.mark.parametrize('status', ['idle', 'active', 'uncertain', 'close_failed', 'close_lost'])
def test_history_does_not_invent_a_terminal_outcome(task_store, status):
    session(task_store, 'no-history', status=status)
    assert page(task_store, {'state': 'history'})[1]['data'] == []


def test_history_includes_closed_session_but_active_work_wins(task_store):
    closed = session(task_store, 'closed', status='closed')
    assert page(task_store, {'state': 'history'})[1]['data'][0]['session_id'] == closed['session_id']
    current = session(task_store, 'current')
    turn(task_store, current, 'failed', 'older', 2000)
    turn(task_store, current, 'running', 'newer', 1000)
    assert [item['session_id'] for item in page(task_store, {'state': 'history'})[1]['data']] == [closed['session_id']]


def test_history_cursor_is_bound_to_filter_and_instance(task_store):
    for index in range(4):
        row = session(task_store, 'history-' + str(index))
        turn(task_store, row, 'failed', str(index))
    first = page(task_store, {'state': 'history', 'limit': '1'})[1]
    assert first['next_cursor']
    rest = page(task_store, {'state': 'history', 'after': first['next_cursor']})[1]
    assert len(rest['data']) == 3
    for changes in [{'state': 'all'}, {'state': 'completed'}, {'state': 'history', 'instance_id': 'alpha'}]:
        with pytest.raises(ValueError, match='cursor'):
            page(task_store, {'after': first['next_cursor'], **changes})


def test_history_keeps_instance_authorization_and_private_content_out_of_projection(task_store):
    allowed = session(task_store, 'history-allowed')
    denied = session(task_store, 'history-denied', instance='beta')
    turn(task_store, allowed, 'failed', 'allowed')
    turn(task_store, denied, 'completed', 'denied')
    result = page(task_store, {'state': 'history'})[1]
    assert [row['session_id'] for row in result['data']] == [allowed['session_id']]
    assert 'private-prompt' not in str(result) and 'private-actor' not in str(result)
    with pytest.raises(HubAccessError):
        page(task_store, {'state': 'history', 'instance_id': 'beta'})
