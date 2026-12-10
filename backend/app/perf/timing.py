# featureos:page-performance@1.2.0
"""Server-side timing for every API request, sent back in response headers so the browser can split a page's API
calls into database time, the API's own work and the network.

* ``Server-Timing: app;dur=<ms>, db;dur=<ms>;desc="<commands>"``: the request's whole time in the API and the part of
  it spent waiting for PostgreSQL.
* ``X-Perf-DB``: the request's heaviest database commands as ``table.command~runs~total ms~max ms`` joined by ``|``.
  Only the table and the kind of command, never a statement's text or values.

Timing costs two ``perf_counter`` calls per statement; nothing is stored on the server here (the browser reports it
with the page open, see app/api/performance.py).
"""

from __future__ import annotations

import re
import time
from contextvars import ContextVar
from dataclasses import dataclass, field

from sqlalchemy import event

MAX_LABELS = 40
TOP_IN_HEADER = 6
_VERB = re.compile(r"^\s*(select|insert|update|delete|with)\b", re.IGNORECASE)
_TABLE = {
    "select": re.compile(r"\bfrom\s+\"?([a-z_][a-z0-9_]*)\"?", re.IGNORECASE),
    "with": re.compile(r"\bfrom\s+\"?([a-z_][a-z0-9_]*)\"?", re.IGNORECASE),
    "insert": re.compile(r"^\s*insert\s+into\s+\"?([a-z_][a-z0-9_]*)\"?", re.IGNORECASE),
    "update": re.compile(r"^\s*update\s+\"?([a-z_][a-z0-9_]*)\"?", re.IGNORECASE),
    "delete": re.compile(r"^\s*delete\s+from\s+\"?([a-z_][a-z0-9_]*)\"?", re.IGNORECASE),
}
_SKIP = re.compile(r"^\s*(select\s+set_config|set\s|select\s+1\b|select\s+pg_try_advisory|select\s+pg_advisory)", re.IGNORECASE)


@dataclass
class RequestTiming:
    db_ms: float = 0.0
    db_count: int = 0
    commands: dict[str, list[float]] = field(default_factory=dict)  # label -> [runs, total ms, max ms]


_current: ContextVar[RequestTiming | None] = ContextVar("candihub_perf_timing", default=None)


def label(statement: str) -> str | None:
    """``candidates.select`` for a statement, or None for the session's own housekeeping (tenant settings)."""
    if _SKIP.match(statement):
        return None
    m = _VERB.match(statement)
    if not m:
        return "other.command"
    verb = m.group(1).lower()
    t = _TABLE[verb].search(statement)
    table = t.group(1).lower() if t else "query"
    return f"{table}.{'select' if verb == 'with' else verb}"


def start() -> tuple[RequestTiming, object]:
    timing = RequestTiming()
    return timing, _current.set(timing)


def stop(token) -> None:
    _current.reset(token)


def headers(timing: RequestTiming, app_ms: float) -> dict[str, str]:
    out = {"Server-Timing": f'app;dur={app_ms:.1f}, db;dur={timing.db_ms:.1f};desc="{timing.db_count}"'}
    if timing.commands:
        top = sorted(timing.commands.items(), key=lambda kv: kv[1][1], reverse=True)[:TOP_IN_HEADER]
        out["X-Perf-DB"] = "|".join(f"{k}~{int(v[0])}~{v[1]:.1f}~{v[2]:.1f}" for k, v in top)
    return out


def _before(conn, cursor, statement, parameters, context, executemany):
    if _current.get() is not None:
        conn.info.setdefault("perf_t0", []).append(time.perf_counter())


def _after(conn, cursor, statement, parameters, context, executemany):
    timing = _current.get()
    if timing is None:
        return
    stack = conn.info.get("perf_t0")
    if not stack:
        return
    ms = (time.perf_counter() - stack.pop()) * 1000
    name = label(statement)
    if name is None:
        return
    timing.db_ms += ms
    timing.db_count += 1
    entry = timing.commands.get(name)
    if entry is None:
        if len(timing.commands) >= MAX_LABELS:
            return
        timing.commands[name] = [1, ms, ms]
    else:
        entry[0] += 1
        entry[1] += ms
        entry[2] = max(entry[2], ms)


def _error(context):
    stack = context.connection.info.get("perf_t0") if context.connection is not None else None
    if stack:
        stack.pop()


_installed = False


def install(engine) -> None:
    """Time every statement the application's engine runs during an API request (idempotent)."""
    global _installed
    if _installed:
        return
    event.listen(engine, "before_cursor_execute", _before)
    event.listen(engine, "after_cursor_execute", _after)
    event.listen(engine, "handle_error", _error)
    _installed = True
