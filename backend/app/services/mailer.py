# featureos:sign-in-code@1.0.0 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0
"""Outgoing email (SMTP) through a pool of servers, set up by the super admin in Settings → Outgoing email.

* The servers live in ``smtp_servers`` (migration 018). Passwords are encrypted (Fernet, like the AI key and the
  Gmail secrets) and never returned by the API. The server list itself is managed in app/services/mail_servers.py.
* Every email goes through :func:`deliver`: the active servers are tried once each, in sending order (priority,
  then age). The first that delivers ends it. A refused recipient stops at once, because every server would refuse it
  too (app/services/mail_failover.py decides). Health and the activity history are written on the side and never
  change the outcome of a send.
* A server is checked before it is saved: Candihub connects, starts TLS and signs in, so a typo never reaches a
  person waiting for a sign-in code. No email is sent by the check.
* :func:`send_detached` sends from a background thread so a slow or unreachable mail server never slows down or fails
  a request; failures are logged. Real product mail never stores its recipient anywhere.
* Plain SMTP without TLS is only accepted in development and only to a mail server on this computer; everywhere else
  the connection is encrypted and the server certificate is verified.
* The functions used before there was more than one server (load, status, save, remove, send_test, current) still
  work, on the Primary: the first active server in the sending order.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import smtplib
import socket
import ssl
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import session_scope
from app.models import SmtpEvent, SmtpServer
from app.services import crypto, rate_limit
from app.services import mail_failover as failover
from app.services.mail_failover import Signals

log = logging.getLogger("ats")

ROW = "smtp_settings"  # the single server saved before migration 018; copied into smtp_servers, no longer read
SECURITY = ("starttls", "ssl", "none")
DEFAULT_PORT = {"starttls": 587, "ssl": 465, "none": 25}
CONNECT_TIMEOUT = 10  # TCP connect and the server's greeting
COMMAND_TIMEOUT = 20  # silence in the middle of the conversation
DNS_TIMEOUT = 5  # host policy lookups
TIMEOUT_SECONDS = CONNECT_TIMEOUT
CACHE_SECONDS = 5.0
PRODUCT = "Candihub"
NO_SERVER = "No outgoing mail server is set up (Settings → Outgoing email)"
UNREADABLE = "Stored credential could not be read. The server's secret key changed: enter the password again"
NONE_NOT_LOCAL = ("No encryption is only allowed for a server on this machine (localhost). Anything else would send "
                  "the password in the clear")
PRIVATE_HOST = "This host resolves to a private or loopback address. Only mail servers on the internet can be used"

_EMAIL = re.compile(r"^[^@\s<>\"',;]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}$")
_HOST = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")


class MailError(ValueError):
    """The server or the settings cannot be used; the message is shown to the super admin."""


class SendFailure(MailError):
    """A server was tried and failed. Carries how the failure is classed (mail_failover) and the step it failed at."""

    def __init__(self, message: str, classification: failover.FailureClass = "TRANSIENT", step: failover.Step = "connect",
                 signals: Signals | None = None):
        super().__init__(message)
        self.classification: failover.FailureClass = classification
        self.step: failover.Step = step
        self.signals = signals or Signals()

    @property
    def failed_step(self) -> str:
        return failover.failed_step(self.signals, self.step)


class NoMailServer(MailError):
    code = "NO_MAIL_SERVER_CONFIGURED"


def development() -> bool:
    return get_settings().environment.lower() == "development"


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    security: str  # starttls | ssl | none
    username: str | None
    password: str | None = field(repr=False)
    from_email: str
    from_name: str
    id: int | None = None  # None for settings that are not saved (a test of the form)
    name: str = ""
    unreadable: bool = False  # the stored password could not be decrypted

    @property
    def label(self) -> str:
        return self.name or f"{self.host}:{self.port}"


# Tests replace the SMTP connection: a callable that receives the config and the message (None for a check only).
# It may return, or raise MailError, SendFailure or an smtplib / socket exception, as a real server would.
Transport = Callable[[SmtpConfig, EmailMessage | None], None]
_transport: Transport | None = None
# Tests also replace the DNS lookup of the host policy: host -> addresses (None = could not be resolved).
Resolver = Callable[[str], list[str] | None]
_resolver: Resolver | None = None


def set_transport(transport: Transport | None) -> None:
    global _transport
    _transport = transport


def set_resolver(resolver: Resolver | None) -> None:
    global _resolver
    _resolver = resolver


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
    if security == "none" and not development():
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
    if password is not None and len(password) > 512:
        raise MailError("The password is too long")
    if username and not password:
        raise MailError("Enter the password for this username")
    from_email = str(raw.get("from_email") or "").strip()
    if not valid_email(from_email) or len(from_email) > 320:
        raise MailError("Enter the address emails are sent from, for example no-reply@yourcompany.com")
    from_name = re.sub(r"[\r\n\t]+", " ", str(raw.get("from_name") or PRODUCT)).strip()[:120] or PRODUCT
    return SmtpConfig(host, port, security, username, password if username else None, from_email.lower(), from_name)


# ---------------------------------------------------------------- host policy
_dns = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mail-dns")


def _resolve(host: str) -> list[str] | None:
    if _resolver is not None:
        return _resolver(host)
    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    try:
        infos = _dns.submit(socket.getaddrinfo, host, None, 0, socket.SOCK_STREAM).result(timeout=DNS_TIMEOUT)
    except Exception:  # noqa: BLE001 - not found or too slow: the connection check then says so
        return None
    return sorted({str(i[4][0]) for i in infos})


def host_problem(host: str, security: str) -> str | None:
    """Why this host may not be used, or None. Outside development a mail server must be on the internet (the settings
    screen must not be a way to reach internal addresses); no encryption is only for a server on this computer."""
    addrs = _resolve(host)
    ips = []
    for a in addrs or []:
        try:
            ips.append(ipaddress.ip_address(a.split("%", 1)[0]))
        except ValueError:
            continue
    if security == "none" and (not ips or not all(ip.is_loopback for ip in ips)):
        return NONE_NOT_LOCAL
    if ips and not development() and any(not ip.is_global for ip in ips):
        return PRIVATE_HOST
    return None


# ---------------------------------------------------------------- the connection
def _redacted(cfg: SmtpConfig, message: str) -> str:
    return failover.redact(message, [cfg.password, cfg.username])


def _close(server: smtplib.SMTP, quit_first: bool) -> None:
    """End the conversation; an error from a connection that is already settled is logged, never raised."""
    try:
        if quit_first:
            server.quit()
        else:
            server.close()
    except Exception as exc:  # noqa: BLE001
        log.debug("closing the SMTP connection: %s", exc.__class__.__name__)
        try:
            server.close()
        except Exception:  # noqa: BLE001
            pass


def _connect_and_send(cfg: SmtpConfig, msg: EmailMessage | None) -> None:
    """Connect, secure, sign in and (when given) send through one server. Raises SendFailure with a plain reason
    (redacted: no password or username), the class of the failure and the step it failed at."""
    step: failover.Step = "connect"
    try:
        if cfg.unreadable:
            raise SendFailure(UNREADABLE, "SERVER_FATAL", "sign_in", Signals(error_code="ECREDENTIAL"))
        if _transport is not None:
            _transport(cfg, msg)
            return
        context = ssl.create_default_context()
        if cfg.security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=CONNECT_TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(cfg.host, cfg.port, timeout=CONNECT_TIMEOUT)
        ok = False
        try:
            if server.sock is not None:
                server.sock.settimeout(COMMAND_TIMEOUT)
            server.ehlo()
            if cfg.security == "starttls":
                step = "encryption"
                if not server.has_extn("starttls"):
                    raise SendFailure("This server does not offer STARTTLS. Try SSL/TLS on port 465", "SERVER_FATAL",
                                      "encryption", Signals(error_code="ETLS"))
                server.starttls(context=context)
                server.ehlo()
            if cfg.username:
                step = "sign_in"
                server.login(cfg.username, cfg.password or "")
            if msg is not None:
                step = "send"
                server.send_message(msg)
            ok = True
        finally:
            _close(server, quit_first=ok)
    except SendFailure as exc:
        raise SendFailure(_redacted(cfg, str(exc)), exc.classification, exc.step, exc.signals) from None
    except MailError as exc:  # a test transport's plain error: moves on, like any unknown failure
        raise SendFailure(_redacted(cfg, str(exc)), "TRANSIENT", step) from None
    except Exception as exc:  # noqa: BLE001 - every failure of a server becomes a classed SendFailure
        signals = failover.signals_of(exc, step)
        raise SendFailure(_redacted(cfg, failover.reason_of(exc, cfg.host, cfg.port)), failover.classify(signals),
                          step, signals) from None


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
def ordered(db: Session, active_only: bool = True) -> list[SmtpServer]:
    """Servers in sending order: priority, then the oldest first (the same order the pool uses)."""
    q = select(SmtpServer)
    if active_only:
        q = q.where(SmtpServer.enabled.is_(True))
    return list(db.scalars(q.order_by(SmtpServer.enabled.desc(), SmtpServer.priority, SmtpServer.created_at, SmtpServer.id)))


def config_of(row: SmtpServer) -> SmtpConfig:
    password, unreadable = None, False
    if row.password_enc:
        try:
            password = crypto.decrypt(row.password_enc)
        except crypto.DecryptionError:
            unreadable = True
    return SmtpConfig(row.host, row.port, row.security, row.username, password, row.from_email, row.from_name or PRODUCT,
                      id=row.id, name=row.name, unreadable=unreadable)


def _primary(db: Session) -> SmtpServer | None:
    rows = ordered(db)
    return rows[0] if rows else None


def detect_provider(host: str) -> str:
    h = (host or "").lower()
    known = {"smtp.gmail.com": "GMAIL", "smtp-mail.outlook.com": "OUTLOOK", "smtp.office365.com": "OUTLOOK",
             "smtp.zoho.com": "ZOHO", "smtp.zoho.eu": "ZOHO", "smtp.zoho.in": "ZOHO", "smtp.zoho.com.au": "ZOHO",
             "smtp-relay.brevo.com": "BREVO", "smtp.sendgrid.net": "SENDGRID", "smtp.mailgun.org": "MAILGUN",
             "smtp.eu.mailgun.org": "MAILGUN", "mail.smtp2go.com": "SMTP2GO", "sandbox.smtp.mailtrap.io": "MAILTRAP"}
    if h in known:
        return known[h]
    return "SES" if re.fullmatch(r"email-smtp\.[a-z0-9-]+\.amazonaws\.com", h) else "CUSTOM"


def load(db: Session) -> SmtpConfig | None:
    """The Primary (first active server), or None when there is none or its password cannot be read."""
    row = _primary(db)
    if row is None:
        return None
    cfg = config_of(row)
    return None if cfg.unreadable else cfg


def status(db: Session) -> dict[str, Any]:
    """The Primary as the single-server settings screen showed it: never the password."""
    row = _primary(db)
    cfg = config_of(row) if row else None
    return {
        "configured": cfg is not None and not cfg.unreadable,
        "host": row.host if row else None,
        "port": row.port if row else None,
        "security": row.security if row else "starttls",
        "username": row.username if row else None,
        "has_password": bool(row and row.password_enc),
        "from_email": row.from_email if row else None,
        "from_name": (row.from_name if row else None) or PRODUCT,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
        "checked_at": row.last_success_at.isoformat() if row and row.last_success_at else None,
        "development": development(),
        "problem": ("The saved mail password can no longer be decrypted because the server's secret key changed. "
                    "Enter the password again.") if cfg is not None and cfg.unreadable else None,
    }


def _count_check(user_id: int | None) -> None:
    """Only requests that reach the mail server count against the super admin's limit. Raises RateLimited."""
    if user_id is not None:
        rate_limit.take([("mail_check", str(user_id), 1)])


def save(db: Session, raw: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    """Check the server (connect, secure, sign in) and store it as the Primary (the first server when there is none).
    An empty password keeps the saved one."""
    row = _primary(db)
    current = config_of(row) if row else None
    same_account = current is not None and not current.unreadable and \
        current.username == (str(raw.get("username") or "").strip() or None)
    cfg = _clean(raw, current.password if same_account and current else None)
    problem = host_problem(cfg.host, cfg.security)
    if problem:
        raise MailError(problem)
    _count_check(user_id)
    _connect_and_send(cfg, None)
    now = datetime.now(timezone.utc)
    if row is None:
        top = db.execute(text("SELECT COALESCE(max(priority), 0) FROM smtp_servers WHERE enabled")).scalar_one()
        row = SmtpServer(name="Main server", priority=min(int(top) + 10, 100000) if top else 10, enabled=True)
        db.add(row)
    if row.host != cfg.host:
        row.provider = detect_provider(cfg.host)
    elif not row.provider:
        row.provider = "CUSTOM"
    row.host, row.port, row.security = cfg.host, cfg.port, cfg.security
    row.username = cfg.username
    row.password_enc = crypto.encrypt(cfg.password) if cfg.password else None
    row.from_email, row.from_name = cfg.from_email, cfg.from_name
    row.last_success_at, row.consecutive_failures = now, 0
    row.updated_at = now
    db.flush()
    invalidate()
    return status(db)


def remove(db: Session, user_id: int | None) -> dict[str, Any]:
    """Delete the Primary. The next server in the order, if any, becomes the Primary."""
    row = _primary(db)
    if row is not None:
        db.delete(row)
        db.flush()
    invalidate()
    return status(db)


def build_test_message(cfg: SmtpConfig, to: str, subject: str | None = None, note: str | None = None) -> EmailMessage:
    subject = (subject or "").strip() or f"{PRODUCT} test email"
    note = (note or "").strip()
    lines = f"\n\n{note}" if note else ""
    text = (f"This is a test email from {PRODUCT}, sent through {cfg.label}.{lines}\n\n"
            f"Outgoing email works: email can be sent from {cfg.from_email}.\n")
    extra = "".join(f'<p style="margin:0 0 12px">{escape(p)}</p>' for p in note.split("\n") if p.strip())
    html = layout("Outgoing email works",
                  f"<p style=\"margin:0 0 12px\">This is a test email from {PRODUCT}, sent through "
                  f"<b>{escape(cfg.label)}</b>.</p>{extra}"
                  f"<p style=\"margin:0\">Email can now be sent from <b>{escape(cfg.from_email)}</b>.</p>",
                  "Sent because the super admin asked for a test email in Settings → Outgoing email.")
    return build_message(cfg, to, re.sub(r"[\r\n]+", " ", subject)[:200], text, html)


def send_test(db: Session, to: str, user_id: int | None) -> None:
    """The single-server test: one email through the Primary."""
    row = _primary(db)
    if row is None:
        raise MailError("No mail server is saved")
    cfg = config_of(row)
    _count_check(user_id)
    attempt(cfg, build_test_message(cfg, to))


# ---------------------------------------------------------------- health and history
def record_health(server_id: int | None, failure: SendFailure | None) -> None:
    """What the last real send, check or test of a server did. Best effort: never raises. A refused message says
    nothing about the server, so it is not recorded against it."""
    if server_id is None or (failure is not None and failure.classification == "MESSAGE_FATAL"):
        return
    try:
        with session_scope() as db:
            if failure is None:
                db.execute(text("UPDATE smtp_servers SET last_success_at = now(), consecutive_failures = 0 WHERE id = :id"),
                           {"id": server_id})
            else:
                db.execute(text("UPDATE smtp_servers SET last_failure_at = now(), last_error = :e, "
                                "consecutive_failures = consecutive_failures + 1 WHERE id = :id"),
                           {"id": server_id, "e": failover.redact(str(failure), [])})
    except Exception:  # noqa: BLE001 - the email was delivered or not regardless
        log.exception("could not record the health of mail server %s", server_id)


def add_event(db: Session, type_: str, server_id: int | None, server_name: str, detail: str, *, ok: bool | None = None,
              classification: str | None = None, position: int | None = None, recipient: str | None = None,
              actor_id: int | None = None) -> None:
    db.add(SmtpEvent(type=type_, server_id=server_id, server_name=(server_name or "—")[:200], ok=ok,
                     classification=classification, position=position, detail=failover.redact(detail, []),
                     recipient=recipient, actor_id=actor_id))


def _record_events(events: list[dict[str, Any]]) -> None:
    if not events:
        return
    try:
        with session_scope() as db:
            for e in events:
                add_event(db, **e)
    except Exception:  # noqa: BLE001 - never changes the outcome of a send
        log.exception("could not record the outgoing mail history")


def attempt(cfg: SmtpConfig, msg: EmailMessage | None) -> None:
    """One server, once, writing its health (a check or a test). Raises SendFailure."""
    try:
        _connect_and_send(cfg, msg)
    except SendFailure as exc:
        record_health(cfg.id, exc)
        raise
    record_health(cfg.id, None)


# ---------------------------------------------------------------- the pool
_cache: tuple[float, list[SmtpConfig]] | None = None
_lock = threading.Lock()


def servers() -> list[SmtpConfig]:
    """The active servers in sending order, read from the database at most every few seconds."""
    global _cache
    with _lock:
        if _cache is not None and time.monotonic() - _cache[0] < CACHE_SECONDS:
            return list(_cache[1])
    with session_scope() as db:
        pool = [config_of(r) for r in ordered(db)]
    with _lock:
        _cache = (time.monotonic(), pool)
    return list(pool)


def current() -> SmtpConfig | None:
    """The first server in the sending order whose password can be read."""
    return next((s for s in servers() if not s.unreadable), None)


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def is_configured() -> bool:
    return current() is not None


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _full_stop(reason: object) -> str:
    """A reason followed by another sentence needs its own full stop (reasons are kept without one)."""
    text = str(reason).rstrip()
    return text if not text or text.endswith((".", "!", "?", "…")) else text + "."


def deliver(to: str, subject: str, text_body: str, html: str) -> SmtpConfig:
    """Send one email through the pool and return the server that delivered it. Raises NoMailServer, or SendFailure
    with the reason (a single server's own reason, as before there was a pool)."""
    pool = servers()
    if not pool:
        raise NoMailServer(NO_SERVER)
    failures: list[SendFailure | None] = []

    def outcome(cfg: SmtpConfig) -> failover.FailureClass | None:
        try:
            _connect_and_send(cfg, build_message(cfg, to, subject, text_body, html))
        except SendFailure as exc:
            failures.append(exc)
            return exc.classification
        failures.append(None)
        return None

    plan = failover.plan_delivery(pool, outcome)
    for a, f in zip(plan.attempts, failures):
        record_health(a.server.id, f)
    events: list[dict[str, Any]] = []
    for i, (a, f) in enumerate(zip(plan.attempts, failures)):
        if f is not None and a.next == "NEXT" and i + 1 < len(pool):
            nxt = pool[i + 1]
            events.append({"type_": "FAILOVER", "server_id": a.server.id, "server_name": a.server.label, "ok": False,
                           "classification": f.classification, "position": a.position,
                           "detail": f"{_full_stop(f)} Moved on to {nxt.label}."})
    if plan.result == "DELIVERED":
        last = plan.attempts[-1]
        if last.position > 1:
            n = last.position - 1
            events.append({"type_": "DELIVERED", "server_id": last.server.id, "server_name": last.server.label, "ok": True,
                           "position": last.position,
                           "detail": f"Delivered by {last.server.label} after {n} failed attempt{'s' if n != 1 else ''}."})
        _record_events(events)
        return plan.delivered_by  # type: ignore[return-value]
    last_failure = failures[-1]
    if last_failure is None:  # cannot happen: a plan that did not deliver ends on a failure
        raise SendFailure("Sending failed")
    last = plan.attempts[-1]
    if plan.result == "REJECTED":
        detail = f"{_full_stop(last_failure)} No other server was tried, because each would refuse it too."
    else:
        detail = (f"All {len(pool)} active servers were tried once, in order. The last answered: {last_failure}"
                  if len(pool) > 1 else str(last_failure))
    events.append({"type_": "DELIVERY_FAILED", "server_id": last.server.id, "server_name": last.server.label, "ok": False,
                   "classification": last_failure.classification, "position": last.position, "detail": detail})
    _record_events(events)
    if plan.result == "REJECTED" or len(pool) == 1:
        raise last_failure
    raise SendFailure(f"None of the {len(pool)} mail servers could send it. The {_ordinal(len(pool))}, "
                      f"{last.server.label}, answered: {last_failure}", last_failure.classification, last_failure.step,
                      last_failure.signals)


_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mail")


def send_now(to: str, subject: str, text: str, html: str) -> None:
    """Send at once from the calling (background) thread; raises MailError with a plain reason. Used where the
    outcome is recorded, such as page performance alerts (featureos:page-performance@1.2.0)."""
    deliver(to, subject, text, html)


def send_detached(to: str, subject: str, text: str, html: str, on_failure: Callable[[Exception], None] | None = None) -> None:
    """Send in the background. Never raises; a failure is logged (and handed to ``on_failure``)."""

    def run() -> None:
        try:
            deliver(to, subject, text, html)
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
