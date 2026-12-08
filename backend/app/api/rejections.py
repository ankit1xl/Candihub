"""Rejection e-mails: the settings and template (recruiters), what is planned and what went out, and a recruiter's
say on one e-mail (don't send, which role, try again). The rules and the sending are in app/mail/rejections.py."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.api.listing import LIKE_ESCAPE, like, search_text
from app.mail import gmail
from app.mail import rejections as R
from app.mail.poller import mailboxes
from app.models import JobDescription, MailMessage, MailRejection
from app.security import DB, CurrentUser, Recruiter
from app.services import rate_limit
from app.services.audit import audit

router = APIRouter(prefix="/rejections", tags=["rejections"])

UPCOMING_STATES = ("planned", "waiting", "held", "not_planned")
HISTORY_STATES = ("sent", "skipped", "failed")


def _open_roles(db) -> list[dict]:
    return [{"id": i, "title": t} for i, t in db.execute(
        select(JobDescription.id, JobDescription.title).where(JobDescription.status == "ready")
        .order_by(func.lower(JobDescription.title), JobDescription.id)).all()]


def _settings_out(db, user) -> dict[str, Any]:
    s = R.load(db)
    decided = R.assess(db, R.open_messages(db, s), s)
    counts = {k: sum(1 for a in decided if a.state == k) for k in UPCOMING_STATES}
    counts["sending"] = sum(1 for a in decided if a.state == "sending")
    for status in HISTORY_STATES:
        counts[status] = db.execute(select(func.count()).where(MailRejection.status == status)).scalar_one()
    return {
        "enabled": s["enabled"], "enabled_since": s["enabled_since"], "days": s["days"], "bands": s["bands"],
        "company": s["company"], "subject": s["subject"], "body": s["body"],
        "defaults": {"subject": R.DEFAULT_SUBJECT, "body": R.DEFAULT_BODY},
        "placeholders": [{"key": k, "label": v} for k, v in R.PLACEHOLDERS.items()],
        # Weakest first, with the score range of each.
        "band_options": [{"key": key, "label": label, "min": low, "max": high}
                         for (low, key, label), high in zip(reversed(R.C.BANDS), [b[0] for b in reversed(R.C.BANDS[:-1])] + [100.0])
                         if key in R.BANDS],
        "days_range": list(R.DAYS_RANGE),
        "limits": {"subject": R.MAX_SUBJECT, "body": R.MAX_BODY, "company": R.MAX_COMPANY, "daily": R.DAILY_LIMIT},
        "inboxes": [{"id": c.id, "email": c.email, "label": c.label, "can_send": bool(c.can_send),
                     "problem": R.inbox_problem(c)} for c in mailboxes(db)],
        "roles": _open_roles(db),
        "counts": counts,
        "test_to": user.email,
    }


@router.get("/settings")
def read_settings(user: Recruiter, db: DB):
    return _settings_out(db, user)


class SettingsIn(BaseModel):
    enabled: bool | None = None
    days: int | None = None
    bands: list[str] | None = Field(default=None, max_length=10)
    company: str | None = Field(default=None, max_length=500)
    subject: str | None = Field(default=None, max_length=2000)
    body: str | None = Field(default=None, max_length=20000)


@router.put("/settings")
def put_settings(body: SettingsIn, user: Recruiter, db: DB):
    try:
        value, changed = R.save(db, body.model_dump(exclude_none=True), user.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if changed:
        audit(db, user.id, "rejection.settings_updated", "app_setting", R.ROW,
              {"changed": changed, "enabled": value["enabled"], "days": value["days"], "bands": value["bands"]})
    db.commit()
    return _settings_out(db, user)


class TestIn(BaseModel):
    mailbox_id: int
    subject: str = Field(max_length=2000)
    body: str = Field(max_length=20000)
    company: str = Field(default="", max_length=500)


@router.post("/test")
def send_test(body: TestIn, user: Recruiter, db: DB):
    """Send the template as it is in the editor (saved or not), filled in with sample data, to the signed-in
    recruiter's own address."""
    try:
        subject, text, company = R.clean_template(body.subject, body.body, body.company)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    rate_limit.enforce("rejection_test", user.id)
    roles = _open_roles(db)
    try:
        R.send_test(db, body.mailbox_id, user.email, subject, text, company, roles[0]["title"] if roles else None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except gmail.GmailError as exc:
        raise HTTPException(503 if exc.retryable else 400, str(exc)) from None
    audit(db, user.id, "rejection.test_sent", "mail_connection", body.mailbox_id, {"to": user.email})
    db.commit()
    return {"ok": True, "to": user.email}


@router.get("/upcoming")
def upcoming(_: Recruiter, db: DB, state: str = Query("planned", pattern="^(planned|waiting|held|not_planned|all)$"),
             limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0)):
    """E-mails whose rejection is still to be decided, soonest first, with what would happen today."""
    s = R.load(db)
    decided = [a for a in R.assess(db, R.open_messages(db, s), s)
               if a.state in (UPCOMING_STATES + ("sending",)) and (state == "all" or a.state == state)]
    decided.sort(key=lambda a: (a.due_at is None, a.due_at, a.message_id))
    page = decided[offset:offset + limit]
    users = R.user_names(db, {a.chosen_by for a in page} | {a.held_by for a in page})
    return {"total": len(decided), "items": [R.assessment_out(a, users) for a in page]}


@router.get("/history")
def history(_: Recruiter, db: DB, status: str = Query("sent", pattern="^(sent|skipped|failed)$"),
            q: str | None = Query(None, max_length=200), limit: int = Query(25, ge=1, le=200),
            offset: int = Query(0, ge=0)):
    stmt = (select(MailRejection, MailMessage).join(MailMessage, MailMessage.id == MailRejection.message_id)
            .where(MailRejection.status == status))
    if term := search_text(q):
        pattern = like(term)
        stmt = stmt.where(or_(*(col.ilike(pattern, escape=LIKE_ESCAPE) for col in (
            MailRejection.to_address, MailRejection.to_name, MailRejection.role_title, MailMessage.from_name))))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(stmt.order_by(MailRejection.updated_at.desc(), MailRejection.id.desc())
                      .limit(limit).offset(offset)).all()
    return {"total": total, "items": [{
        "message_id": r.message_id, "state": r.status, "reason": r.reason, "received_at": m.received_at,
        "mailbox_id": m.connection_id, "mailbox": r.from_address or m.mailbox, "to_address": r.to_address or m.from_address,
        "to_name": r.to_name or m.from_name, "candidate_id": r.candidate_id, "candidate_name": r.to_name,
        "job_id": r.job_id, "role": r.role_title, "band": r.band,
        "band_label": R.BAND_LABEL.get(r.band) if r.band else None,
        "score": round(r.score, 1) if r.score is not None else None, "subject": r.subject,
        "sent_at": r.sent_at, "decided_at": r.updated_at, "attempts": r.attempts, "last_error": r.last_error,
    } for r, m in rows]}


# ---------------------------------------------------------------- one application e-mail
def _message(db, message_id: int) -> MailMessage:
    m = db.get(MailMessage, message_id)
    if m is None or m.status != "processed":
        raise HTTPException(404, "E-mail not found")
    return m


def _message_out(db, m: MailMessage, user) -> dict[str, Any]:
    a = R.assess_one(db, m)
    users = R.user_names(db, {a.chosen_by, a.held_by})
    manage = user.role in ("recruiter", "super_admin")
    s = R.load(db)
    return R.assessment_out(a, users) | {
        "can_manage": manage,
        "roles": _open_roles(db) if manage else [],
        "settings": {"enabled": R.enabled_since(s) is not None, "days": s["days"]},
    }


@router.get("/messages/{message_id}")
def get_message(message_id: int, user: CurrentUser, db: DB):
    return _message_out(db, _message(db, message_id), user)


def _row(db, m: MailMessage) -> MailRejection:
    """The e-mail's row, created when missing, locked for this request."""
    db.execute(insert(MailRejection).values(message_id=m.id, status="scheduled").on_conflict_do_nothing())
    return db.execute(select(MailRejection).where(MailRejection.message_id == m.id).with_for_update()).scalar_one()


def _not_decided(row: MailRejection) -> None:
    if row.status == "sending":
        raise HTTPException(409, "The rejection e-mail is being sent right now")
    if row.status in R.FINAL:
        raise HTTPException(400, {"sent": "The rejection e-mail was already sent",
                                  "skipped": "This e-mail was already decided: no rejection is sent",
                                  "failed": "The rejection e-mail could not be sent. Use Try again"}[row.status])


@router.post("/messages/{message_id}/hold")
def hold(message_id: int, user: Recruiter, db: DB):
    """"Don't send": no rejection e-mail for this application, until a recruiter changes their mind."""
    m = _message(db, message_id)
    row = _row(db, m)
    _not_decided(row)
    if row.status != "held":
        row.status, row.held_by, row.held_at, row.next_attempt_at = "held", user.id, R.now(), None
        row.candidate_id = row.candidate_id or R.assess_one(db, m).candidate_id
        audit(db, user.id, "rejection.held", "mail_message", m.id, {"candidate_id": row.candidate_id})
    db.commit()
    return _message_out(db, m, user)


@router.post("/messages/{message_id}/release")
def release(message_id: int, user: Recruiter, db: DB):
    """Undo "Don't send": the rules decide again (on the due day, or at once when it has passed)."""
    m = _message(db, message_id)
    row = _row(db, m)
    _not_decided(row)
    if row.status == "held":
        row.status, row.held_by, row.held_at, row.next_attempt_at = "scheduled", None, None, None
        audit(db, user.id, "rejection.released", "mail_message", m.id, {"candidate_id": row.candidate_id})
    db.commit()
    return _message_out(db, m, user)


class RoleIn(BaseModel):
    job_id: int | None = None  # None: decided automatically again (subject, else best score)


@router.put("/messages/{message_id}/role")
def set_role(message_id: int, body: RoleIn, user: Recruiter, db: DB):
    m = _message(db, message_id)
    if body.job_id is not None:
        job = db.get(JobDescription, body.job_id)
        if job is None or job.status != "ready":
            raise HTTPException(400, "Choose an open role")
    row = _row(db, m)
    _not_decided(row)
    if row.chosen_job_id != body.job_id:
        row.chosen_job_id, row.chosen_by = body.job_id, user.id if body.job_id is not None else None
        audit(db, user.id, "rejection.role_changed", "mail_message", m.id, {"job_id": body.job_id})
    db.commit()
    return _message_out(db, m, user)


@router.post("/messages/{message_id}/retry")
def retry(message_id: int, user: Recruiter, db: DB):
    """Try a failed e-mail again. Gmail's Sent folder is checked first, so it never goes out twice."""
    m = _message(db, message_id)
    row = db.execute(select(MailRejection).where(MailRejection.message_id == m.id).with_for_update()).scalar_one_or_none()
    if row is None or row.status != "failed":
        raise HTTPException(400, "Only an e-mail that could not be sent can be tried again")
    row.status, row.attempts, row.reason, row.next_attempt_at = "scheduled", 0, None, None
    audit(db, user.id, "rejection.retried", "mail_message", m.id, {"candidate_id": row.candidate_id})
    db.commit()
    return _message_out(db, m, user)

