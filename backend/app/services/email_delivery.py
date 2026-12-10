# featureos:mail-summary@1.0.0
"""Sending one stored email (a summary, or an ordinary Now email) and keeping its status (spec §8.6).

Public interface (used by the gate, the summary job and the Email settings API):

* ``send(delivery_id, *, ladder=True, due_only=False, now=None) -> Result`` – takes the row with a 10-minute lease
  (one conditional UPDATE: status SENDING; only the winner sends), sends the stored message through
  ``mailer.deliver`` and records the outcome: SENT (the message bodies are then removed), RETRYING on the ladder
  (+1, +5, +15 minutes; after the 4th try FAILED), FAILED at once when ``ladder`` is False (``mailer.send_now``
  callers keep their one inline try), or SKIPPED "Account closed" for a closed account. ``Result.error`` is the
  exception of a failed try (``mailer.send_now`` raises it, as before). Never sends a row another run holds.
* ``retry(delivery_id) -> dict`` – "Try again": only a FAILED row (else raises :class:`NotFailed`; also for an id
  that does not exist). Resets it to PENDING with a fresh ladder, sends it in the background (``mailer._pool``)
  through the same lease, and returns the row as the API answers it: ``to_api(row, person)`` (a ``SentEmail``),
  read right after the reset, so its status is PENDING.
* ``to_api(row, person=None, detail=False) -> dict`` – one EmailPrefDelivery in the API's ``SentEmail`` shape
  (frontend/src/lib/emailSettings.ts); ``person`` is the recipient's User (None when the account was deleted). With
  ``detail`` also lastError, skipReason and nextAttemptAt (``SentEmailDetail`` without its columns and events).
* ``end_stale_leases(now)`` and ``due_ids(now, limit)`` – used by the job (app/services/email_summary.py).
* ``status_for_api(status)`` – SENDING is answered as PENDING. ``MAX_ATTEMPTS``, ``LADDER``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from app import tenancy
from app.db import session_scope
from app.models import EmailPrefDelivery, User
from app.services import email_kinds

log = logging.getLogger("ats.email")

MAX_ATTEMPTS = 4
LADDER = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))  # after the 1st, 2nd and 3rd try
LEASE = timedelta(minutes=10)
ERROR_LIMIT = 500
UNCONFIRMED = "We could not confirm this email was sent."
ACCOUNT_CLOSED = "Account closed"
NOT_STORED = "This email is no longer stored, so it cannot be sent."

_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")
_SECRET = re.compile(r"(?i)\b(password|passwd|pwd|pass|secret|token|apikey|api_key)\b\s*[:=]\s*\S+")


class NotFailed(Exception):
    """Try again on a delivery that is not FAILED (or does not exist)."""


@dataclass(frozen=True)
class Result:
    status: str  # SENT RETRYING FAILED SKIPPED, or BUSY when another run holds the row / it is not due
    error: Exception | None = None


def status_for_api(status: str) -> str:
    return "PENDING" if status == "SENDING" else status


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc)


def clean_error(exc: BaseException | str) -> str:
    """The reason, without passwords, user names of the mail servers or any email address; at most 500 chars."""
    from app.services import mailer
    from app.services.mail_failover import redact

    message = str(exc) or exc.__class__.__name__ if isinstance(exc, BaseException) else str(exc)
    secrets: list[str | None] = []
    try:
        for cfg in mailer.servers():
            secrets += [cfg.password, cfg.username]
    except Exception:  # noqa: BLE001 - the reason is still cleaned of addresses below
        pass
    out = redact(message, secrets)
    out = _SECRET.sub(lambda m: f"{m.group(1)}=[redacted]", out)
    out = _EMAIL.sub("[address]", out)
    out = " ".join(out.split()) or "Sending failed"
    return out if len(out) <= ERROR_LIMIT else out[: ERROR_LIMIT - 1] + "…"


# ---------------------------------------------------------------- send
def send(delivery_id: int, *, ladder: bool = True, due_only: bool = False, now: datetime | None = None) -> Result:
    """Send one stored email once, if this call wins the lease. See the module docstring."""
    from app.services import mailer

    now = _now(now)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        row = db.execute(text(
            "UPDATE email_pref_deliveries SET status = 'SENDING', lease_until = :lease, attempts = attempts + 1, "
            "updated_at = :now WHERE id = :id AND status IN ('PENDING', 'RETRYING') "
            + ("AND (next_attempt_at IS NULL OR next_attempt_at <= :now) " if due_only else "")
            + "RETURNING user_id, to_email, subject, body_text, body_html, attempts"),
            {"id": delivery_id, "lease": now + LEASE, "now": now}).mappings().first()
        if row is None:
            return Result("BUSY")
        user = db.get(User, row["user_id"]) if row["user_id"] is not None else None
        if user is None or not user.is_active:
            db.execute(text("UPDATE email_pref_deliveries SET status = 'SKIPPED', skip_reason = :r, lease_until = NULL, "
                            "next_attempt_at = NULL, body_text = NULL, body_html = NULL, updated_at = :now WHERE id = :id"),
                       {"id": delivery_id, "r": ACCOUNT_CLOSED, "now": now})
            return Result("SKIPPED")
        if row["body_text"] is None and row["body_html"] is None:
            db.execute(text("UPDATE email_pref_deliveries SET status = 'FAILED', last_error = :e, lease_until = NULL, "
                            "next_attempt_at = NULL, updated_at = :now WHERE id = :id"),
                       {"id": delivery_id, "e": NOT_STORED, "now": now})
            return Result("FAILED", mailer.MailError(NOT_STORED))
        message = dict(row)
    # The lease is committed: the email goes out outside any transaction, so a slow server holds no lock.
    error: Exception | None = None
    try:
        mailer.deliver(message["to_email"], message["subject"], message["body_text"] or "", message["body_html"] or "")
    except Exception as exc:  # noqa: BLE001 - every failure is recorded on the row
        error = exc
    done = _now(None) if now is None else now
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        if error is None:
            db.execute(text("UPDATE email_pref_deliveries SET status = 'SENT', sent_at = :t, lease_until = NULL, "
                            "next_attempt_at = NULL, last_error = NULL, body_text = NULL, body_html = NULL, "
                            "updated_at = :t WHERE id = :id AND status = 'SENDING'"), {"id": delivery_id, "t": done})
            return Result("SENT")
        attempts = int(message["attempts"])
        final = not ladder or attempts >= MAX_ATTEMPTS
        status = "FAILED" if final else "RETRYING"
        db.execute(text("UPDATE email_pref_deliveries SET status = :s, last_error = :e, lease_until = NULL, "
                        "next_attempt_at = :n, updated_at = :t WHERE id = :id AND status = 'SENDING'"),
                   {"id": delivery_id, "s": status, "e": clean_error(error), "t": done,
                    "n": None if final else done + LADDER[min(attempts, len(LADDER)) - 1]})
    log.warning("Email %s (try %s of %s) could not be sent: %s", delivery_id, attempts, MAX_ATTEMPTS, clean_error(error))
    return Result(status, error)


def send_logged(delivery_id: int, **kw: Any) -> Result | None:
    """``send`` for background threads: never raises (a row left PENDING is picked up by the job)."""
    try:
        return send(delivery_id, **kw)
    except Exception:  # noqa: BLE001
        log.exception("Email %s could not be sent; the next run of the job tries again", delivery_id)
        return None


# ---------------------------------------------------------------- for the job
def end_stale_leases(now: datetime | None = None) -> int:
    """A row still SENDING after its lease (the server stopped mid-send) becomes FAILED. Never resent by itself, so
    nobody gets two copies; Try again is there."""
    now = _now(now)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        n = db.execute(text("UPDATE email_pref_deliveries SET status = 'FAILED', last_error = :e, lease_until = NULL, "
                            "next_attempt_at = NULL, updated_at = :now WHERE status = 'SENDING' AND lease_until < :now"),
                       {"e": UNCONFIRMED, "now": now}).rowcount
    return int(n or 0)


def due_ids(now: datetime | None = None, limit: int = 500) -> list[int]:
    now = _now(now)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        return [int(r[0]) for r in db.execute(text(
            "SELECT id FROM email_pref_deliveries WHERE status IN ('PENDING', 'RETRYING') AND next_attempt_at <= :now "
            "ORDER BY next_attempt_at, id LIMIT :n"), {"now": now, "n": limit})]


# ---------------------------------------------------------------- Try again
def retry(delivery_id: int) -> dict[str, Any]:
    """Try again on a FAILED row: a fresh ladder, sent in the background. Returns ``to_api(row, person)``."""
    from app.services import mailer

    now = _now(None)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        n = db.execute(text("UPDATE email_pref_deliveries SET status = 'PENDING', attempts = 0, last_error = NULL, "
                            "skip_reason = NULL, lease_until = NULL, next_attempt_at = :n, updated_at = :now "
                            "WHERE id = :id AND status = 'FAILED'"),
                       {"id": delivery_id, "now": now, "n": now + LADDER[0]}).rowcount
        if not n:
            raise NotFailed(delivery_id)
        row = db.get(EmailPrefDelivery, delivery_id)
        if row is None:
            raise NotFailed(delivery_id)
        person = db.get(User, row.user_id) if row.user_id is not None else None
        out = to_api(row, person)
    mailer._pool.submit(send_logged, delivery_id)  # noqa: SLF001 - the mailer's own background pool
    return out


# ---------------------------------------------------------------- the API shape
def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value is not None else None


def to_api(row: EmailPrefDelivery, person: User | None = None, detail: bool = False) -> dict[str, Any]:
    """One delivery as ``SentEmail`` (``detail``: plus lastError, skipReason, nextAttemptAt)."""
    kind = email_kinds.get(row.kind_key)
    out: dict[str, Any] = {
        "id": row.id,
        "kindKey": row.kind_key,
        "kindName": kind.name if kind else row.kind_key,
        "type": row.type,
        "subject": row.subject,
        "periodStart": _iso(row.period_start),
        "periodEnd": _iso(row.period_end),
        "timeZone": row.time_zone,
        "eventCount": row.event_count,
        "uniqueCount": row.unique_count,
        "uniqueLabel": kind.unique_label if kind else "people",
        "status": status_for_api(row.status),
        "attempts": row.attempts,
        "maxAttempts": MAX_ATTEMPTS,
        "scheduledFor": _iso(row.scheduled_for),
        "sentAt": _iso(row.sent_at),
        "createdAt": _iso(row.created_at),
        "to": row.to_email,
        "person": {"id": person.id, "name": person.full_name or person.email} if person is not None else None,
    }
    if detail:
        out.update({"lastError": row.last_error, "skipReason": row.skip_reason,
                    "nextAttemptAt": _iso(row.next_attempt_at) if row.status in ("PENDING", "RETRYING") else None})
    return out
