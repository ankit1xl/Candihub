# featureos:page-performance@1.2.0
"""The figures the console shows, worked out from ``perf_loads`` on every request (nothing derived is stored).

Every reader takes a :class:`Scope`: one company or all of them, a period, and the time zone the hours and days are
drawn in. Percentiles are ``percentile_disc``: each one is a real open's time, so with two opens "typical" and
"slowest" are simply those two opens, as the screen explains.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.perf import catalog
from app.perf import config as cfg

PERIODS = ("today", "24h", "7d", "30d", "90d")
COMPARES = ("previous", "yesterday", "week", "month")
PERIOD_LABEL = {"today": "Today", "24h": "Last 24 hours", "7d": "Last 7 days", "30d": "Last 30 days", "90d": "Last 90 days"}
COMPARE_LABEL = {"previous": "the previous period", "yesterday": "yesterday", "week": "the previous week",
                 "month": "the previous month"}
RETENTION_DAYS = 90
FEW_OPENS = 20


# ---------------------------------------------------------------- formatting (the same as the screen's)
def fmt_ms(ms: float | None) -> str:
    if ms is None:
        return "—"
    ms = max(0.0, float(ms))
    if ms < 1000:
        return f"{round(ms)} ms"
    s = ms / 1000
    if s < 60:
        return f"{s:.1f} s"
    total = round(s)
    if total < 3600:
        return f"{total // 60} min {total % 60} s"
    return f"{total // 3600} h {(total % 3600) // 60:02d} min"


def fmt_pct(p: float | None) -> str:
    if p is None:
        return "—"
    v = round(float(p), 1)
    return f"{int(v) if v == int(v) else v} %"


def fmt_limit(seconds: float) -> str:
    return fmt_ms(seconds * 1000)


# ---------------------------------------------------------------- scope
@dataclass(frozen=True)
class Scope:
    company_id: int | None
    period: str
    start: datetime
    end: datetime
    prev_start: datetime
    prev_end: datetime
    tz: str
    compare: str

    @property
    def bucket(self) -> str:
        return "hour" if self.period in ("today", "24h") else "day"

    def where(self, alias: str = "", previous: bool = False) -> tuple[str, dict[str, Any]]:
        a = f"{alias}." if alias else ""
        sql = f"{a}at >= :start AND {a}at < :end"
        params: dict[str, Any] = {"start": self.prev_start if previous else self.start,
                                  "end": self.prev_end if previous else self.end}
        if self.company_id is not None:
            sql += f" AND {a}company_id = :cid"
            params["cid"] = self.company_id
        return sql, params


def zone(name: str | None) -> str:
    if not name or len(name) > 64:
        return "UTC"
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return name


def make_scope(company_id: int | None, period: str, compare: str, tz: str | None, now: datetime | None = None) -> Scope:
    if period not in PERIODS:
        period = "today"
    if compare not in COMPARES:
        compare = "previous"
    tzname = zone(tz)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if period == "today":
        local = now.astimezone(ZoneInfo(tzname))
        start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    else:
        start = now - {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30),
                       "90d": timedelta(days=90)}[period]
    end = now
    shift = {"previous": end - start, "yesterday": timedelta(days=1), "week": timedelta(days=7),
             "month": timedelta(days=30)}[compare]
    return Scope(company_id, period, start, end, start - shift, end - shift, tzname, compare)


# ---------------------------------------------------------------- page settings
def page_settings(db: Session) -> dict[str, dict[str, Any]]:
    rows = db.execute(text("SELECT route, name, kind, monitored, overrides FROM perf_pages")).mappings().all()
    return {r["route"]: dict(r) for r in rows}


def company_settings(db: Session) -> dict[int, dict[str, Any]]:
    rows = db.execute(text("SELECT company_id, monitored, owner_emailed, overrides FROM perf_company_settings")).mappings().all()
    return {r["company_id"]: dict(r) for r in rows}


def page_meta(route: str, pages: dict[str, dict[str, Any]]) -> dict[str, Any]:
    base = catalog.BY_ROUTE.get(route)
    own = pages.get(route) or {}
    return {"route": route, "name": own.get("name") or (base.name if base else route),
            "kind": own.get("kind") or (base.kind if base else "other"), "monitored": own.get("monitored", True),
            "overrides": own.get("overrides") or {}}


def thresholds_for(settings: dict[str, Any], route: str | None, company_id: int | None,
                   pages: dict[str, dict[str, Any]], companies: dict[int, dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Global limits, then the company's (only when one company is in view), then the page's."""
    company_ov = (companies.get(company_id) or {}).get("overrides") if company_id is not None else None
    page_ov = (pages.get(route) or {}).get("overrides") if route else None
    return cfg.merge(settings["thresholds"], company_ov, page_ov)


# ---------------------------------------------------------------- the per-page figures
PAGE_SQL = """
SELECT route,
       count(*) AS loads,
       count(DISTINCT user_hash) AS users,
       avg(duration_ms) AS avg_ms,
       sum(duration_ms) AS total_ms,
       percentile_disc(0.50) WITHIN GROUP (ORDER BY duration_ms) AS p50,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY duration_ms) AS p75,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95,
       percentile_disc(0.99) WITHIN GROUP (ORDER BY duration_ms) AS p99,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY ttfb_ms) FILTER (WHERE kind = 'full' AND ttfb_ms IS NOT NULL) AS ttfb_p95,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY fcp_ms) FILTER (WHERE kind = 'full' AND fcp_ms IS NOT NULL) AS fcp_p75,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY lcp_ms) FILTER (WHERE kind = 'full' AND lcp_ms IS NOT NULL) AS lcp_p75,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY cls) FILTER (WHERE cls IS NOT NULL) AS cls_p75,
       percentile_disc(0.75) WITHIN GROUP (ORDER BY inp_ms) FILTER (WHERE inp_ms IS NOT NULL) AS inp_p75,
       count(*) FILTER (WHERE kind = 'full') AS full_loads,
       count(*) FILTER (WHERE api_failed > 0) AS failed_loads,
       sum(api_calls) AS calls, sum(api_failed) AS failed_calls,
       sum(db_ms) AS db_sum, sum(server_ms) AS server_sum, sum(calls_ms) AS calls_sum, sum(api_wall_ms) AS wall_sum,
       max(at) AS last_at
FROM perf_loads
WHERE {where}
GROUP BY route
"""


def _num(v: Any) -> float | None:
    return None if v is None else float(v)


def figures(db: Session, scope: Scope, route: str | None = None, previous: bool = False,
            by: str = "route") -> dict[Any, dict[str, Any]]:
    """Per page (or per company, ``by="company_id"``): loads, users, avg, percentiles, browser figures, errors."""
    where, params = scope.where(previous=previous)
    if route is not None:
        where += " AND route = :route"
        params["route"] = route
    sql = PAGE_SQL.format(where=where)
    if by == "company_id":
        sql = sql.replace("SELECT route,", "SELECT company_id,").replace("GROUP BY route", "GROUP BY company_id")
    elif by == "all":
        sql = sql.replace("SELECT route,", "SELECT 'all' AS route,").replace("GROUP BY route", "")
    out: dict[Any, dict[str, Any]] = {}
    for r in db.execute(text(sql), params).mappings():
        if not r["loads"]:
            continue
        key = r["company_id"] if by == "company_id" else r["route"]
        d = {k: (_num(v) if k not in ("route", "company_id", "last_at") else v) for k, v in r.items()}
        d["loads"] = int(r["loads"])
        d["users"] = int(r["users"])
        d["error_pct"] = 100.0 * float(r["failed_loads"]) / float(r["loads"])
        d["parts"] = time_parts(d)
        out[key] = d
    return out


def time_parts(f: dict[str, Any]) -> dict[str, float] | None:
    """Where an average open's time goes: database, the API's own work, network, render (milliseconds per open).

    The API calls' time in flight (their union, ``api_wall_ms``) is split by the calls' own shares of database,
    server and network time; whatever is left of the open is the browser drawing the page."""
    loads = f.get("loads") or 0
    if not loads:
        return None
    avg = float(f.get("avg_ms") or 0)
    wall = float(f.get("wall_sum") or 0) / loads
    calls = float(f.get("calls_sum") or 0)
    db_sum = float(f.get("db_sum") or 0)
    server = max(db_sum, float(f.get("server_sum") or 0))
    if calls > 0:
        db_share = min(1.0, db_sum / calls)
        app_share = min(1.0 - db_share, max(0.0, server - db_sum) / calls)
        net_share = max(0.0, 1.0 - db_share - app_share)
    else:
        db_share = app_share = net_share = 0.0
        wall = 0.0
    wall = min(wall, avg)
    return {"db": wall * db_share, "api": wall * app_share, "network": wall * net_share, "render": max(0.0, avg - wall)}


def level_set(f: dict[str, Any], th: dict[str, dict[str, float]]) -> dict[str, str]:
    return {"pageLoad": cfg.level_of(f.get("p95"), th, "pageLoad"),
            "ttfb": cfg.level_of(f.get("ttfb_p95"), th, "ttfb"),
            "lcp": cfg.level_of(f.get("lcp_p75"), th, "lcp"),
            "errorRate": cfg.level_of(f.get("error_pct"), th, "errorRate")}


def status_of(f: dict[str, Any] | None, th: dict[str, dict[str, float]]) -> str:
    """The worst of page load P95, TTFB P95, LCP P75 and the error rate, each against its limits."""
    if not f:
        return "none"
    return cfg.worst(*level_set(f, th).values())


# ---------------------------------------------------------------- endpoints behind each page
ENDPOINT_SQL = """
SELECT l.route, c->>'m' AS m, c->>'p' AS p, count(*) AS calls,
       count(*) FILTER (WHERE (c->>'s')::int >= 400 OR (c->>'s')::int = 0) AS failed,
       count(*) FILTER (WHERE (c->>'s')::int = 0) AS no_reply,
       mode() WITHIN GROUP (ORDER BY (c->>'s')::int) FILTER (WHERE (c->>'s')::int >= 400 OR (c->>'s')::int = 0) AS failed_status,
       avg((c->>'ms')::numeric) AS avg_ms,
       avg(coalesce((c->>'sv')::numeric, 0)) AS server_ms,
       avg(coalesce((c->>'db')::numeric, 0)) AS db_ms,
       avg(coalesce((c->>'kb')::numeric, 0)) AS kb
FROM perf_loads l, jsonb_array_elements(l.calls) c
WHERE {where}
GROUP BY l.route, c->>'m', c->>'p'
"""

COMMAND_SQL = """
SELECT l.route, q->>0 AS label, c->>'m' AS m, c->>'p' AS p,
       sum((q->>1)::numeric) AS runs, sum((q->>2)::numeric) AS total, max((q->>3)::numeric) AS mx
FROM perf_loads l, jsonb_array_elements(l.calls) c,
     jsonb_array_elements(CASE WHEN jsonb_typeof(c->'q') = 'array' THEN c->'q' ELSE '[]'::jsonb END) q
WHERE {where}
GROUP BY l.route, q->>0, c->>'m', c->>'p'
"""


def endpoints(db: Session, scope: Scope, route: str | None = None) -> dict[str, list[dict[str, Any]]]:
    where, params = scope.where("l")
    if route is not None:
        where += " AND l.route = :route"
        params["route"] = route
    out: dict[str, list[dict[str, Any]]] = {}
    for r in db.execute(text(ENDPOINT_SQL.format(where=where)), params).mappings():
        out.setdefault(r["route"], []).append({k: (_num(v) if k in ("avg_ms", "server_ms", "db_ms", "kb") else v)
                                               for k, v in r.items()})
    return out


def commands(db: Session, scope: Scope, route: str | None = None) -> dict[str, list[dict[str, Any]]]:
    where, params = scope.where("l")
    if route is not None:
        where += " AND l.route = :route"
        params["route"] = route
    out: dict[str, list[dict[str, Any]]] = {}
    for r in db.execute(text(COMMAND_SQL.format(where=where)), params).mappings():
        runs = float(r["runs"] or 0)
        total = float(r["total"] or 0)
        out.setdefault(r["route"], []).append({"label": r["label"], "m": r["m"], "p": r["p"], "runs": int(runs),
                                               "total": total, "avg": total / runs if runs else 0.0,
                                               "max": float(r["mx"] or 0)})
    return out


def restarts(db: Session, start: datetime, end: datetime) -> list[datetime]:
    return [r[0] for r in db.execute(text("SELECT at FROM perf_restarts WHERE at >= :s AND at < :e ORDER BY at"),
                                     {"s": start, "e": end})]


# ---------------------------------------------------------------- "How to resolve"
GROUPS = {
    "failing": "Requests are failing",
    "spread": "Slow only on some opens",
    "db": "Slow because of the database",
    "api": "Slow in the API",
    "network": "Big replies or a slow network path",
    "render": "Slow to draw",
    "lcp": "Main content appears late",
    "ttfb": "Slow first byte",
    "slow": "Slower than usual, no single cause",
}
GROUP_MEANS = {
    "failing": "The page opens, but one of the things it asks the server for comes back with an error — the user sees an "
               "empty or broken part of the page.",
    "spread": "Most opens are quick, but a few are much slower — usually one company with more data, or the first open "
              "after signing in.",
    "db": "The page waits for the database: a query reads more rows than it needs to, usually for want of an index.",
    "api": "The server takes a long time to prepare its answer, even before the database is counted.",
    "network": "The answers are big or travel a long way: the time goes on moving data, not on working it out.",
    "render": "The data arrives quickly, but the browser takes long to draw it — usually a long list drawn at once.",
    "lcp": "After a reload, the biggest thing on the screen appears late, so the page looks unfinished.",
    "ttfb": "After a reload, the server takes long to start answering at all.",
    "slow": "The page is over its limit but no single part stands out.",
}
ORDER = list(GROUPS)


def _limit_text(metric: str, level: str, th: dict[str, dict[str, float]]) -> str:
    v = th[metric][level]
    return fmt_limit(v) if metric in cfg.SECONDS else fmt_pct(v)


def _name_level(level: str) -> str:
    return level.capitalize()


def _call(e: dict[str, Any]) -> str:
    return f"{e['m']} {e['p']}"


def resolve(f: dict[str, Any] | None, th: dict[str, dict[str, float]], eps: list[dict[str, Any]],
            cmds: list[dict[str, Any]], restart_times: list[datetime]) -> dict[str, Any] | None:
    """One plain instruction for a page, worked out from its own figures (None when it was not opened).

    The measure that made the page's status decides it: the worst level first, failed requests before loading time
    on a tie. Only what this deployment measures is named: endpoints and commands come from the page's own calls."""
    if not f:
        return None
    lv = level_set(f, th)
    status = cfg.worst(*lv.values())
    p95 = f.get("p95")
    error_pct = f.get("error_pct") or 0.0
    load_ok = f"P95 {fmt_ms(p95)} of {_limit_text('pageLoad', 'warning', th)}"
    if status == "healthy":
        why = f"{load_ok} · " + ("no failed requests" if not f.get("failed_loads") else f"failed requests {fmt_pct(error_pct)}")
        return {"kind": "ok", "text": "Nothing to do — within every limit", "why": why, "link": None,
                "problem": None, "action": None}

    candidates = [(cfg.RANK[lv["errorRate"]], 0, "errorRate"), (cfg.RANK[lv["pageLoad"]], 1, "pageLoad"),
                  (cfg.RANK[lv["lcp"]], 2, "lcp"), (cfg.RANK[lv["ttfb"]], 3, "ttfb")]
    top = max(candidates, key=lambda c: (c[0], -c[1]))[2]
    level = lv[top]
    restart_at = restart_times[-1].isoformat() if restart_times else None

    if top == "errorRate":
        failing = sorted((e for e in eps if e.get("failed")), key=lambda e: (-int(e["failed"]), _call(e)))
        limit = _limit_text("errorRate", level, th)
        if failing:
            e = failing[0]
            status_code = int(e["failed_status"] or 0)
            what = "got no reply" if status_code == 0 else f"returned {status_code}"
            text_ = f"Fix the failing request: {_call(e)} {what} on {int(e['failed'])} of {int(e['calls'])} calls"
            problem = (f"{_call(e)} {what} on {int(e['failed'])} of {int(e['calls'])} calls — "
                       f"{fmt_pct(error_pct)} of opens were affected (limit {limit}).")
            no_reply = int(e.get("no_reply") or 0) > 0
        else:
            text_ = f"Fix the failing requests on this page: {fmt_pct(error_pct)} of opens had one"
            problem = f"{fmt_pct(error_pct)} of opens had a failed request (limit {limit})."
            no_reply = False
        if lv["pageLoad"] == "healthy" and p95 is not None:
            problem += f" Loading time is fine (P95 {fmt_ms(p95)})."
        why = f"Failed requests {fmt_pct(error_pct)} — over the {limit} {_name_level(level)} limit."
        if no_reply and restart_at:
            why += " The backend restarted in this period: a request with no reply during a restart is not a fault to chase."
        return {"kind": "failing", "text": text_, "why": why, "link": "api", "problem": problem,
                "action": "Reproduce the error in the backend log for that request and fix its cause; show the error "
                          "state instead of an empty widget.",
                "restartAt": restart_at if no_reply else None, "noReply": no_reply}

    if top == "lcp":
        v = f.get("lcp_p75")
        limit = _limit_text("lcp", level, th)
        return {"kind": "lcp", "text": f"Show the main content sooner: it appears after {fmt_ms(v)} on full reloads",
                "why": f"LCP P75 {fmt_ms(v)} — over the {limit} {_name_level(level)} limit.", "link": None,
                "problem": f"After a reload, the largest element appears after {fmt_ms(v)} (P75; limit {limit}).",
                "action": "Draw the page's frame and headline before its data arrives, and load large images or charts "
                          "after the main content."}
    if top == "ttfb":
        v = f.get("ttfb_p95")
        limit = _limit_text("ttfb", level, th)
        return {"kind": "ttfb", "text": f"Speed up the server's first byte: {fmt_ms(v)} on full reloads",
                "why": f"TTFB P95 {fmt_ms(v)} — over the {limit} {_name_level(level)} limit.", "link": None,
                "problem": f"After a reload, the server starts answering after {fmt_ms(v)} (P95; limit {limit}).",
                "action": "Check the web server and proxy in front of the app (compression, caching of the built "
                          "files, cold starts) — the page's own API calls are not involved."}

    # The loading time made the status.
    limit = _limit_text("pageLoad", level, th)
    why = f"P95 {fmt_ms(p95)} — over the {limit} {_name_level(level)} limit."
    avg = float(f.get("avg_ms") or 0)
    p50 = f.get("p50")
    if p50 is not None and p50 <= cfg.limit_ms(th, "pageLoad", "warning") and p95 is not None and avg > 0 and p95 >= 3 * avg:
        return {"kind": "spread", "text": "Only some opens are slow: find what the slow ones have in common",
                "why": why + f" A typical open takes {fmt_ms(p50)}.", "link": "api",
                "problem": f"A typical open takes {fmt_ms(p50)}, but the slowest 5 of 100 take {fmt_ms(p95)} (limit {limit}).",
                "action": "Compare the slow opens with the quick ones — a company with much more data, a first open "
                          "after signing in, or one slow call — and fix that case."}
    parts = f.get("parts") or {}
    biggest = max(("db", "api", "network", "render"), key=lambda k: parts.get(k, 0.0)) if parts else None
    share = (parts.get(biggest, 0.0) / avg * 100) if biggest and avg else 0.0
    if biggest is None or parts.get(biggest, 0.0) <= 0:
        return {"kind": "slow", "text": "Slower than its limit, with no single cause", "why": why, "link": None,
                "problem": f"The slowest 5 of 100 opens take {fmt_ms(p95)} (limit {limit}).",
                "action": "Open the page view and compare the API calls and the render time with an earlier period."}
    part_text = f"{fmt_ms(parts[biggest])} of a {fmt_ms(avg)} average open ({round(share)} %)"
    slowest_ep = max(eps, key=lambda e: float(e.get("avg_ms") or 0), default=None)
    if biggest == "db":
        heavy = max(cmds, key=lambda c: c["total"], default=None)
        if heavy:
            text_ = f"Add an index for {heavy['label']} behind {heavy['m']} {heavy['p']}"
            action = (f"Look at the query behind {heavy['m']} {heavy['p']} that reads {heavy['label'].split('.')[0]}: "
                      "add the index its filter and sort need, or read fewer rows.")
        else:
            text_ = "Make the page's database queries cheaper"
            action = "Find the slowest query behind the page's API calls and add the index it needs."
        return {"kind": "db", "text": text_, "why": f"{why} Database {part_text}.", "link": "db",
                "problem": f"The slowest 5 of 100 opens take {fmt_ms(p95)} (limit {limit}); the database takes {part_text}.",
                "action": action}
    if biggest == "api":
        heavy = max(eps, key=lambda e: float(e.get("server_ms") or 0) - float(e.get("db_ms") or 0), default=None)
        target = _call(heavy) if heavy else "the page's API calls"
        return {"kind": "api", "text": f"Speed up {target}: the API's own work is the slow part",
                "why": f"{why} API work {part_text}.", "link": "api",
                "problem": f"The slowest 5 of 100 opens take {fmt_ms(p95)} (limit {limit}); the API's own work takes {part_text}.",
                "action": f"Profile {target}: cache what does not change, compute less per request, or page the result."}
    if biggest == "network":
        big = max(eps, key=lambda e: float(e.get("kb") or 0), default=None)
        if big and float(big.get("kb") or 0) >= 50:
            text_ = f"Make the reply of {_call(big)} smaller: {round(float(big['kb']))} KB per call"
        else:
            text_ = "Cut the time spent moving data: fewer or smaller API calls"
        return {"kind": "network", "text": text_, "why": f"{why} Network {part_text}.", "link": "api",
                "problem": f"The slowest 5 of 100 opens take {fmt_ms(p95)} (limit {limit}); moving the data takes {part_text}.",
                "action": "Return fewer fields, page long lists, and merge calls the page makes one after another."}
    return {"kind": "render", "text": "Draw less at once: rendering is the slow part",
            "why": f"{why} Rendering {part_text}.", "link": None,
            "problem": f"The slowest 5 of 100 opens take {fmt_ms(p95)} (limit {limit}); the browser drawing the page takes {part_text}.",
            "action": "Paginate or virtualise long lists, and draw heavy charts after the rest of the page."
                      + (f" The slowest call is {_call(slowest_ep)}." if slowest_ep else "")}


# ---------------------------------------------------------------- the rows of the Pages table
def trend(db: Session, scope: Scope, by: str = "route", route: str | None = None) -> dict[Any, list[dict[str, Any]]]:
    where, params = scope.where()
    if route is not None:
        where += " AND route = :route"
        params["route"] = route
    key = "company_id" if by == "company_id" else ("'all'" if by == "all" else "route")
    sql = (f"SELECT {key} AS k, date_trunc('{scope.bucket}', at AT TIME ZONE :tz) AS b, count(*) AS loads, "
           "avg(duration_ms) AS avg_ms, percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95 "
           f"FROM perf_loads WHERE {where} GROUP BY 1, 2 ORDER BY 2")
    out: dict[Any, list[dict[str, Any]]] = {}
    for r in db.execute(text(sql), {**params, "tz": scope.tz}).mappings():
        out.setdefault(r["k"], []).append({"at": r["b"].isoformat(timespec="minutes"), "loads": int(r["loads"]),
                                           "avg": float(r["avg_ms"]), "p95": int(r["p95"])})
    return out


def page_rows(db: Session, scope: Scope, settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Every page of the catalog, opened in the period or not, with its figures, status and "How to resolve"."""
    pages = page_settings(db)
    companies = company_settings(db)
    figs = figures(db, scope)
    trends = trend(db, scope)
    eps = endpoints(db, scope)
    cmds = commands(db, scope)
    rs = restarts(db, scope.start, scope.end)
    rows = []
    for p in catalog.PAGES:
        meta = page_meta(p.route, pages)
        th = thresholds_for(settings, p.route, scope.company_id, pages, companies)
        f = figs.get(p.route)
        rows.append(row_of(meta, f, th, trends.get(p.route, []), eps.get(p.route, []), cmds.get(p.route, []), rs))
    return rows


def row_of(meta: dict[str, Any], f: dict[str, Any] | None, th: dict[str, dict[str, float]], tr: list[dict[str, Any]],
           eps: list[dict[str, Any]], cmds: list[dict[str, Any]], rs: list[datetime]) -> dict[str, Any]:
    return {
        "route": meta["route"], "name": meta["name"], "kind": meta["kind"], "monitored": meta["monitored"],
        "overrides": meta["overrides"],
        "loads": f["loads"] if f else 0, "users": f["users"] if f else 0,
        "avg": f["avg_ms"] if f else None, "p50": f["p50"] if f else None, "p75": f["p75"] if f else None,
        "p95": f["p95"] if f else None, "p99": f["p99"] if f else None,
        "total": f["total_ms"] if f else 0, "ttfb": f["ttfb_p95"] if f else None, "lcp": f["lcp_p75"] if f else None,
        "errors": f["error_pct"] if f else None, "failedLoads": int(f["failed_loads"]) if f else 0,
        "lastAt": f["last_at"].isoformat() if f and f["last_at"] else None,
        "status": status_of(f, th), "trend": [{"at": t["at"], "p95": t["p95"]} for t in tr],
        "limits": {"warning": th["pageLoad"]["warning"], "slow": th["pageLoad"]["slow"], "critical": th["pageLoad"]["critical"]},
        "resolve": resolve(f, th, eps, cmds, rs),
    }
