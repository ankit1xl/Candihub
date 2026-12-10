# featureos:sign-in-code@1.0.0 featureos:multi-smtp@1.0.0
"""Dashboard, processing centre, settings and audit log endpoints."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, func, or_, select, text

from app.api.listing import LIKE_ESCAPE, csv_values, like, period_start, search_text
from app.config import get_settings
from app.matching import config as MC
from app.models import (
    AuditLog,
    Company,
    Candidate,
    CandidateDocument,
    IdentityMatch,
    JobDescription,
    MatchRun,
    ProcessingJob,
    User,
)
from app import tenancy
from app.security import DB, SUPER_ADMIN, Developer, Manager, Member, Recruiter, SuperAdmin
from app.services import ai_credentials, companies, mailer, rate_limit, settings_service
from app.services.audit import audit
from app.worker import queue

router = APIRouter(tags=["admin"])


@router.get("/dashboard")
def dashboard(_: Member, db: DB):
    doc_counts = dict(db.execute(select(CandidateDocument.status, func.count()).group_by(CandidateDocument.status)).all())
    pending = sum(doc_counts.get(s, 0) for s in ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings"))
    recent_uploads = db.execute(
        select(CandidateDocument, Candidate.full_name).outerjoin(Candidate, Candidate.id == CandidateDocument.candidate_id)
        .order_by(CandidateDocument.id.desc()).limit(8)
    ).all()
    recent_runs = db.execute(
        select(MatchRun, JobDescription.title, User.full_name).join(JobDescription, JobDescription.id == MatchRun.job_id)
        .outerjoin(User, User.id == MatchRun.created_by).order_by(MatchRun.created_at.desc()).limit(8)
    ).all()
    top_skills = db.execute(text(
        "SELECT s.name, COUNT(*) AS n FROM candidate_skills cs JOIN skills s ON s.id = cs.skill_id "
        "JOIN candidates c ON c.id = cs.candidate_id AND c.status = 'active' "
        "GROUP BY s.name ORDER BY n DESC, s.name LIMIT 12")).all()
    exp_buckets = db.execute(text(
        """
        SELECT bucket, COUNT(*) FROM (
          SELECT CASE WHEN total_experience_months IS NULL THEN 'Unknown'
                      WHEN total_experience_months < 24 THEN '0–2 yrs'
                      WHEN total_experience_months < 60 THEN '2–5 yrs'
                      WHEN total_experience_months < 120 THEN '5–10 yrs'
                      ELSE '10+ yrs' END AS bucket
          FROM candidates WHERE status = 'active') x GROUP BY bucket
        """)).all()
    job_matches = db.execute(text(
        """
        SELECT j.id, j.title,
               COUNT(s.id) AS scored,
               COUNT(s.id) FILTER (WHERE s.final_score >= 80) AS strong,
               COUNT(s.id) FILTER (WHERE s.final_score >= 65 AND s.final_score < 80) AS good,
               (ARRAY_AGG(c.full_name ORDER BY s.final_score DESC, c.id) FILTER (WHERE s.id IS NOT NULL))[1] AS top_name,
               MAX(s.final_score) AS top_score,
               COUNT(s.id) FILTER (WHERE s.final_score >= 50 AND s.final_score < 65) AS partial,
               COUNT(s.id) FILTER (WHERE s.final_score < 50) AS weak
        FROM job_descriptions j
        LEFT JOIN candidate_job_scores s ON s.job_id = j.id AND s.spec_hash = j.score_spec_hash
        LEFT JOIN candidates c ON c.id = s.candidate_id
        WHERE j.status = 'ready' AND (s.id IS NULL OR c.status = 'active')
        GROUP BY j.id, j.title ORDER BY j.updated_at DESC LIMIT 8
        """)).all()
    uploads_by_day = db.execute(text(
        "SELECT to_char(date_trunc('day', created_at), 'YYYY-MM-DD') AS day, COUNT(*) FROM candidate_documents "
        "WHERE created_at > now() - interval '14 days' GROUP BY 1 ORDER BY 1")).all()
    return {
        "totals": {
            "candidates": db.execute(select(func.count()).where(Candidate.status == "active")).scalar_one(),
            "uploaded_cvs": sum(v for k, v in doc_counts.items() if k != "not_cv"),
            "processed_cvs": doc_counts.get("completed", 0),
            "pending_cvs": pending,
            "failed_cvs": doc_counts.get("failed", 0),
            "duplicate_cvs": doc_counts.get("duplicate", 0),
            "active_jobs": db.execute(select(func.count()).where(JobDescription.status.notin_(["archived"]))).scalar_one(),
            "ready_jobs": db.execute(select(func.count()).where(JobDescription.status == "ready")).scalar_one(),
            "identity_reviews": db.execute(select(func.count()).where(IdentityMatch.status == "pending")).scalar_one(),
        },
        "recent_uploads": [{"id": d.id, "filename": d.original_filename, "status": d.status, "candidate_id": d.candidate_id,
                            "source": d.source,
                            "candidate_name": n, "created_at": d.created_at} for d, n in recent_uploads],
        "recent_searches": [{"run_id": r.id, "job_id": r.job_id, "job_title": t, "pool_size": r.pool_size,
                             "duration_ms": r.duration_ms, "created_by": u, "created_at": r.created_at}
                            for r, t, u in recent_runs],
        "job_matches": [{"job_id": i, "job_title": t, "scored": n, "strong": st, "good": g, "partial": p, "weak": w,
                         "top_candidate": tn, "top_score": round(ts, 1) if ts is not None else None}
                        for i, t, n, st, g, tn, ts, p, w in job_matches],
        "top_skills": [{"name": n, "count": c} for n, c in top_skills],
        "experience_distribution": [{"bucket": b, "count": c} for b, c in exp_buckets],
        "uploads_by_day": [{"day": d, "count": c} for d, c in uploads_by_day],
        "ai_configured": ai_credentials.is_configured(db),
    }


# Best current score per active candidate, counting only scores of open jobs whose requirements are unchanged.
_BEST_SCORES = """
    SELECT s.candidate_id, MAX(s.final_score) AS top
    FROM candidate_job_scores s
    JOIN job_descriptions j ON j.id = s.job_id AND j.status = 'ready' AND j.score_spec_hash = s.spec_hash
    JOIN candidates c ON c.id = s.candidate_id AND c.status = 'active'
    GROUP BY s.candidate_id
"""
_PENDING_DOC = ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings")


def _period_counts(db, start: datetime, end: datetime) -> dict:
    """CVs received in [start, end) and how far they got: read, scored, good match or better, strong match."""
    good_min = next(t for t, k, _ in MC.BANDS if k == "good")
    strong_min = next(t for t, k, _ in MC.BANDS if k == "strong")
    row = db.execute(text(f"""
        WITH docs AS (
            SELECT id, candidate_id, status FROM candidate_documents
            WHERE created_at >= :start AND created_at < :end AND status <> 'not_cv'
        ),
        cands AS (SELECT DISTINCT candidate_id FROM docs WHERE candidate_id IS NOT NULL),
        best AS ({_BEST_SCORES})
        SELECT
            (SELECT COUNT(*) FROM docs),
            (SELECT COUNT(*) FROM docs WHERE status = 'completed'),
            (SELECT COUNT(*) FROM docs WHERE status = ANY(:pending)),
            (SELECT COUNT(*) FROM best b JOIN cands USING (candidate_id)),
            (SELECT COUNT(*) FROM best b JOIN cands USING (candidate_id) WHERE b.top >= :good),
            (SELECT COUNT(*) FROM best b JOIN cands USING (candidate_id) WHERE b.top >= :strong)
    """), {"start": start, "end": end, "pending": list(_PENDING_DOC), "good": good_min, "strong": strong_min}).one()
    received, read, pending, scored, good, strong = row
    return {"received": received, "read": read, "pending": pending, "scored": scored, "good": good, "strong": strong}


@router.get("/dashboard/overview")
def dashboard_overview(_: Member, db: DB, days: int = Query(14, ge=1, le=90),
                       tz: str = Query("UTC", max_length=64)):
    """Figures for the dashboard's period view: this period vs the previous one, the inbox-to-shortlist
    funnel, CVs received per day (both periods, bucketed in the viewer's time zone) and the best new matches."""
    # The viewer's IANA time zone, checked against PostgreSQL's own list (Windows Python has no tz database).
    if not db.execute(text("SELECT EXISTS (SELECT 1 FROM pg_timezone_names WHERE name = :tz)"), {"tz": tz}).scalar():
        tz = "UTC"
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=days)
    prev_start = start - timedelta(days=days)
    current = _period_counts(db, start, now)
    previous = _period_counts(db, prev_start, start)

    by_day = db.execute(text(
        "SELECT to_char(date_trunc('day', created_at AT TIME ZONE :tz), 'YYYY-MM-DD') AS day, COUNT(*) "
        "FROM candidate_documents WHERE created_at >= :since AND status <> 'not_cv' GROUP BY 1 ORDER BY 1"),
        {"tz": tz, "since": prev_start - timedelta(days=1)}).all()

    best = db.execute(text("""
        SELECT * FROM (
            SELECT DISTINCT ON (s.candidate_id)
                   s.candidate_id, c.full_name, c.current_title, c.total_experience_months,
                   s.job_id, j.title, s.final_score, d.source, d.created_at
            FROM candidate_job_scores s
            JOIN job_descriptions j ON j.id = s.job_id AND j.status = 'ready' AND j.score_spec_hash = s.spec_hash
            JOIN candidates c ON c.id = s.candidate_id AND c.status = 'active'
            JOIN candidate_documents d ON d.id = s.document_id
            WHERE d.created_at >= :start
            ORDER BY s.candidate_id, s.final_score DESC, j.id
        ) x ORDER BY final_score DESC, candidate_id LIMIT 6
    """), {"start": start}).all()

    # The people behind "strong matches" (same definition as the count: received in the period, best score ≥ strong)
    strong_min = next(t for t, k, _ in MC.BANDS if k == "strong")
    strong_people = db.execute(text(f"""
        WITH cands AS (
            SELECT DISTINCT candidate_id FROM candidate_documents
            WHERE created_at >= :start AND created_at < :end AND status <> 'not_cv' AND candidate_id IS NOT NULL
        ),
        best AS ({_BEST_SCORES})
        SELECT b.candidate_id, c.full_name, b.top
        FROM best b JOIN cands USING (candidate_id) JOIN candidates c ON c.id = b.candidate_id
        WHERE b.top >= :strong ORDER BY b.top DESC, b.candidate_id LIMIT 5
    """), {"start": start, "end": now, "strong": strong_min}).all()

    return {
        "days": days,
        "timezone": tz,
        "current": current,
        "previous": previous,
        "strong_candidates": [{"candidate_id": cid, "candidate_name": name, "score": round(top, 1)}
                              for cid, name, top in strong_people],
        "by_day": [{"day": d, "count": c} for d, c in by_day],
        "best_matches": [{
            "candidate_id": cid, "candidate_name": name, "current_role": role, "total_experience_months": months,
            "job_id": jid, "job_title": title, "score": round(score, 1),
            "band": MC.band(score)[0], "band_label": MC.band(score)[1],
            "source": source, "received_at": received_at,
        } for cid, name, role, months, jid, title, score, source, received_at in best],
    }


@router.get("/platform")
def platform_overview(_: SuperAdmin, db: DB):
    """Super admin: how much every company holds (numbers only, never records), the platform totals, accounts per role
    and the state of the platform's integrations."""
    s = get_settings()
    rows = db.execute(select(Company).order_by(Company.name, Company.id)).scalars().all()
    per_company = companies.counts(db, [c.id for c in rows])
    total = companies._empty()  # noqa: SLF001 - the same shape, summed

    def add(into: dict, part: dict) -> None:
        for k, v in part.items():
            if isinstance(v, dict):
                add(into[k], v)
            elif k == "last_success_at":
                into[k] = max((x for x in (into[k], v) if x is not None), default=None)
            else:
                into[k] += v

    for c in rows:
        add(total, per_company[c.id])
    docs = total["documents"]
    users = dict(((r, a), n) for r, a, n in db.execute(
        select(User.role, User.is_active, func.count())
        # A former super admin (no company, role handed over) is kept for the audit trail, not counted as staff.
        .where(or_(User.company_id.isnot(None), User.role == SUPER_ADMIN))
        .group_by(User.role, User.is_active)).all())
    accounts = {r: {"active": users.get((r, True), 0), "inactive": users.get((r, False), 0)}
                for r in (SUPER_ADMIN, "developer", "recruiter", "employee")}
    return {
        "companies": {"total": len(rows), "active": sum(1 for c in rows if c.is_active)},
        "per_company": [companies.company_out(c, per_company[c.id]) for c in rows],
        "cvs_evaluated": docs["evaluated"],
        "cvs_evaluated_by_source": {"upload": docs["evaluated_upload"], "email": docs["evaluated_email"]},
        "cvs_evaluated_last_30_days": docs["evaluated_last_30_days"],
        "documents": {k: docs[k] for k in ("received", "duplicates", "failed", "pending", "not_cv")},
        "candidates": total["candidates"],
        "jobs": total["jobs"],
        "scores": total["scores"],
        "accounts": accounts,
        "gmail": {
            "connected": total["mailboxes"]["connected"] > 0,
            "mailboxes": total["mailboxes"]["total"],
            "connected_mailboxes": total["mailboxes"]["connected"],
            "last_success_at": total["mailboxes"]["last_success_at"],
        },
        "ai_configured": ai_credentials.is_configured(db),
        "embedding_model": s.embedding_model,
    }


PROCESSING_STATUSES = ("queued", "running", "completed", "failed")
PROCESSING_TYPES = ("cv_process", "cv_reembed", "jd_extract", "jd_embed", "cv_score", "job_score")


@router.get("/processing")
def processing_jobs(_: Member, db: DB, status: str | None = Query(None, max_length=200),
                    job_type: str | None = Query(None, max_length=200), q: str | None = Query(None, max_length=200),
                    limit: int = Query(25, ge=1, le=500), offset: int = Query(0, ge=0)):
    stmt = (select(ProcessingJob, CandidateDocument.original_filename, CandidateDocument.status, JobDescription.title)
            .outerjoin(CandidateDocument, CandidateDocument.id == ProcessingJob.document_id)
            .outerjoin(JobDescription, JobDescription.id == ProcessingJob.job_description_id))
    if statuses := csv_values(status, PROCESSING_STATUSES, "status"):
        stmt = stmt.where(ProcessingJob.status.in_(statuses))
    if types := csv_values(job_type, PROCESSING_TYPES, "job type"):
        stmt = stmt.where(ProcessingJob.job_type.in_(types))
    if term := search_text(q):
        pattern = like(term)
        stmt = stmt.where(or_(CandidateDocument.original_filename.ilike(pattern, escape=LIKE_ESCAPE),
                              JobDescription.title.ilike(pattern, escape=LIKE_ESCAPE),
                              ProcessingJob.last_error.ilike(pattern, escape=LIKE_ESCAPE)))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(ProcessingJob.id.desc()).limit(limit).offset(offset)).all()
    counts = dict(db.execute(select(ProcessingJob.status, func.count()).group_by(ProcessingJob.status)).all())
    return {
        "counts": counts,
        "total": total,
        "items": [{"id": j.id, "job_type": j.job_type, "status": j.status, "document_id": j.document_id,
                   "document_status": dstatus, "job_description_id": j.job_description_id, "label": fname or title,
                   "attempts": j.attempts, "max_attempts": j.max_attempts, "run_after": j.run_after,
                   "last_error": j.last_error, "created_at": j.created_at, "updated_at": j.updated_at,
                   "completed_at": j.completed_at} for j, fname, dstatus, title in rows],
    }


@router.post("/processing/{job_id}/retry")
def retry_processing(job_id: int, user: Recruiter, db: DB):
    j = db.get(ProcessingJob, job_id)
    if j is None:
        raise HTTPException(404, "Job not found")
    if j.status != "failed":
        raise HTTPException(400, "Only failed jobs can be retried")
    rate_limit.enforce("ai_retry", user.id)
    queue.requeue(db, j)
    if j.document_id:
        d = db.get(CandidateDocument, j.document_id)
        if d:
            d.status, d.error_message = "queued", None
    if j.job_description_id:
        jd = db.get(JobDescription, j.job_description_id)
        if jd:
            jd.status = "processing" if j.job_type == "jd_extract" else "embedding"
            jd.error_message = None
    audit(db, user.id, "processing.retry", "processing_job", job_id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- settings
@router.get("/settings")
def get_app_settings(_: SuperAdmin, db: DB):
    s = get_settings()
    meta = dict(db.execute(text("SELECT key, value FROM app_meta")).all())
    return {
        **settings_service.get_all(db),
        "environment": {
            "ai_configured": ai_credentials.is_configured(db),
            "ai_base_url": ai_credentials.load(db).base_url or ai_credentials.DEFAULT_BASE_URL,
            "embedding_model": s.embedding_model,
            "embedding_dimensions": s.embedding_dimensions,
            "database_embedding_model": meta.get("embedding_model"),
            "malware_scanner": "ClamAV" if s.clamav_host else "Built-in file validation only",
            "worker_in_api": s.run_worker_in_api,
        },
    }


# Registered before /settings/{section} so that path does not swallow these routes.
class AICredentialsIn(BaseModel):
    api_key: str | None = Field(default=None, max_length=400)   # empty = keep the saved key
    base_url: str | None = Field(default=None, max_length=400)  # empty = OpenAI


@router.get("/settings/ai-credentials")
def get_ai_credentials(_: SuperAdmin, db: DB):
    """The API key's status (never the key itself)."""
    return ai_credentials.status(db)


@router.put("/settings/ai-credentials")
def put_ai_credentials(body: AICredentialsIn, admin: SuperAdmin, db: DB):
    """Check the key with the provider, then save it encrypted. Applies to every worker within seconds."""
    key = body.api_key if body.api_key and body.api_key.strip() else None
    try:
        out = ai_credentials.save(db, key, body.base_url, admin.id)
    except ai_credentials.CredentialsError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    except rate_limit.RateLimited as exc:
        db.rollback()
        raise rate_limit.http_error(exc) from None
    audit(db, admin.id, "settings.ai_key_updated", "settings", "openai",
          {"key_hint": out["key_hint"], "base_url": out["base_url"], "new_key": key is not None})
    db.commit()
    return out


@router.post("/settings/ai-credentials/test")
def test_ai_credentials(admin: SuperAdmin, db: DB):
    try:
        result = ai_credentials.test_saved(db, admin.id)
    except ai_credentials.CredentialsError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    except rate_limit.RateLimited as exc:
        db.rollback()
        raise rate_limit.http_error(exc) from None
    db.commit()
    return result | {"status": ai_credentials.status(db)}


@router.delete("/settings/ai-credentials")
def delete_ai_credentials(admin: SuperAdmin, db: DB):
    out = ai_credentials.remove(db, admin.id)
    audit(db, admin.id, "settings.ai_key_removed", "settings", "openai")
    db.commit()
    return out


# Outgoing email, the single-server form (before featureos:multi-smtp@1.0.0): these act on the Primary, the first
# server in the sending order. The server list itself is in app/api/outgoing_mail.py. Registered before
# /settings/{section} so that path does not swallow it.
class MailSettingsIn(BaseModel):
    host: str = Field(max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    security: str = Field(default="starttls", pattern="^(starttls|ssl|none)$")
    username: str | None = Field(default=None, max_length=320)
    password: str | None = Field(default=None, max_length=500)  # empty = keep the saved password
    from_email: str = Field(max_length=320)
    from_name: str | None = Field(default=None, max_length=100)


@router.get("/settings/email")
def get_mail_settings(_: SuperAdmin, db: DB):
    """The outgoing mail server (never its password)."""
    return mailer.status(db)


@router.put("/settings/email")
def put_mail_settings(body: MailSettingsIn, admin: SuperAdmin, db: DB):
    """Check the server (connect, secure, sign in), then save it with the password encrypted."""
    try:
        out = mailer.save(db, body.model_dump(), admin.id)
    except mailer.MailError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    except rate_limit.RateLimited as exc:
        db.rollback()
        raise rate_limit.http_error(exc) from None
    audit(db, admin.id, "settings.mail_updated", "settings", "email",
          {"host": out["host"], "port": out["port"], "security": out["security"], "from_email": out["from_email"]})
    db.commit()
    mailer.invalidate()
    return out


@router.post("/settings/email/test")
def test_mail_settings(admin: SuperAdmin, db: DB):
    """Send a test email to the super admin's own address."""
    try:
        mailer.send_test(db, admin.email, admin.id)
    except mailer.MailError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc
    except rate_limit.RateLimited as exc:
        db.rollback()
        raise rate_limit.http_error(exc) from None
    db.commit()
    return {"ok": True, "sent_to": admin.email, "status": mailer.status(db)}


@router.delete("/settings/email")
def delete_mail_settings(admin: SuperAdmin, db: DB):
    out = mailer.remove(db, admin.id)
    audit(db, admin.id, "settings.mail_removed", "settings", "email")
    db.commit()
    mailer.invalidate()
    return mailer.status(db)


@router.put("/settings/{section}")
def put_settings(section: str, body: dict, admin: SuperAdmin, db: DB):
    try:
        value = settings_service.put_section(db, section, body, admin.id)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(db, admin.id, "settings.updated", "settings", section, value)
    db.commit()
    if section == "processing":
        from app.services.runtime_limits import invalidate

        invalidate()  # this process applies the new limits now; others within a few seconds
    return value


@router.post("/settings/reembed")
def reembed_all(admin: SuperAdmin, db: DB):
    """Queue re-embedding of every active candidate (after changing the embedding model)."""
    rate_limit.enforce("reembed", admin.id)
    total = 0
    for (company_id,) in db.execute(select(Company.id).order_by(Company.id)).all():
        with tenancy.scoped(db, tenancy.company(company_id)):  # each company's own CVs and jobs, queued in it
            total += _queue_reembed(db)
    db.execute(text("UPDATE app_meta SET value = :m WHERE key = 'embedding_model'"), {"m": get_settings().embedding_model})
    audit(db, admin.id, "settings.reembed_all", "settings", "embeddings", {"documents": total})
    db.commit()
    return {"queued": total}


def _queue_reembed(db) -> int:
    ids = [d for (d,) in db.execute(select(Candidate.active_document_id).where(Candidate.active_document_id.isnot(None)))]
    for doc_id in ids:
        queue.enqueue(db, "cv_reembed", document_id=doc_id)
    for (jid,) in db.execute(select(JobDescription.id).where(JobDescription.status == "ready")):
        queue.enqueue(db, "jd_embed", job_description_id=jid)
    db.flush()
    return len(ids)


# ---------------------------------------------------------------- AI & processing for a company's developer
@router.get("/ai/status")
def ai_status(_: Developer, db: DB):
    """What the company's developer sees of AI & processing: whether AI is set up (the key itself is the platform's
    and never shown), the models and limits in use, and this company's own processing."""
    s = get_settings()
    ai = settings_service.get_section(db, "ai")
    processing = settings_service.get_section(db, "processing")
    since = datetime.now(timezone.utc) - timedelta(days=30)
    queue_counts = dict(db.execute(select(ProcessingJob.status, func.count()).group_by(ProcessingJob.status)).all())
    docs = dict(db.execute(select(CandidateDocument.status, func.count()).group_by(CandidateDocument.status)).all())
    last_30 = db.execute(select(func.count()).select_from(CandidateDocument).where(
        CandidateDocument.status == "completed", CandidateDocument.created_at >= since)).scalar_one()
    return {
        "ai_configured": ai_credentials.is_configured(db),
        "extraction_model": ai.get("extraction_model"),
        "ocr_mode": ai.get("ocr_mode"),
        "embedding_model": s.embedding_model,
        "worker_threads": processing.get("worker_threads"),
        "ai_max_concurrency": processing.get("ai_max_concurrency"),
        "queue": {k: queue_counts.get(k, 0) for k in PROCESSING_STATUSES},
        "documents": {"evaluated": docs.get("completed", 0), "failed": docs.get("failed", 0),
                      "pending": sum(docs.get(k, 0) for k in _PENDING_DOC), "evaluated_last_30_days": last_30},
    }


@router.post("/ai/reembed")
def ai_reembed(user: Developer, db: DB):
    """Re-process the search data of this company's CVs and jobs (for example after a platform model change)."""
    rate_limit.enforce("reembed", user.id)
    n = _queue_reembed(db)
    audit(db, user.id, "settings.reembed_company", "settings", "embeddings", {"documents": n})
    db.commit()
    return {"queued": n}


class RetentionPreviewOut(BaseModel):
    enabled: bool
    days: int
    candidates_affected: int


@router.get("/settings/retention/preview")
def retention_preview(_: SuperAdmin, db: DB) -> RetentionPreviewOut:
    cfg = settings_service.get_section(db, "retention")
    with tenancy.scoped(db, tenancy.SYSTEM):  # a number across every company, never the records
        n = db.execute(text("SELECT COUNT(*) FROM candidates WHERE last_activity_at < now() - make_interval(days => :d)"),
                       {"d": cfg["candidate_retention_days"]}).scalar_one()
    return RetentionPreviewOut(enabled=cfg["enabled"], days=cfg["candidate_retention_days"], candidates_affected=n)


def audit_scope(user: User):
    """Whose log: a developer reads their company's; the super admin reads the platform's (companies, settings,
    accounts, sign-ins outside any company) and its own actions, never a company's work."""
    if user.role == SUPER_ADMIN:
        return or_(AuditLog.company_id.is_(None), AuditLog.user_id == user.id)
    if user.company_id is None:
        return AuditLog.id.is_(None)
    return AuditLog.company_id == user.company_id


@router.get("/audit-logs")
def audit_logs(user: Manager, db: DB, limit: int = Query(25, ge=1, le=500), offset: int = Query(0, ge=0),
               action: str | None = Query(None, max_length=100), user_id: int | None = Query(None, ge=0),
               period: str | None = Query(None, max_length=10), q: str | None = Query(None, max_length=200)):
    """``action``: a category ("auth") or a full action ("auth.login"). ``user_id=0`` = actions by the system."""
    stmt = select(AuditLog, User.full_name).outerjoin(User, User.id == AuditLog.user_id).where(audit_scope(user))
    if act := search_text(action):
        stmt = stmt.where(AuditLog.action.startswith(act) if "." in act
                          else (AuditLog.action == act) | AuditLog.action.startswith(act + "."))
    if user_id is not None:
        stmt = stmt.where(AuditLog.user_id.is_(None) if user_id == 0 else AuditLog.user_id == user_id)
    if since := period_start(period):
        stmt = stmt.where(AuditLog.created_at >= since)
    if term := search_text(q):
        pattern = like(term)
        stmt = stmt.where(or_(AuditLog.action.ilike(pattern, escape=LIKE_ESCAPE),
                              AuditLog.entity_type.ilike(pattern, escape=LIKE_ESCAPE),
                              AuditLog.entity_id.ilike(pattern, escape=LIKE_ESCAPE),
                              AuditLog.ip_address.ilike(pattern, escape=LIKE_ESCAPE),
                              cast(AuditLog.details, Text).ilike(pattern, escape=LIKE_ESCAPE)))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(AuditLog.id.desc()).limit(limit).offset(offset)).all()
    return {"total": total, "items": [
        {"id": a.id, "user": name, "user_id": a.user_id, "action": a.action, "entity_type": a.entity_type,
         "entity_id": a.entity_id, "details": a.details, "ip_address": a.ip_address, "created_at": a.created_at}
        for a, name in rows]}


@router.get("/audit-logs/facets")
def audit_log_facets(user: Manager, db: DB):
    """Values for the audit log filters: action categories in use and the people who appear in the log."""
    scope = audit_scope(user)
    category = func.split_part(AuditLog.action, ".", 1)
    categories = [c for (c,) in db.execute(select(category).where(scope).group_by(category).order_by(category))]
    users = [{"id": uid, "name": name} for uid, name in db.execute(
        select(User.id, User.full_name).where(select(AuditLog.id).where(AuditLog.user_id == User.id, scope).exists())
        .order_by(func.lower(User.full_name)))]
    has_system = db.execute(select(AuditLog.id).where(AuditLog.user_id.is_(None), scope).limit(1)).first() is not None
    return {"categories": categories, "users": users, "has_system": has_system}
