# featureos:scheduled-reports-module@1.0.10
"""One send of a report: the run, its frozen model and files, and one e-mail per recipient (owner: B3, contract
§4.1, §4.3; spec "How it is sent", parts 15-21, 69-72, 89-91, 97, 121-122, 163).

``start_run`` records the send and its recipients; ``send_run`` does the rest, in two stages:

1. **Build** (once): the report model from the builder (B1), with the owner's access; then the files (B2: PDF and/or
   workbook) and the subject. The model is stored as the run's ``snapshot`` so the shared page shows the send as it
   was sent, explanations included (part 91), and never rebuilds it. Files over 8 MB go as links only.
2. **Send**: one e-mail per pending recipient through ``mailer.send_report`` (the project's own mail servers; this
   module stores no credentials, part 16), each with its own signed links (page, each file, stop). Every result is
   committed as soon as it is known, so a retry never mails an address that already got the send (part 70).
   A recipient that failed is tried again at +1, +5 and +15 minutes (4 tries), then marked failed with the server's
   own words (part 18). A failed send never turns the report off.

Only one process sends a run at a time (``pg_try_advisory_xact_lock(724007, <run>)``, held while it sends), so the
every-minute sweep and "Send now" can never deliver the same run twice.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, undefer

from app import tenancy
from app.db import SessionLocal
from app.models import Company, ScheduledReport, ScheduledReportDelivery, ScheduledReportRun, User
from app.reports import links
from app.reports.model import ATTACH_LIMIT_BYTES, ReportDefinition, ReportModel, to_json
from app.reports.schedule import period_between, period_for, preview_period, previous_period, zone_name
from app.reports.service import OWNER_GONE, UNTITLED, definition_of, module, owner_viewer, saved_parts, utcnow
from app.reports.validate import scope_company_id
from app.services import mailer
from app.services.audit import PLATFORM, audit

if TYPE_CHECKING:
    from app.reports.builder import Viewer

log = logging.getLogger("ats")

LOCK_ID = 724007
MAX_TRIES = 4
RETRY_AFTER = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
PDF_MIME = "application/pdf"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ALL_COMPANIES_GONE = "Every company this report was about is gone, so nothing was sent."
NOTHING_HAPPENED = "Nothing happened in this period."
REPORT_DELETED = "The report was deleted before this send went out."
NOBODY = "No one was on the list, so nothing was sent."
NOBODY_REACHABLE = "No one on the list could be sent this report."
ACCOUNT_OFF = "This person's account is switched off, so the report was not sent to them."
NOT_FINISHED = "This send was not finished."


class BuildFailed(RuntimeError):
    """The report or its files could not be made (not a mail problem)."""


def _lock_key(run_id: int) -> int:
    """The run's advisory lock key (int4, never 0: 0 is the sweep's own lock)."""
    return run_id % 2_147_483_646 + 1


def _company_of(report: ScheduledReport | None, viewer: "Viewer") -> int | None:
    return report.company_id if report is not None else scope_company_id(viewer)


# ---------------------------------------------------------------- start
def start_run(db: Session, report: ScheduledReport | None, d: ReportDefinition, kind: str, viewer: "Viewer",
              due_at: datetime | None, *, now: datetime | None = None, to: str | None = None) -> ScheduledReportRun:
    """Record one send and its recipients (one delivery per address). ``kind``: scheduled (``due_at`` is the slot),
    send_now, or test (``to`` is the signed-in person's own address; nobody else gets a test, part 15)."""
    now = now or utcnow()
    zone = zone_name(d.schedule.zone)
    if kind == "scheduled":
        if due_at is None:
            raise ValueError("a scheduled send needs its slot")
        period = period_for(d.schedule.cadence, due_at, zone)
    elif kind == "send_now":
        period = period_for(d.schedule.cadence, now, zone)  # the last full period (never the one still running)
    elif kind == "test":
        period, _ = preview_period(d.schedule, now)  # what the preview shows: the next send's period
    else:
        raise ValueError(f"unknown run kind {kind!r}")
    company_id = _company_of(report, viewer)
    run = ScheduledReportRun(
        company_id=company_id, report_id=report.id if report is not None else None,
        report_name=(report.name if report is not None else d.name) or UNTITLED,
        owner_name=(report.owner_name if report is not None else viewer.name) or None,
        kind=kind, status="building", due_at=due_at if kind == "scheduled" else None,
        period_start=datetime.fromisoformat(period.start), period_end=datetime.fromisoformat(period.end),
        time_zone=zone, attached=True, attempts=0,
        next_attempt_at=None if kind == "test" else now,  # a test is sent there and then, never by the sweep
        created_by=viewer.user_id if kind != "scheduled" else None,
    )
    db.add(run)
    db.flush()
    if kind == "test":
        targets = [(str(to or "").strip().lower(), viewer.user_id)]
    else:
        targets = [(r.address, r.user_id) for r in d.recipients]
    ids = {uid for _, uid in targets if uid is not None}
    accounts = {u.id: u for u in db.execute(select(User).where(User.id.in_(ids))).scalars()} if ids else {}
    seen: set[str] = set()
    for address, uid in targets:
        if not address or address in seen:
            continue
        seen.add(address)
        account = accounts.get(uid) if uid is not None else None
        row = ScheduledReportDelivery(company_id=company_id, run_id=run.id, address=address,
                                      recipient_key=links.recipient_key(address),
                                      user_id=account.id if account is not None else None, status="pending")
        if account is not None and not account.is_active:
            row.status, row.error = "skipped", ACCOUNT_OFF  # never mail a person whose account is gone (122)
        db.add(row)
    db.flush()
    return run


# ---------------------------------------------------------------- send
def send_run(db: Session, run_id: int, *, definition: ReportDefinition | None = None, viewer: "Viewer | None" = None,
             now: datetime | None = None, model: ReportModel | None = None) -> None:
    """Build (once) and send a recorded run; see the module docstring. Never raises for a mail problem: the result
    is on the run and its deliveries. ``definition`` and ``viewer`` are given for a test (it has no saved report)."""
    lock = SessionLocal()
    try:
        tenancy.bind(lock, tenancy.SYSTEM)
        if not lock.execute(text("SELECT pg_try_advisory_xact_lock(:a, :b)"),
                            {"a": LOCK_ID, "b": _lock_key(run_id)}).scalar():
            return  # another process is sending this run right now
        _send_locked(db, run_id, definition, viewer, now or utcnow(), model)
    finally:
        lock.rollback()
        lock.close()


def _send_locked(db: Session, run_id: int, definition: ReportDefinition | None, viewer: "Viewer | None",
                 now: datetime, model: ReportModel | None) -> None:
    db.expire_all()
    run = db.get(ScheduledReportRun, run_id)
    if run is None or run.status not in ("building", "sending"):
        return
    report = db.get(ScheduledReport, run.report_id) if run.report_id is not None else None
    d = definition
    if d is None and report is not None:
        try:
            d = definition_of(report)
        except ValueError:
            d = None
    if run.status == "building":
        if d is None:
            _finish(db, run, report, "skipped", REPORT_DELETED, now)
            return
        built = _build(db, run, report, d, viewer, now, model)
        if built is None:
            return
        model = built
    elif model is None:
        snap = db.execute(select(ScheduledReportRun.snapshot).where(ScheduledReportRun.id == run.id)).scalar()
        if snap is None:
            _finish(db, run, report, "failed", NOT_FINISHED, now)
            return
        model = ReportModel.from_json(snap)
    _deliver_all(db, run, report, d, model, now)


def _build(db: Session, run: ScheduledReportRun, report: ScheduledReport | None, d: ReportDefinition,
           viewer: "Viewer | None", now: datetime, given: ReportModel | None) -> ReportModel | None:
    """Stage 1: the model, the files and the subject, stored on the run. None when the run ended here."""
    if viewer is None:
        if report is None:
            _finish(db, run, report, "skipped", REPORT_DELETED, now)
            return None
        viewer = owner_viewer(db, report)
        if viewer is None:  # the owner is gone: the run is not attempted, and the report stops (121)
            stop_for_owner(db, report, now)
            _finish(db, run, report, "skipped", OWNER_GONE, now)
            return None
    if d.mode == "companies" and d.companies:
        ids = [c.id for c in d.companies]
        if not db.execute(select(func.count(Company.id)).where(Company.id.in_(ids))).scalar_one():
            _finish(db, run, report, "skipped", ALL_COMPANIES_GONE, now)  # never sent empty (163)
            return None
    if run.kind != "test" and not db.execute(select(func.count(ScheduledReportDelivery.id)).where(
            ScheduledReportDelivery.run_id == run.id)).scalar_one():
        _finish(db, run, report, "skipped", NOBODY, now)
        return None
    try:
        if given is not None:
            model = given
        else:
            parts = saved_parts(report) if report is not None else None
            model = build_model(db, d, viewer, run, now, parts=parts)
        if run.kind == "scheduled" and d.skip_empty and model.empty:
            _finish(db, run, report, "skipped", NOTHING_HAPPENED, now)  # part 19
            return None
        files = render_files(model, d)
        subject = module("subject").subject_for(
            d, period=model.period, send_at=now, single_company=model.single_company, test=run.kind == "test")
    except Exception as exc:  # noqa: BLE001 - recorded on the run; the sweep tries again
        log.exception("Scheduled report run %s could not be built", run.id)
        db.rollback()
        run = db.get(ScheduledReportRun, run.id)  # type: ignore[assignment]
        _retry_or_fail(db, run, report, f"The report could not be made: {type(exc).__name__}: {str(exc)[:300]}",
                       now, final=run.kind == "test")
        if run.kind == "test":
            raise BuildFailed(str(exc)) from exc
        return None
    run.subject = subject.text[:998]
    run.covers = model.covers.line
    if run.kind != "test":
        run.snapshot = to_json(model)  # the page shows this, never a rebuild (part 91)
    (run.pdf_name, run.pdf_data), (run.xlsx_name, run.xlsx_data) = files["pdf"], files["xlsx"]
    run.pdf_size = len(run.pdf_data) if run.pdf_data is not None else None
    run.xlsx_size = len(run.xlsx_data) if run.xlsx_data is not None else None
    total = (run.pdf_size or 0) + (run.xlsx_size or 0)
    run.attached = bool(d.formats.attach) and total <= ATTACH_LIMIT_BYTES  # over 8 MB: links only
    run.status = "sending"
    db.commit()
    return model


def build_model(db: Session, d: ReportDefinition, viewer: "Viewer", run: ScheduledReportRun,
                now: datetime, parts: list[str] | None = None) -> ReportModel:
    """``parts``: the saved part keys, unknown ones included, so the builder leaves them out and says so (part 22)."""
    builder = module("builder")
    if parts is not None and parts != d.parts:
        d = copy.copy(d)
        d.parts = parts
    period = period_between(run.period_start, run.period_end, run.time_zone or d.schedule.zone, d.schedule.cadence)
    previous = previous_period(period, d.schedule.cadence) if d.compare else None
    ctx = builder.BuildContext(definition=d, viewer=viewer, kind=run.kind, period=period, previous=previous,
                               now=now, zone=zone_name(run.time_zone or d.schedule.zone))
    return builder.build_report(db, ctx)


def render_files(model: ReportModel, d: ReportDefinition) -> dict[str, tuple[str | None, bytes | None]]:
    """The PDF and the workbook the formats ask for, with their file names (B2)."""
    pdf_name, xlsx_name = module("subject").file_names(model)
    pdf = module("pdf").render_pdf(model) if d.formats.pdf else None
    xlsx = module("xlsx").render_xlsx(model) if d.formats.xlsx else None
    return {"pdf": (pdf_name if pdf is not None else None, pdf), "xlsx": (xlsx_name if xlsx is not None else None, xlsx)}


def attachments_of(run: ScheduledReportRun) -> list[mailer.Attachment]:
    out = []
    if run.pdf_data is not None and run.pdf_name:
        out.append(mailer.Attachment(run.pdf_name, run.pdf_data, PDF_MIME))
    if run.xlsx_data is not None and run.xlsx_name:
        out.append(mailer.Attachment(run.xlsx_name, run.xlsx_data, XLSX_MIME))
    return out


def email_links(run: ScheduledReportRun, address: str) -> Any:
    """The signed links of one recipient's e-mail. A test has none: its button falls back to the app (part 97)."""
    if run.kind == "test":
        return module("email").EmailLinks(page="", pdf=None, xlsx=None, stop="", app=links.app_url())
    return module("email").EmailLinks(
        page=links.page_url(run.id, address),
        pdf=links.file_url(run.id, address, "pdf") if run.pdf_size else None,
        xlsx=links.file_url(run.id, address, "xlsx") if run.xlsx_size else None,
        stop=links.stop_url(run.id, address), app=links.app_url())


def _deliver_all(db: Session, run: ScheduledReportRun, report: ScheduledReport | None, d: ReportDefinition | None,
                 model: ReportModel, now: datetime) -> None:
    """Stage 2: one e-mail per pending recipient, each result committed at once."""
    if run.attached:
        run = db.execute(select(ScheduledReportRun).where(ScheduledReportRun.id == run.id)
                         .options(undefer(ScheduledReportRun.pdf_data), undefer(ScheduledReportRun.xlsx_data))
                         ).scalar_one()
    files = attachments_of(run) if run.attached else []
    names = {r.address: r.name for r in (d.recipients if d is not None else [])}
    tries = 1 if run.kind == "test" else MAX_TRIES
    last_error: str | None = None
    pending = db.execute(select(ScheduledReportDelivery).where(
        ScheduledReportDelivery.run_id == run.id, ScheduledReportDelivery.status == "pending")
        .order_by(ScheduledReportDelivery.id)).scalars().all()
    render_email = module("email").render_email
    for row in pending:
        retryable = True
        try:
            rendered = render_email(model, subject=run.subject or run.report_name, recipient_name=names.get(row.address),
                                    links=email_links(run, row.address), attached=run.attached,
                                    test=run.kind == "test", schedule=d.schedule if d is not None else None)
            used = mailer.send_report(row.address, run.subject or rendered.subject, rendered.text, rendered.html,
                                      files or None)
        except mailer.SendFailure as exc:
            error, retryable = str(exc), exc.classification != "MESSAGE_FATAL"  # a refused address stays refused
        except mailer.MailError as exc:  # no mail server set up: kept, and tried again
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - one recipient's problem never stops the others
            log.exception("Scheduled report run %s: the e-mail to delivery %s could not be made", run.id, row.id)
            error = f"The e-mail could not be made: {type(exc).__name__}"
        else:
            row.status, row.sent_at, row.server_name, row.error = "sent", utcnow(), used.label[:200], None
            row.attempts += 1
            db.commit()
            continue
        row.attempts += 1
        row.error = error[:2000]
        last_error = row.error
        if not retryable or row.attempts >= tries:
            row.status = "failed"
        db.commit()
    _after_sending(db, run, report, now, last_error)


def _after_sending(db: Session, run: ScheduledReportRun, report: ScheduledReport | None, now: datetime,
                   last_error: str | None) -> None:
    counts = dict(db.execute(select(ScheduledReportDelivery.status, func.count(ScheduledReportDelivery.id))
                             .where(ScheduledReportDelivery.run_id == run.id)
                             .group_by(ScheduledReportDelivery.status)).all())
    if counts.get("pending"):
        run.attempts += 1
        run.status = "sending"
        run.next_attempt_at = now + RETRY_AFTER[min(run.attempts, len(RETRY_AFTER)) - 1]
        run.reason = f"Trying again: {last_error}" if last_error else run.reason
        db.commit()
        return
    if last_error is None:
        last_error = db.execute(select(ScheduledReportDelivery.error).where(
            ScheduledReportDelivery.run_id == run.id, ScheduledReportDelivery.status == "failed")
            .order_by(ScheduledReportDelivery.id.desc())).scalars().first()
    sent, failed = counts.get("sent", 0), counts.get("failed", 0)
    if sent and not failed:
        _finish(db, run, report, "sent", None, now)
    elif sent:
        _finish(db, run, report, "partly_sent", last_error, now)
    elif failed:
        _finish(db, run, report, "failed", last_error, now)  # the server's own words (part 18)
    else:
        _finish(db, run, report, "skipped", NOBODY_REACHABLE, now)


def _retry_or_fail(db: Session, run: ScheduledReportRun, report: ScheduledReport | None, reason: str,
                   now: datetime, final: bool = False) -> None:
    run.attempts += 1
    if final or run.attempts >= MAX_TRIES:
        db.execute(ScheduledReportDelivery.__table__.update().where(
            ScheduledReportDelivery.run_id == run.id, ScheduledReportDelivery.status == "pending")
            .values(status="failed", error=reason[:2000]))
        _finish(db, run, report, "failed", reason, now)
        return
    run.reason = reason
    run.next_attempt_at = now + RETRY_AFTER[min(run.attempts, len(RETRY_AFTER)) - 1]
    db.commit()


def _finish(db: Session, run: ScheduledReportRun, report: ScheduledReport | None, status: str, reason: str | None,
            now: datetime) -> None:
    """The run's result, on the run and on its report's row; ``report.sent`` audited once per run."""
    run.status, run.reason, run.finished_at, run.next_attempt_at = status, reason, utcnow(), None
    if status == "skipped":
        db.execute(ScheduledReportDelivery.__table__.update().where(
            ScheduledReportDelivery.run_id == run.id, ScheduledReportDelivery.status == "pending")
            .values(status="skipped", error=reason))
    if report is not None and run.kind != "test":  # never turned off for a failure (part 18)
        update_report(db, report.id, last_run_at=now, last_run_id=run.id, last_status=status,
                      consecutive_failures=(report.consecutive_failures + 1) if status == "failed" else 0)
    if run.kind != "test":
        counts = dict(db.execute(select(ScheduledReportDelivery.status, func.count(ScheduledReportDelivery.id))
                                 .where(ScheduledReportDelivery.run_id == run.id)
                                 .group_by(ScheduledReportDelivery.status)).all())
        audit(db, run.created_by, "report.sent", "scheduled_report", run.report_id,
              {"run_id": run.id, "name": run.report_name, "kind": run.kind, "status": status,
               "sent": counts.get("sent", 0), "failed": counts.get("failed", 0), "skipped": counts.get("skipped", 0)},
              company_id=run.company_id if run.company_id is not None else PLATFORM)
    db.commit()


def update_report(db: Session, report_id: int, **values: Any) -> None:
    """What the job writes on a report (its next send, its last result) without touching ``updated_at``: that is the
    author's edit stamp, and an editor open on the report must not be told it changed when only a send happened."""
    db.execute(ScheduledReport.__table__.update().where(ScheduledReport.__table__.c.id == report_id)
               .values(**values, updated_at=ScheduledReport.__table__.c.updated_at))


def stop_for_owner(db: Session, report: ScheduledReport, now: datetime) -> None:
    """The owner can no longer send it: off, with the fixed sentence, audited (parts 121, 122). Whoever turns it on
    again becomes its owner."""
    if not report.enabled and report.stopped_reason == OWNER_GONE:
        return
    report.enabled, report.next_run_at = False, None
    report.stopped_reason, report.stopped_at = OWNER_GONE, now
    audit(db, None, "report.stopped_owner_gone", "scheduled_report", report.id,
          {"name": report.name, "owner_id": report.owner_id},
          company_id=report.company_id if report.company_id is not None else PLATFORM)
    db.flush()


# ---------------------------------------------------------------- "Send now": at once, off the request
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="report-send")


def run_detached(run_id: int, on_done: Callable[[], None] | None = None) -> None:
    """Send a recorded run on a background thread, at once ("Send now"). If this process stops first, the sweep
    sends it on its next tick (the run is due from the moment it was recorded)."""

    def work() -> None:
        db = SessionLocal()
        try:
            tenancy.bind(db, tenancy.SYSTEM)
            send_run(db, run_id)
        except Exception:  # noqa: BLE001
            log.exception("Scheduled report run %s: Send now failed", run_id)
        finally:
            db.close()
            if on_done is not None:
                on_done()

    _pool.submit(work)
