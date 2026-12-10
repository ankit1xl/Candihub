# featureos:sign-in-code@1.0.0 featureos:mail-summary@1.0.0
"""Sign in with an email code ("Try another way" on the sign-in page).

Send (``POST /auth/login/code``) mails a 6-digit code to an active account; Verify (``POST /auth/login/code/verify``)
checks it, after which the API starts the session through the same function the password sign-in uses
(``app.api.auth.start_session``), so every check and stamp that applies to a password sign-in applies here too.

The rules this module exists to keep (sign-in-code spec §9):

* The answer never reveals whether an address has an account: Send returns the same 202 body for every address;
  the 60-second wait and the 5-per-hour limit are counted for every address asked about, before any lookup; the
  email goes out from a background thread, so a real address does not answer measurably slower; Verify answers the
  same 401 for a wrong, expired, used or never-sent code. An unknown address never becomes an account.
* Codes come from ``secrets`` (all 1,000,000 values, leading zeros included), are stored only as SHA-256 hashes,
  compared in constant time, valid for 10 minutes and for one use. A new code replaces the old one. Five wrong tries
  burn the code. Checking and using happen in one transaction holding the row lock, so two tabs cannot both use it.
* Codes are never logged, except in development when no mail server is set up, under a tag that says so.

Candihub has no two-factor step, no "email verified" flag, no tenants and no maintenance mode, so those rules of the
spec have nothing to apply to (docs/sign-in-code-findings.md). The one account check the password sign-in makes,
"switched off", applies to both Send (no code is sent) and Verify (no session).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import engine
from app.models import User
from app.services import mailer, rate_limit

log = logging.getLogger("ats")

CODE_TTL_SECONDS = 600
MAX_ATTEMPTS = 5
RESEND_COOLDOWN_SECONDS = 60
MAX_PER_HOUR = 5
CODE = re.compile(r"^[0-9]{6}$")
DEV_TAG = "auth.login-code.DEVELOPMENT_ONLY_no_mail_server"

INVALID = "That code is not right, or it has expired. Check the latest email or request a new code."
EXHAUSTED = "Too many incorrect codes. Request a new one."
HOURLY = "Too many codes have been sent to this address. Try again in an hour, or ask your administrator to reset your password."
UNAVAILABLE = "Signing in with an email code is not available. Sign in with your password."
BAD_CODE = "Enter the 6-digit code from your email."
BAD_EMAIL = "Enter a valid email address."


@dataclass
class LoginCodeError(Exception):
    status: int
    code: str
    message: str
    retry_after: int | None = None

    def __str__(self) -> str:
        return self.message


# ---------------------------------------------------------------- helpers
def normalise(email: str) -> str:
    return (email or "").strip().lower()


def hash_code(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def mint() -> str:
    """Six digits from a cryptographically secure source; every value from 000000 to 999999 is possible."""
    return f"{secrets.randbelow(1_000_000):06d}"


def development() -> bool:
    return get_settings().environment.lower() == "development"


def available() -> bool:
    """Shown on the sign-in page: switched on, and either a mail server is set up or this is a development machine."""
    return get_settings().sign_in_code_enabled and (development() or mailer.is_configured())


def _from_rate_limit(exc: rate_limit.RateLimited) -> LoginCodeError:
    name = exc.policy.name
    if name == "login_code_cooldown":
        return LoginCodeError(429, "LOGIN_CODE_COOLDOWN", f"Wait {exc.retry_after} second{'s' if exc.retry_after != 1 else ''} "
                              "before asking for another code.", exc.retry_after)
    if name == "login_code_hourly":
        return LoginCodeError(429, "LOGIN_CODE_LIMIT", HOURLY, exc.retry_after)
    return LoginCodeError(429, "RATE_LIMITED", str(exc), exc.retry_after)


def validate_email(email: str) -> str:
    email = normalise(email)
    if not mailer.valid_email(email) or len(email) > 320:
        raise LoginCodeError(400, "VALIDATION_ERROR", BAD_EMAIL)
    return email


def validate_code(code: str) -> str:
    code = (code or "").strip()
    if not CODE.match(code):
        raise LoginCodeError(400, "VALIDATION_ERROR", BAD_CODE)
    return code


def _active_user(db: Session, email: str) -> User | None:
    """The account that may sign in with this address: active, and (unless it is the super admin) in a company that
    is switched on. Anything else gets no code and the same answer as an unknown address."""
    from app.security import company_switched_off

    user = db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
    if user is None or not user.is_active or company_switched_off(db, user):
        return None
    return user


# ---------------------------------------------------------------- send
def request_code(db: Session, email: str, ip: str | None) -> dict:
    """Send. The same answer for every address; raises LoginCodeError for refusals that apply to every address."""
    if not available():
        raise LoginCodeError(503, "LOGIN_CODE_UNAVAILABLE", UNAVAILABLE)
    email = validate_email(email)
    network = ip or "unknown"
    try:
        # Counted for this address as typed, before looking it up, so a refusal reveals nothing (§9.5, §9.7, §9.8).
        rate_limit.take([
            ("login_code_cooldown", email, 1),
            ("login_code_hourly", email, 1),
            ("login_code_route", f"{network}|{email}", 1),
            ("login_ip", network, 1),
        ])
    except rate_limit.RateLimited as exc:
        raise _from_rate_limit(exc) from None

    user = _active_user(db, email)
    if user is not None:
        code = mint()
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM login_codes WHERE expires_at < now()"))
            conn.execute(text(
                "INSERT INTO login_codes (email, code_hash, expires_at, attempts, created_at) "
                "VALUES (:e, :h, now() + make_interval(secs => :ttl), 0, now()) "
                "ON CONFLICT (email) DO UPDATE SET code_hash = EXCLUDED.code_hash, expires_at = EXCLUDED.expires_at, "
                "attempts = 0, created_at = now()"), {"e": email, "h": hash_code(code), "ttl": CODE_TTL_SECONDS})
        _send_code_email(user.email, code)
    return {"email": email, "resendIn": RESEND_COOLDOWN_SECONDS, "expiresIn": CODE_TTL_SECONDS}


# ---------------------------------------------------------------- verify
def verify_code(db: Session, email: str, code: str, ip: str | None) -> User:
    """Check and use the code. Returns the account to start a session for; raises LoginCodeError otherwise."""
    return verify(db, email, code, ip)[0]


def verify(db: Session, email: str, code: str, ip: str | None) -> tuple[User, int]:
    """:func:`verify_code`, also returning the id of the code that was used: the sign-in's own key, so the "signed in
    with a code" notice is one event in Email settings however often it is sent (featureos:mail-summary@1.0.0)."""
    if not get_settings().sign_in_code_enabled:
        raise LoginCodeError(503, "LOGIN_CODE_UNAVAILABLE", UNAVAILABLE)
    email = validate_email(email)
    code = validate_code(code)
    network = ip or "unknown"
    try:
        held = rate_limit.take([("login_code_route", f"{network}|{email}", 1), ("login_ip", network, 1)])
    except rate_limit.RateLimited as exc:
        raise _from_rate_limit(exc) from None

    outcome = "invalid"
    code_id = 0
    with engine.begin() as conn:
        row = conn.execute(text(
            "SELECT id, code_hash, attempts, expires_at <= now() AS expired FROM login_codes WHERE email = :e FOR UPDATE"),
            {"e": email}).first()
        if row is None:
            outcome = "invalid"
        elif row.expired:
            conn.execute(text("DELETE FROM login_codes WHERE id = :id"), {"id": row.id})
            outcome = "invalid"
        elif row.attempts >= MAX_ATTEMPTS:
            conn.execute(text("DELETE FROM login_codes WHERE id = :id"), {"id": row.id})
            outcome = "exhausted"
        elif not hmac.compare_digest(hash_code(code), row.code_hash):
            conn.execute(text("UPDATE login_codes SET attempts = attempts + 1 WHERE id = :id"), {"id": row.id})
            outcome = "invalid"
        else:
            conn.execute(text("DELETE FROM login_codes WHERE id = :id"), {"id": row.id})  # used: once only
            outcome, code_id = "ok", int(row.id)

    if outcome == "exhausted":
        raise LoginCodeError(429, "LOGIN_CODE_ATTEMPTS_EXHAUSTED", EXHAUSTED)
    if outcome != "ok":
        raise LoginCodeError(401, "INVALID_LOGIN_CODE", INVALID)
    # The code was right. The account may still not sign in: the password sign-in answers a switched-off account
    # with its generic refusal, and so does this (no session, nothing revealed).
    user = _active_user(db, email)
    if user is None:
        raise LoginCodeError(401, "INVALID_LOGIN_CODE", INVALID)
    rate_limit.release(held)  # a correct code does not count against the network
    return user, code_id


# ---------------------------------------------------------------- emails
def _send_code_email(to: str, code: str) -> None:
    if not mailer.is_configured():
        if development():
            log.warning("%s: sign-in code for %s is %s (no mail server is set up; this is never logged in production)",
                        DEV_TAG, to, code)
        else:
            log.error("A sign-in code could not be sent: no outgoing mail server is set up (Settings → Outgoing email)")
        return

    def failed(exc: Exception) -> None:
        if development():
            log.warning("%s: sending failed (%s); sign-in code for %s is %s", DEV_TAG, exc, to, code)
        else:
            log.error("A sign-in code email could not be sent: %s", exc)

    product = mailer.PRODUCT
    subject = f"{code} is your {product} sign-in code"
    text_body = (
        f"Enter this code on the {product} sign-in page to sign in without your password.\n\n"
        f"    {code}\n\n"
        "Nobody will ever ask you for this code: not by phone, not by chat, not by reply. "
        "The code expires in 10 minutes. If you did not ask to sign in, you can ignore this email.\n\n"
        f"Sent because somebody asked for a sign-in code for this address on the {product} sign-in page.\n"
    )
    spaced = " ".join(code)
    html = mailer.layout(
        "Your sign-in code",
        f"<p style=\"margin:0 0 20px\">Enter this code on the {product} sign-in page to sign in without your password.</p>"
        f"<p style=\"margin:0 0 20px;padding:16px 0;text-align:center;background:#f5f5f6;border-radius:12px;"
        f"font-family:'Google Sans Code',Consolas,monospace;font-size:32px;line-height:40px;font-weight:600;"
        f"letter-spacing:6px;color:#0b2a27\">{spaced}</p>"
        "<p style=\"margin:0;color:#56565e\"><b style=\"color:#0c0c0e\">Nobody will ever ask you for this code</b>: "
        "not by phone, not by chat, not by reply. The code expires in 10 minutes. "
        "If you did not ask to sign in, you can ignore this email.</p>",
        f"Sent because somebody asked for a sign-in code for this address on the {product} sign-in page.",
        preheader="Enter this code to sign in. It expires in 10 minutes.",
    )
    mailer.send_detached(to, subject, text_body, html, on_failure=failed, kind="auth.sign_in_code")  # important


def send_receipt(to: str, ip: str | None, *, user_id: int | None = None, code_id: int | None = None) -> None:
    """The "signed in with a code" notice. Not awaited; a slow mail server never fails a sign-in.

    An ordinary email (Email settings: "Sign-ins with an email code"): the person may get it now, in a summary or not
    at all. The event holds the time only; never the network address or the browser (spec §17)."""
    if not mailer.is_configured():
        return
    from app.services.email_gate import EventIn

    product = mailer.PRODUCT
    signed_in = datetime.now(timezone.utc)
    when = signed_in.strftime("%d %b %Y, %H:%M UTC")
    origin = ip or "Unknown network"
    subject = f"You signed in to {product} with an email code"
    text_body = (
        f"Somebody signed in to your {product} account with a code sent to this address, instead of the password.\n\n"
        f"When: {when}\nFrom: {origin}\n\n"
        "If this was you, there is nothing to do. If it was not, somebody can read this mailbox. Change your email "
        f"password first, then ask your {product} administrator to reset your {product} password.\n"
    )
    row = "padding:6px 0;border-top:1px solid #e6e6e8"
    html = mailer.layout(
        "You signed in with an email code",
        f"<p style=\"margin:0 0 16px\">Somebody signed in to your {product} account with a code sent to this address, "
        "instead of the password.</p>"
        "<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" style=\"margin:0 0 16px;font-size:14px\">"
        f"<tr><td style=\"{row};color:#56565e;width:72px\">When</td><td style=\"{row}\">{mailer.escape(when)}</td></tr>"
        f"<tr><td style=\"{row};color:#56565e\">From</td><td style=\"{row}\">{mailer.escape(origin)}</td></tr></table>"
        "<p style=\"margin:0;color:#56565e\"><b style=\"color:#0c0c0e\">If this was you, there is nothing to do.</b> "
        "If it was not, somebody can read this mailbox. Change your email password first, then ask your "
        f"{product} administrator to reset your {product} password.</p>",
        f"Sent because your {product} account was signed in to with an email code.",
        preheader=f"Signed in at {when}",
    )
    event = None
    if user_id is not None and code_id:
        event = EventIn(dedupe_key=f"auth.code_sign_in:{code_id}", occurred_at=signed_in, details={},
                        actor_user_id=user_id, subject_type="user", subject_id=str(user_id), unique_key=f"user:{user_id}")
    mailer.send_detached(to, subject, text_body, html, kind="auth.code_sign_in", user_id=user_id, event=event)
