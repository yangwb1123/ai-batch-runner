"""Read-only, instance-scoped history for accepted Hub turns."""

import re
import sqlite3
from urllib.parse import unquote, unquote_to_bytes

from .hub_errors import HubAccessError
from .hub_store_helpers import bounded_text, identifier
from .hub_turn_history import _decode, _digest, _encode, _stamp
from .hub_turn_query import ReadBudget, TURN_STATES, _PROGRESS_STEPS

ROUTE = "/dispatch-history"
_SCOPE = "hub-dispatch-history-v1"
_STATES = {
    "all": TURN_STATES,
    "active": ("queued", "running", "cancel_requested"),
    "attention": ("failed", "lost", "interrupted", "cancelled"),
    "completed": ("completed",),
}
_SELECT = """
SELECT CASE WHEN length(t.turn_id)<=256 THEN t.turn_id END AS turn_id,
       CASE WHEN length(t.session_id)<=256 THEN t.session_id END AS session_id,
       CASE WHEN length(t.instance_id)<=256 THEN t.instance_id END AS instance_id,
       CASE WHEN length(t.status)<=32 THEN t.status END AS status,
       t.created_at,t.updated_at,
       CASE WHEN length(s.project_id)<=256 THEN s.project_id END AS project_id,
       CASE WHEN length(s.name)<=256 THEN s.name END AS name
FROM hub_turns t JOIN hub_sessions s
  ON s.tenant=t.tenant AND s.session_id=t.session_id AND s.instance_id=t.instance_id
WHERE """


def is_path(path):
    from .hub_service import PREFIX
    if unquote(path) != PREFIX + ROUTE:
        return False
    unquote_to_bytes(path).decode("utf-8")
    return True


def validate_read_headers(headers):
    lengths = headers.get_all("Content-Length", [])
    if (len(lengths) > 1 or any(value != "0" for value in lengths)
            or any(headers.get_all(name, []) for name in ("Transfer-Encoding", "Idempotency-Key", "If-Match"))):
        raise ValueError("dispatch history GET does not accept a body or mutation headers")


def validate_transport(handler, path, method):
    if not is_path(path):
        return
    if method != "GET":
        handler.close_connection = True
        raise HubAccessError("method_not_allowed", "dispatch history is read-only", 405)
    validate_read_headers(handler.headers)


def _options(query):
    if not isinstance(query, dict) or set(query) - {"limit", "before", "instance_id", "state"}:
        raise ValueError("unsupported dispatch history query")
    limit, state = query.get("limit", "20"), query.get("state", "all")
    if not isinstance(limit, str) or not re.fullmatch(r"[0-9]{1,2}", limit) or not 1 <= int(limit) <= 20:
        raise ValueError("dispatch history limit must be between 1 and 20")
    if not isinstance(state, str) or state not in _STATES:
        raise ValueError("invalid dispatch history state")
    instance = query.get("instance_id", "")
    if instance != "":
        instance = identifier(instance, "instance_id")
    return int(limit), state, instance


def _binding(principal, instance, state):
    identity = [principal.tenant_id, principal.subject, principal.client_id,
                sorted(principal.instances), sorted(principal.scopes)]
    return _digest([_SCOPE, identity]), _digest([_SCOPE, instance, state])


def _query(tenant, instances, state, cursor, limit):
    predicates, values = ["t.tenant=?"], [tenant]
    if instances is not None:
        if len(instances) == 1:
            predicates.append("t.instance_id=?")
        else:
            predicates.append("t.instance_id IN (" + ",".join("?" for _ in instances) + ")")
        values.extend(instances)
    if cursor:
        predicates.append("(t.created_at,t.turn_id) < (?,?)")
        values.extend(cursor)
    if state != "all":
        states = _STATES[state]
        predicates.append("t.status IN (" + ",".join("?" for _ in states) + ")")
        values.extend(states)
    sql = _SELECT + " AND ".join(predicates) + " ORDER BY t.created_at DESC,t.turn_id DESC LIMIT ?"
    return sql, [*values, limit + 1]


def _record(row, principal, instance, state):
    recorded_instance = identifier(row["instance_id"], "instance")
    if not principal.allows(recorded_instance) or (instance and recorded_instance != instance):
        raise HubAccessError("forbidden", "dispatch history instance binding mismatch")
    if row["status"] not in _STATES[state]:
        raise ValueError("invalid recorded dispatch state")
    created, updated = _stamp(row["created_at"]), _stamp(row["updated_at"])
    if updated < created:
        raise ValueError("invalid recorded dispatch time order")
    return {"instance_id": recorded_instance, "session_id": identifier(row["session_id"], "session"),
            "turn_id": identifier(row["turn_id"], "turn"), "project_id": bounded_text(row["project_id"], "project", 256),
            "name": bounded_text(row["name"], "name", 256), "state": row["status"],
            "created_at": created, "updated_at": updated}


def _read(store, principal, instance, state, cursor, limit):
    instances = (instance,) if instance else principal.instance_filter
    if instances == ():
        return []
    budget = ReadBudget()
    conn = store._connect()
    try:
        budget.check()
        conn.execute("PRAGMA busy_timeout=100")
        conn.execute("PRAGMA query_only=ON")
        conn.set_progress_handler(budget.progress, _PROGRESS_STEPS)
        sql, values = _query(principal.tenant_id, instances, state, cursor, limit)
        rows = conn.execute(sql, values).fetchmany(limit + 1)
        budget.check()
        result = [_record(row, principal, instance, state) for row in rows]
        budget.check()
        return result
    except sqlite3.OperationalError:
        budget.check()
        raise
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()


def dispatch(service, method, query, body, principal, key=""):
    if method != "GET":
        raise HubAccessError("method_not_allowed", "dispatch history is read-only", 405)
    if not isinstance(body, dict) or body or key:
        raise ValueError("dispatch history does not accept a body or idempotency key")
    principal.require("agent.instances:read")
    principal.require("agent.sessions:read")
    limit, state, instance = _options(query)
    if instance:
        principal.require("agent.sessions:read", instance)
    binding = _binding(principal, instance, state)
    cursor = _decode(query.get("before", ""), binding)
    rows = _read(service.store, principal, instance, state, cursor, limit)
    selected = rows[:limit]
    next_cursor = ""
    if len(rows) > limit:
        last = selected[-1]
        next_cursor = _encode(binding, last["created_at"], last["turn_id"])
    return 200, {"data": selected, "next_cursor": next_cursor}
