import uuid

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, or_, select

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app.models import Candidate, CandidateDocument, ProcessingJob
from app.processing.ingest import ingest_cv_bytes
from app.processing.text_extraction import render_pdf_page_png
from app.security import DB, CurrentUser, Recruiter, client_ip
from app.services import rate_limit, settings_service, storage
from app.services.audit import audit
from app.services.deletion import delete_document
from app.worker import queue

router = APIRouter(tags=["documents"])
PENDING = ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings")
DOC_STATUSES = (*PENDING, "completed", "duplicate", "failed", "not_cv")


def doc_out(d: CandidateDocument, candidate_name: str | None = None, job: ProcessingJob | None = None) -> dict:
    return {
        "id": d.id, "candidate_id": d.candidate_id, "candidate_name": candidate_name, "batch_id": d.upload_batch_id,
        "filename": d.original_filename, "mime_type": d.mime_type, "file_size": d.file_size, "status": d.status,
        "source": d.source,
        "error_message": d.error_message, "duplicate_of_document_id": d.duplicate_of_document_id,
        "version_number": d.version_number, "is_active": d.is_active, "page_count": d.page_count, "used_ocr": d.used_ocr,
        "security_flags": d.security_flags or [], "created_at": d.created_at, "processed_at": d.processed_at,
        "attempts": job.attempts if job else None, "max_attempts": job.max_attempts if job else None,
        "next_attempt_at": job.run_after if job and job.status == "queued" else None,
    }


@router.post("/documents/upload")
def upload(request: Request, user: Recruiter, db: DB, files: list[UploadFile] = File(...)):
    limits = settings_service.get_section(db, "uploads")
    if len(files) > limits["max_files_per_batch"]:
        raise HTTPException(400, f"At most {limits['max_files_per_batch']} files can be uploaded at once")
    rate_limit.enforce("cv_upload", user.id, cost=max(1, len(files)))  # every file is read by the AI
    max_bytes = limits["max_file_mb"] * 1024 * 1024
    batch = uuid.uuid4()
    results = []
    for f in files:
        data = f.file.read(max_bytes + 1)
        res = ingest_cv_bytes(db, f.filename or "file", data, user.id, batch)
        results.append(vars(res))
    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("queued", "duplicate", "rejected")}
    audit(db, user.id, "documents.uploaded", "batch", batch, counts, client_ip(request))
    db.commit()
    return {"batch_id": batch, "results": results, "counts": counts}


@router.get("/documents")
def list_documents(
    _: CurrentUser, db: DB, status: str | None = Query(None, max_length=300), batch_id: uuid.UUID | None = None,
    batch_ids: str | None = Query(None, max_length=4000), pending: bool = False,
    source: str | None = Query(None, pattern="^(upload|email)$"), q: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
):
    """Uploaded documents, newest first. ``filtered_counts`` = documents per status under these filters
    (except ``status`` / ``pending``), e.g. to show the progress of an upload batch."""
    base = select(CandidateDocument, Candidate.full_name).outerjoin(Candidate, Candidate.id == CandidateDocument.candidate_id)
    scope = []  # filters that define the set of documents; the status filters narrow it further
    batches = [batch_id] if batch_id else []
    for raw in (batch_ids or "").split(","):
        if raw.strip():
            try:
                batches.append(uuid.UUID(raw.strip()))
            except ValueError:
                raise HTTPException(400, f"Invalid batch id: {raw.strip()[:40]}") from None
    if batches:
        scope.append(CandidateDocument.upload_batch_id.in_(batches[:100]))
    if source:
        scope.append(CandidateDocument.source == source)
    if term := search_text(q):
        pattern = like(term)
        scope.append(or_(CandidateDocument.original_filename.ilike(pattern, escape=LIKE_ESCAPE),
                         Candidate.full_name.ilike(pattern, escape=LIKE_ESCAPE)))
    narrow = []
    if statuses := csv_values(status, DOC_STATUSES, "status"):
        narrow.append(CandidateDocument.status.in_(statuses))
    if pending:
        narrow.append(CandidateDocument.status.in_(PENDING))
    stmt = base.where(*scope, *narrow)
    rows = db.execute(stmt.order_by(CandidateDocument.id.desc()).limit(limit).offset(offset)).all()
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    filtered_counts = dict(db.execute(
        select(CandidateDocument.status, func.count()).select_from(CandidateDocument)
        .outerjoin(Candidate, Candidate.id == CandidateDocument.candidate_id)
        .where(*scope).group_by(CandidateDocument.status)).all())
    ids = [d.id for d, _ in rows]
    jobs = {}
    if ids:
        for j in db.execute(
            select(ProcessingJob).where(ProcessingJob.document_id.in_(ids)).order_by(ProcessingJob.id)
        ).scalars():
            jobs[j.document_id] = j
    status_counts = dict(db.execute(select(CandidateDocument.status, func.count()).group_by(CandidateDocument.status)).all())
    return {
        "items": [doc_out(d, name, jobs.get(d.id)) for d, name in rows],
        "total": total,
        "status_counts": status_counts,
        "filtered_counts": filtered_counts,
    }


@router.get("/documents/{doc_id}")
def get_document(doc_id: int, _: CurrentUser, db: DB):
    d = db.get(CandidateDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found")
    name = db.get(Candidate, d.candidate_id).full_name if d.candidate_id else None
    return doc_out(d, name, queue.latest_job_for_document(db, d.id)) | {
        "verification_notes": (d.extracted_json or {}).get("verification_notes", []),
    }


@router.post("/documents/{doc_id}/retry")
def retry_document(doc_id: int, user: Recruiter, db: DB):
    d = db.get(CandidateDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found")
    if d.status != "failed":
        raise HTTPException(400, "Only failed documents can be retried")
    rate_limit.enforce("ai_retry", user.id)
    job = queue.latest_job_for_document(db, d.id)
    if job is None:
        job = queue.enqueue(db, "cv_process", document_id=d.id)
    else:
        queue.requeue(db, job)
    d.status = "queued"
    d.error_message = None
    audit(db, user.id, "document.retry", "document", d.id)
    db.commit()
    return {"ok": True}


@router.delete("/documents/{doc_id}")
def remove_document(doc_id: int, admin: Recruiter, db: DB):
    try:
        if not delete_document(db, doc_id, admin.id):
            raise HTTPException(404, "Document not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return {"ok": True}


def _source_doc(db, doc_id: int) -> CandidateDocument:
    d = db.get(CandidateDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found")
    if d.duplicate_of_document_id and not d.storage_path:
        d = db.get(CandidateDocument, d.duplicate_of_document_id) or d
    if not d.storage_path:
        raise HTTPException(404, "The original file is not available")
    return d


@router.get("/documents/{doc_id}/file")
def download_file(doc_id: int, request: Request, user: Recruiter, db: DB):
    d = _source_doc(db, doc_id)
    audit(db, user.id, "document.downloaded", "document", d.id, ip=client_ip(request))
    db.commit()
    safe = d.original_filename.encode("ascii", "replace").decode().replace('"', "")
    return Response(storage.read_bytes(d.storage_path), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{safe}"', "X-Content-Type-Options": "nosniff"})


@router.get("/documents/{doc_id}/pages/{page}")
def page_image(doc_id: int, page: int, _: CurrentUser, db: DB):
    d = _source_doc(db, doc_id)
    if not d.original_filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Page previews are available for PDF documents")
    try:
        png = render_pdf_page_png(storage.read_bytes(d.storage_path), page - 1)
    except IndexError:
        raise HTTPException(404, "Page not found") from None
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.get("/documents/{doc_id}/text")
def document_text(doc_id: int, _: CurrentUser, db: DB):
    d = _source_doc(db, doc_id)
    return {"pages": d.page_texts or [], "page_count": d.page_count, "is_pdf": d.original_filename.lower().endswith(".pdf"),
            "filename": d.original_filename}
