"""Read one operator-selected task ledger behind independent browser access."""
from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
from pathlib import Path

from .hub_errors import HubAccessError
from .hub_store_helpers import identifier
from .task_browse_lifecycle import classify
from .task_center_io import checked_path, display
from .task_sources import source

ROUTE = "/web/api/local-tasks"
HEADER = "X-ABR-Local-Access"
MAX_TASKS = 200


class LocalTasks:
    def __init__(self, config):
        if not isinstance(config, dict) or set(config) != {"project", "data_dir", "instance_id", "access_sha256"}:
            raise ValueError("web.local_tasks requires project, data_dir, instance_id and access_sha256")
        project = identifier(config["project"], "local task project", 128)
        self.instance_id = identifier(config["instance_id"], "local task instance")
        self._access_sha256 = config["access_sha256"]
        if "*" in self.instance_id or not isinstance(self._access_sha256, str) or not re.fullmatch(
                r"[a-f0-9]{64}", self._access_sha256):
            raise ValueError("local tasks require an exact instance and a SHA-256 access digest")
        raw_path = identifier(config["data_dir"], "local task data directory", 4096)
        path = checked_path(raw_path)
        if not Path(raw_path).is_absolute() or str(path) != raw_path or not path.is_dir():
            raise ValueError("local task data directory must be an existing canonical directory")
        self._source = source(project, str(path))
        self._reader = threading.Lock()

    def authorize(self, principal, keys):
        principal.require("agent.sessions:read", self.instance_id)
        if len(keys) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", keys[0]):
            raise _access_required()
        digest = hashlib.sha256(keys[0].encode("ascii")).hexdigest()
        if not hmac.compare_digest(digest, self._access_sha256):
            raise _access_required()

    def window(self):
        if not self._reader.acquire(blocking=False):
            raise HubAccessError("local_tasks_busy", "local task source is busy", 429)
        try:
            return _window(self._source)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            raise _unavailable() from None
        finally:
            self._reader.release()


def _project(candidate):
    _, key, _, records, _ = candidate
    last = records[-1]
    status = display(last["status"], 80)
    stamp = last["ts"]
    return {"task_id": "tc-" + key, "title": display(last["title"]), "kind": last["kind"],
            "status": status, "group": classify(status),
            "updated_at": stamp if stamp is not None and 0 < stamp < 1e11 else None,
            "stage": display(last["stage"], 160), "agent": display(last["agent"], 160)}


def _select(candidates):
    # Preserve a current/unknown record even if many new terminal records fill the window.
    heads = {}
    for index, candidate in enumerate(candidates):
        heads.setdefault(classify(candidate[3][-1]["status"]), index)
    selected = set(heads.values())
    for index in range(len(candidates)):
        if len(selected) == MAX_TASKS:
            break
        selected.add(index)
    return [_project(candidates[index]) for index in sorted(selected)]


def _window(selected):
    from .task_center import source_candidates
    until = time.monotonic() + 2
    root = checked_path(selected["data_dir"])
    if not root.is_dir():
        raise _unavailable()
    view = {"sources": [], "diagnostics": []}
    candidates = source_candidates(selected, view)
    coverage = view["sources"][0]["coverage"]
    if any(item["error"] for item in coverage):
        raise _unavailable()
    candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
    tasks = _select(candidates)
    if time.monotonic() >= until:
        raise _unavailable()
    partial = len(candidates) > MAX_TASKS or any(
        item["truncated"] or item["malformed"] or item["incomplete"] for item in coverage)
    return {"schema": "abr.hub-local-tasks.v1", "project": selected["name"],
            "observed_count": len(candidates), "partial": bool(partial), "tasks": tasks}


def _unavailable():
    return HubAccessError("local_tasks_unavailable", "local task source is unavailable", 503)


def _access_required():
    return HubAccessError("local_tasks_access_required", "local task access key required", 403)


def handle(handler, web, method, query, key):
    if method != "GET":
        raise HubAccessError("method_not_allowed", "local task records require GET", 405)
    if query:
        raise ValueError("local task records accept no query parameters")
    if web.local_tasks is None:
        raise HubAccessError("local_tasks_disabled", "local tasks are not configured", 404)
    principal = web.principal(key)
    web.local_tasks.authorize(principal, handler.headers.get_all(HEADER, []))
    identity = handler.server.service.identity
    if identity is not None:
        identity.check(principal)
    view = web.local_tasks.window()
    if web.principal(key) != principal:
        raise HubAccessError("web_context_changed", "local task access changed", 403)
    handler._write(200, {"data": view})
