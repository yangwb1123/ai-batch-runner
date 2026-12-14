"""Recorded status groups for browsing; no process-liveness or completion verdict."""
from collections import Counter

GROUPS = frozenset({'all', 'current', 'history', 'unknown'})
_CURRENT = frozenset({'selected', 'queued', 'pending', 'starting', 'running', 'retrying',
    'interrupting', 'reserved', 'staging', 'verifying', 'paused', 'blocked', 'execution_completed',
    'merge_blocked', 'budget_blocked', 'provider_breaker_paused', 'recovery_blocked'})
_HISTORY = frozenset({'succeeded', 'failed', 'rejected', 'cancelled', 'canceled',
    'interrupted', 'timeout', 'timed_out', 'completed', 'closed',
    'passed', 'pipeline_failed', 'gate_rejected', 'validation_failed', 'merged'})


def classify(status: str) -> str:
    value = status.casefold()
    if value in _CURRENT:
        return 'current'
    return 'history' if value in _HISTORY else 'unknown'


def counts(candidates: list) -> dict:
    observed = Counter(classify(row[3][-1]['status']) for row in candidates)
    return {'all': len(candidates), **{group: observed[group]
        for group in ('current', 'history', 'unknown')}}
