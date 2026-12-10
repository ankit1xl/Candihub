"""PostgreSQL-backed job queue (``processing_jobs``).

Claiming uses ``FOR UPDATE SKIP LOCKED`` so any number of worker threads/processes can
consume the queue safely. Failed jobs are retried with exponential back-off; jobs whose
worker died are recovered after ``STALE_LOCK_MINUTES``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app import tenancy
from app.models import ProcessingJob

STALE_LOCK_MINUTES = 15
PRIORITY = {"jd_extract": 10, "jd_embed": 10, "cv_process": 100, "cv_score": 150, "job_score": 150, "cv_reembed": 200}


def enqueue(
    db: Session, job_type: str, *, document_id: int | None = None, job_description_id: int | None = None,
    max_attempts: int = 3,
) -> ProcessingJob:
    job = ProcessingJob(
        job_type=job_type, document_id=document_id, job_description_id=job_description_id,
        priority=PRIORITY.get(job_type, 100), max_attempts=max_attempts, status="queued",
    )
    db.add(job)
    db.flush()
    return job


def enqueue_once(
    db: Session, job_type: str, *, document_id: int | None = None, job_description_id: int | None = None,
) -> None:
    """Enqueue unless the same job is already waiting. A running job does not count: the data it
    works on may have changed since it started."""
    q = select(ProcessingJob.id).where(ProcessingJob.job_type == job_type, ProcessingJob.status == "queued")
    q = q.where(ProcessingJob.document_id == document_id) if document_id is not None else q.where(ProcessingJob.document_id.is_(None))
    q = (q.where(ProcessingJob.job_description_id == job_description_id) if job_description_id is not None
         else q.where(ProcessingJob.job_description_id.is_(None)))
    if db.execute(q.limit(1)).first() is None:
        enqueue(db, job_type, document_id=document_id, job_description_id=job_description_id)


CLAIM_SQL = text(
    """
    UPDATE processing_jobs SET status = 'running', locked_at = now(), locked_by = :worker,
           attempts = attempts + 1, updated_at = now()
    WHERE id = (
        SELECT p.id FROM processing_jobs p
        JOIN companies c ON c.id = p.company_id AND c.is_active  -- a switched-off company's work waits
        WHERE p.status = 'queued' AND p.run_after <= now()
        ORDER BY p.priority, p.run_after, p.id
        FOR UPDATE OF p SKIP LOCKED
        LIMIT 1
    )
    RETURNING id, job_type, document_id, job_description_id, attempts, max_attempts, company_id
    """
)


def claim_next(db: Session, worker_id: str):
    """The next job of any company (the queue is shared). The caller runs it inside the job's company."""
    with tenancy.scoped(db, tenancy.SYSTEM):
        return db.execute(CLAIM_SQL, {"worker": worker_id}).mappings().first()


def mark_completed(db: Session, job_id: int) -> None:
    db.execute(
        update(ProcessingJob).where(ProcessingJob.id == job_id).values(
            status="completed", stage="completed", completed_at=datetime.now(timezone.utc), locked_at=None,
            locked_by=None, last_error=None,
        )
    )


def mark_failed(db: Session, job_id: int, error: str, retry: bool, attempts: int, max_attempts: int) -> bool:
    """Returns True when the job was re-queued for another attempt."""
    if retry and attempts < max_attempts:
        delay = min(600, 15 * (2 ** (attempts - 1)))
        db.execute(
            update(ProcessingJob).where(ProcessingJob.id == job_id).values(
                status="queued", run_after=datetime.now(timezone.utc) + timedelta(seconds=delay),
                locked_at=None, locked_by=None, last_error=error[:2000],
            )
        )
        return True
    db.execute(
        update(ProcessingJob).where(ProcessingJob.id == job_id).values(
            status="failed", locked_at=None, locked_by=None, last_error=error[:2000],
            completed_at=datetime.now(timezone.utc),
        )
    )
    return False


def recover_stale(db: Session) -> int:
    with tenancy.scoped(db, tenancy.SYSTEM):  # jobs of every company whose worker died
        return _recover_stale(db)


def _recover_stale(db: Session) -> int:
    res = db.execute(
        text(
            "UPDATE processing_jobs SET status = 'queued', locked_at = NULL, locked_by = NULL, "
            "last_error = 'Recovered after worker interruption', updated_at = now() "
            "WHERE status = 'running' AND locked_at < now() - make_interval(mins => :m)"
        ),
        {"m": STALE_LOCK_MINUTES},
    )
    return res.rowcount or 0


def requeue(db: Session, job: ProcessingJob) -> None:
    job.status = "queued"
    job.attempts = 0
    job.run_after = datetime.now(timezone.utc)
    job.last_error = None
    job.completed_at = None


def latest_job_for_document(db: Session, document_id: int) -> ProcessingJob | None:
    return db.execute(
        select(ProcessingJob).where(ProcessingJob.document_id == document_id).order_by(ProcessingJob.id.desc()).limit(1)
    ).scalar_one_or_none()
