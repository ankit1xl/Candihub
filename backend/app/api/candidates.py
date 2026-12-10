import logging

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select

from app.ai.provider import AIError
from app.api.listing import LIKE_ESCAPE, like, search_text
from app.services import ai_summary, rate_limit
from app.models import (
    Candidate,
    CandidateDocument,
    CandidateEvidence,
    CandidateSkill,
    IdentityMatch,
    JobDescription,
    JobRequirement,
    MatchResult,
    MatchRun,
    Skill,
)
from app.processing.cv_schema import digits
from app.processing.skills import canonical_name, comparison_key
from app.security import DB, Member, Recruiter, client_ip
from app.services.audit import audit
from app.services.deletion import delete_candidate
from app.services.identity import merge_candidates
from app.worker.queue import enqueue_once

router = APIRouter(tags=["candidates"])
log = logging.getLogger(__name__)


def candidate_row(c: Candidate, skills: list[str], doc: CandidateDocument | None) -> dict:
    return {
        "id": c.id, "full_name": c.full_name, "email": c.email, "location": c.location, "current_title": c.current_title,
        "total_experience_months": c.total_experience_months, "experience_known": c.experience_known, "skills": skills,
        "status": c.status, "created_at": c.created_at, "updated_at": c.updated_at,
        "uploaded_at": doc.created_at if doc else None, "processing_status": doc.status if doc else None,
    }


@router.get("/candidates")
def list_candidates(
    _: Member, db: DB, q: str | None = Query(None, max_length=200), skill: str | None = Query(None, max_length=400),
    min_experience_months: int | None = Query(None, ge=0), status: str = "active",
    sort: str = Query("recent", pattern="^(recent|name|experience)$"),
    limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0),
):
    stmt = select(Candidate)
    if status in ("active", "archived"):
        stmt = stmt.where(Candidate.status == status)
    if term := search_text(q):
        pattern = like(term)
        stmt = stmt.where(or_(Candidate.full_name.ilike(pattern, escape=LIKE_ESCAPE),
                              Candidate.email.ilike(pattern, escape=LIKE_ESCAPE),
                              Candidate.current_title.ilike(pattern, escape=LIKE_ESCAPE),
                              Candidate.location.ilike(pattern, escape=LIKE_ESCAPE),
                              Candidate.search_tsv.op("@@")(func.websearch_to_tsquery("english", term))))
    if skill:
        for s in [x for x in skill.split(",") if x.strip()][:10]:
            key = comparison_key(canonical_name(s) or s)
            stmt = stmt.where(exists().where(CandidateSkill.candidate_id == Candidate.id, CandidateSkill.skill_id == Skill.id,
                                             Skill.normalized_key == key))
    if min_experience_months is not None:
        stmt = stmt.where(Candidate.total_experience_months >= min_experience_months)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    order = {"recent": [Candidate.created_at.desc(), Candidate.id.desc()],
             "name": [func.lower(Candidate.full_name).asc().nulls_last(), Candidate.id],
             "experience": [Candidate.total_experience_months.desc().nulls_last(), Candidate.id]}[sort]
    cands = db.execute(stmt.order_by(*order).limit(limit).offset(offset)).scalars().all()
    ids = [c.id for c in cands]
    skills: dict[int, list[str]] = {i: [] for i in ids}
    if ids:
        for cid, name in db.execute(
            select(CandidateSkill.candidate_id, Skill.name).join(Skill, Skill.id == CandidateSkill.skill_id)
            .where(CandidateSkill.candidate_id.in_(ids))
            .order_by(CandidateSkill.candidate_id, CandidateSkill.evidence_status, CandidateSkill.evidence_count.desc(), Skill.name)
        ):
            skills[cid].append(name)
    docs = {d.id: d for d in db.execute(select(CandidateDocument).where(
        CandidateDocument.id.in_([c.active_document_id for c in cands if c.active_document_id]))).scalars()}
    # The list carries the first 12 skills; skill_count is how many the candidate has, so "+N" is never short.
    return {"items": [{**candidate_row(c, skills[c.id][:12], docs.get(c.active_document_id)), "skill_count": len(skills[c.id])}
                      for c in cands], "total": total}


@router.get("/candidates/{cid}")
def get_candidate(cid: int, request: Request, user: Member, db: DB):
    c = db.get(Candidate, cid)
    if c is None:
        raise HTTPException(404, "Candidate not found")
    evidence = db.execute(select(CandidateEvidence).where(CandidateEvidence.candidate_id == cid)).scalars().all()
    ev_by_key = {(e.evidence_type, e.reference_key): e for e in evidence}
    docs = db.execute(select(CandidateDocument).where(CandidateDocument.candidate_id == cid)
                      .order_by(CandidateDocument.created_at.desc())).scalars().all()
    matches = db.execute(
        select(MatchResult, MatchRun, JobDescription.title)
        .join(MatchRun, MatchRun.id == MatchResult.run_id).join(JobDescription, JobDescription.id == MatchRun.job_id)
        .where(MatchResult.candidate_id == cid).order_by(MatchRun.created_at.desc()).limit(20)
    ).all()
    pending_matches = db.execute(select(IdentityMatch).where(
        IdentityMatch.status == "pending",
        or_(IdentityMatch.candidate_id == cid, IdentityMatch.possible_match_candidate_id == cid))).scalars().all()
    active = next((d for d in docs if d.id == c.active_document_id), None)
    audit(db, user.id, "candidate.viewed", "candidate", cid, ip=client_ip(request))
    db.commit()

    def ev(kind, key):
        e = ev_by_key.get((kind, key))
        return {"text": e.text, "source_page": e.source_page, "verified": e.verified} if e else None

    return {
        **candidate_row(c, [], active),
        "phone": c.phone, "summary": c.summary, "industries": c.industries, "active_document_id": c.active_document_id,
        "security_flags": active.security_flags if active else [],
        "verification_notes": ((active.extracted_json or {}).get("verification_notes", []) if active else []),
        "skills": sorted(
            [{"name": s.skill.name, "raw_name": s.raw_name, "category": s.category or s.skill.category,
              "evidence_status": s.evidence_status, "source_section": s.source_section, "evidence_count": s.evidence_count,
              "evidence": ev("skill", s.skill.normalized_key)} for s in c.skills],
            key=lambda x: (x["evidence_status"] != "documented", -x["evidence_count"], x["name"].lower()),
        ),
        "experience": [
            {"id": e.id, "company": e.company, "title": e.title, "location": e.location, "start_date": e.start_date,
             "end_date": e.end_date, "is_current": e.is_current, "date_precision": e.date_precision,
             "duration_months": e.duration_months, "responsibilities": e.responsibilities, "achievements": e.achievements,
             "skills_used": e.skills_used, "source_verified": e.source_verified, "evidence": ev("experience", f"experience:{e.id}")}
            for e in c.experiences
        ],
        "projects": [{"id": p.id, "name": p.name, "description": p.description, "technologies": p.technologies,
                      "achievements": p.achievements} for p in c.projects],
        "education": [{"id": e.id, "degree": e.degree, "field_of_study": e.field_of_study, "institution": e.institution,
                       "start_year": e.start_year, "end_year": e.end_year} for e in c.education],
        "certifications": [{"id": x.id, "name": x.name, "issuer": x.issuer, "year": x.year} for x in c.certifications],
        "documents": [{"id": d.id, "filename": d.original_filename, "status": d.status, "version_number": d.version_number,
                       "is_active": d.is_active, "created_at": d.created_at, "processed_at": d.processed_at,
                       "page_count": d.page_count, "used_ocr": d.used_ocr, "is_duplicate": d.duplicate_of_document_id is not None,
                       "source": d.source}
                      for d in docs],
        "previous_matches": [{"run_id": run.id, "job_id": run.job_id, "job_title": title, "rank": r.rank,
                              "final_score": r.final_score, "created_at": run.created_at} for r, run, title in matches],
        "identity_suggestions": [{"id": m.id, "other_candidate_id": m.possible_match_candidate_id if m.candidate_id == cid
                                  else m.candidate_id, "reason": m.reason} for m in pending_matches],
    }


class CandidateUpdateIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=40)
    location: str | None = Field(default=None, max_length=200)
    current_title: str | None = Field(default=None, max_length=200)
    status: str | None = Field(default=None, pattern="^(active|archived)$")


@router.patch("/candidates/{cid}")
def update_candidate(cid: int, body: CandidateUpdateIn, user: Recruiter, db: DB):
    c = db.get(Candidate, cid)
    if c is None:
        raise HTTPException(404, "Candidate not found")
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(c, k, (v.strip() or None) if isinstance(v, str) else v)
    if "phone" in changes:
        c.phone_digits = digits(c.phone) or None
    if "email" in changes and c.email:
        c.email = c.email.lower()
    if "status" in changes and c.active_document_id:
        enqueue_once(db, "cv_score", document_id=c.active_document_id)  # add or remove automatic scores
    audit(db, user.id, "candidate.updated", "candidate", cid, {"fields": sorted(changes)})
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- AI summary
AI_MESSAGES = {
    "not_configured": "AI is not set up yet. The super admin adds the OpenAI API key in Settings → AI & processing.",
    "busy": "The AI service is busy or could not be reached. Try again in a minute.",
    "failed": "The AI service could not write the summary. Try again; if it keeps failing, ask your super admin "
              "to check Settings → AI & processing.",
}


def _summary_out(state: dict) -> dict:
    return {k: state[k] for k in ("summary", "created_at", "stale", "available", "reason")}


@router.get("/candidates/{cid}/ai-summary")
def get_ai_summary(cid: int, _: Member, db: DB):
    """The saved AI summary (or null), whether it still matches the profile, and whether one can be written."""
    try:
        return _summary_out(ai_summary.state(db, cid))
    except ai_summary.SummaryUnavailable as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/candidates/{cid}/ai-summary")
def create_ai_summary(cid: int, request: Request, user: Recruiter, db: DB):
    """Write the AI summary, or return the saved one when the profile has not changed (no AI call)."""
    rate_limit.enforce("ai_summary", user.id)
    try:
        row, written = ai_summary.generate(db, cid, user.id)
    except ai_summary.SummaryUnavailable as exc:
        db.rollback()
        raise HTTPException(exc.status, str(exc)) from exc
    except AIError as exc:
        db.rollback()
        log.warning("AI summary for candidate %s failed: %s", cid, exc)
        msg = str(exc)
        key = "not_configured" if "not configured" in msg else "busy" if "temporarily unavailable" in msg else "failed"
        raise HTTPException(503 if key != "failed" else 502, AI_MESSAGES[key]) from exc
    if written:
        audit(db, user.id, "candidate.ai_summary", "candidate", cid, {"model": row.model}, client_ip(request))
    db.commit()
    return _summary_out(ai_summary.state(db, cid))


@router.delete("/candidates/{cid}")
def remove_candidate(cid: int, admin: Recruiter, db: DB):
    if not delete_candidate(db, cid, admin.id):
        raise HTTPException(404, "Candidate not found")
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- identity suggestions
@router.get("/identity-matches")
def list_identity_matches(_: Member, db: DB, status: str = Query("pending", pattern="^(pending|merged|dismissed)$"),
                          limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0)):
    stmt = select(IdentityMatch).where(IdentityMatch.status == status)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(IdentityMatch.id.desc()).limit(limit).offset(offset)).scalars().all()
    ids = {i for m in rows for i in (m.candidate_id, m.possible_match_candidate_id)}
    cands = {c.id: c for c in db.execute(select(Candidate).where(Candidate.id.in_(ids))).scalars()} if ids else {}

    def brief(c: Candidate | None):
        return None if c is None else {"id": c.id, "full_name": c.full_name, "email": c.email, "phone": c.phone,
                                        "current_title": c.current_title, "location": c.location, "created_at": c.created_at}

    return {"total": total, "items": [
        {"id": m.id, "reason": m.reason, "status": m.status, "created_at": m.created_at,
         "candidate": brief(cands.get(m.candidate_id)), "possible_match": brief(cands.get(m.possible_match_candidate_id))}
        for m in rows]}


class MergeIn(BaseModel):
    keep_candidate_id: int


@router.post("/identity-matches/{mid}/merge")
def merge_identity(mid: int, body: MergeIn, user: Recruiter, db: DB):
    m = db.get(IdentityMatch, mid)
    if m is None or m.status != "pending":
        raise HTTPException(404, "Suggestion not found")
    pair = {m.candidate_id, m.possible_match_candidate_id}
    if body.keep_candidate_id not in pair:
        raise HTTPException(400, "keep_candidate_id must be one of the two candidates")
    source = (pair - {body.keep_candidate_id}).pop()
    try:
        merge_candidates(db, source, body.keep_candidate_id, user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return {"ok": True, "candidate_id": body.keep_candidate_id}


@router.post("/identity-matches/{mid}/dismiss")
def dismiss_identity(mid: int, user: Recruiter, db: DB):
    from datetime import datetime, timezone

    m = db.get(IdentityMatch, mid)
    if m is None:
        raise HTTPException(404, "Suggestion not found")
    m.status, m.resolved_by, m.resolved_at = "dismissed", user.id, datetime.now(timezone.utc)
    audit(db, user.id, "identity.dismissed", "identity_match", mid)
    db.commit()
    return {"ok": True}


@router.get("/skills/suggest")
def suggest_skills(_: Member, db: DB, q: str = Query(..., min_length=1, max_length=80)):
    """Skill names already used by this company's candidates or jobs (the skill list itself is shared by every
    company, so it is filtered through the company's own rows, which row-level security limits to the caller's)."""
    term = search_text(q)
    if not term:
        return []
    used = or_(exists().where(CandidateSkill.skill_id == Skill.id),
               exists().where(JobRequirement.skill_id == Skill.id))
    rows = db.execute(select(Skill.name).where(Skill.name.ilike(like(term), escape=LIKE_ESCAPE), used)
                      .order_by(func.length(Skill.name), Skill.name).limit(15))
    return [r[0] for r in rows]
