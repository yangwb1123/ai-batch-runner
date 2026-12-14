"""Pure bounded candidate selection and evidence-window freshness for task browsing."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import json
import re

from .task_browse_lifecycle import GROUPS, classify, counts

MAX_OFFSET = 64 * 5 * 512
MAX_RESPONSE_BYTES = 5 * 1024 * 1024


class TaskQueryError(ValueError):
    def __init__(self, message, status=400, code="invalid_query"):
        super().__init__(message)
        self.status, self.code = status, code


def checked_text(value, maximum, *, fold=False):
    if not isinstance(value, str):
        raise TaskQueryError("task query text must be a string")
    try:
        valid = len(value.encode("utf-8")) <= maximum
        normalized = value.casefold() if fold else value
        valid = valid and len(normalized.encode("utf-8")) <= maximum
    except UnicodeError:
        valid, normalized = False, ""
    if not valid or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value):
        raise TaskQueryError("task query text is invalid or exceeds its UTF-8 budget")
    return normalized


@dataclass(frozen=True)
class TaskQuery:
    source: str = ""
    search: str = ""
    status: str = ""
    order: str = "newest"
    limit: int = 50
    offset: int = 0
    revision: str = ""
    lifecycle: str = "all"
    request_search: str = field(init=False)
    request_status: str = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "source", checked_text(self.source, 512))
        object.__setattr__(self, "request_search", self.search)
        object.__setattr__(self, "request_status", self.status)
        object.__setattr__(self, "search", checked_text(self.search, 256, fold=True))
        object.__setattr__(self, "status", checked_text(self.status, 80, fold=True))
        if not isinstance(self.lifecycle, str) or self.lifecycle not in GROUPS:
            raise TaskQueryError("task lifecycle must be all, current, history or unknown")
        if not isinstance(self.order, str) or self.order not in {"newest", "oldest"}:
            raise TaskQueryError("task order must be newest or oldest")
        if type(self.limit) is not int or not 1 <= self.limit <= 200:
            raise TaskQueryError("task page limit must be between 1 and 200")
        if type(self.offset) is not int or not 0 <= self.offset <= MAX_OFFSET:
            raise TaskQueryError("task offset exceeds the admitted candidate window")
        if (not isinstance(self.revision, str) or self.revision and
                not re.fullmatch(r"tw-[a-f0-9]{64}", self.revision)):
            raise TaskQueryError("invalid task window revision")
        if self.offset and not self.revision:
            raise TaskQueryError("later task pages require the original window revision")


def _revision(candidates, sources, diagnostics, query):
    digest = hashlib.sha256()
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    parts = (sources, diagnostics, {"source": query.source, "search": query.search,
                                   "status": query.status, "order": query.order,
                                   "lifecycle": query.lifecycle}, candidates)
    try:
        for part in parts:
            for chunk in encoder.iterencode(part):
                digest.update(chunk.encode("utf-8"))
            digest.update(b"\0")
    except (ValueError, UnicodeError, RecursionError):
        raise TaskQueryError("task evidence window cannot be fingerprinted", 503, "window_unavailable") from None
    return "tw-" + digest.hexdigest()


def _searchable(candidate):
    _, key, source, rows, _ = candidate
    last = rows[-1]
    fields = [source["name"], source["source_id"], "tc-" + key,
              last["title"], last["run_id"], last["local_task_id"]]
    fields.extend(row[field] for row in rows for field in ("model", "provider", "agent"))
    return "\0".join(fields).casefold()


def _statuses(candidates):
    counts, omitted = Counter(), False
    for _, _, _, rows, _ in candidates:
        try:
            status = checked_text(rows[-1]["status"], 80, fold=True)
        except TaskQueryError:
            omitted = True
            continue
        counts[status] += 1
    return ([{"value": value, "count": count} for value, count in sorted(counts.items())[:64]],
            omitted or len(counts) > 64)


def select(candidates, sources, diagnostics, query):
    revision = _revision(candidates, sources, diagnostics, query)
    if query.revision and query.revision != revision:
        raise TaskQueryError("task window changed; reload the first page", 409, "window_changed")
    matched = [row for row in candidates if _matches(row, query)]
    if query.order == "oldest":
        matched.reverse()
    if query.offset and query.offset >= len(matched):
        raise TaskQueryError("task offset is outside the matched window")
    page = matched[query.offset:query.offset + query.limit]
    statuses, truncated = _statuses(candidates)
    has_next, has_previous = query.offset + len(page) < len(matched), query.offset > 0
    return page, {"search": query.search, "status": query.status, "order": query.order,
        "lifecycle": query.lifecycle, "lifecycle_counts": counts(candidates),
        "request_search": query.request_search, "request_status": query.request_status,
        "offset": query.offset, "limit": query.limit, "matched_count": len(matched),
        "returned_count": len(page), "has_next": has_next, "has_previous": has_previous,
        "next_offset": query.offset + query.limit if has_next else None,
        "previous_offset": max(0, query.offset - query.limit) if has_previous else None,
        "window_revision": revision, "statuses": statuses, "statuses_truncated": truncated,
        "window_only": True}


def _matches(row, query):
    return (query.lifecycle == 'all' or classify(row[3][-1]['status']) == query.lifecycle) and (
        not query.status or rows_status(row) == query.status) and (
        not query.search or query.search in _searchable(row))


def rows_status(candidate):
    return candidate[3][-1]["status"].casefold()


def attach_lineage(tasks, candidates):
    """Resolve admitted parent identities without projecting other tasks; child refs stay capped at 200."""
    parents = {(source["source_id"], rows[-1]["run_id"])
               for _, _, source, rows, _ in candidates if rows[-1]["kind"] == "pipeline"}
    children = {(task["source_id"], task["run_id"]): [] for task in tasks if task["kind"] == "pipeline"}
    for _, key, _source, rows, _ in candidates:
        last = rows[-1]
        parent = (last.get("parent_source_id"), last.get("parent_run_id"))
        if parent in children and len(children[parent]) < 200:
            children[parent].append("tc-" + key)
    for task in tasks:
        lineage = task["lineage"]
        parent = (lineage["parent_source_id"], lineage["parent_run_id"])
        if lineage["parent_run_id"]:
            lineage["resolution"] = "observed_in_window" if parent in parents else "unavailable_in_window"
        if task["kind"] == "pipeline":
            lineage["children"] = children[(task["source_id"], task["run_id"])]


def bounded(value):
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError):
        raise TaskQueryError("task response contains unavailable evidence", 503, "window_unavailable") from None
    if len(encoded) > MAX_RESPONSE_BYTES:
        raise TaskQueryError("task browser response exceeds its byte budget", 413, "response_budget")
    return value
