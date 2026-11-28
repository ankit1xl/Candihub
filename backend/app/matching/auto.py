"""Automatic CV ↔ job scoring (no manual "Match" step, no AI calls).

* A CV finishes processing  → it is scored against every confirmed ("ready") job.
* A job is confirmed         → every active candidate is scored against it.

Each score depends only on that candidate's CV and that job's confirmed requirements, so
results are stored per (candidate, job) in ``candidate_job_scores`` and never compared with
other candidates. ``spec_hash`` ties every score to the exact requirements and model version;
when either changes the affected scores are recalculated.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import and_, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.matching import config as C
from app.matching.engine import build_job_spec, compute_features
from app.matching.scoring import JobSpec, ScoreResult, ScoringConfigError, check_scorable, score_candidate
from app.models import Candidate, CandidateDocument, CandidateJobScore, JobDescription, ProcessingJob
from app.worker.queue import enqueue_once

log = logging.getLogger(__name__)
BATCH = 200


def spec_hash(spec: JobSpec) -> str:
    payload = json.dumps({"model": C.MODEL_VERSION, "embedding": get_settings().embedding_model, "spec": spec.to_dict()},
                         sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def criterion_payload(s: ScoreResult) -> dict:
    return s.criterion_scores_dict() | {
        "_mandatory_items": [vars(i) for i in s.mandatory_items],
        "_relevant_experience_months": s.relevant_experience_months,
        "_band": [s.band, s.band_label],
    }


def _scorable_candidates(db: Session, ids: list[int] | None = None) -> dict[int, int]:
    """candidate_id → active document id, for active candidates whose CV is fully processed."""
    q = (select(Candidate.id, CandidateDocument.id)
         .join(CandidateDocument, CandidateDocument.id == Candidate.active_document_id)
         .where(Candidate.status == "active", CandidateDocument.status == "completed"))
    if ids is not None:
        q = q.where(Candidate.id.in_(ids))
    return dict(db.execute(q).all())


def _current_spec(db: Session, job: JobDescription) -> tuple[JobSpec, str] | None:
    """The job's current requirements and their hash. None when the job has nothing to score."""
    spec = build_job_spec(db, job)
    try:
        check_scorable(spec)
    except ScoringConfigError:
        return None
    return spec, spec_hash(spec)


def _store(db: Session, job_id: int, h: str, results: list[tuple[ScoreResult, dict, int]]) -> None:
    if not results:
        return
    now = datetime.now(timezone.utc)
    rows = [{
        "candidate_id": s.candidate_id, "job_id": job_id, "document_id": doc_id, "model_version": C.MODEL_VERSION,
        "final_score": s.final_score, "score_upper_bound": s.upper_bound, "evidence_coverage": s.evidence_coverage,
        "mandatory_status": s.mandatory_status, "band": s.band, "criterion_scores": criterion_payload(s),
        "features": feats, "spec_hash": h, "computed_at": now,
    } for s, feats, doc_id in results]
    stmt = insert(CandidateJobScore).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["candidate_id", "job_id"],
        set_={k: stmt.excluded[k] for k in rows[0] if k not in ("candidate_id", "job_id")},
    )
    db.execute(stmt)


def _score(db: Session, job: JobDescription, spec: JobSpec, h: str, docs: dict[int, int]) -> int:
    model = get_settings().embedding_model
    feats = compute_features(db, job.id, spec, list(docs), model)
    _store(db, job.id, h, [(score_candidate(spec, f), f.to_dict(), docs[cid]) for cid, f in feats.items()])
    return len(feats)


def score_job(job_id: int) -> int:
    """Score every active candidate against one confirmed job. Returns the number scored."""
    with session_scope() as db:
        job = db.get(JobDescription, job_id)
        if job is None or job.status != "ready":
            return 0
        current = _current_spec(db, job)
        if current is None:
            job.score_spec = job.score_spec_hash = None
            db.execute(delete(CandidateJobScore).where(CandidateJobScore.job_id == job_id))
            return 0
        spec, h = current
        job.score_spec, job.score_spec_hash = spec.to_dict(), h
        candidate_ids = sorted(_scorable_candidates(db))
    total = 0
    for i in range(0, len(candidate_ids), BATCH):
        with session_scope() as db:
            job = db.get(JobDescription, job_id)
            if job is None or job.status != "ready" or job.score_spec_hash != h:
                return total  # the job changed meanwhile; a newer job_score run takes over
            spec = JobSpec.from_dict(job.score_spec)
            docs = _scorable_candidates(db, candidate_ids[i: i + BATCH])
            total += _score(db, job, spec, h, docs)
    with session_scope() as db:
        # Remove scores of candidates that are no longer scorable or were scored against old requirements.
        keep = _scorable_candidates(db)
        db.execute(delete(CandidateJobScore).where(
            CandidateJobScore.job_id == job_id,
            (CandidateJobScore.spec_hash != h) | CandidateJobScore.candidate_id.notin_(list(keep) or [0]),
        ))
    log.info("scored %s candidates against job %s", total, job_id)
    return total


def score_candidate_all_jobs(candidate_id: int) -> int:
    """Score one candidate against every confirmed job. Returns the number of jobs scored."""
    n = 0
    with session_scope() as db:
        docs = _scorable_candidates(db, [candidate_id])
        if not docs:
            db.execute(delete(CandidateJobScore).where(CandidateJobScore.candidate_id == candidate_id))
            return 0
        jobs = db.execute(select(JobDescription).where(JobDescription.status == "ready").order_by(JobDescription.id)).scalars().all()
        for job in jobs:
            current = _current_spec(db, job)
            if current is None:
                continue
            spec, h = current
            if job.score_spec_hash != h:
                # The job's requirements / model changed: re-score the whole job (includes this candidate).
                enqueue_once(db, "job_score", job_description_id=job.id)
                continue
            if _pending_job_score(db, job.id):
                continue  # a full re-score of this job is waiting and will include this candidate
            n += _score(db, job, spec, h, docs)
    return n


def _pending_job_score(db: Session, job_id: int) -> bool:
    return db.execute(select(ProcessingJob.id).where(
        ProcessingJob.job_type == "job_score", ProcessingJob.job_description_id == job_id,
        ProcessingJob.status == "queued").limit(1)).first() is not None


def refresh_stale_jobs() -> int:
    """Queue a re-score for confirmed jobs whose stored scores no longer match the current
    requirements or scoring model (e.g. after an upgrade). Returns the number queued."""
    n = 0
    with session_scope() as db:
        for job in db.execute(select(JobDescription).where(JobDescription.status == "ready")).scalars():
            current = _current_spec(db, job)
            if current is None:
                continue
            h = current[1]
            stale = job.score_spec_hash != h or db.execute(select(CandidateJobScore.id).where(
                CandidateJobScore.job_id == job.id, CandidateJobScore.spec_hash != h).limit(1)).first() is not None
            missing = db.execute(
                select(Candidate.id).join(CandidateDocument, CandidateDocument.id == Candidate.active_document_id)
                .outerjoin(CandidateJobScore, and_(CandidateJobScore.candidate_id == Candidate.id,
                                                   CandidateJobScore.job_id == job.id))
                .where(Candidate.status == "active", CandidateDocument.status == "completed",
                       CandidateDocument.processed_at < func.now() - text("interval '10 minutes'"),
                       CandidateJobScore.id.is_(None)).limit(1)
            ).first() is not None
            if stale or missing:
                enqueue_once(db, "job_score", job_description_id=job.id)
                n += 1
    return n
