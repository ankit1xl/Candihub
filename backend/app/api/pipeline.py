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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app.config import get_settings
from app.mail import fetch as mail_fetch
from app.mail import gmail
from app.mail import rejections
from app.mail.poller import (
    MAX_MAILBOXES,
    POLL_INTERVAL,
    drop_stale_pending,
    get_oauth_client,
    imported_counts,
    is_connected,
    mailboxes,
    oauth_credentials,
)
from app.matching import config as C
from app.models import (
    Candidate,
    CandidateDocument,
    CandidateJobScore,
    Company,
    JobDescription,
    MailAttachment,
    MailConnection,
    MailFetch,
    MailMessage,
)
from app import tenancy
from app.security import (
    DB,
    SUPER_ADMIN,
    CurrentUser,
    Manager,
    Member,
    Recruiter,
    SuperAdmin,
    get_current_user,
    managed_company,
)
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


def mailbox_out(c: MailConnection, imported: int = 0, admin: bool = False) -> dict:
    return {
        "id": c.id,
        "email": c.email,
        "label": c.label,
        # Signs in with its own Google app (Client ID) instead of the shared one; the ID only for the super admin.
        "own_app": bool(c.client_id),
        "client_id": c.client_id if admin else None,
        "status": c.status,
        "connected": is_connected(c),
        "enabled": c.enabled,
        "import_since": c.import_since,
        "last_checked_at": c.last_checked_at,
        "last_success_at": c.last_success_at,
        "last_error": c.last_error,
        "check_requested": bool(c.check_requested),
        "connected_at": c.connected_at,
        # Google's permission to send was granted: rejection e-mails can go out from this inbox.
        "can_send": bool(c.can_send),
        "cvs_imported": imported,
    }


def gmail_out(db, admin: bool, super_admin: bool = False, company=None) -> dict:
    """The shared Google app (its Client ID only for the super admin, whose platform setting it is) and the mailboxes
    of the company the session works in (none outside a company). ``admin``: the caller manages these mailboxes."""
    app = get_oauth_client(db)
    in_company = tenancy.company_id(db) is not None
    counts = imported_counts(db) if in_company else {}
    return {
        "configured": bool(app and app.client_id and app.client_secret_enc),
        "client_id": app.client_id if (app and super_admin) else None,
        "has_client_secret": bool(app and app.client_secret_enc),
        "redirect_uri": gmail.redirect_uri(),
        "poll_interval_seconds": int(POLL_INTERVAL.total_seconds()),
        "max_mailboxes": MAX_MAILBOXES,
        "can_manage": admin,
        "company": {"id": company.id, "name": company.name} if company is not None else None,
        "mailboxes": [mailbox_out(c, counts.get(c.id, 0), admin) for c in mailboxes(db)] if in_company else [],
    }


def _mailbox(db, mailbox_id: int) -> MailConnection:
    c = db.get(MailConnection, mailbox_id)
    if c is None or c.status == "pending":
        raise HTTPException(404, "Mailbox not found")
    return c


def _client_id(value: str) -> str:
    client_id = value.strip()
    if not CLIENT_ID_RE.fullmatch(client_id):
        raise HTTPException(400, "The Client ID should look like 1234567890-abc.apps.googleusercontent.com")
    return client_id


def _client_secret(value: str | None) -> str:
    secret = (value or "").strip()
    if secret and (len(secret) < 10 or re.search(r"\s", secret)):
        raise HTTPException(400, "The Client Secret looks invalid")
    return secret


def _disconnect(c: MailConnection, message: str) -> None:
    """Refresh tokens belong to the Google app that issued them: after a change of app the mailbox signs in again."""
    c.refresh_token_enc = c.access_token_enc = None
    c.access_token_expires = None
    c.can_send = False
    c.status, c.last_error = "not_connected", message


def _manage(db, user, company_id: int | None):
    """The company whose inboxes ``user`` manages here: a developer's own, or the one the super admin chose."""
    return managed_company(db, user, company_id)


@router.get("/gmail")
def get_gmail(user: CurrentUser, db: DB, company_id: int | None = Query(None, ge=1)):
    """Members see their company's inboxes; its developers manage them. The super admin manages the shared Google app
    and, for the company it chooses, that company's inboxes."""
    if user.role == SUPER_ADMIN:
        company = managed_company(db, user, company_id) if company_id is not None else None
        return gmail_out(db, company is not None, super_admin=True, company=company)
    if company_id is not None and company_id != user.company_id:
        raise HTTPException(404, "Company not found")
    return gmail_out(db, user.role == "developer", company=db.get(Company, user.company_id))


class CredentialsIn(BaseModel):
    client_id: str = Field(min_length=10, max_length=250)
    client_secret: str | None = Field(default=None, max_length=250)


@router.put("/gmail/credentials")
def put_credentials(body: CredentialsIn, admin: SuperAdmin, db: DB):
    client_id = _client_id(body.client_id)
    secret = _client_secret(body.client_secret)
    app = get_oauth_client(db, create=True)
    if not secret and not app.client_secret_enc:
        raise HTTPException(400, "Enter the Client Secret")
    changed = app.client_id is not None and app.client_id != client_id
    app.client_id = client_id
    if secret:
        app.client_secret_enc = crypto.encrypt(secret)
    if changed:
        # Every mailbox (in every company) that signs in with the shared app must be connected again; those with
        # their own app are not affected.
        with tenancy.scoped(db, tenancy.SYSTEM):
            for c in db.execute(select(MailConnection).where(MailConnection.refresh_token_enc.is_not(None),
                                                             MailConnection.client_id.is_(None))).scalars():
                _disconnect(c, "The Google Client ID changed. Reconnect this mailbox.")
            db.flush()
    audit(db, admin.id, "gmail.credentials_updated", "mail_oauth_client", 1, {"client_changed": changed})
    db.commit()
    return gmail_out(db, False, super_admin=True)


class ConnectIn(BaseModel):
    company_id: int | None = Field(default=None, ge=1)  # the super admin's choice; a developer's is their own
    mailbox_id: int | None = None  # reconnect this mailbox; empty = add a mailbox
    # Adding a mailbox with its own Google app (instead of the shared one): its Client ID and secret.
    client_id: str | None = Field(default=None, max_length=250)
    client_secret: str | None = Field(default=None, max_length=250)


@router.post("/gmail/connect")
def connect(admin: Manager, db: DB, body: ConnectIn | None = None):
    body = body or ConnectIn()
    company = _manage(db, admin, body.company_id)
    now = datetime.now(timezone.utc)
    drop_stale_pending(db, STATE_TTL + timedelta(minutes=5))
    own = bool(body.client_id and body.client_id.strip())
    if body.mailbox_id:
        if own:
            raise HTTPException(400, "Change a connected mailbox's Google app with its Google app setting")
        target = _mailbox(db, body.mailbox_id)  # reconnect, with the app this mailbox uses
    else:
        if len(mailboxes(db)) >= MAX_MAILBOXES:
            raise HTTPException(400, f"At most {MAX_MAILBOXES} mailboxes can be connected. Remove one first.")
        target = None
        if own:
            # The address is only known after the sign-in: until then the mailbox waits, unlisted, with its app.
            client_id, secret = _client_id(body.client_id), _client_secret(body.client_secret)
            if not secret:
                raise HTTPException(400, "Enter the Client Secret")
            target = MailConnection(status="pending", enabled=True, client_id=client_id,
                                    client_secret_enc=crypto.encrypt(secret), created_at=now)
            db.add(target)
            db.flush()
    creds = oauth_credentials(db, target)
    if creds is None:
        raise HTTPException(400, "Save the Google Client ID and Client Secret first")
    db.commit()
    nonce = secrets.token_urlsafe(24)
    state = jwt.encode({"sub": str(admin.id), "nonce": nonce, "mb": target.id if target else None, "cid": company.id,
                        "iat": now, "exp": now + STATE_TTL}, _state_key(), algorithm="HS256")
    resp = JSONResponse({"auth_url": gmail.authorization_url(creds[0], state, target.email if target else None)})
    resp.set_cookie(STATE_COOKIE, nonce, httponly=True, secure=get_settings().cookie_secure, samesite="lax",
                    max_age=int(STATE_TTL.total_seconds()), path="/api/pipeline/gmail")
    return resp


def _back_to(outcome: str, message: str | None = None, can_send: bool = True, company: int | None = None) -> RedirectResponse:
    params = {"tab": "gmail", "gmail": outcome}
    if company is not None:
        params["company"] = str(company)
    if message:
        params["message"] = message[:300]
    if not can_send:
        params["send"] = "no"  # connected, but Google's permission to send was not ticked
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
        return _back_to("error", "Your session expired. Sign in and connect Gmail again.")
    try:
        claims = jwt.decode(state, _state_key(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return _back_to("error", "The Google sign-in link expired or is invalid. Try again.")
    cookie = request.cookies.get(STATE_COOKIE)
    if not cookie or not secrets.compare_digest(cookie, str(claims.get("nonce", ""))) or claims.get("sub") != str(user.id):
        return _back_to("error", "The Google sign-in did not start from this browser session. Try again.")
    cid = claims.get("cid")
    if not isinstance(cid, int) or isinstance(cid, bool):
        return _back_to("error", "The Google sign-in link expired or is invalid. Try again.")
    if user.role not in ("developer", SUPER_ADMIN) or (user.role == "developer" and user.company_id != cid):
        return _back_to("error", "Only the company's developers and the super admin can connect Gmail.", company=cid)
    company = db.get(Company, cid)
    if company is None:
        return _back_to("error", "That company no longer exists.")
    tenancy.bind(db, tenancy.company(cid))  # the mailbox and its history belong to this company
    wanted = db.get(MailConnection, claims["mb"]) if claims.get("mb") else None
    pending_id = wanted.id if wanted is not None and wanted.status == "pending" else None
    try:
        return _finish_sign_in(db, user, claims, wanted, code, error, cid)
    finally:
        if pending_id is not None:
            # A mailbox being added with its own app that did not get its address: nothing is kept.
            db.rollback()
            left = db.get(MailConnection, pending_id)
            if left is not None and left.status == "pending":
                db.delete(left)
                db.commit()


def _finish_sign_in(db, user, claims: dict, wanted: MailConnection | None, code: str | None,
                    error: str | None, company_id: int) -> RedirectResponse:
    def _back(outcome: str, message: str | None = None, can_send: bool = True) -> RedirectResponse:  # noqa: F811
        return _back_to(outcome, message, can_send, company_id)

    if error:
        return _back("denied" if error == "access_denied" else "error",
                     "Access was not granted." if error == "access_denied" else f"Google returned: {error}")
    if not code:
        return _back("error", "Google did not return an authorization code.")
    if claims.get("mb") and wanted is None:
        return _back("error", "That mailbox was removed meanwhile. Add it again.")
    pending = wanted is not None and wanted.status == "pending"
    creds = oauth_credentials(db, wanted)
    if creds is None:
        return _back("error", "Save the Google Client ID and Client Secret first.")
    # The mailbox signs in with this app from now on: its own (added or reconnected with it) or the shared one.
    app_used = (wanted.client_id, wanted.client_secret_enc) if wanted is not None else (None, None)
    try:
        tokens = gmail.exchange_code(creds[0], crypto.decrypt(creds[1]), code)
        granted = tokens.scope.split()
        if gmail.SCOPE not in granted:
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

    if wanted is not None and not pending and wanted.email and wanted.email != email:
        gmail.revoke(tokens.refresh_token)
        return _back("error", f"You signed in as {email}, but this mailbox is {wanted.email}. Choose {wanted.email} "
                              "on Google's account screen.")
    # An address is connected to one company at a time (its CVs belong there). Looked up across companies, but only
    # whether it exists: nothing of the other company is read.
    with tenancy.scoped(db, tenancy.SYSTEM):
        elsewhere = db.execute(select(MailConnection.id).where(
            MailConnection.email == email, MailConnection.company_id != company_id)).first() is not None
    if elsewhere:
        gmail.revoke(tokens.refresh_token)
        return _back("error", f"{email} is already connected to another company. Remove it there first.")
    existing = db.execute(select(MailConnection).where(MailConnection.email == email)).scalar_one_or_none()
    # A new address adds a mailbox (the pending one, if it was added with its own app); a known address is
    # reconnected, and from now on signs in with the app used here.
    conn = existing or wanted
    added = existing is None if pending else conn is None
    if added and len(mailboxes(db)) >= MAX_MAILBOXES:
        gmail.revoke(tokens.refresh_token)
        return _back("error", f"At most {MAX_MAILBOXES} mailboxes can be connected. Remove one first.")
    now = datetime.now(timezone.utc)
    if pending and existing is not None:
        db.delete(wanted)
    if conn is None:
        conn = MailConnection(email=email, enabled=True, import_since=now, created_at=now)
        db.add(conn)
    elif added:  # the pending mailbox becomes a real one
        conn.import_since, conn.created_at = now, now
    elif conn.import_since is None:
        conn.import_since = now  # import e-mails received from now on
    conn.client_id, conn.client_secret_enc = app_used
    conn.email = email
    conn.refresh_token_enc = crypto.encrypt(tokens.refresh_token)
    conn.access_token_enc = crypto.encrypt(tokens.access_token)
    conn.access_token_expires = now + timedelta(seconds=max(60, tokens.expires_in))
    conn.status, conn.last_error = "connected", None
    conn.can_send = gmail.SEND_SCOPE in granted
    conn.connected_at, conn.connected_by = now, user.id
    conn.check_requested = True
    db.flush()
    if conn.can_send:
        rejections.wake_inbox(db, conn.id)
    if added:
        # The mailbox was connected before and removed: its e-mail history belongs to it again.
        db.execute(update(MailMessage).where(MailMessage.mailbox == email, MailMessage.connection_id.is_(None))
                   .values(connection_id=conn.id))
    audit(db, user.id, "gmail.mailbox_added" if added else "gmail.mailbox_reconnected", "mail_connection", conn.id,
          {"email": email, "own_app": bool(conn.client_id), "can_send": conn.can_send})
    try:
        db.commit()
    except IntegrityError:  # the same address was connected to another company at this very moment
        db.rollback()
        gmail.revoke(tokens.refresh_token)
        return _back("error", f"{email} is already connected elsewhere. Remove it there first.")
    return _back("connected" if added else "reconnected", email, conn.can_send)


class MailboxIn(BaseModel):
    label: str | None = Field(default=None, max_length=60)
    enabled: bool | None = None
    import_since: datetime | None = None


@router.put("/gmail/mailboxes/{mailbox_id}")
def update_mailbox(mailbox_id: int, body: MailboxIn, admin: Manager, db: DB, company_id: int | None = Query(None, ge=1)):
    _manage(db, admin, company_id)
    conn = _mailbox(db, mailbox_id)
    changes = body.model_dump(exclude_unset=True)
    if "label" in changes:
        conn.label = (body.label or "").strip() or None
    if "enabled" in changes and body.enabled is not None:
        conn.enabled = body.enabled
        if body.enabled:
            conn.check_requested = True
            rejections.wake_inbox(db, conn.id)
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
    return mailbox_out(conn, imported_counts(db).get(conn.id, 0), True)


class MailboxAppIn(BaseModel):
    client_id: str | None = Field(default=None, max_length=250)  # empty = sign in with the shared Google app
    client_secret: str | None = Field(default=None, max_length=250)


@router.put("/gmail/mailboxes/{mailbox_id}/google-app")
def put_mailbox_app(mailbox_id: int, body: MailboxAppIn, admin: Manager, db: DB,
                    company_id: int | None = Query(None, ge=1)):
    """Give one mailbox its own Google app, change it, or move it back to the shared one. Only this mailbox has to
    be reconnected, and only when its Client ID changes."""
    company = _manage(db, admin, company_id)
    conn = _mailbox(db, mailbox_id)
    shared = get_oauth_client(db)
    shared_id = shared.client_id if shared and shared.client_secret_enc else None
    before = conn.client_id or (shared.client_id if shared else None)
    if body.client_id and body.client_id.strip():
        client_id, secret = _client_id(body.client_id), _client_secret(body.client_secret)
        if not secret and not (conn.client_id and conn.client_secret_enc):
            raise HTTPException(400, "Enter the Client Secret")
        conn.client_id = client_id
        if secret:
            conn.client_secret_enc = crypto.encrypt(secret)
    else:
        if not shared_id:
            raise HTTPException(400, "Save the shared Google app's Client ID and secret first")
        conn.client_id = conn.client_secret_enc = None
    changed = before != (conn.client_id or shared_id)
    if changed and conn.refresh_token_enc:
        _disconnect(conn, "This mailbox's Google app changed. Reconnect it.")
    audit(db, admin.id, "gmail.mailbox_app_updated", "mail_connection", conn.id,
          {"email": conn.email, "own_app": bool(conn.client_id), "client_changed": changed})
    db.commit()
    return gmail_out(db, True, super_admin=admin.role == SUPER_ADMIN, company=company)


@router.delete("/gmail/mailboxes/{mailbox_id}")
def remove_mailbox(mailbox_id: int, admin: Manager, db: DB, company_id: int | None = Query(None, ge=1)):
    """Stop reading this mailbox and revoke the app's access. CVs already imported stay; its e-mails keep their
    mailbox address, so adding the mailbox again never imports them a second time."""
    company = _manage(db, admin, company_id)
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
    return gmail_out(db, True, super_admin=admin.role == SUPER_ADMIN, company=company)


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


# ---------------------------------------------------------------- fetch older CVs
@router.get("/gmail/mailboxes/{mailbox_id}/fetch-older")
def fetch_older_info(mailbox_id: int, _: Member, db: DB):
    """What a fetch of this inbox would read: e-mails from before its start date, and how many of those were
    already checked (they are skipped)."""
    conn = _mailbox(db, mailbox_id)
    before = mail_fetch.start_date(conn)
    checked, oldest = mail_fetch.checked_before(db, conn.email or "", before) if conn.email else (0, None)
    active = mail_fetch.active_fetch(db, conn.id)
    last = db.execute(select(MailFetch).where(MailFetch.connection_id == conn.id, MailFetch.status.not_in(mail_fetch.ACTIVE))
                      .order_by(MailFetch.id.desc()).limit(1)).scalar_one_or_none()
    names = mail_fetch.user_names(db, [f for f in (active, last) if f is not None])
    return {
        "mailbox_id": conn.id,
        "received_before": before,
        "already_checked": checked,
        "oldest_checked": oldest,
        "unavailable": mail_fetch.unavailable_reason(conn),
        "max_request": mail_fetch.MAX_REQUEST,
        "active": mail_fetch.fetch_out(active, names) if active else None,
        "last": mail_fetch.fetch_out(last, names) if last else None,
    }


class FetchOlderIn(BaseModel):
    count: int = Field(ge=1, le=mail_fetch.MAX_REQUEST)


@router.post("/gmail/mailboxes/{mailbox_id}/fetch-older")
def fetch_older(mailbox_id: int, body: FetchOlderIn, user: Recruiter, db: DB):
    """Check ``count`` older e-mails of this inbox (never checked before) for CVs, in the background."""
    conn = _mailbox(db, mailbox_id)
    reason = mail_fetch.unavailable_reason(conn)
    if reason:
        raise HTTPException(400, reason)
    if mail_fetch.active_fetch(db, conn.id):
        raise HTTPException(409, "Older e-mails are already being fetched from this inbox. Wait for it to finish or cancel it")
    rate_limit.enforce("mailbox_fetch", user.id)
    f = MailFetch(connection_id=conn.id, mailbox=conn.email, requested_by=user.id, requested=body.count,
                  received_before=mail_fetch.start_date(conn), status="queued")
    db.add(f)
    try:
        db.flush()
    except IntegrityError:  # another request started one for this inbox at the same moment
        db.rollback()
        raise HTTPException(409, "Older e-mails are already being fetched from this inbox. Wait for it to finish or cancel it")
    audit(db, user.id, "gmail.fetch_started", "mail_fetch", f.id,
          {"email": conn.email, "count": body.count, "before": f.received_before.isoformat()})
    db.commit()
    db.refresh(f)
    return mail_fetch.fetch_out(f, mail_fetch.user_names(db, [f]))


@router.post("/gmail/fetches/{fetch_id}/cancel")
def cancel_fetch(fetch_id: int, user: Recruiter, db: DB):
    """Stop a fetch. CVs it already imported stay; a new fetch carries on from where this one stopped."""
    f = db.execute(select(MailFetch).where(MailFetch.id == fetch_id).with_for_update()).scalar_one_or_none()
    if f is None:
        raise HTTPException(404, "Fetch not found")
    if f.status not in mail_fetch.ACTIVE:
        raise HTTPException(400, "This fetch has already finished")
    mail_fetch.cancel(db, f)
    audit(db, user.id, "gmail.fetch_cancelled", "mail_fetch", f.id, {"email": f.mailbox, "checked": f.checked})
    db.commit()
    return mail_fetch.fetch_out(f, mail_fetch.user_names(db, [f]))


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
def summary(_: Member, db: DB):
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    is_today = MailAttachment.created_at >= today

    def stage(statuses: list[str] | None = None, view: str = "received") -> tuple[int, int]:
        q = _cv_query(view, statuses)
        return _count(db, q), _count(db, q.where(is_today))

    received, read, scored, strong, ignored = stage(), stage(["completed"]), stage(["scored"]), stage(["strong"]), stage(None, "ignored")
    imported = imported_counts(db)
    fetches = mail_fetch.recent(db)
    names = mail_fetch.user_names(db, fetches)
    return {
        # Status of every connected mailbox (no credentials).
        "mailboxes": [mailbox_out(c, imported.get(c.id, 0)) for c in mailboxes(db)],
        "poll_interval_seconds": int(POLL_INTERVAL.total_seconds()),
        # "Fetch older CVs": those waiting or running, and those that finished in the last 30 minutes.
        "fetches": [mail_fetch.fetch_out(f, names) for f in fetches],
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
def list_cvs(_: Member, db: DB, view: str = Query("received", pattern="^(received|ignored)$"),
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
            "mailbox": m.mailbox or None, "mailbox_id": m.connection_id, "message_id": m.id,
            "note": (d.error_message if d is not None and d.status in ("failed", "not_cv") else a.note),
            "cv_score": a.cv_score, "cv_band": a.cv_band, "reasons": a.reasons or [],
            "document_id": a.document_id, "candidate_id": c.id if c else None,
            "candidate_name": c.full_name if c else None, "current_role": c.current_title if c else None,
            "candidate_active": bool(c and c.status == "active"),
            "scores": scores.get(c.id, []) if c else [],
        })
    return {"total": total, "items": items}

