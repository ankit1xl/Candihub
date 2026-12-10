"""Source-agnostic CV ingestion.

Manual uploads and the Gmail pipeline (``app/mail/poller.py``) both call
:func:`ingest_cv_bytes`; validation, duplicate detection, versioning and processing are shared.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import tenancy
from app.models import CandidateDocument
from app.processing.file_validation import FileRejected, safe_filename, validate_upload
from app.services import settings_service, storage
from app.worker.queue import enqueue


def _company(db: Session) -> int:
    cid = tenancy.company_id(db)
    if cid is None:
        raise RuntimeError("A CV can only be added inside a company")
    return cid


@dataclass
class IngestResult:
    filename: str
    document_id: int | None
    status: str  # queued | duplicate | rejected | not_cv
    message: str | None = None
    duplicate_of_document_id: int | None = None
    candidate_id: int | None = None


def ingest_cv_bytes(
    db: Session, filename: str, data: bytes, user_id: int | None, batch_id: uuid.UUID | None = None,
    source: str = "upload",
) -> IngestResult:
    uploads = settings_service.get_section(db, "uploads")
    processing = settings_service.get_section(db, "processing")
    name = safe_filename(filename)
    try:
        vf = validate_upload(name, data, uploads["max_file_mb"] * 1024 * 1024, allow_images=uploads["allow_images"])
    except FileRejected as exc:
        return IngestResult(name, None, "rejected", str(exc))

    digest = storage.sha256_hex(data)
    original = db.execute(
        select(CandidateDocument).where(
            CandidateDocument.sha256 == digest, CandidateDocument.duplicate_of_document_id.is_(None)
        )
    ).scalar_one_or_none()
    if original is not None and original.status == "not_cv":
        if source == "email":
            return IngestResult(name, original.id, "not_cv", "This file was already identified as not being a CV")
        # HR uploaded it deliberately: process it as a CV (extracted again without the e-mail check).
        original.storage_path = storage.save_bytes(data, digest, vf.extension, "cv", company_id=_company(db))
        original.source, original.status, original.error_message = "upload", "queued", None
        original.extracted_json = None
        original.uploaded_by = user_id
        db.flush()
        enqueue(db, "cv_process", document_id=original.id, max_attempts=processing["max_attempts"])
        return IngestResult(name, original.id, "queued")
    if original is not None:
        return _record_duplicate(db, name, vf.mime_type, data, digest, original, user_id, batch_id, source)

    path = storage.save_bytes(data, digest, vf.extension, "cv", company_id=_company(db))
    doc = CandidateDocument(
        upload_batch_id=batch_id, original_filename=name, mime_type=vf.mime_type, file_size=len(data), sha256=digest,
        storage_path=path, status="queued", security_flags=vf.flags, uploaded_by=user_id, source=source,
    )
    try:
        with db.begin_nested():
            db.add(doc)
            db.flush()
    except IntegrityError:
        # Another upload of the same file won the race.
        original = db.execute(
            select(CandidateDocument).where(
                CandidateDocument.sha256 == digest, CandidateDocument.duplicate_of_document_id.is_(None)
            )
        ).scalar_one()
        return _record_duplicate(db, name, vf.mime_type, data, digest, original, user_id, batch_id, source)
    enqueue(db, "cv_process", document_id=doc.id, max_attempts=processing["max_attempts"])
    return IngestResult(name, doc.id, "queued")


def _record_duplicate(db, name, mime, data, digest, original, user_id, batch_id, source) -> IngestResult:
    dup = CandidateDocument(
        candidate_id=original.candidate_id, upload_batch_id=batch_id, original_filename=name, mime_type=mime,
        file_size=len(data), sha256=digest, storage_path=None, status="duplicate",
        duplicate_of_document_id=original.id, uploaded_by=user_id, source=source,
        error_message=f"Identical to '{original.original_filename}' uploaded earlier, so it was not reprocessed",
    )
    db.add(dup)
    db.flush()
    return IngestResult(name, dup.id, "duplicate", dup.error_message, original.id, original.candidate_id)
