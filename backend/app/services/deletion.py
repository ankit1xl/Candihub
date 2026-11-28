"""Data deletion (right to erasure, retention policy, admin deletes)."""

from __future__ import annotations

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.models import Candidate, CandidateDocument, MailAttachment, MailMessage
from app.services import storage
from app.services.audit import audit


def delete_candidate(db: Session, candidate_id: int, user_id: int | None, reason: str = "user_request") -> bool:
    cand = db.get(Candidate, candidate_id)
    if cand is None:
        return False
    paths = [p for (p,) in db.execute(
        select(CandidateDocument.storage_path).where(CandidateDocument.candidate_id == candidate_id)
    ) if p]
    _forget_emails(db, select(CandidateDocument.id).where(CandidateDocument.candidate_id == candidate_id))
    db.delete(cand)  # cascades: documents, profile, embeddings, evidence, results, shortlists
    db.flush()
    for p in paths:
        storage.delete_file(p)
    audit(db, user_id, "candidate.deleted", "candidate", candidate_id, {"reason": reason, "files_removed": len(paths)})
    return True


def _forget_emails(db: Session, document_ids) -> None:
    """Erase the e-mail records (sender, subject, file name) that delivered these documents.
    The Gmail id is kept without personal data so the e-mail is never imported again."""
    msg_ids = [m for (m,) in db.execute(
        select(MailAttachment.message_id).where(MailAttachment.document_id.in_(document_ids)).distinct())]
    if not msg_ids:
        return
    db.execute(delete(MailAttachment).where(MailAttachment.document_id.in_(document_ids)))
    db.execute(update(MailMessage).where(MailMessage.id.in_(msg_ids)).values(
        from_address=None, from_name=None, subject=None, note="Removed at the candidate's request"))
    db.execute(update(MailAttachment).where(MailAttachment.message_id.in_(msg_ids)).values(filename="attachment"))


def delete_document(db: Session, document_id: int, user_id: int | None) -> bool:
    doc = db.get(CandidateDocument, document_id)
    if doc is None:
        return False
    if doc.candidate_id and doc.is_active:
        raise ValueError("This is the candidate's active CV. Delete the candidate instead, or upload a newer CV first.")
    path = doc.storage_path
    _forget_emails(db, select(CandidateDocument.id).where(CandidateDocument.id == document_id))
    # Duplicates that point at this original keep existing but lose the link.
    db.delete(doc)
    db.flush()
    if path:
        storage.delete_file(path)
    audit(db, user_id, "document.deleted", "document", document_id, {"filename": doc.original_filename})
    return True
