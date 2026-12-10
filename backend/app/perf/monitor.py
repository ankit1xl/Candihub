# featureos:page-performance@1.2.0 featureos:mail-summary@1.0.0
"""The minute check: once a minute, per company x page, is the page over its load-time limit, and for how long?

* Runs from the worker's background loop (:func:`run_due`), at most once per minute across every process: a
  transaction-level advisory lock plus the last minute done, kept in ``app_meta``. Never an in-process timer per
  request; with no worker running nothing is checked (and nothing pretends to be).
* :func:`evaluate` takes the minute as an argument, so every case (a page that recovers half way, an incident that
  gets worse, a page that goes quiet) is an ordinary unit of work for the tests.
* Only the page load time (P95 of the window) opens incidents and sends e-mails. Failed requests, TTFB, LCP, API
  and database limits colour the screen; they never e-mail.
* Retention: raw loads older than 90 days are deleted (every period the console offers is worked out from them).
* Alerts to a person with an account follow that person's Email settings ("Page speed alerts": now, in a summary, or
  off; featureos:mail-summary@1.0.0). Typed-in addresses and test alerts are sent at once, as before.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import tenancy
from app.config import get_settings
from app.db import session_scope
from app.models import Company, PerfAlert, PerfIncident, PerfMonitorState, User
from app.perf import catalog, stats
from app.perf import config as cfg
from app.services import mailer

log = logging.getLogger("ats.perf")

LOCK = (724004, 1)  # pg_try_advisory_xact_lock; 724001 migrations, 724002 rate limits, 724003 search reconcile
LAST_MINUTE_KEY = "perf_last_minute"
LAST_RETENTION_KEY = "perf_last_retention"
RETENTION_EVERY = timedelta(hours=6)
ALERT_KEEP_DAYS = 400
ACTIVE = ("open", "investigating")
LEVEL_WORD = {"warning": "Warning", "slow": "Slow", "critical": "Critical"}
ALERT_WORD = {**LEVEL_WORD, "escalation": "Still slow", "recovery": "Fast again"}  # the Alert column of a summary
CONSOLE_PATH = "/performance?tab=incidents"  # where an alert email links to


@dataclass(frozen=True)
class AlertEvent:
    """What one alert reports, for Email settings (spec §8.3): the values the email shows, never the current time as
    its key. ``dedupe_key`` is the incident and the alert kind, so the same alert sent twice is one event."""

    dedupe_key: str
    occurred_at: datetime
    company_id: int | None
    route: str
    details: dict[str, str] = field(default_factory=dict)


def _meta(db: Session, key: str) -> str | None:
    return db.execute(text("SELECT value FROM app_meta WHERE key = :k"), {"k": key}).scalar()


def _set_meta(db: Session, key: str, value: str) -> None:
    db.execute(text("INSERT INTO app_meta (key, value) VALUES (:k, :v) ON CONFLICT (key) DO UPDATE SET value = :v"),
               {"k": key, "v": value})


def run_due(now: datetime | None = None) -> bool:
    """Evaluate the minute that has just ended, once, in one process. Returns whether it ran."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    minute = now.replace(second=0, microsecond=0)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        if not db.execute(text("SELECT pg_try_advisory_xact_lock(:a, :b)"), {"a": LOCK[0], "b": LOCK[1]}).scalar():
            return False
        last = _meta(db, LAST_MINUTE_KEY)
        if last is not None and datetime.fromisoformat(last) >= minute:
            return False
        evaluate(db, minute)
        _set_meta(db, LAST_MINUTE_KEY, minute.isoformat())
        last_ret = _meta(db, LAST_RETENTION_KEY)
        if last_ret is None or minute - datetime.fromisoformat(last_ret) >= RETENTION_EVERY:
            removed = apply_retention(db, minute)
            _set_meta(db, LAST_RETENTION_KEY, minute.isoformat())
            if removed:
                log.info("page performance retention removed %s page loads", removed)
    return True


def apply_retention(db: Session, now: datetime) -> int:
    n = db.execute(text("DELETE FROM perf_loads WHERE at < :t"), {"t": now - timedelta(days=stats.RETENTION_DAYS)}).rowcount
    db.execute(text("DELETE FROM perf_restarts WHERE at < :t"), {"t": now - timedelta(days=stats.RETENTION_DAYS)})
    db.execute(text("DELETE FROM perf_incidents WHERE started_at < :t AND status NOT IN ('open', 'investigating')"),
               {"t": now - timedelta(days=ALERT_KEEP_DAYS)})
    db.execute(text("DELETE FROM perf_alerts WHERE created_at < :t"), {"t": now - timedelta(days=ALERT_KEEP_DAYS)})
    return int(n or 0)


def record_restart() -> None:
    """The API process started: drawn on the charts, because a failure at a restart is not a fault to chase."""
    try:
        with session_scope() as db:
            tenancy.bind(db, tenancy.SYSTEM)
            db.execute(text("INSERT INTO perf_restarts DEFAULT VALUES"))
    except Exception:  # noqa: BLE001 - never stop the API from starting for a chart marker
        log.exception("could not record the restart for page performance")


# ---------------------------------------------------------------- the evaluation
WINDOW_SQL = """
SELECT company_id, route, count(*) AS n, percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95
FROM perf_loads WHERE at >= :ws AND at < :we GROUP BY company_id, route
"""


def evaluate(db: Session, minute: datetime) -> None:
    """One minute-check for every company x page that had opens in the window, has counters running, or has an
    incident in progress. ``db`` works in the SYSTEM scope."""
    settings = cfg.load(db)
    rules = settings["rules"]
    pages = stats.page_settings(db)
    companies = stats.company_settings(db)
    window_start = minute - timedelta(minutes=rules["windowMinutes"])
    window = {(r["company_id"], r["route"]): (int(r["n"]), int(r["p95"]))
              for r in db.execute(text(WINDOW_SQL), {"ws": window_start, "we": minute}).mappings()}
    states = {(s.company_id, s.route): s for s in db.scalars(select(PerfMonitorState))}
    incidents = {(i.company_id, i.route): i
                 for i in db.scalars(select(PerfIncident).where(PerfIncident.status.in_(ACTIVE)))}
    live_companies = set(db.scalars(select(Company.id)))
    keys = set(window) | {k for k, s in states.items() if s.over_warning or s.over_slow or s.over_critical} | set(incidents)
    for key in sorted(keys):
        company_id, route = key
        if company_id not in live_companies or not catalog.known(route):
            continue
        n, p95 = window.get(key, (0, None))
        state = states.get(key)
        if state is None:
            state = PerfMonitorState(company_id=company_id, route=route, minute=minute, over_critical=0, over_slow=0,
                                     over_warning=0, under=0)
            db.add(state)
        th = stats.thresholds_for(settings, route, company_id, pages, companies)
        _count(state, minute, n, p95, th, rules)
        paused = not (companies.get(company_id) or {}).get("monitored", True) or not (pages.get(route) or {}).get("monitored", True)
        reached = _reached(state, rules)
        incident = incidents.get(key)
        if incident is None:
            if reached and not paused:
                _open(db, settings, company_id, route, reached, p95, th, minute, window_start)
            continue
        _follow(db, settings, incident, state, reached, p95, th, minute, paused)
    db.flush()


def _count(state: PerfMonitorState, minute: datetime, n: int, p95: int | None, th: dict, rules: dict) -> None:
    if state.minute is not None and minute - state.minute > timedelta(minutes=1):
        # The check did not run for a while: what happened in between is unknown, so nothing is "in a row" any more.
        state.over_critical = state.over_slow = state.over_warning = state.under = 0
    warning = cfg.limit_ms(th, "pageLoad", "warning")
    if n >= rules["minLoads"] and p95 is not None:
        state.over_critical = state.over_critical + 1 if p95 > cfg.limit_ms(th, "pageLoad", "critical") else 0
        state.over_slow = state.over_slow + 1 if p95 > cfg.limit_ms(th, "pageLoad", "slow") else 0
        state.over_warning = state.over_warning + 1 if p95 > warning else 0
        state.under = state.under + 1 if p95 <= warning else 0
    else:
        # Too few opens to judge: not a minute "over" anything. No opens at all counts as calm for recovery.
        state.over_critical = state.over_slow = state.over_warning = 0
        state.under = state.under + 1 if n == 0 or (p95 is not None and p95 <= warning) else 0
    state.minute = minute


def _reached(state: PerfMonitorState, rules: dict) -> str | None:
    if state.over_critical >= rules["consecutiveMinutes"]:
        return "critical"
    if state.over_slow >= rules["consecutiveMinutes"]:
        return "slow"
    if state.over_warning >= rules["warningMinutes"]:
        return "warning"
    return None


def _scope_for(company_id: int, start: datetime, end: datetime) -> stats.Scope:
    return stats.Scope(company_id, "24h", start, end, start, end, "UTC", "previous")


def _cause(db: Session, settings: dict, company_id: int, route: str, start: datetime, end: datetime,
           pages: dict, companies: dict) -> str | None:
    scope = _scope_for(company_id, start, end)
    f = stats.figures(db, scope, route).get(route)
    th = stats.thresholds_for(settings, route, company_id, pages, companies)
    r = stats.resolve(f, th, stats.endpoints(db, scope, route).get(route, []), stats.commands(db, scope, route).get(route, []),
                      stats.restarts(db, start, end))
    return r["text"] if r and r["kind"] != "ok" else None


def _baseline(db: Session, company_id: int, route: str, before: datetime) -> int | None:
    row = db.execute(text("SELECT count(*), avg(duration_ms) FROM perf_loads WHERE company_id = :c AND route = :r "
                          "AND at >= :s AND at < :e"),
                     {"c": company_id, "r": route, "s": before - timedelta(days=7), "e": before}).one()
    return int(row[1]) if row[0] and row[0] >= stats.FEW_OPENS else None


def _open(db: Session, settings: dict, company_id: int, route: str, level: str, p95: int | None, th: dict,
          minute: datetime, window_start: datetime) -> None:
    pages = stats.page_settings(db)
    companies = stats.company_settings(db)
    threshold = int(cfg.limit_ms(th, "pageLoad", level))
    incident = PerfIncident(company_id=company_id, route=route, severity=level, status="open", started_at=minute,
                            p95_ms=int(p95 or 0), peak_p95_ms=int(p95 or 0), threshold_ms=threshold,
                            affected_loads=_affected(db, company_id, route, window_start, threshold),
                            baseline_ms=_baseline(db, company_id, route, window_start),
                            cause=_cause(db, settings, company_id, route, window_start, minute, pages, companies),
                            assignees=[], levels_emailed=[])
    db.add(incident)
    db.flush()
    _alert(db, settings, incident, level, minute, cooldown=True)


def _affected(db: Session, company_id: int, route: str, since: datetime, threshold_ms: int) -> int:
    return int(db.execute(text("SELECT count(*) FROM perf_loads WHERE company_id = :c AND route = :r AND at >= :s "
                               "AND duration_ms > :t"),
                          {"c": company_id, "r": route, "s": since, "t": threshold_ms}).scalar() or 0)


def _follow(db: Session, settings: dict, incident: PerfIncident, state: PerfMonitorState, reached: str | None,
            p95: int | None, th: dict, minute: datetime, paused: bool) -> None:
    rules = settings["rules"]
    if p95 is not None:
        incident.peak_p95_ms = max(incident.peak_p95_ms, int(p95))
    window_start = incident.started_at - timedelta(minutes=rules["windowMinutes"])
    incident.affected_loads = _affected(db, incident.company_id, incident.route, window_start, incident.threshold_ms)
    if state.under >= rules["resolveMinutes"]:
        incident.status = "resolved"
        incident.resolved_at = minute
        state.over_critical = state.over_slow = state.over_warning = state.under = 0
        if rules["recoveryEmail"] and not paused:
            _alert(db, settings, incident, "recovery", minute, cooldown=False)
        return
    if reached and cfg.RANK[reached] > cfg.RANK[incident.severity]:
        incident.severity = reached
        incident.threshold_ms = int(cfg.limit_ms(th, "pageLoad", reached))
        if reached not in (incident.levels_emailed or []) and not paused:
            _alert(db, settings, incident, reached, minute, cooldown=False)  # a worse level is always told, once
    if (incident.escalated_at is None and not paused
            and minute - incident.started_at >= timedelta(minutes=rules["escalationMinutes"])):
        incident.escalated_at = minute
        _alert(db, settings, incident, "escalation", minute, cooldown=False)


# ---------------------------------------------------------------- e-mails
def recipients(db: Session, settings: dict, kind: str, company_id: int | None, incident: PerfIncident | None) -> list[str]:
    """Who an alert of ``kind`` goes to: the alert recipients (as "Send them" says), the super admin when copied,
    the company's developers when "Owner emailed" is on, and always the incident's assignees."""
    r = settings["recipients"]
    severity = incident.severity if incident is not None else "critical"
    mode = r["copyAdmins"]
    wanted = (mode == "all" or kind == "test"
              or (mode == "critical" and (kind in ("critical", "escalation") or (kind == "recovery" and severity == "critical")))
              or (mode == "escalation" and kind == "escalation"))
    out: list[str] = list(r["adminRecipients"]) if wanted else []
    if r["copySuperAdmins"]:
        out += [e for (e,) in db.execute(select(User.email).where(User.role == "super_admin", User.is_active.is_(True)))]
    if company_id is not None and kind != "test":
        owner = (stats.company_settings(db).get(company_id) or {}).get("owner_emailed")
        if owner:
            out += [e for (e,) in db.execute(select(User.email).where(User.company_id == company_id, User.role == "developer",
                                                                     User.is_active.is_(True)))]
    if incident is not None:
        out += list(incident.assignees or [])
    seen: list[str] = []
    for e in out:
        e = (e or "").strip().lower()
        if e and e not in seen:
            seen.append(e)
    return seen


def _subject(kind: str, page: str, company: str) -> str:
    if kind == "recovery":
        return f"[{mailer.PRODUCT}] Fast again: {page} for {company}"
    if kind == "escalation":
        return f"[{mailer.PRODUCT}] Still slow after the escalation time: {page} for {company}"
    if kind == "test":
        return f"[{mailer.PRODUCT}] Test: Critical — {page} is slow for {company}"
    return f"[{mailer.PRODUCT}] {LEVEL_WORD[kind]}: {page} is slow for {company}"


def message(kind: str, page: str, route: str, company: str, p95_ms: int, threshold_ms: int, started: datetime,
            affected: int, baseline_ms: int | None, cause: str | None, test: bool = False) -> tuple[str, str, str]:
    """(subject, text, html) of an alert. The figures a report would lead with are in the body itself."""
    subject = _subject(kind, page, company)
    link = f"{get_settings().public_app_url.rstrip('/')}/performance?tab=incidents"
    if kind == "recovery":
        heading = f"{page} is fast again"
        lead = f"{page} ({route}) is back under its Warning limit for {company}. The incident is resolved."
    elif kind == "escalation":
        heading = f"{page} is still slow"
        lead = f"The incident for {page} ({route}) at {company} is still open after the escalation time."
    else:
        word = "Critical" if kind == "test" else LEVEL_WORD[kind]
        heading = f"{word}: {page} is slow"
        lead = (f"The slowest 5 of 100 opens of {page} ({route}) at {company} take {stats.fmt_ms(p95_ms)}, over the "
                f"{stats.fmt_ms(threshold_ms)} {word} limit, for several minutes in a row.")
    lines = [
        ("Slowest 5 of 100 opens (P95)", stats.fmt_ms(p95_ms)),
        ("Limit", stats.fmt_ms(threshold_ms)),
        ("Started", started.strftime("%d/%m/%Y %H:%M UTC")),
        ("Opens over the limit", str(affected)),
        ("Normally opens in", stats.fmt_ms(baseline_ms) if baseline_ms else "not enough history yet"),
        ("Suspected cause", cause or "no single cause found"),
    ]
    note = ("This is a test: the figures are a sample, nothing is wrong." if test else
            "Sent by Candihub's page performance monitor. PDF reports are not attached on this server; the figures "
            "are above and in the console.")
    text_body = "\n".join([lead, ""] + [f"{k}: {v}" for k, v in lines] + ["", f"Open the console: {link}", "", note])
    rows = "".join(f'<tr><td style="padding:4px 12px 4px 0;color:#56565e">{mailer.escape(k)}</td>'
                   f'<td style="padding:4px 0;font-weight:600">{mailer.escape(v)}</td></tr>' for k, v in lines)
    html = mailer.layout(heading,
                         f'<p style="margin:0 0 16px">{mailer.escape(lead)}</p>'
                         f'<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:14px;margin:0 0 16px">{rows}</table>'
                         f'<p style="margin:0"><a href="{mailer.escape(link)}" style="color:#0d8a7e;font-weight:600">Open page performance</a></p>',
                         note, preheader=lead)
    return subject, text_body, html


def _accounts(addresses: list[str]) -> dict[str, int]:
    """Active accounts among the recipients, by lower-cased address. A failed look-up sends to every address as
    before (as typed-in addresses), so an alert is never held back by it."""
    wanted = sorted({(a or "").strip().lower() for a in addresses if a})
    if not wanted:
        return {}
    try:
        with session_scope() as db:
            tenancy.bind(db, tenancy.SYSTEM)
            rows = db.execute(select(User.id, func.lower(User.email))
                              .where(func.lower(User.email).in_(wanted), User.is_active.is_(True)))
            return {email: int(uid) for uid, email in rows}
    except Exception:  # noqa: BLE001
        log.exception("could not look up the alert recipients' accounts; every address is sent to at once")
        return {}


def deliver(to: list[str], subject: str, text_body: str, html: str, *, alert: AlertEvent | None = None,
            test: bool = False) -> tuple[str, str | None]:
    """Send one message per recipient. Returns (delivery, error).

    A recipient with an account gets the alert as their Email settings say (``alert`` describes it): now, in their
    "Page speed" summary, or not at all; each counts as delivered. Other addresses, and test alerts, are sent now."""
    from app.services.email_gate import EventIn

    if not to:
        return "skipped", "No recipients: add Email IDs in Settings & Recipients"
    accounts = _accounts(to) if alert is not None and not test else {}
    errors: list[str] = []
    for addr in to:
        user_id = accounts.get((addr or "").strip().lower())
        event = None
        if user_id is not None and alert is not None:
            event = EventIn(dedupe_key=alert.dedupe_key, occurred_at=alert.occurred_at, details=dict(alert.details),
                            company_id=alert.company_id, subject_type="page", subject_id=alert.route[:80],
                            unique_key=f"{alert.company_id}:{alert.route}", link_path=CONSOLE_PATH)
        try:
            mailer.send_now(addr, subject, text_body, html, kind="perf.alert", user_id=user_id, event=event, test=test)
        except mailer.MailError as exc:
            errors.append(f"{addr}: {exc}")
        except Exception as exc:  # noqa: BLE001 - one bad address never stops the others
            errors.append(f"{addr}: {exc.__class__.__name__}")
    if errors:
        return "failed", "; ".join(errors)[:1000]
    return "sent", None


def _alert(db: Session, settings: dict, incident: PerfIncident, kind: str, now: datetime, cooldown: bool) -> None:
    company = db.get(Company, incident.company_id)
    page = stats.page_meta(incident.route, stats.page_settings(db))["name"]
    company_name = company.name if company else "a company"
    subject, text_body, html = message(kind, page, incident.route, company_name, incident.peak_p95_ms, incident.threshold_ms,
                                       incident.started_at, incident.affected_loads, incident.baseline_ms, incident.cause)
    to = recipients(db, settings, kind, incident.company_id, incident)
    cool = timedelta(minutes=settings["rules"]["cooldownMinutes"])
    last = db.execute(text("SELECT max(created_at) FROM perf_alerts WHERE company_id = :c AND route = :r AND delivery = 'sent'"),
                      {"c": incident.company_id, "r": incident.route}).scalar()
    if cooldown and last is not None and now - last < cool:
        delivery, error = "suppressed", "Inside the notification cooldown"
    else:
        alert = AlertEvent(dedupe_key=f"perf.alert:{incident.id}:{kind}", occurred_at=now, company_id=incident.company_id,
                           route=incident.route,
                           details={"alert": ALERT_WORD.get(kind, kind.title()), "page": page, "company": company_name,
                                    "p95": stats.fmt_ms(incident.peak_p95_ms)})
        delivery, error = deliver(to, subject, text_body, html, alert=alert)
    db.add(PerfAlert(incident_id=incident.id, company_id=incident.company_id, route=incident.route, kind=kind,
                     delivery=delivery, recipients=to, subject=subject, error=error, created_at=now))
    if kind in cfg.LEVELS:
        incident.levels_emailed = sorted(set(incident.levels_emailed or []) | {kind})
    if delivery == "sent":
        incident.last_email_at = now


def send_test(db: Session, settings: dict, now: datetime | None = None) -> dict[str, Any]:
    """A sample Critical alert to the saved recipients (never the form being edited). Recorded in the Alerts tab."""
    now = now or datetime.now(timezone.utc)
    to = recipients(db, settings, "test", None, None)
    subject, text_body, html = message("test", "Candidates", "/candidates", "Example company", 4600, 4000,
                                       now - timedelta(minutes=5), 12, 1200,
                                       "Add an index for candidates.select behind GET /api/candidates", test=True)
    delivery, error = deliver(to, subject, text_body, html, test=True)
    db.add(PerfAlert(kind="test", delivery=delivery, recipients=to, subject=subject, error=error, created_at=now))
    return {"delivery": delivery, "error": error, "recipients": to}
