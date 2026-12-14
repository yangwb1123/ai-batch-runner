"""Pure regular-file history reads with one traversal deadline; no repair."""
from __future__ import annotations

import os
import stat
import time
import math
from pathlib import Path

from .hub_oauth_config import strict_json
from .task_center_io import checked_path, _open_regular
from .local_task_history_schema import (HistoryError, JOB, MAX_TASKS,
    MAX_METADATA_BYTES, MAX_SNAPSHOT_BYTES, digest, validate_metadata, validate_snapshot)

READ_SECONDS = 2
FILES = {"metadata.json", "queued.json", "terminal.json"}


def deadline(value=None):
    started = time.monotonic()
    if value is None:
        return started + READ_SECONDS
    if (type(value) not in {int, float} or type(value) is float and not math.isfinite(value)
            or value <= started):
        raise HistoryError()
    return min(value, started + READ_SECONDS)


def remaining(until):
    value = until - time.monotonic()
    if value <= 0:
        raise HistoryError()
    return value


def entries(directory, until, *, root=False):
    remaining(until)
    checked_path(directory)
    if not directory.exists():
        return []
    if not directory.is_dir():
        raise HistoryError()
    result = []
    with os.scandir(directory) as iterator:
        for item in iterator:
            remaining(until)
            if len(result) >= (MAX_TASKS + 1 if root else 3):
                raise HistoryError()
            if item.is_symlink():
                raise HistoryError()
            if root and item.name == "archive.lock":
                valid = item.is_file(follow_symlinks=False)
            elif root:
                valid = bool(JOB.fullmatch(item.name)) and item.is_dir(follow_symlinks=False)
            else:
                valid = item.name in FILES and item.is_file(follow_symlinks=False)
            if not valid:
                raise HistoryError()
            result.append(item.name)
    return result


def read_json(path, maximum, until):
    remaining(until)
    with _open_regular(path) as handle:
        before = os.fstat(handle.fileno())
        raw = handle.read(maximum + 1)
        after = os.fstat(handle.fileno())
        current = os.stat(path, follow_symlinks=False)
    remaining(until)
    if (len(raw) > maximum or not stat.S_ISREG(current.st_mode)
            or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
            or (after.st_dev, after.st_ino) != (current.st_dev, current.st_ino)):
        raise HistoryError()
    return strict_json(raw), digest(raw)


def metadata(store, job_id, until):
    directory = store.directory / job_id
    names = entries(directory, until)
    if "metadata.json" not in names or "queued.json" not in names:
        raise HistoryError()
    value, checksum = read_json(directory / "metadata.json", MAX_METADATA_BYTES, until)
    validate_metadata(value, store.boundary_id, job_id)
    if value["snapshot"] not in names:
        raise HistoryError()
    return value, checksum


def catalog(store, until):
    names = entries(store.directory, until, root=True)
    jobs = [name for name in names if name != "archive.lock"]
    if len(jobs) > MAX_TASKS:
        raise HistoryError()
    values = [metadata(store, name, until)[0] for name in jobs]
    remaining(until)
    return sorted(values, key=lambda r: (r["created_at"], r["session_id"], r["job_id"]), reverse=True)


def observation(store, session_id, job_id, until):
    names = entries(store.directory, until, root=True)
    if job_id not in names:
        raise HistoryError("task history record not found", 404, "history_not_found")
    value, original = metadata(store, job_id, until)
    if value["session_id"] != session_id:
        raise HistoryError("task history record not found", 404, "history_not_found")
    body, checksum = read_json(store.directory / job_id / value["snapshot"], MAX_SNAPSHOT_BYTES, until)
    if checksum != value["snapshot_sha256"]:
        raise HistoryError()
    validate_snapshot(body, value, store.boundary_id)
    if metadata(store, job_id, until)[1] != original:
        raise HistoryError()
    remaining(until)
    return value, body
