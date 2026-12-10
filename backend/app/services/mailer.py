# featureos:sign-in-code@1.0.0 featureos:page-performance@1.2.0
"""Outgoing email (SMTP), set up by the super admin in Settings → Outgoing email.

* Stored in ``app_settings`` under ``smtp_settings``; the password is encrypted (Fernet, like the AI key and the
  Gmail secrets) and never returned by the API.
* A server is checked before it is saved: Candihub connects, starts TLS and signs in, so a typo never reaches a
  person waiting for a sign-in code. No email is sent by the check; "Send test email" sends one on purpose.
* Only two kinds of email go out: sign-in codes and the "signed in with a code" notice (app/services/login_code.py).
* :func:`send_detached` sends from a background thread so a slow or unreachable mail server never slows down or fails
  a request; failures are logged.
* Plain SMTP without TLS is only accepted in development (for a local test server); everywhere else the
  connection is encrypted and the server certificate is verified.
"""

from __future__ import annotations

import logging
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import AppSetting
from app.services import crypto, rate_limit

log = logging.getLogger("ats")

ROW = "smtp_settings"
SECURITY = ("starttls", "ssl", "none")
DEFAULT_PORT = {"starttls": 587, "ssl": 465, "none": 25}
TIMEOUT_SECONDS = 15
CACHE_SECONDS = 5.0
PRODUCT = "Candihub"

_EMAIL = re.compile(r"^[^@\s<>\"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
_HOST = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


class MailError(ValueError):
    """The server or the settings cannot be used; the message is shown to the super admin."""


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security: str  # starttls | ssl | none
    username: str | None
    password: str | None
    from_email: str
    from_name: str


# Tests replace the SMTP connection: a callable that receives the config and the message (None for a check only).
Transport = Callable[[SmtpConfig, EmailMessage | None], None]
_transport: Transport | None = None


def set_transport(transport: Transport | None) -> None:
    global _transport
    _transport = transport


# ---------------------------------------------------------------- validation
def valid_email(value: str) -> bool:
    return bool(_EMAIL.match(value or ""))


def _clean(raw: dict[str, Any], keep_password: str | None) -> SmtpConfig:
    host = str(raw.get("host") or "").strip().lower()
    if not _HOST.match(host):
        raise MailError("Enter the mail server's host name, for example smtp.gmail.com")
    security = str(raw.get("security") or "starttls")
    if security not in SECURITY:
        raise MailError("Choose how to secure the connection")
    if security == "none" and get_settings().environment.lower() != "development":
        raise MailError("An unencrypted connection is only allowed in development. Choose STARTTLS or SSL/TLS")
    try:
        port = int(raw.get("port") or DEFAULT_PORT[security])
    except (TypeError, ValueError):
        raise MailError("The port must be a number") from None
    if not 1 <= port <= 65535:
        raise MailError("The port must be between 1 and 65535")
    username = str(raw.get("username") or "").strip() or None
    if username and len(username) > 320:
        raise MailError("The username is too long")
    password = raw.get("password")
    password = str(password) if password not in (None, "") else keep_password
    if password is not None and len(password) > 500:
        raise MailError("The password is too long")
    if username and not password:
        raise MailError("Enter the password for this username")
    from_email = str(raw.get("from_email") or "").strip()
    if not valid_email(from_email):
        raise MailError("Enter the address emails are sent from, for example no-reply@yourcompany.com")
    from_name = re.sub(r"[\r\n\t]+", " ", str(raw.get("from_name") or PRODUCT)).strip()[:100] or PRODUCT
    return SmtpConfig(host, port, security, username, password if username else None, from_email.lower(), from_name)


# ---------------------------------------------------------------- the connection
def _connect_and_send(cfg: SmtpConfig, msg: EmailMessage | None) -> None:
    """Connect, secure, sign in and (when given) send. Raises MailError with a plain reason."""
    if _transport is not None:
        _transport(cfg, msg)
        return
    context = ssl.create_default_context()
    try:
        if cfg.security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=TIMEOUT_SECONDS, context=context)
        else:
            server = smtplib.SMTP(cfg.host, cfg.port, timeout=TIMEOUT_SECONDS)
        with server:
            server.ehlo()
            if cfg.security == "starttls":
                if not server.has_extn("starttls"):
                    raise MailError("This server does not offer STARTTLS. Try SSL/TLS on port 465")
                server.starttls(context=context)
                server.ehlo()
            if cfg.username:
                server.login(cfg.username, cfg.password or "")
            if msg is not None:
                server.send_message(msg)
    except MailError:
        raise
    except smtplib.SMTPAuthenticationError:
        raise MailError("The mail server rejected the username or password") from None
    except smtplib.SMTPRecipientsRefused:
        raise MailError("The mail server refused the recipient address") from None
    except smtplib.SMTPSenderRefused:
        raise MailError("The mail server refused the sender address. Use an address this account may send from") from None
    except ssl.SSLError as exc:
        raise MailError(f"A secure connection could not be made ({exc.reason or 'TLS error'}). Check the port and security") from None
    except (TimeoutError, OSError) as exc:
        raise MailError(f"Could not reach {cfg.host}:{cfg.port} ({exc.__class__.__name__}). Check the host and port") from None
    except smtplib.SMTPException as exc:
        raise MailError(f"The mail server answered with an error ({exc.__class__.__name__})") from None


def build_message(cfg: SmtpConfig, to: str, subject: str, text: str, html: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((cfg.from_name, cfg.from_email))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=cfg.from_email.split("@", 1)[1])
    msg["Auto-Submitted"] = "auto-generated"  # transactional: no out-of-office replies
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


# ---------------------------------------------------------------- storage
def _row(db: Session) -> dict[str, Any]:
    row = db.get(AppSetting, ROW)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def _write(db: Session, value: dict[str, Any], user_id: int | None) -> None:
    stmt = insert(AppSetting).values(key=ROW, value=value, updated_by=user_id)
    db.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_by": user_id}))
    invalidate()


def load(db: Session) -> SmtpConfig | None:
    v = _row(db)
    if not v.get("host"):
        return None
    password = None
    if v.get("password_enc"):
        try:
            password = crypto.decrypt(v["password_enc"])
        except crypto.DecryptionError:
            return None  # the server key changed: status() reports it, the super admin enters the password again
    return SmtpConfig(v["host"], int(v["port"]), v["security"], v.get("username"), password, v["from_email"],
                      v.get("from_name") or PRODUCT)


def status(db: Session) -> dict[str, Any]:
    """What the super admin sees: never the password."""
    v = _row(db)
    cfg = load(db)
    unreadable = bool(v.get("host")) and cfg is None
    return {
        "configured": cfg is not None,
        "host": v.get("host"),
        "port": v.get("port"),
        "security": v.get("security") or "starttls",
        "username": v.get("username"),
        "has_password": bool(v.get("password_enc")),
        "from_email": v.get("from_email"),
        "from_name": v.get("from_name") or PRODUCT,
        "updated_at": v.get("updated_at"),
        "checked_at": v.get("checked_at"),
        "development": get_settings().environment.lower() == "development",
        "problem": ("The saved mail password can no longer be decrypted because the server's secret key changed. "
                    "Enter the password again.") if unreadable else None,
    }


def _count_check(user_id: int | None) -> None:
    """Only requests that reach the mail server count against the super admin's limit. Raises RateLimited."""
    if user_id is not None:
        rate_limit.take([("mail_check", str(user_id), 1)])


def save(db: Session, raw: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    """Check the server (connect, secure, sign in) and store it. An empty password keeps the saved one."""
    current = load(db)
    same_account = current is not None and current.username == (str(raw.get("username") or "").strip() or None)
    cfg = _clean(raw, current.password if same_account else None)
    _count_check(user_id)
    _connect_and_send(cfg, None)
    now = datetime.now(timezone.utc).isoformat()
    _write(db, {"host": cfg.host, "port": cfg.port, "security": cfg.security, "username": cfg.username,
                "password_enc": crypto.encrypt(cfg.password) if cfg.password else None,
                "from_email": cfg.from_email, "from_name": cfg.from_name, "updated_at": now, "checked_at": now}, user_id)
    return status(db)


def remove(db: Session, user_id: int | None) -> dict[str, Any]:
    _write(db, {"updated_at": datetime.now(timezone.utc).isoformat()}, user_id)
    return status(db)


def send_test(db: Session, to: str, user_id: int | None) -> None:
    cfg = load(db)
    if cfg is None:
        raise MailError("No mail server is saved")
    _count_check(user_id)
    text = (f"This is a test email from {PRODUCT}.\n\nOutgoing email works: sign-in codes can be sent from "
            f"{cfg.from_email}.\n")
    html = layout("Outgoing email works",
                  f"<p style=\"margin:0 0 12px\">This is a test email from {PRODUCT}.</p>"
                  f"<p style=\"margin:0\">Sign-in codes can now be sent from <b>{escape(cfg.from_email)}</b>.</p>",
                  "Sent because the super admin asked for a test email in Settings → Outgoing email.")
    _connect_and_send(cfg, build_message(cfg, to, f"{PRODUCT} test email", text, html))
    _write(db, {**_row(db), "checked_at": datetime.now(timezone.utc).isoformat()}, None)


# ---------------------------------------------------------------- used when sending
_cache: tuple[float, SmtpConfig | None] | None = None
_lock = threading.Lock()


def current() -> SmtpConfig | None:
    """The server in use, read from the database at most every few seconds."""
    global _cache
    with _lock:
        if _cache is not None and time.monotonic() - _cache[0] < CACHE_SECONDS:
            return _cache[1]
    with session_scope() as db:
        cfg = load(db)
    with _lock:
        _cache = (time.monotonic(), cfg)
    return cfg


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def is_configured() -> bool:
    return current() is not None


_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mail")


def send_now(to: str, subject: str, text: str, html: str) -> None:
    """Send at once from the calling (background) thread; raises MailError with a plain reason. Used where the
    outcome is recorded, such as page performance alerts (featureos:page-performance@1.2.0)."""
    cfg = current()
    if cfg is None:
        raise MailError("No outgoing mail server is set up (Settings → Outgoing email)")
    _connect_and_send(cfg, build_message(cfg, to, subject, text, html))


def send_detached(to: str, subject: str, text: str, html: str, on_failure: Callable[[Exception], None] | None = None) -> None:
    """Send in the background. Never raises; a failure is logged (and handed to ``on_failure``)."""

    def run() -> None:
        try:
            cfg = current()
            if cfg is None:
                raise MailError("No outgoing mail server is set up (Settings → Outgoing email)")
            _connect_and_send(cfg, build_message(cfg, to, subject, text, html))
        except Exception as exc:  # noqa: BLE001 - a background send must never take a request down
            if on_failure is not None:
                on_failure(exc)
            else:
                log.error("Email %r could not be sent: %s", subject.split(" ", 1)[-1], exc)

    _pool.submit(run)


# ---------------------------------------------------------------- the email layout
def escape(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def layout(heading: str, body_html: str, reason: str, preheader: str = "") -> str:
    """Candihub's email frame: one white card on a light grey page, the wordmark, ink-teal accents.

    Email clients ignore stylesheets and CSS variables, so the colours here are written out; they are Candihub's
    light-theme values (index.css: --foreground, --muted-foreground, --primary, --border).
    """
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{escape(heading)}</title></head>
<body style="margin:0;padding:0;background:#f1f1f2;font-family:'Google Sans','Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0c0c0e">
<span style="display:none;max-height:0;overflow:hidden;opacity:0">{escape(preheader)}</span>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f1f2;padding:32px 16px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px">
<tr><td style="padding:0 4px 16px;font-size:18px;font-weight:600;color:#0b2a27">Candi<span style="color:#0d8a7e">hub</span></td></tr>
<tr><td style="background:#ffffff;border-radius:16px;padding:28px;border:1px solid #e6e6e8;font-size:15px;line-height:22px">
<h1 style="margin:0 0 16px;font-size:20px;line-height:28px;font-weight:600">{escape(heading)}</h1>
{body_html}
</td></tr>
<tr><td style="padding:16px 4px 0;font-size:12px;line-height:18px;color:#56565e">{escape(reason)}</td></tr>
</table>
</td></tr></table>
</body></html>"""
