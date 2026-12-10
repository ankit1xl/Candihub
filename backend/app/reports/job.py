# featureos:scheduled-reports-module@1.0.10
"""The every-minute sweep of scheduled reports (owner: B3, contract §4.3; spec "When it is sent", "It must actually
run", parts 18, 19, 21, 30, 70-72, 121, 163).

Called by the worker thread "ats-scheduled-reports" (app/worker/runner.py) a few seconds into every minute. One
process runs a tick at a time: the tick holds ``pg_try_advisory_xact_lock(724007, 0)``, and a process that cannot
take it skips the tick. In tenancy SYSTEM (reports of every company and of the platform), it:

1. stops every report whose owner can no longer send it (missing, switched off, moved out of the company, no longer
   a super admin or developer), with the fixed sentence of part 121, audited ``report.stopped_owner_gone``;
2. records a run for every report that is due ("due and not yet run for this period": the unique slot
   ``(report_id, due_at)`` means it already ran) and moves ``next_run_at`` on BEFORE sending, then sends it;
3. sends the runs that wait for a retry (+1, +5, +15 minutes) or were recorded by "Send now" in a process that
   stopped before sending them;
4. drops the files and the frozen model of runs older than 31 days (the link window is 30), keeping the row.

``stopping()`` is checked between reports; one report's failure never stops the others.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError

from app import tenancy
from app.db import session_scope
from app.models import ScheduledReport, ScheduledReportRun
from app.reports import send
from app.reports.model import LINK_WINDOW_DAYS
from app.reports.schedule import latest_slot, next_run
from app.reports.service import definition_of, owner_problem, owner_viewer, utcnow

log = logging.getLogger("ats")

LOCK_ID = 724007
BATCH = 200
KEEP_FILES = timedelta(days=LINK_WINDOW_DAYS + 1)
PURGE_BATCH = 500


def run_due(stopping: Callable[[], bool] = lambda: False, now: datetime | None = None) -> dict[str, int] | None:
    """One tick of the sweep. Returns what it did, or None when another process holds the tick. Never raises for one
    report's failure; returns early when ``stopping()`` is true."""
    now = now or utcnow()
    out = {"stopped": 0, "due": 0, "sent": 0, "retried": 0, "purged": 0}
    with session_scope() as lock:  # held until the tick is over
        tenancy.bind(lock, tenancy.SYSTEM)
        if not lock.execute(text("SELECT pg_try_advisory_xact_lock(:a, :b)"), {"a": LOCK_ID, "b": 0}).scalar():
            return None
        try:
            out["stopped"] = stop_owners_gone(now, stopping)
        except Exception:  # noqa: BLE001
            log.exception("Scheduled reports: the owner check failed")
        for rid in _ids("SELECT id FROM scheduled_reports WHERE enabled AND next_run_at <= :now "
                        "ORDER BY next_run_at, id LIMIT :n", now):
            if stopping():
                return out
            try:
                run_id = record_due(rid, now)
            except Exception:  # noqa: BLE001
                log.exception("Scheduled reports: report %s could not be started", rid)
                continue
            if run_id is None:
                continue
            out["due"] += 1
            if _send(run_id, now):
                out["sent"] += 1
        for run_id in _ids("SELECT id FROM scheduled_report_runs WHERE status IN ('building', 'sending') "
                           "AND kind <> 'test' AND next_attempt_at <= :now ORDER BY next_attempt_at, id LIMIT :n", now):
            if stopping():
                return out
            if _send(run_id, now):
                out["retried"] += 1
        try:
            out["purged"] = purge_files(now, stopping)
        except Exception:  # noqa: BLE001
            log.exception("Scheduled reports: dropping old files failed")
    return out


def _ids(sql: str, now: datetime) -> list[int]:
    try:
        with session_scope() as db:
            tenancy.bind(db, tenancy.SYSTEM)
            return [int(r[0]) for r in db.execute(text(sql), {"now": now, "n": BATCH})]
    except Exception:  # noqa: BLE001
        log.exception("Scheduled reports: reading the due rows failed")
        return []


def _send(run_id: int, now: datetime) -> bool:
    try:
        with session_scope() as db:
            tenancy.bind(db, tenancy.SYSTEM)
            send.send_run(db, run_id, now=now)
        return True
    except Exception:  # noqa: BLE001 - recorded on the run where it could be; the next tick tries again
        log.exception("Scheduled reports: run %s could not be sent", run_id)
        return False


def stop_owners_gone(now: datetime, stopping: Callable[[], bool] = lambda: False) -> int:
    """Step 1: every report that is on and whose owner can no longer send it is turned off with the fixed sentence."""
    stopped = 0
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        reports = db.execute(select(ScheduledReport).where(ScheduledReport.enabled.is_(True))
                             .order_by(ScheduledReport.id)).scalars().all()
        for r in reports:
            if stopping():
                break
            if owner_problem(db, r.owner_id, r.company_id) is not None:
                send.stop_for_owner(db, r, now)
                stopped += 1
    return stopped


def record_due(report_id: int, now: datetime) -> int | None:
    """Step 2 for one report: the run of its latest due slot, with ``next_run_at`` moved on in the same transaction.
    None when it is not due any more, or when this slot already has its run (one run per period)."""
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        r = db.execute(select(ScheduledReport).where(ScheduledReport.id == report_id)
                       .with_for_update(skip_locked=True)).scalar_one_or_none()
        if r is None or not r.enabled or r.next_run_at is None or r.next_run_at > now:
            return None
        try:
            d = definition_of(r)
        except ValueError:
            log.error("Scheduled report %s: the saved definition cannot be read; it is not sent", r.id)
            r.next_run_at = None
            r.enabled = False
            r.stopped_reason, r.stopped_at = "The saved report could not be read, so it stopped.", now
            return None
        due_at = latest_slot(d.schedule, r.next_run_at, now) or r.next_run_at
        # set BEFORE sending: a crash never sends this slot again
        send.update_report(db, r.id, next_run_at=next_run(d.schedule, now))
        viewer = owner_viewer(db, r)
        if viewer is None:
            send.stop_for_owner(db, r, now)
            return None
        try:
            with db.begin_nested():
                run = send.start_run(db, r, d, "scheduled", viewer, due_at, now=now)
        except IntegrityError:  # (report_id, due_at) exists: this period already ran
            return None
        return run.id


def purge_files(now: datetime, stopping: Callable[[], bool] = lambda: False) -> int:
    """Step 4: files and frozen models of runs past the link window are dropped; the run row stays (part 21)."""
    purged = 0
    cutoff = now - KEEP_FILES
    while not stopping():
        with session_scope() as db:
            tenancy.bind(db, tenancy.SYSTEM)
            ids = list(db.execute(select(ScheduledReportRun.id).where(
                ScheduledReportRun.created_at < cutoff, ScheduledReportRun.files_purged_at.is_(None))
                .order_by(ScheduledReportRun.id).limit(PURGE_BATCH)).scalars())
            if ids:
                db.execute(update(ScheduledReportRun).where(ScheduledReportRun.id.in_(ids)).values(
                    pdf_data=None, xlsx_data=None, snapshot=None, files_purged_at=now))
        purged += len(ids)
        if len(ids) < PURGE_BATCH:
            break
    return purged
