"""Manual resolution of uncertain duplicate identities (HR decides; never automatic on names)."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from app.models import (
    Candidate,
    CandidateCertification,
    CandidateDocument,
    CandidateEducation,
    CandidateEmbedding,
    CandidateEvidence,
    CandidateExperience,
    CandidateProject,
    CandidateSkill,
    IdentityMatch,
    MatchResult,
)
from app.processing.cv_pipeline import SEARCH_TSV_SQL
from app.services.audit import audit

PROFILE_TABLES = (CandidateExperience, CandidateSkill, CandidateProject, CandidateEducation, CandidateCertification,
                  CandidateEvidence, CandidateEmbedding)


def merge_candidates(db: Session, source_id: int, target_id: int, user_id: int) -> Candidate:
    """Merge ``source`` into ``target``. The most recently processed CV becomes the active profile."""
    if source_id == target_id:
        raise ValueError("Cannot merge a candidate with itself")
    source, target = db.get(Candidate, source_id), db.get(Candidate, target_id)
    if source is None or target is None:
        raise ValueError("Candidate not found")

    docs = db.execute(
        select(CandidateDocument).where(CandidateDocument.candidate_id.in_([source_id, target_id]),
                                        CandidateDocument.duplicate_of_document_id.is_(None))
    ).scalars().all()
    completed = [d for d in docs if d.status == "completed" and d.processed_at]
    newest = max(completed, key=lambda d: d.processed_at) if completed else None

    if newest is not None and newest.candidate_id == source_id:
        for t in PROFILE_TABLES:
            db.execute(delete(t).where(t.candidate_id == target_id))
            db.execute(update(t).where(t.candidate_id == source_id).values(candidate_id=target_id))
        for f in ("full_name", "email", "phone", "phone_digits", "location", "current_title", "summary",
                  "total_experience_months", "experience_known", "industries"):
            setattr(target, f, getattr(source, f))
        target.active_document_id = newest.id
    else:
        for t in PROFILE_TABLES:
            db.execute(delete(t).where(t.candidate_id == source_id))

    db.execute(update(CandidateDocument).where(CandidateDocument.candidate_id == source_id).values(candidate_id=target_id))
    ordered = sorted([d for d in docs], key=lambda d: (d.created_at, d.id))
    for i, d in enumerate(ordered, start=1):
        d.candidate_id = target_id
        d.version_number = i
        d.is_active = newest is not None and d.id == newest.id

    # Historical results of the source would conflict with the target's rows in the same run.
    db.execute(delete(MatchResult).where(MatchResult.candidate_id == source_id))
    db.execute(text(
        "UPDATE shortlist_candidates sc SET candidate_id = :t WHERE candidate_id = :s AND NOT EXISTS "
        "(SELECT 1 FROM shortlist_candidates x WHERE x.shortlist_id = sc.shortlist_id AND x.candidate_id = :t)"
    ), {"s": source_id, "t": target_id})
    db.execute(update(IdentityMatch).where(
        ((IdentityMatch.candidate_id == source_id) & (IdentityMatch.possible_match_candidate_id == target_id))
        | ((IdentityMatch.candidate_id == target_id) & (IdentityMatch.possible_match_candidate_id == source_id))
    ).values(status="merged", resolved_by=user_id, resolved_at=datetime.now(timezone.utc)))
    target.last_activity_at = datetime.now(timezone.utc)
    db.flush()
    db.delete(source)
    db.flush()
    db.execute(SEARCH_TSV_SQL, {"cid": target_id})
    if target.active_document_id:
        from app.worker.queue import enqueue_once

        enqueue_once(db, "cv_score", document_id=target.active_document_id)
    audit(db, user_id, "candidate.merged", "candidate", target_id, {"merged_candidate_id": source_id})
    return target
