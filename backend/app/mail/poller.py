# featureos:global-header@1.0.0
"""Gmail poller: every 2 minutes per mailbox, import CV attachments of new e-mails.

Several mailboxes can be connected. Each one is checked on its own schedule:

* **Its own lock.** A mailbox is polled under a PostgreSQL advisory lock keyed by its id, so two processes never
  poll the same mailbox, while different processes may poll different mailboxes at the same time.
* **Fair turns.** One poll handles at most ``MAX_MESSAGES_PER_POLL`` e-mails of one mailbox. A mailbox with a
  backlog asks for another turn straight away, but mailboxes are visited least-recently-checked first, so a busy
  mailbox never starves the others.
* **Isolated failures.** Token, permission or Gmail errors change only that mailbox's status.

For each new e-mail (oldest first):
  1. skip e-mails sent by the mailbox itself and delivery-failure notices;
  2. for each attachment: file-type/size check → malware & format validation → text extraction (no OCR, no AI) →
     rule-based CV detection;
  3. "likely" and "possible" CVs go through :func:`ingest_cv_bytes`, exactly like a manual upload, into the one
     shared processing queue, so duplicates (also across mailboxes) cost no AI call;
  4. the decision for every attachment is recorded.

Each e-mail is processed exactly once per mailbox (``mail_messages`` is unique on mailbox + Gmail id).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, aliased

from app import tenancy
from app.db import engine, session_scope
from app.mail import gmail
from app.mail.detect import detect_cv, precheck, sender_skip_reason
from app.mail.parse import parse_raw
from app.models import CandidateDocument, Company, MailAttachment, MailConnection, MailMessage, MailOAuthClient
from app.processing.file_validation import FileRejected, safe_filename, validate_upload
from app.processing.ingest import ingest_cv_bytes
from app.processing.text_extraction import ExtractionError, extract_text
from app.services import crypto, notifications, settings_service, storage

log = logging.getLogger("ats.mail")

POLL_INTERVAL = timedelta(minutes=2)
MAX_MAILBOXES = 10
MAX_MESSAGES_PER_POLL = 40
MAX_LISTED = 2000
WINDOW_OVERLAP = timedelta(days=2)     # re-list recent mail; already processed ids are skipped
MAX_MESSAGE_ATTEMPTS = 3
LOCK_KEY = 724101                      # pg advisory lock (LOCK_KEY, mailbox id)
QUERY_FILTER = "has:attachment -in:sent -in:drafts -in:chats {filename:pdf filename:docx filename:doc filename:eml}"


def now() -> datetime:
    return datetime.now(timezone.utc)


def get_oauth_client(db: Session, create: bool = False) -> MailOAuthClient | None:
    row = db.get(MailOAuthClient, 1)
    if row is None and create:
        row = MailOAuthClient(id=1)
        db.add(row)
        db.flush()
    return row


def mailboxes(db: Session) -> list[MailConnection]:
    """Every mailbox, oldest first. A mailbox still waiting for its first Google sign-in ("pending") is left out."""
    return list(db.execute(select(MailConnection).where(MailConnection.status != "pending")
                           .order_by(MailConnection.created_at, MailConnection.id)).scalars())


def drop_stale_pending(db: Session, older_than: timedelta) -> int:
    """Remove mailboxes that were being added with their own Google app but whose sign-in was never finished."""
    stale = db.execute(select(MailConnection).where(MailConnection.status == "pending",
                                                    MailConnection.created_at < now() - older_than)).scalars().all()
    for c in stale:
        db.delete(c)
    return len(stale)


def oauth_credentials(db: Session, conn: MailConnection | None) -> tuple[str, str] | None:
    """The Client ID and (encrypted) secret that sign in this mailbox: its own Google app, else the shared one
    (also for ``None``, a mailbox being added with the shared app). None when that app is incomplete."""
    if conn is not None and conn.client_id:
        return (conn.client_id, conn.client_secret_enc) if conn.client_secret_enc else None
    app = get_oauth_client(db)
    if app is None or not app.client_id or not app.client_secret_enc:
        return None
    return app.client_id, app.client_secret_enc


def is_connected(conn: MailConnection | None) -> bool:
    return bool(conn and conn.refresh_token_enc and conn.status != "reauth_required")


def is_due(conn: MailConnection | None, at: datetime | None = None) -> bool:
    if conn is None or not conn.enabled or conn.status not in ("connected", "error") or not conn.refresh_token_enc:
        return False
    if conn.check_requested or conn.last_checked_at is None:
        return True
    return (at or now()) - conn.last_checked_at >= POLL_INTERVAL


def due_mailboxes(db: Session, at: datetime | None = None) -> list[tuple[int, int]]:
    """(mailbox, company) to poll now, across companies (the worker calls it in the SYSTEM scope; inside a company it
    sees that company's only): asked-for checks first, then the one checked longest ago. Mailboxes of a switched-off
    company wait."""
    rows = [c for c in db.execute(
        select(MailConnection).join(Company, Company.id == MailConnection.company_id)
        .where(MailConnection.status != "pending", Company.is_active.is_(True))).scalars() if is_due(c, at)]
    rows.sort(key=lambda c: (not c.check_requested, c.last_checked_at or datetime.min.replace(tzinfo=timezone.utc), c.id))
    return [(c.id, c.company_id) for c in rows]


def due_mailbox_ids(db: Session, at: datetime | None = None) -> list[int]:
    return [mid for mid, _ in due_mailboxes(db, at)]


# ---------------------------------------------------------------- tokens
def access_token(connection_id: int, force_refresh: bool = False) -> str:
    """A valid access token for one mailbox; refreshed with its stored refresh token when expired."""
    with session_scope() as db:
        conn = db.get(MailConnection, connection_id)
        if conn is None or not conn.refresh_token_enc:
            raise gmail.ReauthRequired("This mailbox is not connected")
        creds = oauth_credentials(db, conn)
        if creds is None:
            raise gmail.ReauthRequired("The Google Client ID and secret are missing. Enter them in Settings → Gmail.")
        if (not force_refresh and conn.access_token_enc and conn.access_token_expires
                and conn.access_token_expires > now() + timedelta(seconds=90)):
            return crypto.decrypt(conn.access_token_enc)
        token, expires_in = gmail.refresh_access_token(
            creds[0], crypto.decrypt(creds[1]), crypto.decrypt(conn.refresh_token_enc))
        conn.access_token_enc = crypto.encrypt(token)
        conn.access_token_expires = now() + timedelta(seconds=max(60, expires_in))
        return token


def client(connection_id: int) -> gmail.GmailClient:
    return gmail.GmailClient(lambda force: access_token(connection_id, force))


# ---------------------------------------------------------------- polling
@dataclass
class PollResult:
    listed: int = 0
    processed: int = 0
    imported: int = 0
    backlog: bool = False
    mailboxes: list[int] = field(default_factory=list)  # ids polled successfully

    def add(self, other: PollResult) -> None:
        self.listed += other.listed
        self.processed += other.processed
        self.imported += other.imported
        self.backlog = self.backlog or other.backlog
        self.mailboxes += other.mailboxes


def gmail_query(since: datetime) -> str:
    return f"{QUERY_FILTER} after:{int(since.timestamp())}"


def poll_once(connection_id: int | None = None) -> PollResult | None:
    """Poll every due mailbox (or just ``connection_id``, if due), each under its own lock.

    Returns the combined result of the mailboxes polled successfully, or None when none was."""
    with tenancy.use(tenancy.SYSTEM), session_scope() as db:
        due = due_mailboxes(db)
    if connection_id is not None:
        due = [d for d in due if d[0] == connection_id]
    total: PollResult | None = None
    for mid, company_id in due:
        with tenancy.use(tenancy.company(company_id)):  # everything this mailbox brings in belongs to its company
            res = poll_mailbox(mid)
        if res is not None:
            if total is None:
                total = PollResult()
            total.add(res)
    return total


@contextmanager
def mailbox_lock(connection_id: int) -> Iterator[bool]:
    """Hold the mailbox's lock while the block runs; yields False (and holds nothing) when another process has it.
    The regular check and "Fetch older CVs" both read a mailbox only under this lock, so an e-mail is never handled
    by two of them at once."""
    with engine.connect() as lock_conn:
        got = bool(lock_conn.execute(text("SELECT pg_try_advisory_lock(:k, :id)"),
                                     {"k": LOCK_KEY, "id": int(connection_id)}).scalar())
        lock_conn.commit()  # the session-level lock outlives the transaction
        try:
            yield got
        finally:
            if got:
                lock_conn.execute(text("SELECT pg_advisory_unlock(:k, :id)"), {"k": LOCK_KEY, "id": int(connection_id)})
                lock_conn.commit()


def poll_mailbox(connection_id: int) -> PollResult | None:
    """Poll one mailbox if no other process is polling it. Returns None when skipped or failed."""
    with mailbox_lock(connection_id) as got:
        if not got:
            return None
        return _poll(connection_id)


def _poll(connection_id: int) -> PollResult | None:
    with session_scope() as db:
        conn = db.get(MailConnection, connection_id)
        if not is_due(conn):
            return None
        conn.check_requested = False
        conn.last_checked_at = now()
        own = conn.email or ""
        since = conn.import_since or conn.connected_at or now()
        if conn.watermark is not None:
            since = max(since, conn.watermark - WINDOW_OVERLAP)
        watermark = conn.watermark
    try:
        result, newest = _run(client(connection_id), connection_id, own, since)
    except (gmail.ReauthRequired, crypto.DecryptionError) as exc:
        message = str(exc) if isinstance(exc, gmail.ReauthRequired) else (
            "Stored Google credentials can no longer be decrypted (the server key changed). Reconnect this mailbox.")
        _set_status(connection_id, "reauth_required", message)
        log.warning("gmail %s: %s", own, message)
        return None
    except gmail.GmailError as exc:
        _set_status(connection_id, "error", str(exc))
        log.warning("gmail %s: poll failed: %s", own, exc)
        return None
    with session_scope() as db:
        conn = db.get(MailConnection, connection_id)
        if conn is not None and conn.refresh_token_enc:
            conn.status = "connected"
            conn.last_error = None
            conn.last_success_at = now()
            if not result.backlog and newest is not None and (watermark is None or newest > watermark):
                conn.watermark = newest
            if result.backlog:
                conn.check_requested = True  # another turn right after the other mailboxes
            if result.imported:
                n = result.imported
                notifications.notify(db, notifications.staff_ids(db), "cvs_received", [
                    notifications.part(f"{n} new CV{'' if n == 1 else 's'}", bold=True),
                    notifications.part(" arrived from "),
                    notifications.part(own or "the HR inbox", bold=True),
                ], "/pipeline")
    result.mailboxes = [connection_id]
    if result.processed:
        log.info("gmail %s: %s e-mails processed, %s CVs imported", own, result.processed, result.imported)
    return result


def _set_status(connection_id: int, status: str, message: str) -> None:
    with session_scope() as db:
        conn = db.get(MailConnection, connection_id)
        if conn is not None:
            if status == "reauth_required" and conn.status != "reauth_required":
                # Once per disconnection, not on every 2-minute check while it stays disconnected.
                notifications.notify(db, notifications.admin_ids(db, include_super_admin=True), "inbox_attention", [
                    notifications.part("The inbox "), notifications.part(conn.email or "for CVs", bold=True),
                    notifications.part(f" of {notifications.company_name(db) or 'your company'}"
                                       " was disconnected. Sign in to it again in Settings"),
                ], f"/settings?tab=gmail&company={conn.company_id}")
            conn.status = status
            conn.last_error = message[:1000]
            if status == "reauth_required":
                conn.access_token_enc = None
                conn.access_token_expires = None


def _run(api: gmail.GmailClient, connection_id: int, mailbox: str, since: datetime) -> tuple[PollResult, datetime | None]:
    ids = api.list_message_ids(gmail_query(since), MAX_LISTED)
    res = PollResult(listed=len(ids))
    if not ids:
        return res, None
    with session_scope() as db:
        known = {gid: (status, attempts) for gid, status, attempts in db.execute(
            select(MailMessage.gmail_id, MailMessage.status, MailMessage.attempts)
            .where(MailMessage.mailbox == mailbox, MailMessage.gmail_id.in_(ids)))}
    todo = [gid for gid in reversed(ids)  # Gmail lists newest first
            if gid not in known or (known[gid][0] == "failed" and known[gid][1] < MAX_MESSAGE_ATTEMPTS)]
    res.backlog = len(todo) > MAX_MESSAGES_PER_POLL
    newest: datetime | None = None
    for gid in todo[:MAX_MESSAGES_PER_POLL]:
        try:
            raw = api.get_raw(gid)
        except gmail.GmailError as exc:
            if exc.retryable or isinstance(exc, gmail.ReauthRequired):
                raise  # Gmail unavailable or access lost: stop this poll, nothing is marked as processed
            _record_failure(connection_id, mailbox, gid, None, str(exc))
            continue
        received = datetime.fromtimestamp(raw.internal_date_ms / 1000, timezone.utc) if raw.internal_date_ms else now()
        try:
            res.imported += process_message(gid, raw.thread_id, raw.raw, received, mailbox, connection_id)
        except Exception as exc:  # noqa: BLE001 - one bad e-mail must not stop the pipeline
            log.exception("gmail %s: failed to process message %s", mailbox, gid)
            _record_failure(connection_id, mailbox, gid, received,
                            f"Processing stopped because of an internal error ({exc.__class__.__name__})")
        res.processed += 1
        newest = received if newest is None or received > newest else newest
    return res, newest


def _message(db: Session, mailbox: str, gid: str) -> MailMessage | None:
    return db.execute(select(MailMessage).where(MailMessage.mailbox == mailbox, MailMessage.gmail_id == gid)).scalar_one_or_none()


def _record_failure(connection_id: int, mailbox: str, gid: str, received: datetime | None, message: str) -> None:
    with session_scope() as db:
        msg = _message(db, mailbox, gid)
        if msg is None:
            db.add(MailMessage(gmail_id=gid, mailbox=mailbox, connection_id=connection_id, received_at=received,
                               status="failed", note=message[:1000], attempts=1))
        else:
            msg.status = "failed"
            msg.note = message[:1000]
            msg.attempts = (msg.attempts or 0) + 1


def process_message(gid: str, thread_id: str | None, raw: bytes, received: datetime, mailbox: str,
                    connection_id: int | None = None) -> int:
    """Classify and import the attachments of one e-mail of ``mailbox``. Returns the number of CVs imported."""
    parsed = parse_raw(raw)
    imported = 0
    with session_scope() as db:
        uploads = settings_service.get_section(db, "uploads")
        max_bytes = uploads["max_file_mb"] * 1024 * 1024
        msg = _message(db, mailbox, gid)
        if msg is None:
            msg = MailMessage(gmail_id=gid, mailbox=mailbox, attempts=1, status="ignored")
            db.add(msg)
        else:  # retry of a failed e-mail
            msg.attempts = (msg.attempts or 0) + 1
            db.query(MailAttachment).filter(MailAttachment.message_id == msg.id).delete()
        msg.connection_id = connection_id
        msg.thread_id = thread_id
        msg.from_address = parsed.from_address
        msg.from_name = parsed.from_name
        msg.subject = parsed.subject
        msg.received_at = received
        db.flush()

        skip = sender_skip_reason(parsed.from_address, mailbox)
        if skip:
            msg.status, msg.note = "ignored", skip
            return 0

        decisions: list[str] = []
        for att in parsed.attachments:
            name = safe_filename(att.filename)
            row = MailAttachment(message_id=msg.id, filename=name, mime_type=att.content_type, size=len(att.data),
                                 sha256=storage.sha256_hex(att.data) if att.data else None, reasons=[])
            reason = precheck(name, len(att.data), max_bytes)
            if reason:
                row.decision, row.note = "ignored", reason
            else:
                row.decision, row.note, row.cv_score, row.cv_band, row.reasons, cv = _classify(
                    name, att.data, max_bytes, uploads["allow_images"], parsed.subject, parsed.body_text)
                if cv:
                    r = ingest_cv_bytes(db, name, att.data, user_id=None, source="email")
                    if r.status == "queued":
                        row.decision, row.document_id = "imported", r.document_id
                        imported += 1
                    elif r.status == "duplicate":
                        row.decision, row.document_id, row.note = "duplicate", r.document_id, r.message
                    elif r.status == "not_cv":
                        row.decision, row.note = "ignored", r.message
                    else:
                        row.decision, row.note = "rejected", r.message
            db.add(row)
            decisions.append(row.decision)
        if any(d in ("imported", "duplicate") for d in decisions):
            msg.status, msg.note = "processed", None
        else:
            msg.status = "ignored"
            msg.note = "No CV attachments" if parsed.attachments else "No attachments"
    return imported


def _classify(name: str, data: bytes, max_bytes: int, allow_images: bool, subject: str, body: str):
    """→ (decision, note, score, band, reasons, is_cv)"""
    try:
        vf = validate_upload(name, data, max_bytes, allow_images=allow_images)
    except FileRejected as exc:
        return "rejected", str(exc), None, None, [], False
    try:
        ex = extract_text(data, vf.extension, ocr_mode="off")
        text_, pages = ex.text, len(ex.pages)
    except ExtractionError:
        text_, pages = "", None
    except Exception as exc:  # noqa: BLE001 - corrupt / encrypted document
        return "rejected", f"The document could not be read ({exc.__class__.__name__})", None, None, [], False
    d = detect_cv(name, text_, pages, subject, body)
    if not d.is_cv:
        return "ignored", "Not a CV", d.score, d.band, d.reasons, False
    return "imported", None, d.score, d.band, d.reasons, True


def imported_counts(db: Session) -> dict[int, int]:
    """CVs received per mailbox: the same rows as the Pipeline's CV list (imported or already received, minus
    documents the AI check found are not CVs)."""
    doc, orig = aliased(CandidateDocument), aliased(CandidateDocument)
    not_cv = (func.coalesce(doc.status, "") == "not_cv") | (func.coalesce(orig.status, "") == "not_cv")
    return dict(db.execute(
        select(MailMessage.connection_id, func.count(MailAttachment.id))
        .join(MailAttachment, MailAttachment.message_id == MailMessage.id)
        .outerjoin(doc, doc.id == MailAttachment.document_id)
        .outerjoin(orig, orig.id == doc.duplicate_of_document_id)
        .where(MailMessage.connection_id.isnot(None), MailAttachment.decision.in_(["imported", "duplicate"]), ~not_cv)
        .group_by(MailMessage.connection_id)).all())


def anonymize_old_messages(days: int = 90) -> int:
    """Remove sender/subject of e-mails that contained no CV, after ``days`` (kept: the mailbox and Gmail id,
    so the e-mail is never imported twice)."""
    with tenancy.use(tenancy.SYSTEM), session_scope() as db:  # a clean-up across companies; nothing is read
        res = db.execute(text(
            "UPDATE mail_messages SET from_address = NULL, from_name = NULL, subject = NULL "
            "WHERE status <> 'processed' AND from_address IS NOT NULL AND created_at < now() - make_interval(days => :d)"
        ), {"d": days})
        db.execute(text(
            "UPDATE mail_attachments a SET filename = 'attachment' FROM mail_messages m "
            "WHERE a.message_id = m.id AND m.status <> 'processed' AND a.filename <> 'attachment' "
            "AND m.created_at < now() - make_interval(days => :d)"), {"d": days})
        return res.rowcount or 0
