"""Read-only joins of admitted sources, workspace ledgers and process metadata."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from .instance_view import instance_rows, projects_root
from .task_center_activity import MAX_PROCESSES, activity_snapshot
from .task_sources import MAX_SOURCES, discover_sources
from .user_dirs import project_runtime_dir


def _source_ids(process: dict, sources: list[dict]) -> list[str]:
    declared = process.get('workspace', '')
    if not isinstance(declared, str) or not declared or not Path(declared).is_absolute():
        return []
    try:
        workspace = str(Path(declared).resolve())
        default = str(project_runtime_dir(workspace))
    except (OSError, ValueError, RuntimeError):
        return []
    return [source['source_id'] for source in sources
            if source['workspace'] == workspace or source['data_dir'] == default]


def _workspace(source: dict, observed: dict, root: Path) -> dict:
    runtime = Path(source['data_dir'])
    observation = observed.get(runtime.name) if runtime.parent == root else None
    return {key: source[key] for key in ('source_id', 'name', 'workspace', 'data_dir')} | {
        'observation': observation}


def snapshot(*, preferred_source: dict | None = None) -> dict:
    """Metadata associations are not authenticated ownership or control grants."""
    sources, notes = discover_sources(preferred_source=preferred_source)
    ledgers, activity = instance_rows(), activity_snapshot()
    if len(sources) > MAX_SOURCES or len(activity['processes']) > MAX_PROCESSES:
        raise ValueError('instance observation window exceeds its budget')
    observed = {row['workspace']: row for row in ledgers['workspaces']}
    processes = [{**row, 'source_ids': _source_ids(row, sources), 'controllable': False,
                  'source_match_basis': 'declared_workspace_metadata_not_authenticated_ownership'}
                 for row in activity['processes']]
    diagnostics = [*notes, *activity['diagnostics']]
    if ledgers['unavailable'] is not None:
        diagnostics.append('workspace ledger observation is unavailable; missing facts are not zero')
    return {'schema_version': 1, 'window_only': True,
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'workspaces': [_workspace(source, observed, projects_root()) for source in sources],
        'processes': processes, 'coverage': {'registry': activity['coverage'],
                                            'workspaces': ledgers['coverage']},
        'diagnostics': diagnostics, 'complete_inventory': False, 'grants_execution': False}
