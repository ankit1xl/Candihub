from datetime import datetime, timezone

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app.models import JobDescription, JobRequirement, MatchRun, ProcessingJob, Shortlist, ShortlistCandidate
from app.processing.file_validation import FileRejected, safe_filename, validate_upload
from app.processing.jd_pipeline import REQUIREMENT_KINDS, replace_requirements
from app.processing.text_extraction import ExtractionError, extract_text
from app.security import DB, Member, Recruiter
from app.services import rate_limit, settings_service, storage
from app.services.audit import audit
from app.worker import queue

router = APIRouter(tags=["jobs"])


def job_out(j: JobDescription, reqs: list[JobRequirement] | None = None, extra: dict | None = None) -> dict:
    out = {
        "id": j.id, "title": j.title, "department": j.department, "location": j.location, "status": j.status,
        "source_type": j.source_type, "source_filename": j.source_filename, "summary": j.summary,
        "min_experience_months": j.min_experience_months, "experience_text": j.experience_text,
        "experience_mandatory": j.experience_mandatory, "error_message": j.error_message, "created_at": j.created_at,
        "updated_at": j.updated_at, "confirmed_at": j.confirmed_at,
    }
    if reqs is not None:
        out["requirements"] = [{"id": r.id, "kind": r.kind, "text": r.text, "is_mandatory": r.is_mandatory,
                                "is_core": r.kind in ("required_skill", "preferred_skill") and (r.weight or 1) >= 2,
                                "items": [{"name": i["name"], "aliases": i.get("aliases", [])} for i in (r.items or [])],
                                "aliases": r.aliases or [], "position": r.position} for r in reqs]
        out["raw_text"] = j.raw_text
        out["soft_skills"] = (j.extracted_json or {}).get("soft_skills", [])
        out["embedded_instructions_detected"] = bool((j.extracted_json or {}).get("embedded_instructions_detected"))
    return out | (extra or {})


def _get(db, job_id: int) -> JobDescription:
    j = db.get(JobDescription, job_id)
    if j is None:
        raise HTTPException(404, "Job description not found")
    return j


JOB_STATUSES = ("draft", "processing", "review", "embedding", "ready", "failed", "archived")
JOB_SORTS = {
    "recent": [JobDescription.created_at.desc(), JobDescription.id.desc()],
    "updated": [JobDescription.updated_at.desc(), JobDescription.id.desc()],
    "title": [func.lower(JobDescription.title).asc(), JobDescription.id],
}


@router.get("/jobs")
def list_jobs(
    _: Member, db: DB, status: str | None = Query(None, max_length=200), include_archived: bool = False,
    q: str | None = Query(None, max_length=200), sort: str = Query("recent", pattern="^(recent|updated|title)$"),
    limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0),
):
    """Jobs, newest first. ``status`` (comma separated) wins over ``include_archived``."""
    stmt = select(JobDescription)
    if statuses := csv_values(status, JOB_STATUSES, "status"):
        stmt = stmt.where(JobDescription.status.in_(statuses))
    elif not include_archived:
        stmt = stmt.where(JobDescription.status != "archived")
    if term := search_text(q):
        pattern = like(term)
        stmt = stmt.where(or_(JobDescription.title.ilike(pattern, escape=LIKE_ESCAPE),
                              JobDescription.department.ilike(pattern, escape=LIKE_ESCAPE),
                              JobDescription.location.ilike(pattern, escape=LIKE_ESCAPE)))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    status_counts = dict(db.execute(select(JobDescription.status, func.count()).group_by(JobDescription.status)).all())
    jobs = db.execute(stmt.order_by(*JOB_SORTS[sort]).limit(limit).offset(offset)).scalars().all()
    ids = [j.id for j in jobs]
    counts, last_runs, shortlisted = {}, {}, {}
    if ids:
        counts = {jid: dict() for jid in ids}
        for jid, kind, n in db.execute(select(JobRequirement.job_id, JobRequirement.kind, func.count())
                                       .where(JobRequirement.job_id.in_(ids)).group_by(JobRequirement.job_id, JobRequirement.kind)):
            counts[jid][kind] = n
        last_runs = dict(db.execute(select(MatchRun.job_id, func.max(MatchRun.created_at)).where(MatchRun.job_id.in_(ids))
                                    .group_by(MatchRun.job_id)).all())
        shortlisted = dict(db.execute(select(Shortlist.job_id, func.count(ShortlistCandidate.candidate_id))
                                      .join(ShortlistCandidate, ShortlistCandidate.shortlist_id == Shortlist.id)
                                      .where(Shortlist.job_id.in_(ids)).group_by(Shortlist.job_id)).all())
    return {"total": total, "status_counts": status_counts, "items": [
        job_out(j, extra={"requirement_counts": counts.get(j.id, {}), "last_search_at": last_runs.get(j.id),
                          "shortlisted": shortlisted.get(j.id, 0)}) for j in jobs]}


class JobCreateIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    department: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=60_000)
    manual: bool = False


@router.post("/jobs", status_code=201)
def create_job(body: JobCreateIn, user: Recruiter, db: DB):
    if body.manual:
        if not body.title:
            raise HTTPException(400, "A title is required")
        j = JobDescription(title=body.title.strip(), department=body.department, location=body.location, status="review",
                           source_type="manual", raw_text=body.text, created_by=user.id)
        db.add(j)
        db.flush()
    else:
        if not body.text or len(body.text.strip()) < 50:
            raise HTTPException(400, "Paste the full job description (at least 50 characters)")
        rate_limit.enforce("jd_ai", user.id)
        j = JobDescription(title=(body.title or "Untitled job").strip(), department=body.department, location=body.location,
                           status="processing", source_type="text", raw_text=body.text.strip(), created_by=user.id)
        db.add(j)
        db.flush()
        queue.enqueue(db, "jd_extract", job_description_id=j.id)
    audit(db, user.id, "job.created", "job", j.id, {"source": j.source_type})
    db.commit()
    return job_out(j, [])


@router.post("/jobs/upload", status_code=201)
def upload_job(user: Recruiter, db: DB, file: UploadFile = File(...), title: str | None = Form(None),
               department: str | None = Form(None), location: str | None = Form(None)):
    rate_limit.enforce("jd_ai", user.id)
    limits = settings_service.get_section(db, "uploads")
    data = file.file.read(limits["max_file_mb"] * 1024 * 1024 + 1)
    name = safe_filename(file.filename or "job")
    try:
        vf = validate_upload(name, data, limits["max_file_mb"] * 1024 * 1024, allow_images=False)
        ai_ocr = settings_service.get_section(db, "ai")["ocr_mode"]
        extracted = extract_text(data, vf.extension, "tesseract" if ai_ocr in ("auto", "tesseract") else "off")
    except (FileRejected, ExtractionError) as exc:
        raise HTTPException(400, str(exc)) from exc
    digest = storage.sha256_hex(data)
    path = storage.save_bytes(data, digest, vf.extension, "jd", company_id=user.company_id)
    j = JobDescription(title=(title or "Untitled job").strip()[:200], department=department, location=location,
                       status="processing", source_type="file", source_filename=name, storage_path=path,
                       raw_text=extracted.text, created_by=user.id)
    db.add(j)
    db.flush()
    queue.enqueue(db, "jd_extract", job_description_id=j.id)
    audit(db, user.id, "job.created", "job", j.id, {"source": "file"})
    db.commit()
    return job_out(j, [])


@router.get("/jobs/{job_id}")
def get_job(job_id: int, _: Member, db: DB):
    j = _get(db, job_id)
    reqs = db.execute(select(JobRequirement).where(JobRequirement.job_id == job_id)
                      .order_by(JobRequirement.kind, JobRequirement.position)).scalars().all()
    pj = db.execute(select(ProcessingJob).where(ProcessingJob.job_description_id == job_id)
                    .order_by(ProcessingJob.id.desc()).limit(1)).scalar_one_or_none()
    return job_out(j, reqs, {
        "processing": {"status": pj.status, "type": pj.job_type, "attempts": pj.attempts, "last_error": pj.last_error} if pj else None,
    })


class JobUpdateIn(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    department: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    summary: str | None = Field(default=None, max_length=5000)
    min_experience_months: int | None = Field(default=None, ge=0, le=600)
    experience_text: str | None = Field(default=None, max_length=2000)
    experience_mandatory: bool | None = None


@router.patch("/jobs/{job_id}")
def update_job(job_id: int, body: JobUpdateIn, user: Recruiter, db: DB):
    j = _get(db, job_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(j, k, v)
    if j.min_experience_months == 0:
        j.min_experience_months = None
    if not j.min_experience_months:
        j.experience_mandatory = False
    if j.status == "ready" and set(changes) & {"title", "summary", "experience_text"}:
        j.status = "review"  # embeddings must be regenerated
    audit(db, user.id, "job.updated", "job", job_id, {"fields": sorted(changes)})
    db.commit()
    return {"ok": True, "status": j.status}


class SkillItemIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    aliases: list[str] = Field(default_factory=list, max_length=20)


class RequirementIn(BaseModel):
    kind: str
    text: str = Field(min_length=1, max_length=400)
    is_mandatory: bool = False
    is_core: bool = False
    items: list[SkillItemIn] = Field(default_factory=list, max_length=40)
    aliases: list[str] = Field(default_factory=list, max_length=20)


class RequirementsIn(BaseModel):
    requirements: list[RequirementIn] = Field(max_length=200)


@router.put("/jobs/{job_id}/requirements")
def put_requirements(job_id: int, body: RequirementsIn, user: Recruiter, db: DB):
    j = _get(db, job_id)
    if j.status == "processing":
        raise HTTPException(409, "Requirements are still being extracted")
    for r in body.requirements:
        if r.kind not in REQUIREMENT_KINDS:
            raise HTTPException(400, f"Unknown requirement kind '{r.kind}'")
    try:
        replace_requirements(db, j, [r.model_dump() for r in body.requirements])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if j.status in ("ready", "failed", "draft"):
        j.status = "review"
    audit(db, user.id, "job.requirements_updated", "job", job_id, {"count": len(body.requirements)})
    db.commit()
    return {"ok": True, "status": j.status}


@router.post("/jobs/{job_id}/confirm")
def confirm_job(job_id: int, user: Recruiter, db: DB):
    j = _get(db, job_id)
    if j.status not in ("review", "failed", "ready"):
        raise HTTPException(409, f"Job is {j.status}; it can be confirmed once requirements are extracted")
    n = db.execute(select(func.count()).where(JobRequirement.job_id == job_id)).scalar_one()
    if n == 0 and not j.summary:
        raise HTTPException(400, "Add at least one requirement before confirming")
    rate_limit.enforce("jd_ai", user.id)
    j.status = "embedding"
    j.confirmed_at = datetime.now(timezone.utc)
    j.confirmed_by = user.id
    j.error_message = None
    queue.enqueue(db, "jd_embed", job_description_id=job_id)
    audit(db, user.id, "job.confirmed", "job", job_id)
    db.commit()
    return {"ok": True, "status": j.status}


@router.post("/jobs/{job_id}/reextract")
def reextract_job(job_id: int, user: Recruiter, db: DB):
    j = _get(db, job_id)
    if not j.raw_text:
        raise HTTPException(400, "This job has no source text to extract from")
    rate_limit.enforce("jd_ai", user.id)
    j.status = "processing"
    j.error_message = None
    queue.enqueue(db, "jd_extract", job_description_id=job_id)
    audit(db, user.id, "job.reextract", "job", job_id)
    db.commit()
    return {"ok": True}


@router.post("/jobs/{job_id}/archive")
def archive_job(job_id: int, user: Recruiter, db: DB, archived: bool = Query(True)):
    j = _get(db, job_id)
    if archived:
        j.status = "archived"
    elif j.status == "archived":
        j.status = "review"
    audit(db, user.id, "job.archived" if archived else "job.restored", "job", job_id)
    db.commit()
    return {"ok": True}


