# featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10
"""Background worker: polls the job queue and runs the CV / JD pipelines.

Run standalone with ``python -m app.worker.runner`` or embedded in the API process
(``RUN_WORKER_IN_API=true``, the default for development).
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update

from app.ai.provider import AIError
from app.config import get_settings
from app.db import session_scope
from app import tenancy
from app.models import Candidate, CandidateDocument, Company, JobDescription, ProcessingJob
from app.processing.cv_pipeline import PipelineError, process_cv_document, reembed_candidate
from app.processing.jd_pipeline import embed_job, extract_job
from app.processing.text_extraction import ExtractionError
from app.services import exports, notifications, search
from app.worker import queue

log = logging.getLogger("ats.worker")


def _classify(exc: Exception) -> tuple[str, bool]:
    if isinstance(exc, AIError):
        return str(exc), exc.retryable
    if isinstance(exc, PipelineError):
        return str(exc), exc.retryable
    if isinstance(exc, ExtractionError):
        return str(exc), False
    # The full error (SQL statements, parameters, CV data) goes to the server log only; users see a plain message.
    return (f"Processing stopped because of an internal error ({exc.__class__.__name__}). "
            "Use Retry to try again; the details are in the server log."), True


def _on_final_failure(job, message: str) -> None:
    # Only processing jobs change the document / job status; a failed scoring job does not.
    if job["job_type"] not in ("cv_process", "cv_reembed", "jd_extract", "jd_embed"):
        return
    with session_scope() as db:
        if job["document_id"]:
            db.execute(update(CandidateDocument).where(CandidateDocument.id == job["document_id"])
                       .values(status="failed", error_message=message[:2000], updated_at=func.now()))
            if job["job_type"] == "cv_process":
                _notify_cv_failed(db, job["document_id"])
        if job["job_description_id"]:
            db.execute(update(JobDescription).where(JobDescription.id == job["job_description_id"])
                       .values(status="failed", error_message=message[:2000]))
    if job["job_description_id"]:
        search.refresh([("jobs", job["job_description_id"])])  # a bulk update is not seen by the ORM hooks


def _notify_cv_failed(db, document_id: int) -> None:
    """Bell: the person who uploaded the CV hears that it failed; CVs from the HR inbox go to the company's developers."""
    doc = db.get(CandidateDocument, document_id)
    if doc is None:
        return
    to = [doc.uploaded_by] if doc.uploaded_by else notifications.admin_ids(db)
    notifications.notify(db, to, "cv_failed", [
        notifications.part(doc.original_filename or "A CV", bold=True),
        notifications.part(" could not be processed. Open the Processing center to see why or retry it"),
    ], "/processing")


def _on_retry(job, message: str) -> None:
    if job["document_id"] and job["job_type"] == "cv_process":
        with session_scope() as db:
            db.execute(update(CandidateDocument).where(CandidateDocument.id == job["document_id"])
                       .values(status="queued", error_message=f"Retrying: {message[:500]}"))


def run_job(job) -> None:
    jt = job["job_type"]
    if jt == "cv_process":
        process_cv_document(job["document_id"])
    elif jt == "jd_extract":
        extract_job(job["job_description_id"])
    elif jt == "jd_embed":
        embed_job(job["job_description_id"])
    elif jt == "cv_reembed":
        with session_scope() as db:
            doc = db.get(CandidateDocument, job["document_id"])
            cid = doc.candidate_id if doc else None
        if cid:
            reembed_candidate(cid)
    elif jt == "cv_score":
        from app.matching.auto import score_candidate_all_jobs

        with session_scope() as db:
            doc = db.get(CandidateDocument, job["document_id"])
            cid = doc.candidate_id if doc else None
        if cid:
            score_candidate_all_jobs(cid)
    elif jt == "job_score":
        from app.matching.auto import score_job

        score_job(job["job_description_id"])
    else:
        raise PipelineError(f"Unknown job type {jt}")


def work_once(worker_id: str) -> bool:
    """Claim and run one job. Returns False when the queue is empty."""
    with session_scope() as db:
        job = queue.claim_next(db, worker_id)
        job = dict(job) if job else None
    if job is None:
        return False
    # Everything the job reads and writes stays inside its company (row-level security): a CV is compared, matched
    # and scored only against that company's candidates and jobs.
    with tenancy.use(tenancy.company(job["company_id"])):
        _work(job)
    return True


def _work(job: dict) -> None:
    log.info("job %s (%s) attempt %s/%s", job["id"], job["job_type"], job["attempts"], job["max_attempts"])
    try:
        run_job(job)
    except Exception as exc:  # noqa: BLE001
        message, retryable = _classify(exc)
        log.warning("job %s failed: %s", job["id"], message, exc_info=not isinstance(exc, (AIError, PipelineError, ExtractionError)))
        with session_scope() as db:
            requeued = queue.mark_failed(db, job["id"], message, retryable, job["attempts"], job["max_attempts"])
        if requeued:
            _on_retry(job, message)
        else:
            _on_final_failure(job, message)
        return
    with session_scope() as db:
        queue.mark_completed(db, job["id"])


def company_ids(active_only: bool = True) -> list[int]:
    with session_scope() as db:
        q = select(Company.id).order_by(Company.id)
        if active_only:
            q = q.where(Company.is_active.is_(True))
        return list(db.execute(q).scalars())


def for_each_company(fn, active_only: bool = True) -> int:
    """Run ``fn()`` once inside every company. Returns the sum of what it returned."""
    total = 0
    for company_id in company_ids(active_only):
        with tenancy.use(tenancy.company(company_id)):
            try:
                total += fn() or 0
            except Exception:  # noqa: BLE001 - one company's problem must not hold up the others
                log.exception("maintenance for company %s failed", company_id)
    return total


def apply_retention() -> int:
    """Delete candidates inactive for longer than the retention period (if enabled), in every company. The policy is
    a platform setting; a switched-off company's data is kept under the same rule."""
    return for_each_company(_apply_retention, active_only=False)


def _apply_retention() -> int:
    from app.services import settings_service
    from app.services.deletion import delete_candidate

    with session_scope() as db:
        cfg = settings_service.get_section(db, "retention")
        if not cfg["enabled"]:
            return 0
        cutoff = datetime.now(timezone.utc) - timedelta(days=cfg["candidate_retention_days"])
        ids = [r[0] for r in db.execute(select(Candidate.id).where(Candidate.last_activity_at < cutoff).limit(500))]
    for cid in ids:
        with session_scope() as db:
            delete_candidate(db, cid, user_id=None, reason="retention_policy")
    return len(ids)


class Worker:
    """Background job workers plus maintenance and the Gmail poller.

    The number of job threads follows the super admin's setting (Settings → AI & processing) while the
    app runs: extra threads are started, surplus threads finish their current job and stop. Passing
    ``threads`` fixes the number instead (tests, one-off runs).
    """

    SCALE_EVERY = 5.0

    def __init__(self, threads: int | None = None):
        settings = get_settings()
        self.fixed_threads = threads
        self.poll = settings.worker_poll_seconds
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._loops: dict[int, tuple[threading.Thread, threading.Event]] = {}
        self._loops_lock = threading.Lock()
        self._base_id = f"{socket.gethostname()}:{os.getpid()}"

    @property
    def threads(self) -> int:
        """Job threads currently running (not counting those asked to stop)."""
        with self._loops_lock:
            return sum(1 for t, ev in self._loops.values() if t.is_alive() and not ev.is_set())

    def _desired(self) -> int:
        if self.fixed_threads:
            return self.fixed_threads
        from app.services.runtime_limits import worker_threads

        return worker_threads()

    def _loop(self, idx: int, retire: threading.Event) -> None:
        wid = f"{self._base_id}:{idx}"
        while not (self._stop.is_set() or retire.is_set()):
            try:
                if not work_once(wid):
                    retire.wait(self.poll)
            except Exception:  # noqa: BLE001 - keep the worker alive on DB hiccups
                log.exception("worker loop error")
                retire.wait(5)

    def scale(self, desired: int | None = None) -> int:
        """Start or retire job threads so that ``desired`` are running. Returns the new count."""
        desired = max(1, desired if desired is not None else self._desired())
        with self._loops_lock:
            for i in [i for i, (t, _) in self._loops.items() if not t.is_alive()]:
                del self._loops[i]
            active = sorted(i for i, (_, ev) in self._loops.items() if not ev.is_set())
            if len(active) < desired and not self._stop.is_set():
                idx = max(self._loops, default=-1) + 1
                for _ in range(desired - len(active)):
                    retire = threading.Event()
                    t = threading.Thread(target=self._loop, args=(idx, retire), name=f"ats-worker-{idx}", daemon=True)
                    self._loops[idx] = (t, retire)
                    t.start()
                    idx += 1
            elif len(active) > desired:
                for i in active[desired:]:
                    self._loops[i][1].set()  # finishes its current job, then stops
            count = sum(1 for _, ev in self._loops.values() if not ev.is_set())
        if count != len(active):
            log.info("worker threads: %s -> %s", len(active), count)
        return count

    def _supervise(self) -> None:
        while not self._stop.wait(self.SCALE_EVERY):
            try:
                self.scale()
            except Exception:  # noqa: BLE001
                log.exception("worker scaling error")

    def _maintenance(self) -> None:
        from app.mail.poller import anonymize_old_messages
        from app.matching.auto import refresh_stale_jobs

        last_retention = last_rescore = 0.0
        while not self._stop.is_set():
            try:
                with tenancy.use(tenancy.SYSTEM):  # rebuilds index entries of every company from their records
                    search.reconcile_nightly()  # search-reconcile: once a night from 02:00, in one process
                with session_scope() as db:
                    gone = exports.remove_expired(db)  # large exports are kept for 24 hours
                if gone:
                    log.info("removed %s expired exports", gone)
                with session_scope() as db:
                    n = queue.recover_stale(db)
                if n:
                    log.warning("recovered %s stale jobs", n)
                if time.time() - last_rescore > 3600:
                    queued = for_each_company(refresh_stale_jobs)
                    if queued:
                        log.info("queued automatic re-scoring for %s jobs", queued)
                    last_rescore = time.time()
                if time.time() - last_retention > 6 * 3600:
                    removed = apply_retention()
                    if removed:
                        log.info("retention policy removed %s candidates", removed)
                    anonymize_old_messages()
                    last_retention = time.time()
            except Exception:  # noqa: BLE001
                log.exception("maintenance error")
            self._stop.wait(60)

    def _mailbox(self) -> None:
        """Gmail pipeline: every connected mailbox is checked every 2 minutes (or on "Check now"), each under its
        own lock; a mailbox with a backlog gets another turn after the others. Between those checks, "Fetch older
        CVs" requests take one batch per turn, so a large fetch never holds up the new e-mails. Rejection e-mails
        whose day has come go out in small batches too (at most every 30 seconds when there is nothing to send)."""
        from app.mail import rejections
        from app.mail.fetch import run_due
        from app.mail.poller import poll_once

        while not self._stop.is_set():
            busy = False
            try:
                poll_once()
            except Exception:  # noqa: BLE001 - keep polling after DB / network hiccups
                log.exception("mailbox poll error")
            try:
                busy = run_due()
            except Exception:  # noqa: BLE001
                log.exception("mailbox fetch error")
            try:
                busy = rejections.run_due() or busy
            except Exception:  # noqa: BLE001
                log.exception("rejection e-mail error")
            self._stop.wait(0.5 if busy else 5)

    def _perf_monitor(self) -> None:
        """Page performance: the minute check of every company x page, once a minute across all processes."""
        from app.perf import monitor

        while not self._stop.is_set():
            try:
                monitor.run_due()
            except Exception:  # noqa: BLE001 - a failed minute is skipped, the next one runs
                log.exception("page performance monitor error")
            # wake a couple of seconds into the next minute
            self._stop.wait(max(1.0, 62 - time.time() % 60))

    def _mail_health(self) -> None:
        """Outgoing mail: the 15-minute check of idle mail servers and the daily history clean-up
        (featureos:multi-smtp@1.0.0), once across all processes."""
        from app.services import mail_servers

        self._stop.wait(30)  # let the API finish starting first
        while not self._stop.is_set():
            try:
                mail_servers.run_due(stopping=self._stop.is_set)
            except Exception:  # noqa: BLE001 - a failed run is skipped, the next one runs
                log.exception("outgoing mail health check error")
            self._stop.wait(60)

    def _email_summaries(self) -> None:
        """Email settings: due summaries, last summaries owed after a change, emails to try again and the daily
        clean-up (featureos:mail-summary@1.0.0), once a minute across all processes, a couple of seconds into it."""
        from app.services import email_summary

        while not self._stop.is_set():
            try:
                email_summary.run_due(stopping=self._stop.is_set)
            except Exception:  # noqa: BLE001 - a failed tick is skipped, the next one runs
                log.exception("email summaries error")
            self._stop.wait(max(1.0, 62 - time.time() % 60))

    def _scheduled_reports(self) -> None:
        """Scheduled reports: due sends, retries and the link-window clean-up
        (featureos:scheduled-reports-module@1.0.10), once a minute across all processes (advisory lock 724007),
        a few seconds into the minute."""
        from app.reports import job as report_job

        while not self._stop.is_set():
            try:
                report_job.run_due(stopping=self._stop.is_set)
            except Exception:  # noqa: BLE001 - a failed tick is skipped, the next one runs
                log.exception("scheduled reports error")
            self._stop.wait(max(1.0, 64 - time.time() % 60))

    def start(self) -> None:
        search.install_index_hooks()  # documents processed here appear in global search at once
        n = self.scale()
        services = [(self._maintenance, "ats-maintenance"), (self._mailbox, "ats-mailbox"),
                    (self._perf_monitor, "ats-perf-monitor"), (self._mail_health, "ats-mail-health"),
                    (self._email_summaries, "ats-email-summaries"),
                    (self._scheduled_reports, "ats-scheduled-reports")]
        if not self.fixed_threads:
            services.append((self._supervise, "ats-worker-scaler"))
        for target, name in services:
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("worker started with %s threads", n)

    def stop(self, timeout: float = 10) -> None:
        self._stop.set()
        with self._loops_lock:
            loops = list(self._loops.values())
        for _, retire in loops:
            retire.set()
        for t in [t for t, _ in loops] + self._threads:
            t.join(timeout)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from app.migrate import run_migrations

    run_migrations()
    from app.services import settings_service

    s = get_settings()
    with session_scope() as db:
        settings_service.seed_processing_from_environment(db, s.worker_threads, s.ai_max_concurrency)
    w = Worker()
    w.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        w.stop()


if __name__ == "__main__":
    main()
