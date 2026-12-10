# featureos:scheduled-reports-module@1.0.10
"""What the scheduled-reports API and job share (owner: B3, contract §4): who is asking (the Viewer), whether a
report's owner can still send it (part 121), the rows and details the screens get, and the public link's answer
(which face the shared page shows, parts 93-95).

The builder (B1, app/reports/builder.py) and the outputs (B2, app/reports/words.py, subject.py, email.py, pdf.py,
xlsx.py, page.py) are imported when first used, never at import time: the API module is loaded when the app starts,
and a report problem must never stop the app from starting.
"""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import ModuleType
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Company, ScheduledReport, ScheduledReportDelivery, ScheduledReportRun, User
from app.reports import catalogue, links
from app.reports.model import LINK_WINDOW_DAYS, ReportDefinition, ScheduleDef, to_json
from app.reports.schedule import next_runs, period_between, when_display, zone_name
from app.reports.validate import normalise

if TYPE_CHECKING:
    from app.reports.builder import Viewer

log = logging.getLogger("ats")

OWNER_GONE = "The person who set this report up no longer has an account, so it stopped."
AN_ADMIN = "An admin"
UNTITLED = "Untitled report"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(at: datetime | None) -> str | None:
    return at.astimezone(timezone.utc).isoformat() if at is not None else None


# ---------------------------------------------------------------- B1 and B2, loaded when first used
def module(name: str) -> ModuleType:
    """``app.reports.<name>`` (builder, words, subject, email, pdf, xlsx, page)."""
    return importlib.import_module(f"app.reports.{name}")


def make_viewer(user_id: int | None, role: str, company_id: int | None, name: str) -> "Viewer":
    return module("builder").Viewer(user_id=user_id, role=role, company_id=company_id if role != catalogue.TOP_ROLE else None,
               name=name or "")


def viewer_of(user: User) -> "Viewer":
    """The signed-in person, for the preview, a test and the rules (the super admin has no company)."""
    return make_viewer(user.id, user.role, user.company_id, user.full_name)


def can_use(user: User) -> bool:
    """The page exists for the super admin and a company's developer (part 4); everyone else gets 403."""
    return user.role in catalogue.REPORT_ROLES and getattr(user, "viewing_company", None) is None


# ---------------------------------------------------------------- the owner (parts 121, 122)
def owner_problem(db: Session, owner_id: int | None, company_id: int | None) -> str | None:
    """Why the owner can no longer send the report (missing, switched off, out of the company, no longer a
    super admin or developer), or None: B1's one rule (people.owner_problem, contract §5)."""
    return module("people").owner_problem(db, owner_id, company_id)


def owner_viewer(db: Session, report: ScheduledReport) -> "Viewer | None":
    """The owner, as the builder sees them for a send ("sends with their access", part 121); None when gone."""
    if owner_problem(db, report.owner_id, report.company_id) is not None:
        return None
    owner = db.get(User, report.owner_id)
    if owner is None:
        return None
    return make_viewer(owner.id, owner.role, report.company_id if owner.role != catalogue.TOP_ROLE else None,
                       owner.full_name)


# ---------------------------------------------------------------- definitions
def definition_of(report: ScheduledReport) -> ReportDefinition:
    """The saved definition, normalised: a part that no longer exists is dropped on load, never an error (22)."""
    return normalise(ReportDefinition.from_json(report.definition or {}))


def saved_parts(report: ScheduledReport) -> list[str]:
    """The part keys as saved, unknown ones included and in tick order, so the builder can say in the e-mail that a
    part no longer exists (part 22). Everything else reads :func:`definition_of`, where they are already dropped."""
    raw = (report.definition or {}).get("parts") if isinstance(report.definition, dict) else None
    out: list[str] = []
    for key in raw if isinstance(raw, list) else []:
        if isinstance(key, str) and key.strip() and key.strip() not in out:
            out.append(key.strip()[:60])
    return out


def state_of(report: ScheduledReport) -> str:
    if report.enabled:
        return "on"
    return "stopped" if report.stopped_reason else "off"


def schedule_words(s: ScheduleDef) -> str:
    return module("words").schedule_words(s)


def summary_line(d: ReportDefinition, *, owner_name: str, by_you: bool) -> str:
    """The row's one sentence (part 56), from B2's one function, so the list and the editor cannot disagree."""
    companies = len(d.companies) if d.mode == "companies" else 0
    picked = sum(len(c.people) for c in d.companies if isinstance(c.people, list)) if d.mode == "companies" else 0
    return module("words").summary_line(d, owner_name=owner_name, by_you=by_you, companies=companies,
                                       people_picked=picked)


def next_runs_out(d: ReportDefinition, now: datetime, count: int = 3) -> list[dict[str, str]]:
    zone = zone_name(d.schedule.zone)
    try:
        runs = next_runs(d.schedule, now, count)
    except (ValueError, KeyError):
        runs = []
    return [{"at": iso(r) or "", "display": when_display(r, zone)} for r in runs]


def _company_ref(db: Session, company_id: int | None) -> dict[str, Any] | None:
    if company_id is None:
        return None
    c = db.get(Company, company_id)
    return {"id": c.id, "name": c.name} if c is not None else None


def report_row(db: Session, report: ScheduledReport, user: User) -> dict[str, Any]:
    """A ReportRow (frontend/src/lib/reports.ts)."""
    try:
        d = definition_of(report)
    except ValueError:
        d = ReportDefinition(name=report.name)
    mine = report.owner_id == user.id
    zone = zone_name(report.time_zone)
    return {
        "id": report.id, "name": report.name, "enabled": report.enabled, "state": state_of(report),
        "stopped_reason": report.stopped_reason, "cadence": report.cadence, "schedule_words": schedule_words(d.schedule),
        "next_run_at": iso(report.next_run_at),
        "next_run_display": when_display(report.next_run_at, zone) if report.next_run_at else None,
        "last_run_at": iso(report.last_run_at), "last_status": report.last_status,
        "summary_line": summary_line(d, owner_name=report.owner_name, by_you=mine),
        "recipients": len(d.recipients), "owner_name": report.owner_name, "mine": mine,
        "company": _company_ref(db, report.company_id), "updated_at": iso(report.updated_at),
    }


def report_detail(db: Session, report: ScheduledReport, user: User, now: datetime | None = None) -> dict[str, Any]:
    """A ReportDetail: the saved definition (normalised), its next three sends and its one-line summary."""
    d = definition_of(report)
    mine = report.owner_id == user.id
    return {
        "id": report.id, "enabled": report.enabled, "state": state_of(report), "stopped_reason": report.stopped_reason,
        "owner_name": report.owner_name, "definition": to_json(d),
        "next_runs": next_runs_out(d, now or utcnow()),
        "summary_line": summary_line(d, owner_name=report.owner_name, by_you=mine),
        "created_at": iso(report.created_at), "updated_at": iso(report.updated_at),
    }


# ---------------------------------------------------------------- sent history
def run_counts(db: Session, run_ids: list[int]) -> dict[int, dict[str, int]]:
    out = {rid: {"sent": 0, "failed": 0, "skipped": 0, "stopped": 0, "total": 0} for rid in run_ids}
    if not run_ids:
        return out
    rows = db.execute(
        select(ScheduledReportDelivery.run_id, ScheduledReportDelivery.status,
               func.count(ScheduledReportDelivery.id), func.count(ScheduledReportDelivery.stopped_at))
        .where(ScheduledReportDelivery.run_id.in_(run_ids))
        .group_by(ScheduledReportDelivery.run_id, ScheduledReportDelivery.status)).all()
    for rid, status, n, stopped in rows:
        c = out[rid]
        c["total"] += n
        c["stopped"] += stopped
        if status in ("sent", "failed", "skipped"):
            c[status] += n
    return out


def period_label(run: ScheduledReportRun) -> str | None:
    if run.period_start is None or run.period_end is None:
        return None
    return period_between(run.period_start, run.period_end, run.time_zone or "UTC").label


def run_row(run: ScheduledReportRun, counts: dict[str, int]) -> dict[str, Any]:
    """A RunRow."""
    kept = run.files_purged_at is None
    return {
        "id": run.id, "report_id": run.report_id, "report_name": run.report_name, "kind": run.kind,
        "status": run.status, "reason": run.reason, "period_label": period_label(run), "subject": run.subject,
        "created_at": iso(run.created_at), "finished_at": iso(run.finished_at), "recipients": counts,
        "files": {"pdf": bool(run.pdf_size) and kept, "xlsx": bool(run.xlsx_size) and kept},
        "attached": run.attached, "files_kept": kept,
    }


def run_detail(db: Session, run: ScheduledReportRun) -> dict[str, Any]:
    """A RunDetail: the row, the covers line and one line per recipient (the author's own Sent history)."""
    deliveries = db.execute(select(ScheduledReportDelivery).where(ScheduledReportDelivery.run_id == run.id)
                            .order_by(ScheduledReportDelivery.id)).scalars().all()
    return {
        **run_row(run, run_counts(db, [run.id])[run.id]), "covers": run.covers,
        "deliveries": [{"address": x.address, "status": x.status, "error": x.error, "server_name": x.server_name,
                        "sent_at": iso(x.sent_at), "stopped_at": iso(x.stopped_at)} for x in deliveries],
    }


# ---------------------------------------------------------------- the public link (parts 89-99)
Face = Literal["live", "expired", "stopped", "invalid"]


@dataclass
class Lookup:
    face: Face
    run: ScheduledReportRun | None = None
    delivery: ScheduledReportDelivery | None = None
    report: ScheduledReport | None = None
    purpose: str | None = None

    @property
    def zone(self) -> str:
        return zone_name(self.run.time_zone or "UTC") if self.run is not None else "UTC"

    @property
    def sent_at(self) -> datetime | None:
        if self.delivery is not None and self.delivery.sent_at is not None:
            return self.delivery.sent_at
        return self.run.created_at if self.run is not None else None

    @property
    def expires_at(self) -> datetime | None:
        return self.sent_at + timedelta(days=LINK_WINDOW_DAYS) if self.sent_at is not None else None


def on_list(report: ScheduledReport, rkey: str) -> bool:
    try:
        recipients = (report.definition or {}).get("recipients") or []
        return any(links.recipient_key(str(r.get("address") or "")) == rkey for r in recipients if isinstance(r, dict))
    except AttributeError:
        return False


def lookup(db: Session, token: str, purposes: tuple[str, ...], now: datetime | None = None) -> Lookup:
    """Which face a signed link gets, judged on the server (parts 90, 93, 94). The session must see every company
    (tenancy SYSTEM). Forged, malformed, unknown, a test send, or an address the send never reached: "invalid",
    which the page shows exactly like an expired link (the difference only helps somebody guessing)."""
    now = now or utcnow()
    parsed = links.verify(token)
    if parsed is None or parsed[0] not in purposes:
        return Lookup("invalid")
    purpose, run_id, rkey = parsed
    run = db.get(ScheduledReportRun, run_id)
    if run is None or run.kind == "test":
        return Lookup("invalid", purpose=purpose)
    delivery = db.execute(select(ScheduledReportDelivery).where(
        ScheduledReportDelivery.run_id == run.id, ScheduledReportDelivery.recipient_key == rkey,
        ScheduledReportDelivery.status == "sent")).scalars().first()
    if delivery is None:  # a valid signature naming an address this send never reached
        return Lookup("invalid", run=run, purpose=purpose)
    report = db.get(ScheduledReport, run.report_id) if run.report_id is not None else None
    out = Lookup("live", run=run, delivery=delivery, report=report, purpose=purpose)
    if report is not None:
        if not on_list(report, rkey):  # stopped by the reader, or taken off the list (part 94)
            out.face = "stopped"
            return out
    elif delivery.stopped_at is not None:
        out.face = "stopped"
        return out
    if run.files_purged_at is not None or (out.expires_at is not None and now >= out.expires_at):
        out.face = "expired"
    return out


def owner_for_page(db: Session, found: Lookup) -> str:
    """The name the page gives the owner: the one it had at the send, or "An admin" once that account is gone (121)."""
    run, report = found.run, found.report
    if run is None:
        return AN_ADMIN
    if report is not None and owner_problem(db, report.owner_id, report.company_id) is not None:
        return AN_ADMIN
    return run.owner_name or AN_ADMIN
