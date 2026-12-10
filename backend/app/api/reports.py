# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports API (owner: B3, contract §4). Three routers, all registered in app/main.py:

* ``router``            /api/reports/...   signed-in: the super admin and developers only (403 for everyone else)
* ``public_api_router`` /api/r/...         no sign-in: the files behind a signed link (PDF, workbook)
* ``public_router``     /r/...             no sign-in: the shared report page and the stop page (server-rendered HTML,
                                            registered before the app's catch-all so it is never the SPA)

Signed-in routes: the session's tenant keeps every query inside its scope (row-level security): a developer works on
its own company's reports (``company_id`` = the company), the super admin on the platform's (``company_id`` NULL).
Another scope's report or run is 404. The super admin's read-only company view counts as an employee: 403
VIEW_READ_ONLY. Errors are ``{"detail", "code", "fields"?}``; 429 adds ``Retry-After``.

Public routes work in tenancy SYSTEM, take nothing but the signed token, set no cookie and create no session; the
page and the files say ``noindex`` and are never cached (parts 89-99). Rate limits per network address.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import tenancy
from app.models import AuditLog, Company, ScheduledReport, ScheduledReportRun, User
from app.reports import catalogue, links, send
from app.reports.model import (PERSONAL_SHEETS, PRODUCT, SCOPE_WORD,
                               ReportDefinition, ReportModel, to_json)
from app.reports.schedule import date_display, next_run, preview_period, previous_period, when_display, zone_label, zone_name
from app.reports.service import (AN_ADMIN, UNTITLED, can_use, definition_of, lookup, module,
                                 next_runs_out, owner_for_page, owner_viewer, report_detail, report_row, run_counts,
                                 run_detail, run_row, summary_line, utcnow, viewer_of)
from app.reports.validate import (is_name_taken_only, normalise, parse, resolve_recipients, scope_company_id,
                                  unavailable_parts, unavailable_sentence, validate)
from app.security import DB, CurrentUser, client_ip, viewing_company
from app.services import email_prefs, mailer, rate_limit
from app.services.audit import PLATFORM, audit

log = logging.getLogger("ats")

router = APIRouter(prefix="/reports", tags=["reports"])
public_api_router = APIRouter(prefix="/r", tags=["reports-public"])
public_router = APIRouter(prefix="/r", tags=["reports-public"], include_in_schema=False)

FORBIDDEN_TEXT = "Scheduled reports are for the super admin and a company's developers."
VIEW_TEXT = "Scheduled reports are not available in a read-only company view. Exit the company view to use them."
NOT_FOUND_TEXT = "This report does not exist, or it was deleted."
RUN_NOT_FOUND_TEXT = "This send does not exist."
FILE_GONE_TEXT = "This file is not kept any more: files are kept for 30 days after a send."
NOT_SAVED = "The report was not saved, because some answers need a change."
STALE_TEXT = ("This report was changed somewhere else after you opened it, so your changes were not saved. "
              "Reload it to see the latest version.")
NO_MAIL_TEXT = ("no outgoing mail server is set up. The super admin sets one up in Settings → Outgoing email.")
LINK_DEAD = "This link does not work."
PAGE_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'",
}
FILE_HEADERS = {"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
MIME = {"pdf": send.PDF_MIME, "xlsx": send.XLSX_MIME}


class ReportError(Exception):
    """A refusal or failure, answered as ``{"detail", "code", "fields"?}``."""

    def __init__(self, status: int, code: str, detail: str, fields: dict[str, str] | None = None,
                 headers: dict[str, str] | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.fields, self.headers = status, code, detail, fields, headers

    def response(self) -> JSONResponse:
        body: dict[str, Any] = {"detail": self.detail, "code": self.code}
        if self.fields:
            body["fields"] = self.fields
        return JSONResponse(body, status_code=self.status, headers=self.headers)


def _run(db: Session, user: Any, work: Callable[[], Any]) -> Any:
    """Check the person, run the work; turn a refusal into its JSON answer (nothing half-saved)."""
    try:
        if viewing_company(user) is not None:
            raise ReportError(403, "VIEW_READ_ONLY", VIEW_TEXT)
        if not can_use(user):
            raise ReportError(403, "FORBIDDEN", FORBIDDEN_TEXT)
        return work()
    except ReportError as exc:
        db.rollback()
        return exc.response()


def _limit(name: str, key: Any) -> None:
    try:
        rate_limit.take([(name, str(key), 1)])
    except rate_limit.RateLimited as exc:
        raise ReportError(429, "RATE_LIMITED", str(exc), headers={"Retry-After": str(exc.retry_after)}) from None


def _body(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ReportError(422, "VALIDATION", "The request could not be read: an object is expected.")
    return body


def _definition(body: dict[str, Any]) -> ReportDefinition:
    try:
        return normalise(parse(body.get("definition")))
    except ValueError as exc:
        raise ReportError(422, "VALIDATION", str(exc)) from None


def _flag(body: dict[str, Any], key: str, default: bool | None) -> bool | None:
    value = body.get(key, default)
    if value is not None and not isinstance(value, bool):
        raise ReportError(422, "VALIDATION", f"“{key}” is true or false.")
    return value


def _check(db: Session, user: User, d: ReportDefinition, *, report_id: int | None, require_recipients: bool,
           refused: str = NOT_SAVED) -> None:
    """The rules, answered with the contract's codes: UNAVAILABLE_PARTS (each part named), NAME_TAKEN, VALIDATION."""
    viewer = viewer_of(user)
    locked = unavailable_parts(viewer, d)
    if locked:
        sentence = unavailable_sentence(locked)
        raise ReportError(422, "UNAVAILABLE_PARTS", sentence, {"parts": sentence})
    errors = validate(db, viewer, d, report_id=report_id, require_recipients=require_recipients)
    if not errors:
        return
    if is_name_taken_only(errors, d):
        raise ReportError(409, "NAME_TAKEN", errors["name"], errors)
    raise ReportError(422, "VALIDATION", refused, errors)


def _report(db: Session, user: User, report_id: int) -> ScheduledReport:
    """A report of the person's own scope (row-level security), else 404."""
    r = db.get(ScheduledReport, report_id)
    if r is None or r.company_id != scope_company_id(viewer_of(user)):
        raise ReportError(404, "NOT_FOUND", NOT_FOUND_TEXT)
    return r


def _audit(db: Session, request: Request, user: User, action: str, report_id: int | None, details: dict[str, Any]):
    audit(db, user.id, action, "scheduled_report", report_id, details, client_ip(request))


def _apply(r: ScheduledReport, d: ReportDefinition) -> None:
    r.name, r.cadence, r.time_zone = d.name, d.schedule.cadence, zone_name(d.schedule.zone)
    r.definition, r.definition_version = to_json(d), d.version


def _take_over(r: ScheduledReport, user: User) -> None:
    """A stopped report turned on again belongs to whoever turned it on (decision 15, part 121)."""
    r.owner_id, r.owner_name = user.id, (user.full_name or user.email)[:200]
    r.stopped_reason, r.stopped_at = None, None


def _save(db: Session, r: ScheduledReport, d: ReportDefinition) -> None:
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        sentence = f"A report called “{d.name}” already exists."
        raise ReportError(409, "NAME_TAKEN", sentence, {"name": sentence}) from None


def _mail_note() -> dict[str, Any]:
    """The mail server's state in words (part 17: stated, never used to block a save)."""
    pool = mailer.servers()
    configured = any(not s.unreadable for s in pool)
    tested = False
    if configured:
        try:
            from app.db import session_scope
            from app.models import SmtpServer

            with session_scope() as s:
                tested = bool(s.execute(select(func.count(SmtpServer.id)).where(
                    SmtpServer.enabled.is_(True), SmtpServer.last_success_at.is_not(None))).scalar_one())
        except Exception:  # noqa: BLE001 - only the wording depends on it
            tested = False
    if not configured:
        note = ("No outgoing mail server is set up, so nothing can be sent yet. Reports can still be saved; the super "
                "admin sets a server up in Settings → Outgoing email.")
    elif not tested:
        note = "The mail server has not been tested yet. Send a test to check that reports arrive."
    else:
        note = None
    return {"configured": configured, "tested": tested, "note": note}


# ---------------------------------------------------------------- what the builder offers
def _default_zone(db: Session, user: User) -> str:
    try:
        return email_prefs.default_zone(db) or email_prefs.zone_for(db, user.id)
    except Exception:  # noqa: BLE001
        return "UTC"


@router.get("/options")
def options(user: CurrentUser, db: DB):
    def work():
        zone = zone_name(_default_zone(db, user))
        base = module("builder").options_out(db, viewer_of(user), zone)
        own = None
        if user.role != catalogue.TOP_ROLE and user.company_id is not None:
            c = db.get(Company, user.company_id)
            own = {"id": c.id, "name": c.name} if c is not None else None
        return {**base, "role": user.role, "scope_word": SCOPE_WORD, "product": PRODUCT, "products": [PRODUCT],
                "zone": zone, "zone_label": zone_label(zone, utcnow()), "own_company": own, "mail": _mail_note()}

    return _run(db, user, work)


# ---------------------------------------------------------------- pickers
def _people_counts(db: Session, ids: list[int]) -> dict[int, int]:
    if not ids:
        return {}
    rows = db.execute(select(User.company_id, func.count(User.id)).where(
        User.company_id.in_(ids), User.is_active.is_(True), User.role != catalogue.TOP_ROLE)
        .group_by(User.company_id)).all()
    return {int(cid): int(n) for cid, n in rows}


@router.get("/companies")
def companies(user: CurrentUser, db: DB, q: str = Query("", max_length=200), limit: int = Query(50, ge=1, le=500)):
    def work():
        stmt = select(Company)
        if user.role != catalogue.TOP_ROLE:
            stmt = stmt.where(Company.id == user.company_id)  # a developer has its own company only
        if q.strip():
            like = f"%{q.strip().lower()}%"
            stmt = stmt.where(or_(func.lower(Company.name).like(like), func.lower(Company.slug).like(like)))
        total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        rows = db.execute(stmt.order_by(func.lower(Company.name), Company.id).limit(limit)).scalars().all()
        people = _people_counts(db, [c.id for c in rows])
        return {"items": [{"id": c.id, "name": c.name, "slug": c.slug, "people": people.get(c.id, 0),
                           "active": c.is_active, "products": [PRODUCT]} for c in rows], "total": total}

    return _run(db, user, work)


def _left_dates(db: Session, user_ids: list[int]) -> dict[int, date]:
    """When each account was switched off: the latest audit entry that switched it off."""
    if not user_ids:
        return {}
    rows = db.execute(select(AuditLog.entity_id, func.max(AuditLog.created_at)).where(
        AuditLog.action == "user.updated", AuditLog.entity_type == "user",
        AuditLog.entity_id.in_([str(i) for i in user_ids]), AuditLog.details["is_active"].astext == "false")
        .group_by(AuditLog.entity_id)).all()
    return {int(eid): at.date() for eid, at in rows if eid and eid.isdigit()}


@router.get("/companies/{company_id}/people")
def people(company_id: int, user: CurrentUser, db: DB, q: str = Query("", max_length=200), left: bool = False):
    def work():
        if user.role != catalogue.TOP_ROLE and company_id != user.company_id:
            raise ReportError(404, "NOT_FOUND", "This company does not exist.")
        if db.get(Company, company_id) is None:
            raise ReportError(404, "NOT_FOUND", "This company does not exist.")
        stmt = select(User).where(User.company_id == company_id, User.role != catalogue.TOP_ROLE)
        if not left:
            stmt = stmt.where(User.is_active.is_(True))
        if q.strip():
            stmt = stmt.where(func.lower(User.full_name).like(f"%{q.strip().lower()}%"))  # names only, never e-mails
        total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        rows = db.execute(stmt.order_by(func.lower(User.full_name), User.id).limit(500)).scalars().all()
        gone = _left_dates(db, [u.id for u in rows if not u.is_active])
        return {"items": [{"id": u.id, "name": u.full_name, "role": u.role,
                           "status": "active" if u.is_active else "switched_off",
                           "joined": u.created_at.date().isoformat() if u.created_at else None,
                           "left_at": gone[u.id].isoformat() if u.id in gone else None} for u in rows],
                "total": total}

    return _run(db, user, work)


@router.get("/recipients")
def recipients(user: CurrentUser, db: DB, q: str = Query("", max_length=200)):
    def work():
        stmt = select(User).where(User.is_active.is_(True))
        if user.role != catalogue.TOP_ROLE:
            stmt = stmt.where(User.company_id == user.company_id)
        if q.strip():
            like = f"%{q.strip().lower()}%"
            stmt = stmt.where(or_(func.lower(User.full_name).like(like), func.lower(User.email).like(like)))
        rows = db.execute(stmt.order_by(func.lower(User.full_name), User.id).limit(20)).scalars().all()
        return {"items": [{"user_id": u.id, "name": u.full_name, "address": u.email.lower()} for u in rows]}

    return _run(db, user, work)


# ---------------------------------------------------------------- the list and one report
STATES = ("all", "on", "off", "stopped")


@router.get("")
def list_reports(user: CurrentUser, db: DB, q: str = Query("", max_length=200), state: str = Query("all", max_length=10)):
    def work():
        if state not in STATES:
            raise ReportError(422, "VALIDATION", "Choose all, on, off or stopped.", {"state": "Choose all, on, off or stopped."})
        stmt = select(ScheduledReport).where(ScheduledReport.company_id.is_(None) if scope_company_id(viewer_of(user)) is None
                                             else ScheduledReport.company_id == user.company_id)
        if q.strip():
            stmt = stmt.where(func.lower(ScheduledReport.name).like(f"%{q.strip().lower()}%"))
        rows = db.execute(stmt.order_by(func.lower(ScheduledReport.name), ScheduledReport.id)).scalars().all()
        counts = {"all": len(rows), "on": 0, "off": 0, "stopped": 0}
        items = []
        for r in rows:
            row = report_row(db, r, user)
            counts[row["state"]] += 1
            if state in ("all", row["state"]):
                items.append(row)
        return {"items": items, "counts": counts}

    return _run(db, user, work)


@router.post("")
def create_report(request: Request, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_write", user.id)
        b = _body(body)
        d, enabled = _definition(b), _flag(b, "enabled", True)
        viewer = viewer_of(user)
        resolve_recipients(db, viewer, d)
        _check(db, user, d, report_id=None, require_recipients=bool(enabled))
        now = utcnow()
        r = ScheduledReport(company_id=scope_company_id(viewer), owner_id=user.id,
                            owner_name=(user.full_name or user.email)[:200], enabled=bool(enabled),
                            next_run_at=next_run(d.schedule, now) if enabled else None)
        _apply(r, d)
        db.add(r)
        _save(db, r, d)
        _audit(db, request, user, "report.created", r.id,
               {"name": r.name, "enabled": r.enabled, "parts": len(d.parts), "sheets": len(d.sheets),
                "recipients": len(d.recipients), "cadence": r.cadence})
        db.commit()
        db.refresh(r)
        return JSONResponse(report_detail(db, r, user, now), status_code=201)

    return _run(db, user, work)


@router.get("/runs")
def runs(user: CurrentUser, db: DB, report_id: int | None = Query(None, ge=1), limit: int = Query(25, ge=1, le=100),
         offset: int = Query(0, ge=0, le=1_000_000)):
    def work():
        scope = scope_company_id(viewer_of(user))
        stmt = select(ScheduledReportRun).where(ScheduledReportRun.company_id.is_(None) if scope is None
                                                else ScheduledReportRun.company_id == scope)
        if report_id is not None:
            stmt = stmt.where(ScheduledReportRun.report_id == report_id)
        total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
        rows = db.execute(stmt.order_by(ScheduledReportRun.created_at.desc(), ScheduledReportRun.id.desc())
                          .limit(limit).offset(offset)).scalars().all()
        counts = run_counts(db, [r.id for r in rows])
        return {"items": [run_row(r, counts[r.id]) for r in rows], "total": total}

    return _run(db, user, work)


def _run_of(db: Session, user: User, run_id: int) -> ScheduledReportRun:
    run = db.get(ScheduledReportRun, run_id)
    if run is None or run.company_id != scope_company_id(viewer_of(user)):
        raise ReportError(404, "NOT_FOUND", RUN_NOT_FOUND_TEXT)
    return run


@router.get("/runs/{run_id}")
def run_one(run_id: int, user: CurrentUser, db: DB):
    return _run(db, user, lambda: run_detail(db, _run_of(db, user, run_id)))


def _attachment_name(name: str) -> str:
    ascii_name = name.encode("ascii", "ignore").decode("ascii").replace('"', "") or "report"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


@router.get("/runs/{run_id}/files/{kind}")
def run_file(run_id: int, kind: str, user: CurrentUser, db: DB):
    def work():
        if kind not in MIME:
            raise ReportError(404, "NOT_FOUND", FILE_GONE_TEXT)
        run = _run_of(db, user, run_id)
        col = ScheduledReportRun.pdf_data if kind == "pdf" else ScheduledReportRun.xlsx_data
        data = db.execute(select(col).where(ScheduledReportRun.id == run.id)).scalar()
        name = run.pdf_name if kind == "pdf" else run.xlsx_name
        if data is None or run.files_purged_at is not None or not name:
            raise ReportError(404, "NOT_FOUND", FILE_GONE_TEXT)
        return Response(bytes(data), media_type=MIME[kind], headers={"Content-Disposition": _attachment_name(name)})

    return _run(db, user, work)


@router.get("/{report_id}")
def get_report(report_id: int, user: CurrentUser, db: DB):
    return _run(db, user, lambda: report_detail(db, _report(db, user, report_id), user))


def _stamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ReportError(422, "VALIDATION", "The report's last-changed time is missing. Reload the report.")
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ReportError(422, "VALIDATION", "The report's last-changed time could not be read. Reload the report.") from None
    if at.tzinfo is None:
        raise ReportError(422, "VALIDATION", "The report's last-changed time could not be read. Reload the report.")
    return at


@router.put("/{report_id}")
def update_report(report_id: int, request: Request, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_write", user.id)
        b = _body(body)
        r = _report(db, user, report_id)
        if _stamp(b.get("updated_at")) != r.updated_at:
            raise ReportError(409, "STALE", STALE_TEXT)
        d, asked = _definition(b), _flag(b, "enabled", None)
        enabled = r.enabled if asked is None else asked
        viewer = viewer_of(user)
        resolve_recipients(db, viewer, d)
        _check(db, user, d, report_id=r.id, require_recipients=bool(enabled))
        before = definition_of(r)
        was_on, now = r.enabled, utcnow()
        changed = sorted(k for k, v in to_json(d).items() if to_json(before).get(k) != v)
        _apply(r, d)
        if enabled and not was_on:
            if r.stopped_reason is not None or r.owner_id is None:
                _take_over(r, user)
            r.enabled, r.next_run_at = True, next_run(d.schedule, now)
        elif enabled:
            if "schedule" in changed or r.next_run_at is None:
                r.next_run_at = next_run(d.schedule, now)
        else:
            r.enabled, r.next_run_at = False, None
        _save(db, r, d)
        if changed:
            _audit(db, request, user, "report.updated", r.id, {"name": r.name, "changed": changed})
        if was_on != r.enabled:
            _audit(db, request, user, "report.enabled" if r.enabled else "report.disabled", r.id, {"name": r.name})
        db.commit()
        db.refresh(r)
        return report_detail(db, r, user, now)

    return _run(db, user, work)


@router.delete("/{report_id}")
def delete_report(report_id: int, request: Request, user: CurrentUser, db: DB):
    def work():
        _limit("report_write", user.id)
        r = _report(db, user, report_id)
        _audit(db, request, user, "report.deleted", r.id, {"name": r.name})
        db.delete(r)  # its sends stay in Sent history (report_id becomes NULL, the name is kept), part 21
        db.commit()
        return Response(status_code=204)

    return _run(db, user, work)


def _copy_name(db: Session, user: User, name: str) -> str:
    base = f"Copy of {name}"
    viewer = viewer_of(user)
    from app.reports.validate import name_taken

    for n in range(1, 200):
        suffix = "" if n == 1 else f" ({n})"
        candidate = base[:120 - len(suffix)].rstrip() + suffix
        if not name_taken(db, viewer, candidate, None):
            return candidate
    raise ReportError(409, "NAME_TAKEN", f"A report called “{base}” already exists.")


@router.post("/{report_id}/duplicate")
def duplicate_report(report_id: int, request: Request, user: CurrentUser, db: DB):
    def work():
        _limit("report_write", user.id)
        r = _report(db, user, report_id)
        d = definition_of(r)  # the company choice is copied with everything else (part 163)
        d.name = _copy_name(db, user, r.name)
        copy = ScheduledReport(company_id=r.company_id, owner_id=user.id, owner_name=(user.full_name or user.email)[:200],
                               enabled=False, next_run_at=None)
        _apply(copy, d)
        db.add(copy)
        _save(db, copy, d)
        _audit(db, request, user, "report.duplicated", copy.id, {"name": copy.name, "from": r.id})
        db.commit()
        db.refresh(copy)
        return JSONResponse(report_detail(db, copy, user), status_code=201)

    return _run(db, user, work)


def _refused(name: str, what: str, errors: dict[str, str]) -> str:
    """A refusal, not a failure (part 61): what was not done, because of which rule, and what clears it."""
    return f"“{name}” was not {what}, because it is not ready to send. {next(iter(errors.values()))}"


@router.post("/{report_id}/enabled")
def set_enabled(report_id: int, request: Request, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_write", user.id)
        b = _body(body)
        on = _flag(b, "enabled", None)
        if on is None:
            raise ReportError(422, "VALIDATION", "Say whether the report is on or off.")
        r = _report(db, user, report_id)
        if on == r.enabled:
            return report_row(db, r, user)
        if on:
            d = definition_of(r)
            try:
                _check(db, user, d, report_id=r.id, require_recipients=True)
            except ReportError as exc:
                if exc.fields:
                    exc.detail = _refused(r.name, "turned on", exc.fields)
                raise
            if r.stopped_reason is not None or r.owner_id is None:
                _take_over(r, user)  # re-checks the owner: whoever turns it on owns it now
            r.enabled, r.next_run_at = True, next_run(d.schedule, utcnow())
        else:
            r.enabled, r.next_run_at = False, None
        _audit(db, request, user, "report.enabled" if on else "report.disabled", r.id, {"name": r.name})
        db.commit()
        db.refresh(r)
        return report_row(db, r, user)

    return _run(db, user, work)


@router.post("/{report_id}/send-now")
def send_now(report_id: int, request: Request, user: CurrentUser, db: DB):
    def work():
        r = _report(db, user, report_id)
        _limit("report_send_now", user.id)
        if not mailer.is_configured():
            raise ReportError(409, "NO_MAIL_SERVER", f"“{r.name}” was not sent, because {NO_MAIL_TEXT}")
        d = definition_of(r)
        try:
            _check(db, user, d, report_id=r.id, require_recipients=True)
        except ReportError as exc:
            if exc.fields:
                exc.detail = _refused(r.name, "sent", exc.fields)
            raise
        owner = owner_viewer(db, r)
        if owner is None:
            raise ReportError(409, "OWNER_GONE", f"“{r.name}” was not sent, because the person who set it up no longer "
                                                 "has an account. Turn it on to take it over, then send it.")
        run = send.start_run(db, r, d, "send_now", owner, None)
        run.created_by = user.id
        _audit(db, request, user, "report.send_now", r.id, {"name": r.name, "run_id": run.id,
                                                             "recipients": len(d.recipients)})
        db.commit()
        send.run_detached(run.id)  # at once; the sweep is the fallback (contract §4.2)
        return JSONResponse({"run_id": run.id}, status_code=202)

    return _run(db, user, work)


# ---------------------------------------------------------------- test, preview and the size check
def _form(db: Session, user: User, body: Any) -> ReportDefinition:
    d = _definition(_body(body))
    resolve_recipients(db, viewer_of(user), d)
    return d


def _built(db: Session, user: User, d: ReportDefinition, kind: str = "preview") -> tuple[ReportModel, Any, datetime]:
    """The preview's model (the same builder as a send, part 23), its period and its send time."""
    viewer = viewer_of(user)
    now = utcnow()
    period, send_at = preview_period(d.schedule, now)
    builder = module("builder")
    ctx = builder.BuildContext(definition=d, viewer=viewer, kind=kind, period=period,
                               previous=previous_period(period, d.schedule.cadence) if d.compare else None,
                               now=now, zone=zone_name(d.schedule.zone))
    return builder.build_report(db, ctx), period, send_at


def _drop_locked(user: User, d: ReportDefinition) -> list[str]:
    """Parts this role cannot carry are never built, whatever was posted (part 157: "the sender ignores them")."""
    locked = unavailable_parts(viewer_of(user), d)
    d.parts = [k for k in d.parts if catalogue.allowed(user.role, k)]
    return locked


@router.post("/test")
def send_test(request: Request, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_test", user.id)
        d = _form(db, user, body)
        viewer = viewer_of(user)
        locked = unavailable_parts(viewer, d)
        if locked:
            sentence = unavailable_sentence(locked)
            raise ReportError(422, "UNAVAILABLE_PARTS", sentence, {"parts": sentence})
        errors = {k: v for k, v in validate(db, viewer, d, report_id=None, require_recipients=False,
                                            check_name=False).items()
                  if k != "name" and not k.startswith("recipients")}  # a test goes to you, with or without a name
        if errors:
            raise ReportError(422, "VALIDATION", "The test was not sent, because some answers need a change.", errors)
        if not mailer.is_configured():
            raise ReportError(409, "NO_MAIL_SERVER", f"The test was not sent, because {NO_MAIL_TEXT}")
        if not d.name:
            d.name = UNTITLED
        run = send.start_run(db, None, d, "test", viewer, None, to=user.email)
        db.commit()
        run_id = run.id
        try:
            send.send_run(db, run_id, definition=d, viewer=viewer)
        except send.BuildFailed:
            return JSONResponse({"detail": "The test could not be made. The reason is in the server log.",
                                 "code": "BUILD_FAILED"}, status_code=500)
        db.expire_all()
        run = db.get(ScheduledReportRun, run_id)
        if run is None or run.status != "sent":
            error = (run.reason if run is not None else None) or "The test could not be sent."
            if mailer.NO_SERVER in error:
                raise ReportError(409, "NO_MAIL_SERVER", f"The test was not sent, because {NO_MAIL_TEXT}")
            raise ReportError(502, "SEND_FAILED", error)  # the server's own words
        _audit(db, request, user, "report.test_sent", None, {"run_id": run_id, "name": run.report_name})
        db.commit()
        return {"run_id": run_id, "to": user.email, "status": run.status}

    return _run(db, user, work)


def _warnings(d: ReportDefinition, mail: dict[str, Any]) -> list[str]:
    out = []
    outside = [r for r in d.recipients if r.user_id is None]
    if outside and any(s in PERSONAL_SHEETS for s in d.sheets):
        n = len(outside)
        out.append(f"This report includes team members' names, and {n} recipient{'s are' if n != 1 else ' is'} not "
                   "a Candihub account of this company.")
    if mail.get("note"):
        out.append(mail["note"])
    return out


@router.post("/preview")
def preview(user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_preview", user.id)
        b = _body(body)
        d = _form(db, user, body)
        viewer = viewer_of(user)
        report_id = b.get("report_id") if isinstance(b.get("report_id"), int) else None
        errors = validate(db, viewer, d, report_id=report_id, check_name=report_id is not None)
        locked = _drop_locked(user, d)
        if locked:
            errors["parts"] = unavailable_sentence(locked)
        shown = d
        if not d.name:
            shown = normalise(d)
            shown.name = UNTITLED
        model, period, send_at = _built(db, user, shown)
        subject = module("subject").subject_for(shown, period=period, send_at=send_at,
                                                single_company=model.single_company, test=False)
        email = module("email").render_email(model, subject=subject.text, recipient_name=viewer.name or None,
                                             links=None, attached=d.formats.attach, test=False, schedule=d.schedule)
        mail = _mail_note()
        return {
            "subject": subject.text, "people_will_see": subject.people_will_see,
            "subject_notes": list(subject.notes) + ([subject.cadence_notice] if subject.cadence_notice else []),
            "summary_line": summary_line(d, owner_name=user.full_name, by_you=True),
            "next_runs": next_runs_out(d, utcnow()), "period_label": period.label,
            "email_html": email.html, "email_text": email.text,
            "workbook_html": module("page").render_workbook_html(model),
            "model": to_json(model), "attach_ok": bool(d.formats.attach), "warnings": _warnings(d, mail),
            "errors": errors,
        }

    return _run(db, user, work)


@router.post("/preview/pdf")
def preview_pdf(user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_preview", user.id)
        d = _form(db, user, body)
        if not d.formats.pdf:
            sentence = "The PDF is off for this report. Tick PDF in step 4 to see it."
            raise ReportError(422, "VALIDATION", sentence, {"formats": sentence})
        _drop_locked(user, d)
        if not d.name:
            d.name = UNTITLED
        model, _period, _at = _built(db, user, d)
        pdf = module("pdf").render_pdf(model)
        name = module("subject").file_names(model)[0]
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": _attachment_name(name).replace("attachment", "inline", 1)})

    return _run(db, user, work)


@router.post("/login-size")
def login_size(user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _limit("report_size_check", user.id)
        d = _form(db, user, body)
        _drop_locked(user, d)
        viewer = viewer_of(user)
        now = utcnow()
        period, _at = preview_period(d.schedule, now)
        builder = module("builder")
        ctx = builder.BuildContext(definition=d, viewer=viewer, kind="preview", period=period,
                                   previous=None, now=now, zone=zone_name(d.schedule.zone))
        return builder.login_size(db, ctx)  # one count query (parts 179, 188)

    return _run(db, user, work)


# ---------------------------------------------------------------- the public page, its files and the stop link
def _public(db: Session) -> None:
    tenancy.bind(db, tenancy.SYSTEM)


def _ip(request: Request) -> str:
    return f"ip:{client_ip(request) or 'unknown'}"


def _too_many_page(exc: rate_limit.RateLimited) -> HTMLResponse:
    html = ("<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\"><meta name=\"robots\" content=\"noindex\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Too many requests</title>"
            "</head><body style=\"font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0c0c0e;"
            "background:#f1f1f2;margin:0;padding:48px 20px\"><div style=\"max-width:520px;margin:0 auto;"
            "background:#fff;border:1px solid #e6e6e8;border-radius:8px;padding:28px\">"
            f"<h1 style=\"font-size:20px;margin:0 0 12px\">Too many requests</h1><p style=\"margin:0;color:#56565e\">"
            f"{mailer.escape(str(exc))}.</p></div></body></html>")
    return HTMLResponse(html, status_code=429, headers={**PAGE_HEADERS, "Retry-After": str(exc.retry_after)})


def _page_links(run: ScheduledReportRun, address: str) -> Any:
    return module("page").PageLinks(
        pdf=links.file_url(run.id, address, "pdf") if run.pdf_size else None,
        xlsx=links.file_url(run.id, address, "xlsx") if run.xlsx_size else None,
        stop=links.stop_url(run.id, address), sign_in=links.sign_in_url())


@public_router.get("/s/{token}", response_class=HTMLResponse)
def stop_page(token: str, request: Request, db: DB):
    try:
        rate_limit.take([("report_stop", _ip(request), 1)])
    except rate_limit.RateLimited as exc:
        return _too_many_page(exc)
    _public(db)
    found = lookup(db, token, ("stop",))
    page = module("page")
    if found.face == "invalid" or found.run is None:
        html = page.render_stop_page(state="invalid", report_name=None, action_url=None)
    elif found.face == "stopped":
        html = page.render_stop_page(state="stopped", report_name=found.run.report_name, action_url=None)
    else:  # live or past the page's window: stopping always works
        html = page.render_stop_page(state="confirm", report_name=found.run.report_name, action_url=f"/r/s/{token}")
    return HTMLResponse(html, headers=PAGE_HEADERS)


@public_router.post("/s/{token}", response_class=HTMLResponse)
def stop(token: str, request: Request, db: DB):
    """Stops this one report for this one address (part 20): the delivery is marked, the address leaves the report's
    list, and the reader is told. Nothing else changes; a repeated press says the same."""
    try:
        rate_limit.take([("report_stop", _ip(request), 1)])
    except rate_limit.RateLimited as exc:
        return _too_many_page(exc)
    _public(db)
    found = lookup(db, token, ("stop",))
    page = module("page")
    if found.face == "invalid" or found.run is None or found.delivery is None:
        return HTMLResponse(page.render_stop_page(state="invalid", report_name=None, action_url=None),
                            headers=PAGE_HEADERS)
    run, delivery, report = found.run, found.delivery, found.report
    now = utcnow()
    if delivery.stopped_at is None:
        delivery.stopped_at = now
    removed = False
    if report is not None:
        definition = dict(report.definition or {})
        before = list(definition.get("recipients") or [])
        kept = [r for r in before if not (isinstance(r, dict)
                                          and links.recipient_key(str(r.get("address") or "")) == delivery.recipient_key)]
        if len(kept) != len(before):
            definition["recipients"] = kept
            report.definition = definition
            removed = True
    if removed or found.face != "stopped":
        audit(db, None, "report.stopped_by_recipient", "scheduled_report", run.report_id,
              {"name": run.report_name, "run_id": run.id,
               **({"user_id": delivery.user_id} if delivery.user_id is not None else {})},
              company_id=run.company_id if run.company_id is not None else PLATFORM)
    db.commit()
    return HTMLResponse(page.render_stop_page(state="stopped", report_name=run.report_name, action_url=None),
                        headers=PAGE_HEADERS)


@public_router.get("/{token}", response_class=HTMLResponse)
def shared_page(token: str, request: Request, db: DB):
    """The send as it was sent, from its snapshot (parts 89-99). Forged, unknown or deleted links get the expired face."""
    try:
        rate_limit.take([("report_public_page", _ip(request), 1)])
    except rate_limit.RateLimited as exc:
        return _too_many_page(exc)
    _public(db)
    found = lookup(db, token, ("page",))
    page = module("page")
    sign_in = page.PageLinks(pdf=None, xlsx=None, stop="", sign_in=links.sign_in_url())
    if found.face == "invalid" or found.run is None:
        html = page.render_page(None, face="expired", recipient=None, sent_at_display=None, expires_on_display=None,
                                owner_name=None, links=sign_in)
        return HTMLResponse(html, headers=PAGE_HEADERS)
    run, zone = found.run, found.zone
    owner = owner_for_page(db, found)
    sent = when_display(found.sent_at, zone) if found.sent_at else None
    expires = date_display(found.expires_at, zone) if found.expires_at else None
    snapshot = None
    if found.face == "live":
        snapshot = db.execute(select(ScheduledReportRun.snapshot).where(ScheduledReportRun.id == run.id)).scalar()
        if snapshot is None:
            found.face = "expired"
    if found.face != "live":  # no figure and no download (part 95)
        html = page.render_page(None, face=found.face, recipient=None, sent_at_display=sent, expires_on_display=expires,
                                owner_name=owner, links=sign_in)
        return HTMLResponse(html, headers=PAGE_HEADERS)
    model = ReportModel.from_json(snapshot)
    if owner == AN_ADMIN:
        model.owner_name = AN_ADMIN  # the owner's account is gone: every sentence names "An admin" (121)
    schedule = None
    if found.report is not None:
        try:
            schedule = definition_of(found.report).schedule
        except ValueError:
            schedule = None
    html = page.render_page(model, face="live", recipient=found.delivery.address if found.delivery else None,
                            sent_at_display=sent, expires_on_display=expires, owner_name=owner,
                            links=_page_links(run, found.delivery.address if found.delivery else ""), schedule=schedule)
    return HTMLResponse(html, headers=PAGE_HEADERS)


@public_api_router.get("/f/{token}")
def shared_file(token: str, request: Request, db: DB):
    """One file of a send, behind its own signed link (a page token never opens a file, part 90)."""
    try:
        rate_limit.take([("report_public_file", _ip(request), 1)])
    except rate_limit.RateLimited as exc:
        return PlainTextResponse(f"{exc}.", status_code=429,
                                 headers={**FILE_HEADERS, "Retry-After": str(exc.retry_after)})
    _public(db)
    found = lookup(db, token, ("pdf", "xlsx"))
    if found.face != "live" or found.run is None or found.purpose not in MIME:
        return PlainTextResponse(LINK_DEAD, status_code=404, headers=FILE_HEADERS)
    kind = found.purpose
    col = ScheduledReportRun.pdf_data if kind == "pdf" else ScheduledReportRun.xlsx_data
    data = db.execute(select(col).where(ScheduledReportRun.id == found.run.id)).scalar()
    name = found.run.pdf_name if kind == "pdf" else found.run.xlsx_name
    if data is None or not name:
        return PlainTextResponse(LINK_DEAD, status_code=404, headers=FILE_HEADERS)
    return Response(bytes(data), media_type=MIME[kind],
                    headers={**FILE_HEADERS, "Content-Disposition": _attachment_name(name)})
