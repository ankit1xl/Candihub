"""E-mail pipeline: the Gmail mailboxes (OAuth) and the list of CVs received by e-mail."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import jwt
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import aliased

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app.config import get_settings
from app.mail import gmail
from app.mail.poller import (
    MAX_MAILBOXES,
    POLL_INTERVAL,
    get_oauth_client,
    imported_counts,
    is_connected,
    mailboxes,
)
from app.matching import config as C
from app.models import (
    Candidate,
    CandidateDocument,
    CandidateJobScore,
    JobDescription,
    MailAttachment,
    MailConnection,
    MailMessage,
)
from app.security import DB, CurrentUser, Recruiter, SuperAdmin, get_current_user
from app.services import crypto, rate_limit
from app.services.audit import audit

router = APIRouter(prefix="/pipeline", tags=["pipeline"])

STATE_COOKIE = "ats_gmail_oauth"
STATE_TTL = timedelta(minutes=10)
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,200}\.apps\.googleusercontent\.com$")
PENDING_DOC = ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings")


def _state_key() -> str:
    # Distinct from the session key: an OAuth state token can never be used as a login session.
    return get_settings().jwt_secret + "::gmail-oauth-state"


def mailbox_out(c: MailConnection, imported: int = 0) -> dict:
    return {
        "id": c.id,
        "email": c.email,
        "label": c.label,
        "status": c.status,
        "connected": is_connected(c),
        "enabled": c.enabled,
        "import_since": c.import_since,
        "last_checked_at": c.last_checked_at,
        "last_success_at": c.last_success_at,
        "last_error": c.last_error,
        "check_requested": bool(c.check_requested),
        "connected_at": c.connected_at,
        "cvs_imported": imported,
    }


def gmail_out(db, admin: bool) -> dict:
    """The Google app (credentials only for the super admin) and every connected mailbox."""
    app = get_oauth_client(db)
    counts = imported_counts(db)
    return {
        "configured": bool(app and app.client_id and app.client_secret_enc),
        "client_id": app.client_id if (app and admin) else None,
        "has_client_secret": bool(app and app.client_secret_enc),
        "redirect_uri": gmail.redirect_uri(),
        "poll_interval_seconds": int(POLL_INTERVAL.total_seconds()),
        "max_mailboxes": MAX_MAILBOXES,
        "mailboxes": [mailbox_out(c, counts.get(c.id, 0)) for c in mailboxes(db)],
    }


def _mailbox(db, mailbox_id: int) -> MailConnection:
    c = db.get(MailConnection, mailbox_id)
    if c is None:
        raise HTTPException(404, "Mailbox not found")
    return c


@router.get("/gmail")
def get_gmail(user: CurrentUser, db: DB):
    return gmail_out(db, user.role == "super_admin")


class CredentialsIn(BaseModel):
    client_id: str = Field(min_length=10, max_length=250)
    client_secret: str | None = Field(default=None, max_length=250)


@router.put("/gmail/credentials")
def put_credentials(body: CredentialsIn, admin: SuperAdmin, db: DB):
    client_id = body.client_id.strip()
    if not CLIENT_ID_RE.fullmatch(client_id):
        raise HTTPException(400, "The Client ID should look like 1234567890-abc.apps.googleusercontent.com")
    secret = (body.client_secret or "").strip()
    if secret and (len(secret) < 10 or re.search(r"\s", secret)):
        raise HTTPException(400, "The Client Secret looks invalid")
    app = get_oauth_client(db, create=True)
    if not secret and not app.client_secret_enc:
        raise HTTPException(400, "Enter the Client Secret")
    changed = app.client_id is not None and app.client_id != client_id
    app.client_id = client_id
    if secret:
        app.client_secret_enc = crypto.encrypt(secret)
    if changed:
        # Refresh tokens belong to the OAuth client that issued them: every mailbox must be connected again.
        for c in mailboxes(db):
            if c.refresh_token_enc:
                c.refresh_token_enc = c.access_token_enc = None
                c.access_token_expires = None
                c.status, c.last_error = "not_connected", "The Google Client ID changed. Reconnect this mailbox."
    audit(db, admin.id, "gmail.credentials_updated", "mail_oauth_client", 1, {"client_changed": changed})
    db.commit()
    return gmail_out(db, True)


class ConnectIn(BaseModel):
    mailbox_id: int | None = None  # reconnect this mailbox; empty = add a mailbox


@router.post("/gmail/connect")
def connect(admin: SuperAdmin, db: DB, body: ConnectIn | None = None):
    app = get_oauth_client(db)
    if app is None or not app.client_id or not app.client_secret_enc:
        raise HTTPException(400, "Save the Google Client ID and Client Secret first")
    target = _mailbox(db, body.mailbox_id) if body and body.mailbox_id else None
    if target is None and len(mailboxes(db)) >= MAX_MAILBOXES:
        raise HTTPException(400, f"At most {MAX_MAILBOXES} mailboxes can be connected. Remove one first.")
    nonce = secrets.token_urlsafe(24)
    now = datetime.now(timezone.utc)
    state = jwt.encode({"sub": str(admin.id), "nonce": nonce, "mb": target.id if target else None, "iat": now,
                        "exp": now + STATE_TTL}, _state_key(), algorithm="HS256")
    resp = JSONResponse({"auth_url": gmail.authorization_url(app.client_id, state, target.email if target else None)})
    resp.set_cookie(STATE_COOKIE, nonce, httponly=True, secure=get_settings().cookie_secure, samesite="lax",
                    max_age=int(STATE_TTL.total_seconds()), path="/api/pipeline/gmail")
    return resp


def _back(outcome: str, message: str | None = None) -> RedirectResponse:
    params = {"tab": "gmail", "gmail": outcome}
    if message:
        params["message"] = message[:300]
    resp = RedirectResponse(f"{get_settings().public_app_url.rstrip('/')}/settings?{urlencode(params)}", status_code=303)
    resp.delete_cookie(STATE_COOKIE, path="/api/pipeline/gmail")
    return resp


@router.get("/gmail/callback", include_in_schema=False)
def callback(request: Request, db: DB, state: str = "", code: str | None = None, error: str | None = None):
    """Google redirects the super admin's browser here after the consent screen.

    The signed-in Google account decides the mailbox: a new address adds a mailbox, a connected address only gets
    fresh tokens (never a duplicate). Reconnecting a specific mailbox requires signing in to that same address."""
    try:
        user = get_current_user(request, db)
    except HTTPException:
        return _back("error", "Your session expired. Sign in and connect Gmail again.")
    try:
        claims = jwt.decode(state, _state_key(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return _back("error", "The Google sign-in link expired or is invalid. Try again.")
    cookie = request.cookies.get(STATE_COOKIE)
    if not cookie or not secrets.compare_digest(cookie, str(claims.get("nonce", ""))) or claims.get("sub") != str(user.id):
        return _back("error", "The Google sign-in did not start from this browser session. Try again.")
    if user.role != "super_admin":
        return _back("error", "Only the super admin can connect Gmail.")
    if error:
        return _back("denied" if error == "access_denied" else "error",
                     "Access was not granted." if error == "access_denied" else f"Google returned: {error}")
    if not code:
        return _back("error", "Google did not return an authorization code.")
    app = get_oauth_client(db)
    if app is None or not app.client_id or not app.client_secret_enc:
        return _back("error", "Save the Google Client ID and Client Secret first.")
    try:
        tokens = gmail.exchange_code(app.client_id, crypto.decrypt(app.client_secret_enc), code)
        if gmail.SCOPE not in tokens.scope.split():
            return _back("error", "Gmail read access was not granted. Connect again and tick the Gmail permission.")
        if not tokens.refresh_token:
            return _back("error", "Google did not issue a refresh token. Remove the app's access in your Google "
                                  "account (Security → Third-party access) and connect again.")
        email = gmail.GmailClient(lambda _force: tokens.access_token).profile_email().strip().lower()
    except crypto.DecryptionError:
        return _back("error", "The stored Client Secret can no longer be decrypted. Enter it again.")
    except gmail.GmailError as exc:
        return _back("error", str(exc))
    if not email:
        return _back("error", "Google did not return the mailbox address.")

    wanted = db.get(MailConnection, claims["mb"]) if claims.get("mb") else None
    if claims.get("mb") and wanted is None:
        gmail.revoke(tokens.refresh_token)
        return _back("error", "That mailbox was removed meanwhile. Add it again.")
    if wanted is not None and wanted.email and wanted.email != email:
        gmail.revoke(tokens.refresh_token)
        return _back("error", f"You signed in as {email}, but this mailbox is {wanted.email}. Choose {wanted.email} "
                              "on Google's account screen.")
    conn = db.execute(select(MailConnection).where(MailConnection.email == email)).scalar_one_or_none() or wanted
    added = conn is None
    if added and len(mailboxes(db)) >= MAX_MAILBOXES:
        gmail.revoke(tokens.refresh_token)
        return _back("error", f"At most {MAX_MAILBOXES} mailboxes can be connected. Remove one first.")
    now = datetime.now(timezone.utc)
    if added:
        conn = MailConnection(email=email, enabled=True, import_since=now, created_at=now)
        db.add(conn)
    elif conn.import_since is None:
        conn.import_since = now  # import e-mails received from now on
    conn.email = email
    conn.refresh_token_enc = crypto.encrypt(tokens.refresh_token)
    conn.access_token_enc = crypto.encrypt(tokens.access_token)
    conn.access_token_expires = now + timedelta(seconds=max(60, tokens.expires_in))
    conn.status, conn.last_error = "connected", None
    conn.connected_at, conn.connected_by = now, user.id
    conn.check_requested = True
    db.flush()
    if added:
        # The mailbox was connected before and removed: its e-mail history belongs to it again.
        db.execute(update(MailMessage).where(MailMessage.mailbox == email, MailMessage.connection_id.is_(None))
                   .values(connection_id=conn.id))
    audit(db, user.id, "gmail.mailbox_added" if added else "gmail.mailbox_reconnected", "mail_connection", conn.id,
          {"email": email})
    db.commit()
    return _back("connected" if added else "reconnected", email)


class MailboxIn(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    enabled: bool | None = None
    import_since: datetime | None = None


@router.put("/gmail/mailboxes/{mailbox_id}")
def update_mailbox(mailbox_id: int, body: MailboxIn, admin: SuperAdmin, db: DB):
    conn = _mailbox(db, mailbox_id)
    changes = body.model_dump(exclude_unset=True)
    if "label" in changes:
        conn.label = (body.label or "").strip() or None
    if "enabled" in changes and body.enabled is not None:
        conn.enabled = body.enabled
        if body.enabled:
            conn.check_requested = True
    if "import_since" in changes and body.import_since is not None:
        since = body.import_since if body.import_since.tzinfo else body.import_since.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if since > now + timedelta(minutes=5):
            raise HTTPException(400, "The start date cannot be in the future")
        if since < now - timedelta(days=365):
            raise HTTPException(400, "The start date can be at most one year ago")
        if conn.import_since is None or since < conn.import_since:
            conn.watermark = None  # look back again; e-mails already processed are skipped
        conn.import_since = since
        conn.check_requested = True
    audit(db, admin.id, "gmail.mailbox_updated", "mail_connection", conn.id,
          {k: str(v) for k, v in changes.items()} | {"email": conn.email})
    db.commit()
    return mailbox_out(conn, imported_counts(db).get(conn.id, 0))


@router.delete("/gmail/mailboxes/{mailbox_id}")
def remove_mailbox(mailbox_id: int, admin: SuperAdmin, db: DB):
    """Stop reading this mailbox and revoke the app's access. CVs already imported stay; its e-mails keep their
    mailbox address, so adding the mailbox again never imports them a second time."""
    conn = _mailbox(db, mailbox_id)
    token = None
    if conn.refresh_token_enc:
        try:
            token = crypto.decrypt(conn.refresh_token_enc)
        except crypto.DecryptionError:
            token = None
    email = conn.email
    db.delete(conn)
    audit(db, admin.id, "gmail.mailbox_removed", "mail_connection", mailbox_id, {"email": email})
    db.commit()
    if token:
        gmail.revoke(token)  # after commit: the app stops using the mailbox even if Google is unreachable
    return gmail_out(db, True)


def _request_check(conns: list[MailConnection]) -> int:
    n = 0
    for c in conns:
        if is_connected(c) and c.enabled:
            c.check_requested = True
            n += 1
    return n


@router.post("/gmail/check")
def check_all(user: Recruiter, db: DB):
    """Check every connected mailbox now."""
    rate_limit.enforce("mailbox_check", user.id)
    if not _request_check(mailboxes(db)):
        raise HTTPException(400, "No mailbox is connected and switched on")
    db.commit()
    return {"ok": True}


@router.post("/gmail/mailboxes/{mailbox_id}/check")
def check_mailbox(mailbox_id: int, user: Recruiter, db: DB):
    conn = _mailbox(db, mailbox_id)
    if not is_connected(conn):
        raise HTTPException(400, "This mailbox is not connected")
    if not conn.enabled:
        raise HTTPException(400, "This mailbox is switched off")
    rate_limit.enforce("mailbox_check", user.id)
    _request_check([conn])
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- received CVs
def _scores_by_candidate(db, candidate_ids: list[int]) -> dict[int, list[dict]]:
    if not candidate_ids:
        return {}
    rows = db.execute(
        select(CandidateJobScore, JobDescription.title)
        .join(JobDescription, and_(JobDescription.id == CandidateJobScore.job_id, JobDescription.status == "ready",
                                   JobDescription.score_spec_hash == CandidateJobScore.spec_hash))
        .where(CandidateJobScore.candidate_id.in_(candidate_ids))
        .order_by(CandidateJobScore.final_score.desc(), JobDescription.id)
    ).all()
    out: dict[int, list[dict]] = {}
    for s, title in rows:
        out.setdefault(s.candidate_id, []).append({
            "job_id": s.job_id, "job_title": title, "score": round(s.final_score, 1), "band": s.band,
            "band_label": C.band(s.final_score)[1], "mandatory_status": s.mandatory_status,
        })
    return out


def _has_score(minimum: float | None = None):
    """EXISTS: the row's candidate has a current score for a confirmed job (at least ``minimum``)."""
    cond = [CandidateJobScore.candidate_id == Candidate.id]
    if minimum is not None:
        cond.append(CandidateJobScore.final_score >= minimum)
    return (select(CandidateJobScore.id)
            .join(JobDescription, and_(JobDescription.id == CandidateJobScore.job_id, JobDescription.status == "ready",
                                       JobDescription.score_spec_hash == CandidateJobScore.spec_hash))
            .where(*cond).exists())


def _cv_query(view: str, statuses: list[str] | None = None, q: str | None = None, mailbox: int | None = None):
    """E-mail attachments in the "received" (CVs) or "ignored" view. A duplicate may have been recorded
    before its original finished processing, so it is followed to the original's candidate / status.

    ``statuses`` narrows the view (see ``CV_FILTERS``); ``q`` searches sender, subject, file and candidate;
    ``mailbox`` keeps the e-mails of one connected mailbox."""
    orig = aliased(CandidateDocument)
    stmt = (select(MailAttachment, MailMessage, CandidateDocument, Candidate, orig.status)
            .join(MailMessage, MailMessage.id == MailAttachment.message_id)
            .outerjoin(CandidateDocument, CandidateDocument.id == MailAttachment.document_id)
            .outerjoin(orig, orig.id == CandidateDocument.duplicate_of_document_id)
            .outerjoin(Candidate, Candidate.id == func.coalesce(CandidateDocument.candidate_id, orig.candidate_id)))
    not_cv = and_(CandidateDocument.id.is_not(None),
                  (CandidateDocument.status == "not_cv") | (func.coalesce(orig.status, "") == "not_cv"))
    if view == "received":
        stmt = stmt.where(MailAttachment.decision.in_(["imported", "duplicate"]), ~not_cv)
    else:
        stmt = stmt.where(MailAttachment.decision.in_(["ignored", "rejected"]) | not_cv)
    if statuses:
        imported = MailAttachment.decision == "imported"
        conditions = {
            "processing": and_(imported, CandidateDocument.status.in_(PENDING_DOC)),
            "completed": and_(imported, CandidateDocument.status == "completed"),
            "failed": and_(imported, CandidateDocument.status == "failed"),
            "duplicate": or_(MailAttachment.decision == "duplicate", CandidateDocument.status == "duplicate"),
            "not_cv": not_cv,
            "ignored": and_(MailAttachment.decision == "ignored", ~not_cv),
            "rejected": and_(MailAttachment.decision == "rejected", ~not_cv),
            # The candidate behind the CV has a current score against an open job (80+ for "strong").
            "scored": _has_score(),
            "strong": _has_score(C.BANDS[0][0]),
        }
        stmt = stmt.where(or_(*(conditions[s] for s in statuses)))
    if term := search_text(q):
        pattern = like(term)
        stmt = stmt.where(or_(*(col.ilike(pattern, escape=LIKE_ESCAPE) for col in (
            MailMessage.from_name, MailMessage.from_address, MailMessage.subject, MailAttachment.filename,
            Candidate.full_name, Candidate.current_title))))
    if mailbox is not None:
        stmt = stmt.where(MailMessage.connection_id == mailbox)
    return stmt


# Status filters offered in each view of the CV list.
CV_FILTERS = {"received": ("processing", "completed", "failed", "duplicate", "scored", "strong"),
              "ignored": ("ignored", "rejected", "not_cv")}


def _count(db, q) -> int:
    return db.execute(select(func.count()).select_from(q.subquery())).scalar_one()


@router.get("/summary")
def summary(_: CurrentUser, db: DB):
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    is_today = MailAttachment.created_at >= today

    def stage(statuses: list[str] | None = None, view: str = "received") -> tuple[int, int]:
        q = _cv_query(view, statuses)
        return _count(db, q), _count(db, q.where(is_today))

    received, read, scored, strong, ignored = stage(), stage(["completed"]), stage(["scored"]), stage(["strong"]), stage(None, "ignored")
    imported = imported_counts(db)
    return {
        # Status of every connected mailbox (no credentials).
        "mailboxes": [mailbox_out(c, imported.get(c.id, 0)) for c in mailboxes(db)],
        "poll_interval_seconds": int(POLL_INTERVAL.total_seconds()),
        "counts": {
            # The flow of e-mailed attachments: received as CVs → read by AI → scored → strong (80+), and the
            # attachments skipped as not being CVs. *_today counts what arrived today (UTC).
            "received_total": received[0], "received_today": received[1],
            "read_total": read[0], "read_today": read[1],
            "scored_total": scored[0], "scored_today": scored[1],
            "strong_total": strong[0], "strong_today": strong[1],
            "ignored": ignored[0], "ignored_today": ignored[1],
            "processing": _count(db, _cv_query("received", ["processing"])),
            "ready_jobs": db.execute(select(func.count()).where(JobDescription.status == "ready")).scalar_one(),
        },
    }


@router.get("/cvs")
def list_cvs(_: CurrentUser, db: DB, view: str = Query("received", pattern="^(received|ignored)$"),
             status: str | None = Query(None, max_length=200), q: str | None = Query(None, max_length=200),
             mailbox: int | None = Query(None, ge=1), limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0)):
    stmt = _cv_query(view, csv_values(status, CV_FILTERS[view], f"status for the {view} view"), q, mailbox)
    total = _count(db, stmt)
    rows = db.execute(stmt.order_by(MailMessage.received_at.desc().nulls_last(), MailAttachment.id.desc())
                      .limit(limit).offset(offset)).all()
    scores = _scores_by_candidate(db, [c.id for _, _, _, c, _ in rows if c is not None])
    items = []
    for a, m, d, c, orig_status in rows:
        status = "not_cv" if d is not None and "not_cv" in (d.status, orig_status) else (
            "duplicate" if a.decision == "duplicate" else (d.status if d is not None else a.decision))
        items.append({
            "id": a.id, "received_at": m.received_at, "from_name": m.from_name, "from_address": m.from_address,
            "subject": m.subject, "filename": a.filename, "decision": a.decision, "status": status,
            "mailbox": m.mailbox or None, "mailbox_id": m.connection_id,
            "note": (d.error_message if d is not None and d.status in ("failed", "not_cv") else a.note),
            "cv_score": a.cv_score, "cv_band": a.cv_band, "reasons": a.reasons or [],
            "document_id": a.document_id, "candidate_id": c.id if c else None,
            "candidate_name": c.full_name if c else None, "current_role": c.current_title if c else None,
            "candidate_active": bool(c and c.status == "active"),
            "scores": scores.get(c.id, []) if c else [],
        })
    return {"total": total, "items": items}

