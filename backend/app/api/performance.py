# featureos:page-performance@1.2.0
"""Page performance: the collector every signed-in company member's browser reports to, and the super admin's console.

* ``POST /page-performance/track``: written by every company member on every page open. The company and the person
  come from the session, never from the body, so a report can only ever be about oneself; the person is stored as a
  per-day hash. Pages and API paths are accepted only as patterns (no ids), and only pages of the catalog.
* Everything else is the super admin's, and deliberately reads across companies: the console exists to answer "is the
  product slow, or is this company slow?". Its reads see ``perf_loads`` only (row-level security lets the platform
  scope read that table and no other company table); company names and record totals are aggregates.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text

from app.config import get_settings
from app.models import Company, PerfAlert, PerfCompanySetting, PerfIncident, PerfLoad, PerfPage, User
from app.perf import catalog, monitor, prompt, stats
from app.perf import config as cfg
from app.security import DB, Member, SuperAdmin, client_ip
from app.services import companies as company_totals
from app.services import mailer, rate_limit
from app.services.audit import audit

router = APIRouter(prefix="/page-performance", tags=["page-performance"])
log = logging.getLogger("ats.perf")

MAX_LOADS = 10
MAX_CALLS = 40
STATUSES = ("healthy", "warning", "slow", "critical")
ID_SEGMENT = re.compile(r"^(\d+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{24,})$")
CMD_LABEL = re.compile(r"^[a-z_][a-z0-9_]{0,62}\.(select|insert|update|delete|command)$")


# ---------------------------------------------------------------- the collector
class CallIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    m: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    p: str = Field(max_length=200)
    s: int = Field(ge=0, le=599)
    ms: float = Field(ge=0, le=120000)
    fb: float | None = Field(default=None, ge=0, le=120000)
    sv: float | None = Field(default=None, ge=0, le=120000)
    db: float | None = Field(default=None, ge=0, le=120000)
    dbn: int | None = Field(default=None, ge=0, le=100000)
    kb: float | None = Field(default=None, ge=0, le=1_000_000)
    q: list[Any] = Field(default_factory=list, max_length=6)  # [table.command, runs, total ms, max ms]

    @field_validator("p")
    @classmethod
    def _path(cls, v: str) -> str:
        if not catalog.API_PATH.match(v):
            raise ValueError("not an API path pattern")
        # A pattern, never a record: ids are folded into :id here too, whatever the browser sent
        return "/".join(":id" if ID_SEGMENT.match(part) else part for part in v.split("/"))

    @field_validator("q")
    @classmethod
    def _commands(cls, v: list) -> list:
        out = []
        for item in v:
            if not isinstance(item, (list, tuple)) or len(item) != 4:
                continue
            label, runs, total, mx = item
            if (not isinstance(label, str) or not CMD_LABEL.match(label)
                    or any(isinstance(n, bool) or not isinstance(n, (int, float)) for n in (runs, total, mx))):
                continue
            if 0 < runs <= 100000 and 0 <= total <= 120000 and 0 <= mx <= 120000:
                out.append([label, int(runs), round(float(total), 1), round(float(mx), 1)])
        return out


class LoadIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    route: str = Field(max_length=120)
    kind: Literal["full", "spa"]
    ms: int = Field(ge=0, le=120000)
    ttfb: int | None = Field(default=None, ge=0, le=120000)
    fcp: int | None = Field(default=None, ge=0, le=120000)
    lcp: int | None = Field(default=None, ge=0, le=120000)
    cls: float | None = Field(default=None, ge=0, le=100)
    inp: int | None = Field(default=None, ge=0, le=120000)
    wall: int = Field(default=0, ge=0, le=120000)
    device: Literal["desktop", "mobile", "tablet"]
    browser: Literal["Chrome", "Edge", "Firefox", "Safari", "Opera", "Other"]
    calls: list[CallIn] = Field(default_factory=list, max_length=MAX_CALLS)


class TrackIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    loads: list[LoadIn] = Field(min_length=1, max_length=MAX_LOADS)


def user_hash(user_id: int, day: str) -> str:
    """The person, as a hash of their id, the day and the server's secret: counted once a day, never identified."""
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, f"perf:{user_id}:{day}".encode(), hashlib.sha256).hexdigest()[:16]


@router.post("/track", status_code=204)
def track(body: TrackIn, user: Member, db: DB) -> Response:
    """Page opens reported by the browser (batched, sent after the page has rendered; a failure changes nothing for
    the person). The session's company and person are used, whatever the body says."""
    rate_limit.enforce("perf_track", user.id)
    now = datetime.now(timezone.utc)
    h = user_hash(user.id, now.strftime("%Y-%m-%d"))
    for load in body.loads:
        if not catalog.known(load.route):
            continue  # a page this server does not list (an older or newer browser build): not stored
        calls = [c.model_dump(exclude_none=True) for c in load.calls]
        for c in calls:
            if not c.get("q"):
                c.pop("q", None)
        failed = sum(1 for c in load.calls if c.s == 0 or c.s >= 400)
        db.add(PerfLoad(at=now, route=load.route, kind=load.kind, duration_ms=load.ms,
                        ttfb_ms=load.ttfb if load.kind == "full" else None,
                        fcp_ms=load.fcp if load.kind == "full" else None,
                        lcp_ms=load.lcp if load.kind == "full" else None,
                        cls=load.cls, inp_ms=load.inp, api_calls=len(load.calls), api_failed=failed,
                        api_wall_ms=min(load.wall, load.ms),
                        db_ms=int(sum(c.db or 0 for c in load.calls)), server_ms=int(sum(c.sv or 0 for c in load.calls)),
                        calls_ms=int(sum(c.ms for c in load.calls)), user_hash=h, device=load.device,
                        browser=load.browser, calls=calls))
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- the console's scope
def _company(db: DB, organization: str) -> int | None:
    if organization in ("", "all"):
        return None
    if not organization.isdigit() or len(organization) > 18:
        raise HTTPException(422, "organization must be all or a company id")
    cid = int(organization)
    if db.get(Company, cid) is None:
        raise HTTPException(404, "Company not found")
    return cid


def _scope(db: DB, organization: str, period: str, compare: str, tz: str | None) -> stats.Scope:
    if period not in stats.PERIODS:
        raise HTTPException(422, f"period must be one of {', '.join(stats.PERIODS)}")
    if compare not in stats.COMPARES:
        raise HTTPException(422, f"compare must be one of {', '.join(stats.COMPARES)}")
    return stats.make_scope(_company(db, organization), period, compare, tz)


Org = Query("all", max_length=20)
Period = Query("today", max_length=10)
Compare = Query("previous", max_length=12)
Tz = Query(None, max_length=64)


def _scope_out(db: DB, s: stats.Scope) -> dict[str, Any]:
    name = None
    if s.company_id is not None:
        c = db.get(Company, s.company_id)
        name = c.name if c else None
    return {"organization": str(s.company_id) if s.company_id is not None else "all", "organizationName": name,
            "period": s.period, "periodLabel": stats.PERIOD_LABEL[s.period], "compare": s.compare,
            "compareLabel": stats.COMPARE_LABEL[s.compare], "tz": s.tz, "bucket": s.bucket,
            "start": s.start.isoformat(), "end": s.end.isoformat()}


def _company_names(db: DB) -> dict[int, str]:
    return {i: n for i, n in db.execute(select(Company.id, Company.name))}


def _open_incidents(db: DB, company_id: int | None) -> list[PerfIncident]:
    q = select(PerfIncident).where(PerfIncident.status.in_(monitor.ACTIVE)).order_by(PerfIncident.started_at.desc())
    if company_id is not None:
        q = q.where(PerfIncident.company_id == company_id)
    return list(db.scalars(q))


def _sort_key(value: Any) -> tuple[int, Any]:
    return (1, 0) if value is None else (0, value)


def _paged(items: list[dict[str, Any]], sort: str, direction: str, limit: int, offset: int, allowed: tuple[str, ...]):
    if sort not in allowed:
        raise HTTPException(422, f"sort must be one of {', '.join(allowed)}")
    rev = direction == "desc"
    present = [i for i in items if i.get(sort) is not None]
    missing = [i for i in items if i.get(sort) is None]
    present.sort(key=lambda i: (i[sort].lower() if isinstance(i[sort], str) else i[sort]), reverse=rev)
    ordered = present + missing  # an empty figure sorts last both ways
    return ordered[offset: offset + limit], len(ordered)


# ---------------------------------------------------------------- overview
@router.get("/overview")
def overview(user: SuperAdmin, db: DB, organization: str = Org, period: str = Period, compare: str = Compare, tz: str | None = Tz):
    s = _scope(db, organization, period, compare, tz)
    settings = cfg.load(db)
    rows = stats.page_rows(db, s, settings)
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in STATUSES}
    now_all = stats.figures(db, s, by="all").get("all")
    prev_all = stats.figures(db, s, by="all", previous=True).get("all")
    series = stats.trend(db, s, by="all").get("all", [])
    th = settings["thresholds"]
    incidents = _open_incidents(db, s.company_id)
    names = _company_names(db)
    pages = stats.page_settings(db)
    newest = None
    if incidents:
        i = incidents[0]
        newest = {"id": i.id, "page": stats.page_meta(i.route, pages)["name"], "route": i.route, "severity": i.severity,
                  "company": names.get(i.company_id), "startedAt": i.started_at.isoformat()}

    def tile(key: str) -> dict[str, Any]:
        return {"value": (now_all or {}).get(key), "prev": (prev_all or {}).get(key)}

    return {
        "scope": _scope_out(db, s),
        "health": {"measured": sum(1 for r in rows if r["loads"]), "total": len(catalog.PAGES), "counts": counts,
                   "limits": th["pageLoad"]},
        "users": (now_all or {}).get("users", 0),
        "openIncidents": len(incidents), "newestIncident": newest,
        "tiles": {"loads": {"value": (now_all or {}).get("loads", 0), "prev": (prev_all or {}).get("loads", 0),
                            "series": [p["loads"] for p in series]},
                  "avg": tile("avg_ms"), "p95": {**tile("p95"), "status": cfg.level_of((now_all or {}).get("p95"), th, "pageLoad")},
                  "p99": tile("p99")},
        "chart": {"points": series, "restarts": [r.isoformat() for r in stats.restarts(db, s.start, s.end)],
                  "limits": th["pageLoad"]},
        "glance": {"errorPct": (now_all or {}).get("error_pct"), "failedLoads": int((now_all or {}).get("failed_loads") or 0),
                   "loads": (now_all or {}).get("loads", 0), "errorLimit": th["errorRate"]["warning"],
                   "errorLevel": cfg.level_of((now_all or {}).get("error_pct"), th, "errorRate"),
                   "pagesOpened": sum(1 for r in rows if r["loads"]), "pagesTotal": len(catalog.PAGES)},
    }


# ---------------------------------------------------------------- organizations
ORG_SORTS = ("name", "loads", "avg", "p95", "p99", "errors", "incidents", "status")


@router.get("/organizations")
def organizations(user: SuperAdmin, db: DB, organization: str = Org, period: str = Period, compare: str = Compare,
                  tz: str | None = Tz, q: str | None = Query(None, max_length=200), status: str | None = Query(None, max_length=12),
                  sort: str = Query("p95", max_length=12), dir: Literal["asc", "desc"] = "desc",
                  limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    s = _scope(db, "all", period, compare, tz)
    settings = cfg.load(db)
    pages = stats.page_settings(db)
    comps = stats.company_settings(db)
    by_company = stats.figures(db, s, by="company_id")
    trends = stats.trend(db, s, by="company_id")
    names = _company_names(db)
    open_by = {}
    for i in _open_incidents(db, None):
        open_by[i.company_id] = open_by.get(i.company_id, 0) + 1
    totals = company_totals.counts(db, list(names)) if names else {}
    items = []
    for cid, name in names.items():
        f = by_company.get(cid)
        if not f:
            continue
        cs = stats.Scope(cid, s.period, s.start, s.end, s.prev_start, s.prev_end, s.tz, s.compare)
        per_page = stats.figures(db, cs)
        worst_status, slowest = "healthy", None
        for route, pf in per_page.items():
            th = stats.thresholds_for(settings, route, cid, pages, comps)
            worst_status = cfg.worst(worst_status, stats.status_of(pf, th))
            if slowest is None or (pf.get("p95") or 0) > (slowest["p95"] or 0):
                slowest = {"route": route, "name": stats.page_meta(route, pages)["name"], "p95": pf.get("p95")}
        t = totals.get(cid) or {}
        items.append({"id": cid, "name": name, "loads": f["loads"], "users": f["users"], "avg": f["avg_ms"],
                      "p95": f["p95"], "p99": f["p99"], "errors": f["error_pct"], "slowest": slowest,
                      "candidates": (t.get("candidates") or {}).get("active", 0), "jobs": (t.get("jobs") or {}).get("open", 0),
                      "incidents": open_by.get(cid, 0), "status": worst_status,
                      "trend": [{"at": x["at"], "p95": x["p95"]} for x in trends.get(cid, [])]})
    counts = {k: sum(1 for i in items if i["status"] == k) for k in STATUSES}
    tiles = {"organizations": len(items), "users": sum(i["users"] for i in items), "loads": sum(i["loads"] for i in items),
             "attention": {k: counts[k] for k in ("critical", "slow", "warning")}}
    if q and q.strip():
        term = q.strip().lower()
        items = [i for i in items if term in i["name"].lower()]
    if status:
        if status not in STATUSES:
            raise HTTPException(422, "Unknown status")
        items = [i for i in items if i["status"] == status]
    for i in items:
        i["statusRank"] = cfg.RANK[i["status"]]
    page_items, total = _paged(items, "statusRank" if sort == "status" else sort, dir, limit, offset,
                               ORG_SORTS + ("statusRank",))
    return {"scope": _scope_out(db, s), "items": page_items, "total": total, "counts": {"all": len(by_company), **counts},
            "tiles": tiles}


# ---------------------------------------------------------------- pages
PAGE_SORTS = ("name", "loads", "avg", "p50", "p95", "p99", "ttfb", "lcp", "errors", "lastAt", "status", "total")


@router.get("/pages")
def pages_list(user: SuperAdmin, db: DB, organization: str = Org, period: str = Period, compare: str = Compare,
               tz: str | None = Tz, q: str | None = Query(None, max_length=200), status: str | None = Query(None, max_length=12),
               measured: bool = True, kind: str | None = Query(None, max_length=12),
               sort: str = Query("p95", max_length=12), dir: Literal["asc", "desc"] = "desc",
               limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Every page with its figures. Status chips count the whole scope (before the search and chips)."""
    s = _scope(db, organization, period, compare, tz)
    rows = stats.page_rows(db, s, cfg.load(db))
    measured_rows = [r for r in rows if r["loads"]]
    base = measured_rows if measured else rows
    counts = {"all": len(base), **{k: sum(1 for r in base if r["status"] == k) for k in STATUSES}}
    items = base
    if q and q.strip():
        term = q.strip().lower()
        items = [r for r in items if term in r["name"].lower() or term in r["route"].lower()]
    if kind:
        if kind not in catalog.KINDS:
            raise HTTPException(422, "Unknown page type")
        items = [r for r in items if r["kind"] == kind]
    if status:
        if status not in STATUSES:
            raise HTTPException(422, "Unknown status")
        items = [r for r in items if r["status"] == status]
    for r in items:
        r["statusRank"] = cfg.RANK.get(r["status"], -1)
    page_items, total = _paged(items, "statusRank" if sort == "status" else sort, dir, limit, offset,
                               PAGE_SORTS + ("statusRank",))
    return {"scope": _scope_out(db, s), "items": page_items, "total": total, "all": len(rows), "counts": counts,
            "notOpened": len(rows) - len(measured_rows),
            "attention": sum(1 for r in measured_rows if r["status"] != "healthy")}


def _route(route: str) -> str:
    if not catalog.known(route):
        raise HTTPException(404, "Page not found")
    return route


@router.get("/pages/detail")
def page_detail(user: SuperAdmin, db: DB, route: str = Query(max_length=120), organization: str = Org, period: str = Period,
                compare: str = Compare, tz: str | None = Tz):
    route = _route(route)
    s = _scope(db, organization, period, compare, tz)
    settings = cfg.load(db)
    pages = stats.page_settings(db)
    comps = stats.company_settings(db)
    meta = stats.page_meta(route, pages)
    th = stats.thresholds_for(settings, route, s.company_id, pages, comps)
    f = stats.figures(db, s, route).get(route)
    prev = stats.figures(db, s, route, previous=True).get(route)
    eps = stats.endpoints(db, s, route).get(route, [])
    cmds = stats.commands(db, s, route).get(route, [])
    rs = stats.restarts(db, s.start, s.end)
    where, params = s.where()
    params["route"] = route
    who_dev = [dict(r) for r in db.execute(text(
        f"SELECT device, count(*) AS loads, percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95 "
        f"FROM perf_loads WHERE {where} AND route = :route GROUP BY device ORDER BY 2 DESC"), params).mappings()]
    who_browser = [dict(r) for r in db.execute(text(
        f"SELECT browser, count(*) AS loads FROM perf_loads WHERE {where} AND route = :route GROUP BY browser ORDER BY 2 DESC, 1"),
        params).mappings()]
    who_kind = {r["kind"]: {"loads": int(r["loads"]), "p95": int(r["p95"])} for r in db.execute(text(
        f"SELECT kind, count(*) AS loads, percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95 "
        f"FROM perf_loads WHERE {where} AND route = :route GROUP BY kind"), params).mappings()}
    # The same page in every company, whatever the organization filter says: is it the page or the data?
    all_scope = stats.Scope(None, s.period, s.start, s.end, s.prev_start, s.prev_end, s.tz, s.compare)
    names = _company_names(db)
    others = [{"id": cid, "name": names.get(cid, "—"), "loads": o["loads"], "users": o["users"], "avg": o["avg_ms"], "p95": o["p95"]}
              for cid, o in stats.figures(db, all_scope, route, by="company_id").items()]
    others.sort(key=lambda o: (-o["loads"], o["name"].lower()))
    hist_q = select(PerfIncident).where(PerfIncident.route == route).order_by(PerfIncident.started_at.desc()).limit(20)
    alerts_q = select(PerfAlert).where(PerfAlert.route == route).order_by(PerfAlert.created_at.desc()).limit(20)
    if s.company_id is not None:
        hist_q = hist_q.where(PerfIncident.company_id == s.company_id)
        alerts_q = alerts_q.where(PerfAlert.company_id == s.company_id)
    history = [{"type": "incident", "id": i.id, "at": i.started_at.isoformat(), "severity": i.severity, "status": i.status,
                "company": names.get(i.company_id), "p95": i.peak_p95_ms, "threshold": i.threshold_ms}
               for i in db.scalars(hist_q)]
    history += [{"type": "alert", "id": a.id, "at": a.created_at.isoformat(), "kind": a.kind, "delivery": a.delivery,
                 "company": names.get(a.company_id) if a.company_id else None, "recipients": a.recipients}
                for a in db.scalars(alerts_q)]
    history.sort(key=lambda h: h["at"], reverse=True)
    loads = f["loads"] if f else 0
    api_time = sum(float(e["avg_ms"] or 0) * int(e["calls"]) for e in eps) / loads if loads else None
    slowest = max(eps, key=lambda e: float(e["avg_ms"] or 0), default=None)
    db_limit = cfg.limit_ms(th, "db", "warning")
    open_incident = next((i for i in _open_incidents(db, s.company_id) if i.route == route), None)
    return {
        "scope": _scope_out(db, s), "page": meta, "status": stats.status_of(f, th), "limits": th,
        "figures": _fig_out(f), "previous": _fig_out(prev),
        "resolve": stats.resolve(f, th, eps, cmds, rs),
        "chart": {"points": stats.trend(db, s, route=route).get(route, []), "restarts": [r.isoformat() for r in rs],
                  "limits": th["pageLoad"]},
        "parts": (f or {}).get("parts"),
        "api": {"endpoints": len(eps), "callsPerLoad": (sum(int(e["calls"]) for e in eps) / loads) if loads else None,
                "apiTimePerLoad": api_time,
                "slowest": {"m": slowest["m"], "p": slowest["p"], "avg": slowest["avg_ms"]} if slowest else None},
        "commands": {"commands": len({c["label"] for c in cmds}), "runs": sum(c["runs"] for c in cmds),
                     "over": sum(1 for c in cmds if c["avg"] > db_limit)},
        "who": {"devices": [{"device": d["device"], "loads": int(d["loads"]), "p95": int(d["p95"])} for d in who_dev],
                "browsers": [{"browser": b["browser"], "loads": int(b["loads"])} for b in who_browser],
                "full": who_kind.get("full"), "spa": who_kind.get("spa")},
        "others": others, "history": history[:30],
        "incident": {"id": open_incident.id, "severity": open_incident.severity,
                     "startedAt": open_incident.started_at.isoformat()} if open_incident else None,
    }


def _fig_out(f: dict[str, Any] | None) -> dict[str, Any] | None:
    if not f:
        return None
    return {"loads": f["loads"], "users": f["users"], "avg": f["avg_ms"], "p50": f["p50"], "p75": f["p75"], "p95": f["p95"],
            "p99": f["p99"], "total": f["total_ms"], "ttfb": f["ttfb_p95"], "fcp": f["fcp_p75"], "lcp": f["lcp_p75"],
            "cls": f["cls_p75"], "inp": f["inp_p75"], "errors": f["error_pct"], "failedLoads": int(f["failed_loads"]),
            "fullLoads": int(f["full_loads"]), "lastAt": f["last_at"].isoformat() if f.get("last_at") else None}


API_SORTS = ("endpoint", "perLoad", "calls", "avg", "p95", "fb", "server", "db", "kb", "errors", "status")


@router.get("/pages/detail/api-calls")
def page_api_calls(user: SuperAdmin, db: DB, route: str = Query(max_length=120), organization: str = Org,
                   period: str = Period, compare: str = Compare, tz: str | None = Tz,
                   q: str | None = Query(None, max_length=200), filter: Literal["", "slow", "errors"] = "",
                   sort: str = Query("avg", max_length=12), dir: Literal["asc", "desc"] = "desc",
                   limit: int = Query(5, ge=1, le=100), offset: int = Query(0, ge=0)):
    route = _route(route)
    s = _scope(db, organization, period, compare, tz)
    settings = cfg.load(db)
    th = stats.thresholds_for(settings, route, s.company_id, stats.page_settings(db), stats.company_settings(db))
    where, params = s.where("l")
    params["route"] = route
    loads = db.execute(text(f"SELECT count(*) FROM perf_loads l WHERE {where} AND l.route = :route"), params).scalar() or 0
    sql = (f"SELECT c->>'m' AS m, c->>'p' AS p, count(*) AS calls, avg((c->>'ms')::numeric) AS avg, "
           "percentile_disc(0.95) WITHIN GROUP (ORDER BY (c->>'ms')::numeric) AS p95, "
           "avg((c->>'fb')::numeric) AS fb, avg((c->>'sv')::numeric) AS server, avg((c->>'db')::numeric) AS db, "
           "avg((c->>'dbn')::numeric) AS dbn, avg((c->>'kb')::numeric) AS kb, "
           "count(*) FILTER (WHERE (c->>'s')::int >= 400 OR (c->>'s')::int = 0) AS errors "
           f"FROM perf_loads l, jsonb_array_elements(l.calls) c WHERE {where} AND l.route = :route GROUP BY 1, 2")
    items = []
    for r in db.execute(text(sql), params).mappings():
        avg = float(r["avg"] or 0)
        p95 = float(r["p95"] or 0)
        server = float(r["server"]) if r["server"] is not None else None
        dbt = float(r["db"]) if r["db"] is not None else None
        item = {"endpoint": f"{r['m']} {r['p']}", "m": r["m"], "p": r["p"], "calls": int(r["calls"]),
                "perLoad": int(r["calls"]) / loads if loads else None, "avg": avg, "p95": p95,
                "fb": float(r["fb"]) if r["fb"] is not None else None, "server": server, "db": dbt,
                "dbn": float(r["dbn"]) if r["dbn"] is not None else None,
                "kb": float(r["kb"]) if r["kb"] is not None else None, "errors": int(r["errors"]),
                "status": cfg.worst(cfg.level_of(p95, th, "api"), cfg.level_of(dbt, th, "db"))}
        # The bar: the server's database time, its own work, and the rest of the call (the network)
        if avg > 0:
            d = min(avg, dbt or 0.0)
            w = min(avg - d, max(0.0, (server or 0.0) - (dbt or 0.0)))
            item["split"] = {"db": d / avg, "api": w / avg, "network": max(0.0, 1 - (d + w) / avg)}
        items.append(item)
    if q and q.strip():
        term = q.strip().lower()
        items = [i for i in items if term in i["endpoint"].lower()]
    if filter == "slow":
        items = [i for i in items if i["status"] != "healthy"]
    elif filter == "errors":
        items = [i for i in items if i["errors"]]
    for i in items:
        i["statusRank"] = cfg.RANK[i["status"]]
    page_items, total = _paged(items, "statusRank" if sort == "status" else sort, dir, limit, offset, API_SORTS + ("statusRank",))
    return {"items": page_items, "total": total, "loads": loads}


CMD_SORTS = ("label", "endpoint", "avg", "max", "runs", "share", "status")


@router.get("/pages/detail/commands")
def page_commands(user: SuperAdmin, db: DB, route: str = Query(max_length=120), organization: str = Org,
                  period: str = Period, compare: str = Compare, tz: str | None = Tz,
                  q: str | None = Query(None, max_length=200), filter: Literal["", "over"] = "",
                  sort: str = Query("avg", max_length=12), dir: Literal["asc", "desc"] = "desc",
                  limit: int = Query(5, ge=1, le=100), offset: int = Query(0, ge=0)):
    route = _route(route)
    s = _scope(db, organization, period, compare, tz)
    settings = cfg.load(db)
    th = stats.thresholds_for(settings, route, s.company_id, stats.page_settings(db), stats.company_settings(db))
    cmds = stats.commands(db, s, route).get(route, [])
    total_db = sum(c["total"] for c in cmds) or 0.0
    items = [{"label": c["label"], "endpoint": f"{c['m']} {c['p']}", "m": c["m"], "p": c["p"], "avg": c["avg"], "max": c["max"],
              "runs": c["runs"], "share": (c["total"] / total_db) if total_db else 0.0,
              "status": cfg.level_of(c["avg"], th, "db")} for c in cmds]
    if q and q.strip():
        term = q.strip().lower()
        items = [i for i in items if term in i["label"].lower() or term in i["endpoint"].lower()]
    if filter == "over":
        items = [i for i in items if i["status"] != "healthy"]
    for i in items:
        i["statusRank"] = cfg.RANK[i["status"]]
    page_items, total = _paged(items, "statusRank" if sort == "status" else sort, dir, limit, offset, CMD_SORTS + ("statusRank",))
    return {"items": page_items, "total": total}


class PromptIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    routes: list[str] = Field(max_length=20)
    onlyProblems: bool = False
    organization: str = Field("all", max_length=20)
    period: str = Field("today", max_length=10)
    compare: str = Field("previous", max_length=12)
    tz: str | None = Field(None, max_length=64)


@router.post("/pages/ai-prompt")
def fix_prompt(body: PromptIn, user: SuperAdmin, db: DB):
    """The Fix prompt for one or more pages. A read: nothing is stored and nothing is sent anywhere."""
    rate_limit.enforce("perf_prompt", user.id)
    if not body.routes:
        raise HTTPException(422, "No pages selected.")
    routes = prompt.known_routes(body.routes)
    if not routes:
        raise HTTPException(404, "Page not found")
    s = _scope(db, body.organization, body.period, body.compare, body.tz)
    settings = cfg.load(db)
    pages = stats.page_settings(db)
    comps = stats.company_settings(db)
    figs = stats.figures(db, s)
    eps = stats.endpoints(db, s)
    cmds = stats.commands(db, s)
    rs = stats.restarts(db, s.start, s.end)
    names = _company_names(db)
    scope_label = names.get(s.company_id, "—") if s.company_id is not None else "All organizations"
    open_by_route = {}
    for i in _open_incidents(db, s.company_id):
        open_by_route.setdefault(i.route, f"{i.severity.capitalize()} since {i.started_at.strftime('%d/%m/%Y %H:%M UTC')} "
                                          f"({names.get(i.company_id, '—')})")
    sections, done, skipped = [], [], []
    for route in routes:
        meta = stats.page_meta(route, pages)
        th = stats.thresholds_for(settings, route, s.company_id, pages, comps)
        f = figs.get(route)
        r = stats.resolve(f, th, eps.get(route, []), cmds.get(route, []), rs)
        if f is None or r is None:
            skipped.append({"route": route, "name": meta["name"], "reason": "not opened in this period"})
            continue
        if r["kind"] == "ok" and body.onlyProblems:
            skipped.append({"route": route, "name": meta["name"], "reason": "healthy — within every limit"})
            continue
        sections.append(prompt.page_section(meta, f, th, r, eps.get(route, []), cmds.get(route, []), scope_label,
                                            stats.PERIOD_LABEL[s.period], open_by_route.get(route)))
        done.append({"route": route, "name": meta["name"], "loads": f["loads"], "status": stats.status_of(f, th)})
    markdown = "\n\n---\n\n".join(sections)
    return {"markdown": markdown, "refined": False, "refinedBy": None,
            "filename": prompt.filename([d["route"] for d in done] or routes, s.period), "pages": done, "skipped": skipped}


class PageSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    route: str = Field(max_length=120)
    name: str = Field(min_length=1, max_length=80)
    kind: str = Field(max_length=12)
    monitored: bool = True
    overrides: dict[str, dict[str, float | str | None]] = Field(default_factory=dict)


def _clean_overrides(raw: dict, base: dict) -> dict:
    try:
        ov = cfg.clean_thresholds(raw, partial=True)
        merged = cfg.merge(base, ov)
        cfg.clean_thresholds(merged)  # Warning ≤ Slow ≤ Critical once the overrides apply
    except cfg.ConfigError as exc:
        raise HTTPException(422, str(exc)) from None
    return ov


def _diff(before: dict, after: dict, prefix: str = "") -> list[dict[str, Any]]:
    out = []
    for k in sorted(set(before) | set(after)):
        a, b = before.get(k), after.get(k)
        name = f"{prefix}{k}"
        if isinstance(a, dict) or isinstance(b, dict):
            out += _diff(a or {}, b or {}, name + ".")
        elif a != b:
            out.append({"field": name, "from": a, "to": b})
    return out


@router.put("/pages/settings")
def save_page_settings(body: PageSettingsIn, user: SuperAdmin, db: DB, request: Request):
    route = _route(body.route)
    if body.kind not in catalog.KINDS:
        raise HTTPException(422, "Unknown page type")
    settings = cfg.load(db)
    ov = _clean_overrides(body.overrides, settings["thresholds"])
    row = db.get(PerfPage, route)
    before = stats.page_meta(route, stats.page_settings(db))
    if row is None:
        row = PerfPage(route=route)
        db.add(row)
    row.name, row.kind, row.monitored, row.overrides = body.name.strip(), body.kind, body.monitored, ov
    after = {"name": row.name, "kind": row.kind, "monitored": row.monitored, "overrides": ov}
    changes = _diff({k: before[k] for k in after}, after)
    if changes:
        audit(db, user.id, "page_performance.page_updated", "page", route, {"scope": route, "changes": changes}, client_ip(request))
    db.commit()
    return stats.page_meta(route, stats.page_settings(db))


# ---------------------------------------------------------------- incidents and alerts
INCIDENT_SORTS = ("started", "severity", "duration", "p95", "affected", "status", "page")


def _incident_out(i: PerfIncident, names: dict[int, str], pages: dict, now: datetime) -> dict[str, Any]:
    meta = stats.page_meta(i.route, pages)
    end = i.resolved_at or now
    return {"id": i.id, "title": f"{meta['name']} is {('very slow' if i.severity == 'critical' else 'slow')}",
            "page": meta["name"], "route": i.route, "companyId": i.company_id, "company": names.get(i.company_id),
            "severity": i.severity, "status": i.status, "startedAt": i.started_at.isoformat(),
            "resolvedAt": i.resolved_at.isoformat() if i.resolved_at else None,
            "duration": max(0, int((end - i.started_at).total_seconds())), "p95": i.p95_ms, "peak": i.peak_p95_ms,
            "threshold": i.threshold_ms, "affected": i.affected_loads, "baseline": i.baseline_ms, "cause": i.cause,
            "assignees": list(i.assignees or []), "notes": i.notes, "escalatedAt": i.escalated_at.isoformat() if i.escalated_at else None,
            "lastEmailAt": i.last_email_at.isoformat() if i.last_email_at else None}


@router.get("/incidents")
def incidents(user: SuperAdmin, db: DB, organization: str = Org, q: str | None = Query(None, max_length=200),
              status: str | None = Query(None, max_length=16), severity: str | None = Query(None, max_length=10),
              sort: str = Query("started", max_length=12), dir: Literal["asc", "desc"] = "desc",
              limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    cid = _company(db, organization)
    query = select(PerfIncident)
    if cid is not None:
        query = query.where(PerfIncident.company_id == cid)
    if status:
        if status not in ("open", "investigating", "resolved", "closed", "false_positive"):
            raise HTTPException(422, "Unknown status")
        query = query.where(PerfIncident.status == status)
    if severity:
        if severity not in cfg.LEVELS:
            raise HTTPException(422, "Unknown severity")
        query = query.where(PerfIncident.severity == severity)
    names = _company_names(db)
    pages = stats.page_settings(db)
    now = datetime.now(timezone.utc)
    items = [_incident_out(i, names, pages, now) for i in db.scalars(query)]
    if q and q.strip():
        term = q.strip().lower()
        items = [i for i in items if term in i["title"].lower() or term in i["route"].lower()
                 or term in (i["company"] or "").lower() or term in (i["cause"] or "").lower() or str(i["id"]) == term]
    for i in items:
        i["started"] = i["startedAt"]
        i["severityRank"] = cfg.RANK[i["severity"]]
    sort_key = {"severity": "severityRank", "affected": "affected", "page": "page"}.get(sort, sort)
    page_items, total = _paged(items, sort_key, dir, limit, offset, INCIDENT_SORTS + ("severityRank",))
    open_count = db.execute(select(func.count()).select_from(PerfIncident).where(
        PerfIncident.status.in_(monitor.ACTIVE), *( [PerfIncident.company_id == cid] if cid is not None else []))).scalar_one()
    return {"items": page_items, "total": total, "open": open_count}


class IncidentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["open", "investigating", "resolved", "closed", "false_positive"] | None = None
    assignees: list[str] | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=4000)


@router.patch("/incidents/{incident_id}")
def update_incident(incident_id: int, body: IncidentIn, user: SuperAdmin, db: DB, request: Request):
    i = db.get(PerfIncident, incident_id)
    if i is None:
        raise HTTPException(404, "Incident not found")
    before = {"status": i.status, "assignees": list(i.assignees or []), "notes": i.notes}
    if body.status is not None and body.status != i.status:
        if body.status in monitor.ACTIVE and i.status not in monitor.ACTIVE:
            clash = db.scalar(select(PerfIncident.id).where(PerfIncident.company_id == i.company_id, PerfIncident.route == i.route,
                                                            PerfIncident.status.in_(monitor.ACTIVE), PerfIncident.id != i.id))
            if clash:
                raise HTTPException(409, f"Incident {clash} for this page is already open")
            i.resolved_at = None
        elif body.status not in monitor.ACTIVE and i.resolved_at is None:
            i.resolved_at = datetime.now(timezone.utc)
        i.status = body.status
    if body.assignees is not None:
        try:
            i.assignees = cfg.clean_emails(body.assignees)
        except cfg.ConfigError as exc:
            raise HTTPException(422, str(exc)) from None
    if body.notes is not None:
        i.notes = body.notes.strip() or None
    after = {"status": i.status, "assignees": list(i.assignees or []), "notes": i.notes}
    changes = _diff(before, after)
    if changes:
        audit(db, user.id, "page_performance.incident_updated", "incident", i.id, {"scope": i.route, "changes": changes},
              client_ip(request))
    db.commit()
    return _incident_out(i, _company_names(db), stats.page_settings(db), datetime.now(timezone.utc))


@router.get("/alerts")
def alerts(user: SuperAdmin, db: DB, organization: str = Org, q: str | None = Query(None, max_length=200),
           type: str | None = Query(None, max_length=12), delivery: str | None = Query(None, max_length=12),
           incident: int | None = Query(None, ge=1), dir: Literal["asc", "desc"] = "desc",
           limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    cid = _company(db, organization)
    query = select(PerfAlert)
    if cid is not None:
        query = query.where((PerfAlert.company_id == cid) | (PerfAlert.kind == "test"))
    if incident is not None:
        query = query.where(PerfAlert.incident_id == incident)
    if type:
        if type == "suppressed":
            query = query.where(PerfAlert.delivery == "suppressed")
        elif type in ("warning", "slow", "critical", "escalation", "recovery", "test"):
            query = query.where(PerfAlert.kind == type)
        else:
            raise HTTPException(422, "Unknown alert type")
    if delivery:
        if delivery not in ("sent", "failed", "skipped", "suppressed"):
            raise HTTPException(422, "Unknown delivery")
        query = query.where(PerfAlert.delivery == delivery)
    if q and q.strip():
        like = f"%{q.strip().lower()[:200]}%"
        query = query.where(func.lower(PerfAlert.subject).like(like) | func.lower(func.coalesce(PerfAlert.route, "")).like(like)
                            | func.lower(func.array_to_string(PerfAlert.recipients, ",")).like(like))
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    order = PerfAlert.created_at.desc() if dir == "desc" else PerfAlert.created_at.asc()
    names = _company_names(db)
    pages = stats.page_settings(db)
    items = [{"id": a.id, "at": a.created_at.isoformat(), "kind": a.kind, "delivery": a.delivery, "route": a.route,
              "page": stats.page_meta(a.route, pages)["name"] if a.route else None,
              "company": names.get(a.company_id) if a.company_id else None, "incidentId": a.incident_id,
              "recipients": list(a.recipients or []), "subject": a.subject, "error": a.error}
             for a in db.scalars(query.order_by(order, PerfAlert.id.desc()).limit(limit).offset(offset))]
    return {"items": items, "total": total}


# ---------------------------------------------------------------- settings
def _super_admins(db: DB) -> list[str]:
    return [e for (e,) in db.execute(select(User.email).where(User.role == "super_admin", User.is_active.is_(True)))]


@router.get("/settings")
def get_settings_(user: SuperAdmin, db: DB):
    return {**cfg.load(db), "defaults": cfg.DEFAULTS, "superAdmins": _super_admins(db), "mailConfigured": mailer.is_configured(),
            "pdfAvailable": False, "retentionDays": stats.RETENTION_DAYS}


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thresholds: dict | None = None
    rules: dict | None = None
    recipients: dict | None = None


@router.put("/settings")
def put_settings(body: SettingsIn, user: SuperAdmin, db: DB, request: Request):
    """Save the thresholds and rules, the recipients, or both. Every value is validated again here."""
    current = cfg.load(db)
    new = {**current}
    try:
        if body.thresholds is not None:
            new["thresholds"] = cfg.clean_thresholds(body.thresholds)
        if body.rules is not None:
            new["rules"] = cfg.clean_rules(body.rules)
        if body.recipients is not None:
            new["recipients"] = cfg.clean_recipients(body.recipients)
    except cfg.ConfigError as exc:
        raise HTTPException(400, str(exc)) from None
    changes = _diff({k: current[k] for k in ("thresholds", "rules", "recipients")},
                    {k: new[k] for k in ("thresholds", "rules", "recipients")})
    cfg.save(db, {k: new[k] for k in ("thresholds", "rules", "recipients")}, user.id)
    if changes:
        audit(db, user.id, "page_performance.settings_updated", "settings", "global", {"scope": "global", "changes": changes},
              client_ip(request))
    db.commit()
    return get_settings_(user, db)


class EmptyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


@router.post("/settings/test-email")
def test_email(body: EmptyIn, user: SuperAdmin, db: DB, request: Request):
    """A sample Critical alert to the **saved** recipients: the body names nobody, so a test proves what is stored."""
    rate_limit.enforce("perf_test_email", user.id)
    settings = cfg.load(db)
    result = monitor.send_test(db, settings)
    audit(db, user.id, "page_performance.test_email", "settings", "global",
          {"scope": "global", "changes": [{"field": "Test email sent to", "from": None, "to": ", ".join(result["recipients"]) or "nobody"}],
           "delivery": result["delivery"]}, client_ip(request))
    db.commit()
    if result["delivery"] == "skipped":
        raise HTTPException(400, "No saved recipients: add Email IDs and save them first")
    if result["delivery"] == "failed":
        raise HTTPException(502, f"The test email could not be sent: {result['error']}")
    return result


# ---------------------------------------------------------------- per organization
@router.get("/organizations/settings")
def org_settings(user: SuperAdmin, db: DB, q: str | None = Query(None, max_length=200), sort: Literal["name", "monitoring", "owner"] = "name",
                 dir: Literal["asc", "desc"] = "asc", limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    comps = stats.company_settings(db)
    devs: dict[int, list[dict[str, str]]] = {}
    for cid, name, email in db.execute(select(User.company_id, User.full_name, User.email).where(
            User.role == "developer", User.is_active.is_(True), User.company_id.is_not(None)).order_by(User.id)):
        devs.setdefault(cid, []).append({"name": name, "email": email})
    items = []
    for c in db.scalars(select(Company)):
        s = comps.get(c.id) or {}
        ov = s.get("overrides") or {}
        items.append({"id": c.id, "name": c.name, "region": c.region, "isActive": c.is_active, "owners": devs.get(c.id, []),
                      "owner": (devs.get(c.id) or [{}])[0].get("name", ""), "ownerEmailed": bool(s.get("owner_emailed", False)),
                      "monitored": bool(s.get("monitored", True)), "monitoring": 1 if s.get("monitored", True) else 0,
                      "overrides": ov, "overrideCount": sum(len(v) for v in ov.values() if isinstance(v, dict))})
    pills = {"organizations": len(items), "monitored": sum(1 for i in items if i["monitored"]),
             "paused": sum(1 for i in items if not i["monitored"]), "ownerEmailed": sum(1 for i in items if i["ownerEmailed"]),
             "withOverrides": sum(1 for i in items if i["overrideCount"])}
    if q and q.strip():
        term = q.strip().lower()
        items = [i for i in items if term in i["name"].lower() or any(term in o["name"].lower() or term in o["email"].lower()
                                                                       for o in i["owners"])]
    page_items, total = _paged(items, sort, dir, limit, offset, ("name", "monitoring", "owner"))
    return {"items": page_items, "total": total, "pills": pills}


class OrgSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monitored: bool
    ownerEmailed: bool
    overrides: dict[str, dict[str, float | str | None]] = Field(default_factory=dict)


@router.put("/organizations/{company_id}/settings")
def save_org_settings(company_id: int, body: OrgSettingsIn, user: SuperAdmin, db: DB, request: Request):
    c = db.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    ov = _clean_overrides(body.overrides, cfg.load(db)["thresholds"])
    row = db.get(PerfCompanySetting, company_id)
    before = {"monitored": True, "ownerEmailed": False, "overrides": {}} if row is None else \
        {"monitored": row.monitored, "ownerEmailed": row.owner_emailed, "overrides": row.overrides or {}}
    if row is None:
        row = PerfCompanySetting(company_id=company_id)
        db.add(row)
    row.monitored, row.owner_emailed, row.overrides = body.monitored, body.ownerEmailed, ov
    after = {"monitored": body.monitored, "ownerEmailed": body.ownerEmailed, "overrides": ov}
    changes = _diff(before, after)
    if changes:
        audit(db, user.id, "page_performance.organization_updated", "company", company_id, {"scope": c.name, "changes": changes},
              client_ip(request))
    db.commit()
    return {"id": c.id, **after}
