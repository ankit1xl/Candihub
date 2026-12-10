"""Fetch older CVs: check a number of older e-mails of one inbox for CVs, on request.

The regular check (:mod:`app.mail.poller`) reads the e-mails an inbox received from the date it started importing
(``import_since``, else the moment it was connected). A fetch reaches back before that date:

* **Exactly the e-mails not checked yet.** Every e-mail ever checked is recorded once per inbox
  (``mail_messages``, unique on inbox + Gmail id), whether it held a CV, held none or could not be read. A fetch
  skips those records, so "100 e-mails" means 100 e-mails never checked before, and every new fetch reaches
  further back. E-mails that failed earlier are tried again, up to the same limit as the regular check.
* **Newest first.** Gmail lists e-mails newest first; a fetch walks back from the start date. ``cursor_at`` keeps
  the oldest date reached, so each batch lists from there instead of from the top.
* **Small batches, one inbox lock.** The worker handles ``BATCH`` e-mails per turn under the same per-inbox lock
  as the regular check, between its 2-minute checks. Counts are saved after every batch, so a restart carries on
  where it stopped, and a cancelled fetch keeps what it imported.
* **The same import path.** Each e-mail goes through :func:`app.mail.poller.process_message`, like a new one:
  rule-based CV detection, then the shared processing queue, where a CV already on file costs no AI call.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import tenancy
from app.db import session_scope
from app.mail import gmail
from app.mail.poller import (
    MAX_MESSAGE_ATTEMPTS,
    QUERY_FILTER,
    _record_failure,
    _set_status,
    client,
    mailbox_lock,
    process_message,
)
from app.models import Company, MailAttachment, MailConnection, MailFetch, MailMessage, User
from app.services import crypto, notifications

log = logging.getLogger("ats.mail.fetch")

MAX_REQUEST = 2000            # e-mails per fetch
BATCH = 40                    # e-mails handled per turn (as many as one regular check)
PAGE = 500                    # Gmail ids per list request (Gmail's maximum)
SCAN_PAGES = 10               # list requests per turn at most, when many e-mails were checked before
ACTIVE = ("queued", "running")
RETRY_PAUSE = 60.0            # seconds to wait after Gmail was unavailable
MAX_TRANSIENT_FAILURES = 15   # in a row (about 15 minutes) before a fetch gives up

# Fetch id → (do not try before this monotonic time, failures in a row). Per process; a restart starts afresh.
_paused: dict[int, tuple[float, int]] = {}


def now() -> datetime:
    return datetime.now(timezone.utc)


def start_date(conn: MailConnection) -> datetime:
    """The date the inbox started importing from: the regular check reads e-mails from here on, a fetch before it."""
    return conn.import_since or conn.connected_at or now()


def query_before(at: datetime) -> str:
    """Gmail's ``before:`` takes whole seconds and excludes that second, so one second is added: e-mails in that same
    second were seen already and are skipped as known."""
    return f"{QUERY_FILTER} before:{int(at.timestamp()) + 1}"


def unavailable_reason(conn: MailConnection | None) -> str | None:
    """Why a fetch cannot read this inbox now, or None."""
    if conn is None or conn.status == "pending":
        return "The inbox was removed"
    if not conn.refresh_token_enc or conn.status in ("reauth_required", "not_connected"):
        return "The inbox is not connected. Sign in to it again in Settings → Gmail"
    if not conn.enabled:
        return "The inbox is switched off in Settings → Gmail"
    return None


def active_fetch(db: Session, connection_id: int) -> MailFetch | None:
    return db.execute(select(MailFetch).where(MailFetch.connection_id == connection_id,
                                              MailFetch.status.in_(ACTIVE))).scalar_one_or_none()


def checked_before(db: Session, mailbox: str, before: datetime) -> tuple[int, datetime | None]:
    """E-mails of this inbox from before ``before`` that were already checked, and the oldest of them."""
    count, oldest = db.execute(select(func.count(MailMessage.id), func.min(MailMessage.received_at))
                               .where(MailMessage.mailbox == mailbox, MailMessage.received_at < before)).one()
    return int(count or 0), oldest


# ---------------------------------------------------------------- the worker's side
def run_due() -> bool:
    """One batch of every fetch that is waiting or running and whose inbox is free. True when any work was done."""
    with tenancy.use(tenancy.SYSTEM), session_scope() as db:  # which fetches are waiting, in every company
        rows = db.execute(select(MailFetch.id, MailFetch.company_id).join(Company, Company.id == MailFetch.company_id)
                          .where(MailFetch.status.in_(ACTIVE), Company.is_active.is_(True))
                          .order_by(MailFetch.id)).all()
    ids = [fid for fid, _ in rows]
    for gone in [i for i in _paused if i not in ids]:
        _paused.pop(gone, None)
    did = False
    for fid, company_id in rows:
        paused = _paused.get(fid)
        if paused and paused[0] > time.monotonic():
            continue
        with tenancy.use(tenancy.company(company_id)):  # the batch works inside the fetch's company only
            try:
                did = run_step(fid) or did
            except Exception as exc:  # noqa: BLE001 - one fetch must not stop the others or the regular checks
                log.exception("fetch %s: batch failed", fid)
                if _pause(fid) >= MAX_TRANSIENT_FAILURES:
                    _give_up(fid, f"Stopped after repeated errors ({exc.__class__.__name__})")
    return did


def _give_up(fetch_id: int, message: str) -> None:
    _paused.pop(fetch_id, None)
    try:
        with session_scope() as db:
            f = db.execute(select(MailFetch).where(MailFetch.id == fetch_id).with_for_update()).scalar_one_or_none()
            if f is not None and f.status in ACTIVE:
                _finish(db, f, "failed", message)
    except Exception:  # noqa: BLE001 - the database itself may be the problem; the next turn tries again
        log.exception("fetch %s: could not be marked as failed", fetch_id)


def run_step(fetch_id: int) -> bool:
    """Handle one batch of one fetch under its inbox's lock. False when there was nothing to do or the inbox is busy."""
    with session_scope() as db:
        f = db.get(MailFetch, fetch_id)
        if f is None or f.status not in ACTIVE:
            return False
        connection_id = f.connection_id
    if connection_id is None:
        return False
    with mailbox_lock(connection_id) as got:
        if not got:
            return False  # the regular check (or another process) is reading this inbox; next turn
        return _step(fetch_id)


@dataclass
class Batch:
    take: list[str] = field(default_factory=list)   # Gmail ids to check, newest first
    oldest: datetime | None = None                   # oldest date seen while listing (known e-mails)
    exhausted: bool = False                          # Gmail has no older e-mails left
    listed: int = 0


def _pick(api: gmail.GmailClient, mailbox: str, before: datetime, need: int) -> Batch:
    """The next ``need`` e-mails before ``before`` that were never checked (or failed and may be tried again)."""
    out = Batch()
    token: str | None = None
    for _ in range(SCAN_PAGES):
        ids, token = api.list_page(query_before(before), token, PAGE)
        out.listed += len(ids)
        if ids:
            with session_scope() as db:
                known = {gid: (status, attempts, received) for gid, status, attempts, received in db.execute(
                    select(MailMessage.gmail_id, MailMessage.status, MailMessage.attempts, MailMessage.received_at)
                    .where(MailMessage.mailbox == mailbox, MailMessage.gmail_id.in_(ids)))}
            for gid in ids:
                k = known.get(gid)
                if k is None or (k[0] == "failed" and (k[1] or 0) < MAX_MESSAGE_ATTEMPTS):
                    if gid not in out.take:
                        out.take.append(gid)
                    if len(out.take) >= need:
                        return out
                elif k[2] is not None and (out.oldest is None or k[2] < out.oldest):
                    out.oldest = k[2]
        if not token:
            out.exhausted = True
            return out
    return out


def _step(fetch_id: int) -> bool:
    with session_scope() as db:
        f = db.get(MailFetch, fetch_id)
        if f is None or f.status not in ACTIVE:
            return False
        conn = db.get(MailConnection, f.connection_id) if f.connection_id else None
        reason = unavailable_reason(conn)
        if reason is None and conn is not None and conn.email != f.mailbox:
            reason = "The inbox's address changed"
        if reason:
            _finish(db, f, "failed", reason)
            return True
        if f.status == "queued":
            f.status, f.started_at = "running", now()
        need = min(BATCH, f.requested - f.checked)
        if need <= 0:
            _finish(db, f, "completed")
            return True
        mailbox, connection_id = f.mailbox, f.connection_id
        before = min(f.cursor_at, f.received_before) if f.cursor_at else f.received_before
        cursor_before = f.cursor_at

    api = client(connection_id)
    done: list[str] = []
    oldest: datetime | None = None
    batch = Batch()
    error: Exception | None = None
    try:
        batch = _pick(api, mailbox, before, need)
        oldest = batch.oldest
        for gid in batch.take:
            if _status(fetch_id) not in ACTIVE:
                break  # cancelled meanwhile: keep what was done
            try:
                raw = api.get_raw(gid)
            except gmail.GmailError as exc:
                if exc.retryable or isinstance(exc, gmail.ReauthRequired):
                    raise
                _record_failure(connection_id, mailbox, gid, None, str(exc))
                _progress(fetch_id, mailbox, gid, None)
                done.append(gid)
                continue
            received = datetime.fromtimestamp(raw.internal_date_ms / 1000, timezone.utc) if raw.internal_date_ms else None
            try:
                process_message(gid, raw.thread_id, raw.raw, received or now(), mailbox, connection_id)
            except Exception as exc:  # noqa: BLE001 - one bad e-mail must not stop the fetch
                log.exception("fetch %s: failed to process message %s", fetch_id, gid)
                _record_failure(connection_id, mailbox, gid, received,
                                f"Processing stopped because of an internal error ({exc.__class__.__name__})")
            _progress(fetch_id, mailbox, gid, received)  # the counts follow every e-mail, not every batch
            done.append(gid)
    except (gmail.GmailError, crypto.DecryptionError) as exc:
        error = exc

    with session_scope() as db:
        f = db.execute(select(MailFetch).where(MailFetch.id == fetch_id).with_for_update()).scalar_one_or_none()
        if f is None:
            return True
        if oldest is not None and (f.cursor_at is None or oldest < f.cursor_at):
            f.cursor_at = oldest
        f.updated_at = now()
        if error is not None:
            _failed_batch(db, f, connection_id, error)
            return True
        _paused.pop(fetch_id, None)
        f.error = None
        if f.status not in ACTIVE:
            return True  # cancelled while this batch ran
        if f.checked >= f.requested:
            _finish(db, f, "completed")
        elif batch.exhausted and len(done) >= len(batch.take):
            f.exhausted = True
            _finish(db, f, "completed")
        elif not done and (f.cursor_at is None or (cursor_before is not None and f.cursor_at >= cursor_before)):
            # Nothing new to check and no way further back (only e-mails without a date): stop instead of looping.
            f.exhausted = True
            _finish(db, f, "completed")
    return True


def _status(fetch_id: int) -> str | None:
    with session_scope() as db:
        return db.execute(select(MailFetch.status).where(MailFetch.id == fetch_id)).scalar_one_or_none()


def _progress(fetch_id: int, mailbox: str, gid: str, received: datetime | None) -> None:
    """Count one e-mail just checked and widen the dates it covered, in its own short transaction."""
    with session_scope() as db:
        f = db.execute(select(MailFetch).where(MailFetch.id == fetch_id).with_for_update()).scalar_one_or_none()
        if f is None:
            return  # its inbox was removed meanwhile
        _count(db, f, mailbox, [gid])
        if received is not None:
            if f.cursor_at is None or received < f.cursor_at:
                f.cursor_at = received
            if f.oldest_at is None or received < f.oldest_at:
                f.oldest_at = received
            if f.newest_at is None or received > f.newest_at:
                f.newest_at = received
        f.updated_at = now()


def _count(db: Session, f: MailFetch, mailbox: str, gids: list[str]) -> None:
    """Add the outcome of the e-mails just checked to the fetch's counts."""
    if not gids:
        return
    messages = db.execute(select(MailMessage.id, MailMessage.status)
                          .where(MailMessage.mailbox == mailbox, MailMessage.gmail_id.in_(gids))).all()
    ids = [m for m, _ in messages]
    decisions = dict(db.execute(select(MailAttachment.decision, func.count(MailAttachment.id))
                                .where(MailAttachment.message_id.in_(ids))
                                .group_by(MailAttachment.decision)).all()) if ids else {}
    f.checked += len(gids)
    f.imported += int(decisions.get("imported", 0))
    f.duplicates += int(decisions.get("duplicate", 0))
    f.no_cv += sum(1 for _, s in messages if s == "ignored")
    f.failed += sum(1 for _, s in messages if s == "failed")


def _failed_batch(db: Session, f: MailFetch, connection_id: int, exc: Exception) -> None:
    if isinstance(exc, (gmail.ReauthRequired, crypto.DecryptionError)) or not getattr(exc, "retryable", False):
        message = str(exc) if isinstance(exc, gmail.GmailError) else (
            "Stored Google credentials can no longer be decrypted (the server key changed). Reconnect this inbox.")
        if isinstance(exc, (gmail.ReauthRequired, crypto.DecryptionError)):
            db.commit()  # keep this batch's counts before the inbox's status changes in its own transaction
            _set_status(connection_id, "reauth_required", message)
        _paused.pop(f.id, None)
        if f.status in ACTIVE:
            _finish(db, f, "failed", message)
        return
    failures = _pause(f.id)
    if failures >= MAX_TRANSIENT_FAILURES and f.status in ACTIVE:
        _paused.pop(f.id, None)
        _finish(db, f, "failed", f"Gmail stayed unavailable: {exc}")
    else:
        f.error = f"{exc}. Trying again shortly"[:1000]
    log.warning("fetch %s: %s", f.id, exc)


def _pause(fetch_id: int) -> int:
    failures = _paused.get(fetch_id, (0.0, 0))[1] + 1
    _paused[fetch_id] = (time.monotonic() + RETRY_PAUSE, failures)
    return failures


def _finish(db: Session, f: MailFetch, status: str, error: str | None = None) -> None:
    f.status, f.finished_at, f.updated_at = status, now(), now()
    f.error = error[:1000] if error else None
    if f.started_at is None:
        f.started_at = f.finished_at
    log.info("fetch %s (%s): %s, %s e-mails checked, %s CVs imported", f.id, f.mailbox, status, f.checked, f.imported)
    if f.requested_by is None or status == "cancelled":
        return
    who = db.get(User, f.requested_by)
    if who is None or not who.is_active:
        return
    p = notifications.part
    if status == "completed":
        n = f.imported
        parts = [p("Fetched older e-mails from "), p(f.mailbox, bold=True), p(": "),
                 p(f"{n} new CV{'' if n == 1 else 's'}", bold=True),
                 p(f" in {f.checked} e-mail{'' if f.checked == 1 else 's'}")]
        parts += range_parts(f)
        if f.duplicates:
            parts.append(p(f", {f.duplicates} already on file"))
        if f.exhausted:
            parts.append(p(". No older e-mails left"))
    else:
        parts = [p("Fetching older e-mails from "), p(f.mailbox, bold=True), p(" stopped")]
        if f.checked:
            parts += [p(f" after {f.checked} e-mail{'' if f.checked == 1 else 's'}")] + range_parts(f)
        parts.append(p(f": {f.error or 'unknown error'}"))
    notifications.notify(db, [who.id], "inbox_fetch", parts, "/pipeline")


def range_parts(f: MailFetch) -> list[dict]:
    """' received 21 Nov 2026 to 23 Nov 2026': the dates of the e-mails checked, shown in the reader's own time zone.
    Nothing when no e-mail with a date was checked."""
    if f.oldest_at is None or f.newest_at is None:
        return []
    return [notifications.part(" received "), notifications.date_part(f.oldest_at, f.newest_at)]


def cancel(db: Session, f: MailFetch) -> None:
    _finish(db, f, "cancelled")
    _paused.pop(f.id, None)


def fetch_out(f: MailFetch, names: dict[int, str] | None = None) -> dict:
    return {
        "id": f.id,
        "mailbox_id": f.connection_id,
        "mailbox": f.mailbox,
        "requested_by": (names or {}).get(f.requested_by) if f.requested_by else None,
        "requested": f.requested,
        "received_before": f.received_before,
        "reached": f.cursor_at,
        # The dates of the e-mails it checked (oldest and newest); null until the first one is checked.
        "oldest": f.oldest_at,
        "newest": f.newest_at,
        "status": f.status,
        "checked": f.checked,
        "imported": f.imported,
        "duplicates": f.duplicates,
        "no_cv": f.no_cv,
        "failed": f.failed,
        "exhausted": f.exhausted,
        "error": f.error,
        "created_at": f.created_at,
        "started_at": f.started_at,
        "finished_at": f.finished_at,
    }


def user_names(db: Session, fetches: list[MailFetch]) -> dict[int, str]:
    ids = {f.requested_by for f in fetches if f.requested_by}
    if not ids:
        return {}
    return {uid: name or email for uid, name, email in db.execute(
        select(User.id, User.full_name, User.email).where(User.id.in_(ids)))}


def recent(db: Session, within: timedelta = timedelta(minutes=30), limit: int = 10) -> list[MailFetch]:
    """Fetches that are waiting or running, and those that finished within ``within`` (newest first)."""
    cutoff = now() - within
    return list(db.execute(select(MailFetch).where(MailFetch.status.in_(ACTIVE) | (MailFetch.finished_at >= cutoff))
                           .order_by(MailFetch.id.desc()).limit(limit)).scalars())
