# featureos:multi-smtp@1.0.0
"""The outgoing mail servers, as the super admin manages them in Settings → Outgoing email.

Sending itself is in app/services/mailer.py (the pool) and the failover rules in app/services/mail_failover.py.
This module holds what the settings screen needs: the provider presets, validation, the server list and its order,
checks and test emails, the failover simulator, the activity history and the two scheduled jobs.

* Saving checks first: a server is connected to and signed in to before it is stored (no email is sent).
* A stored password is never returned, and only ever sent to the host it was saved for: changing the host of a
  server, or testing settings from the form, needs the password typed again.
* Every change writes an audit entry and a SETTINGS event in the same transaction.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import tenancy
from app.config import get_settings
from app.db import session_scope
from app.models import SmtpEvent, SmtpServer
from app.services import crypto, mailer, rate_limit
from app.services import mail_failover as failover
from app.services.audit import audit

log = logging.getLogger("ats")

# ---------------------------------------------------------------- provider presets (served to the screen, never
# read by the send path: changing a preset can never rewrite a saved server)
_SES_REGIONS = ["us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-central-1", "ap-south-1", "ap-southeast-1",
                "ap-southeast-2"]
PRESETS: list[dict[str, Any]] = [
    {"id": "GMAIL", "label": "Gmail / Google Workspace", "host": "smtp.gmail.com", "port": 587, "encryption": "STARTTLS",
     "usernameHint": "The full address, e.g. you@yourdomain.com",
     "notice": "Use an App Password, never the account password. Google refuses plain account passwords on SMTP, and "
               "an App Password can be revoked on its own.",
     "tile": {"color": "#c5372c", "initials": "G"}},
    {"id": "OUTLOOK", "label": "Outlook / Microsoft 365", "host": "smtp-mail.outlook.com", "port": 587,
     "encryption": "STARTTLS", "usernameHint": "The full address, e.g. you@yourdomain.com",
     "notice": "Microsoft is switching basic SMTP authentication off tenant by tenant. If sending fails with an "
               "authentication error on credentials you know are correct, SMTP AUTH is disabled for the mailbox and "
               "has to be enabled in Exchange admin.",
     "hosts": ["smtp.office365.com"],
     "tile": {"color": "#0b5cad", "initials": "O"}},
    {"id": "ZOHO", "label": "Zoho Mail", "host": "smtp.zoho.com", "port": 587, "encryption": "STARTTLS",
     "usernameHint": "The full address, e.g. you@yourdomain.com",
     "notice": "Zoho hosts regional endpoints. An account created in the EU, India or Australia needs smtp.zoho.eu, "
               "smtp.zoho.in or smtp.zoho.com.au rather than the .com host filled in here.",
     "regions": [{"value": "com", "label": "United States / global", "host": "smtp.zoho.com"},
                 {"value": "eu", "label": "Europe", "host": "smtp.zoho.eu"},
                 {"value": "in", "label": "India", "host": "smtp.zoho.in"},
                 {"value": "au", "label": "Australia", "host": "smtp.zoho.com.au"}],
     "tile": {"color": "#c8202f", "initials": "Z"}},
    {"id": "BREVO", "label": "Brevo", "host": "smtp-relay.brevo.com", "port": 587, "encryption": "STARTTLS",
     "usernameHint": "Your Brevo SMTP login, which is not your Brevo account email", "notice": None,
     "tile": {"color": "#0b7a62", "initials": "B"}},
    {"id": "SENDGRID", "label": "SendGrid", "host": "smtp.sendgrid.net", "port": 587, "encryption": "STARTTLS",
     "usernameHint": 'The literal string "apikey"',
     "notice": "The username is the word apikey. The password is the API key itself.",
     "tile": {"color": "#1a82c4", "initials": "SG"}},
    {"id": "MAILGUN", "label": "Mailgun", "host": "smtp.mailgun.org", "port": 587, "encryption": "STARTTLS",
     "usernameHint": "The domain's postmaster address, e.g. postmaster@mg.yourdomain.com",
     "notice": "Use the SMTP credentials from the domain's own settings, not your Mailgun account login. An EU-region "
               "domain needs smtp.eu.mailgun.org instead of the host filled in here.",
     "regions": [{"value": "us", "label": "United States", "host": "smtp.mailgun.org"},
                 {"value": "eu", "label": "Europe", "host": "smtp.eu.mailgun.org"}],
     "tile": {"color": "#c0263f", "initials": "MG"}},
    {"id": "SES", "label": "Amazon SES", "host": "email-smtp.us-east-1.amazonaws.com", "port": 587,
     "encryption": "STARTTLS", "usernameHint": "An SES SMTP username — it is NOT your AWS access key id",
     "notice": "SMTP credentials are generated separately in the SES console and are not your AWS access keys. Change "
               "the region in the host to match the region the identity is verified in, and remember a new account is "
               "sandboxed until you request production access.",
     "regions": [{"value": r, "label": r, "host": f"email-smtp.{r}.amazonaws.com"} for r in _SES_REGIONS],
     "hostPattern": r"^email-smtp\.[a-z0-9-]+\.amazonaws\.com$",
     "tile": {"color": "#b8620b", "initials": "SES"}},
    {"id": "SMTP2GO", "label": "SMTP2GO", "host": "mail.smtp2go.com", "port": 587, "encryption": "STARTTLS",
     "usernameHint": "The SMTP username from the SMTP Users page", "notice": None,
     "tile": {"color": "#3f5bd0", "initials": "S2"}},
    {"id": "MAILTRAP", "label": "Mailtrap (testing)", "host": "sandbox.smtp.mailtrap.io", "port": 2525,
     "encryption": "STARTTLS", "usernameHint": "The inbox's own credentials, from the Mailtrap console",
     "notice": "Delivers to nobody. Everything sent through this server lands in the Mailtrap inbox, which is what "
               "makes it safe for staging.",
     "tile": {"color": "#1f9d55", "initials": "MT"}},
    {"id": "CUSTOM", "label": "Custom / other SMTP", "host": None, "port": None, "encryption": None,
     "usernameHint": "Whatever the server expects", "notice": None,
     "tile": {"color": "#5b6470", "initials": "—"}},
]
PROVIDERS = {p["id"]: p for p in PRESETS}
ENCRYPTION = {"STARTTLS": "starttls", "SSL_TLS": "ssl", "NONE": "none"}
ENCRYPTION_OF = {v: k for k, v in ENCRYPTION.items()}
EVENT_TYPES = ("CONNECTION_CHECK", "TEST_EMAIL", "FAILOVER", "DELIVERED", "DELIVERY_FAILED", "SIMULATION", "SETTINGS")
FILTERS: dict[str, Any] = {
    "all": None,
    "tests_ok": (("CONNECTION_CHECK", "TEST_EMAIL"), True),
    "tests_failed": (("CONNECTION_CHECK", "TEST_EMAIL"), False),
    "failover": (("FAILOVER", "DELIVERED", "DELIVERY_FAILED"), None),
    "simulations": (("SIMULATION",), None),
}
MAX_PRIORITY = 10000
KEEP_EVENTS_DAYS = 90
HEALTH_EVERY = timedelta(minutes=15)
HEALTH_IDLE = timedelta(minutes=15)
HEALTH_MAX = 20
CLEANUP_AT = dtime(3, 15)
CLEANUP_BATCH = 1000
LOCK = (724005, 1)  # pg_try_advisory_xact_lock; 724001 migrations, 724002 rate limits, 724003 search, 724004 perf
HEALTH_KEY = "smtp_health_last"
CLEANUP_KEY = "smtp_cleanup_day"


class ServerError(Exception):
    """A request the settings screen made that cannot be done; becomes {detail, code, fields?, ...} with ``status``."""

    def __init__(self, status: int, code: str, message: str, fields: dict[str, str] | None = None, **extra: Any):
        super().__init__(message)
        self.status, self.code, self.message, self.fields, self.extra = status, code, message, fields or {}, extra

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"detail": self.message, "code": self.code}
        if self.fields:
            out["fields"] = self.fields
        return {**out, **self.extra}


def _invalid(fields: dict[str, str]) -> ServerError:
    n = len(fields)
    return ServerError(400, "VALIDATION_FAILED", next(iter(fields.values())) if n == 1
                       else f"{n} fields need attention before this server can be saved.", fields)


def _not_found() -> ServerError:
    return ServerError(404, "NOT_FOUND", "Mail server not found")


# ---------------------------------------------------------------- the server view
def status_of(row: SmtpServer, unreadable: bool = False) -> str:
    if not row.enabled:
        return "INACTIVE"
    if unreadable:
        return "FAILING"
    if row.last_failure_at and (row.last_success_at is None or row.last_failure_at > row.last_success_at):
        return "FAILING"
    return "WORKING" if row.last_success_at else "NOT_TESTED"


def _iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


def _unreadable(row: SmtpServer) -> bool:
    if not row.password_enc:
        return False
    try:
        crypto.decrypt(row.password_enc)
        return False
    except crypto.DecryptionError:
        return True


def view(row: SmtpServer, position: int | None) -> dict[str, Any]:
    """What the screen gets for a server: never the password, nor its ciphertext."""
    unreadable = _unreadable(row)
    return {
        "id": row.id, "name": row.name, "priority": row.priority, "enabled": row.enabled, "provider": row.provider,
        "host": row.host, "port": row.port, "encryption": ENCRYPTION_OF.get(row.security, "STARTTLS"),
        "username": row.username, "fromName": row.from_name, "fromEmail": row.from_email,
        "hasPassword": bool(row.password_enc), "passwordUnreadable": unreadable,
        "status": status_of(row, unreadable), "position": position,
        "lastSuccessAt": _iso(row.last_success_at), "lastFailureAt": _iso(row.last_failure_at),
        "lastError": mailer.UNREADABLE if unreadable else row.last_error,
        "consecutiveFailures": row.consecutive_failures,
        "createdAt": _iso(row.created_at), "updatedAt": _iso(row.updated_at),
    }


def list_views(db: Session) -> list[dict[str, Any]]:
    """Every server: the active ones in sending order (with their position), then the inactive ones."""
    rows = mailer.ordered(db, active_only=False)
    out, pos = [], 0
    for r in rows:
        if r.enabled:
            pos += 1
        out.append(view(r, pos if r.enabled else None))
    return out


def _position(db: Session, row: SmtpServer) -> int | None:
    if not row.enabled:
        return None
    ids = [r.id for r in mailer.ordered(db)]
    return ids.index(row.id) + 1 if row.id in ids else None


def _get(db: Session, server_id: int, lock: bool = False) -> SmtpServer:
    q = select(SmtpServer).where(SmtpServer.id == server_id)
    row = db.scalar(q.with_for_update() if lock else q)
    if row is None:
        raise _not_found()
    return row


def next_priority(db: Session, exclude: int | None = None) -> int:
    """The end of the sending order: the highest active priority + 10 (10 for the first)."""
    q = select(func.max(SmtpServer.priority)).where(SmtpServer.enabled.is_(True))
    if exclude is not None:
        q = q.where(SmtpServer.id != exclude)
    top = db.scalar(q)
    return 10 if top is None else min(int(top) + 10, MAX_PRIORITY)


def rank_label(position: int | None) -> str:
    if position is None:
        return "not in rotation"
    if position == 1:
        return "Primary"
    if position == 2:
        return "Secondary"
    return f"{mailer._ordinal(position)} in line"


# ---------------------------------------------------------------- validation (server rules decide; the screen mirrors)
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


def host_error(host: str) -> str | None:
    if not host:
        return "Enter the server's host name."
    if len(host) > 255:
        return "That does not look like a server address, e.g. smtp.example.com."
    if "://" in host:
        return "Enter just the host name, without smtp:// or https://."
    if re.search(r"[\s/@]", host):
        return "A host name cannot contain spaces." if re.search(r"\s", host) else \
            "That does not look like a server address, e.g. smtp.example.com."
    if host == "::1" or host == "localhost":
        return None
    if re.fullmatch(r"[^:]+:\d+", host):
        return "Put the port in the Port field, not on the end of the host."
    if re.fullmatch(r"[\d.]+", host):
        parts = host.split(".")
        if len(parts) == 4 and all(p.isdigit() and len(p) <= 3 and int(p) <= 255 for p in parts):
            return None
        return "That does not look like a server address, e.g. smtp.example.com."
    labels = host.split(".")
    if len(labels) >= 2 and all(_LABEL.match(lab) for lab in labels) and not labels[-1].isdigit():
        return None
    return "That does not look like a server address, e.g. smtp.example.com."


@dataclass
class Clean:
    name: str
    provider: str
    host: str
    port: int
    security: str
    username: str | None
    password: str | None  # None = keep the stored one (edit) or none at all
    from_name: str
    from_email: str
    enabled: bool
    priority: int | None


def _text(raw: dict[str, Any], key: str) -> str:
    v = raw.get(key)
    return "" if v is None else str(v)


def validate(raw: dict[str, Any], row: SmtpServer | None = None, *, for_test: bool = False) -> Clean:
    """The values to store, from a create (row None), a partial update (row given) or an unsaved test. Raises
    ServerError VALIDATION_FAILED with a message per field."""
    errs: dict[str, str] = {}
    have = (lambda k: k in raw) if row is not None else (lambda k: True)

    name = re.sub(r"[\r\n\t]+", " ", _text(raw, "name")).strip() if have("name") else row.name  # type: ignore[union-attr]
    if not for_test and not 1 <= len(name) <= 120:
        errs["name"] = "Give this server a name." if not name else "The name can be at most 120 characters."

    provider = (_text(raw, "provider") or "CUSTOM") if have("provider") else row.provider  # type: ignore[union-attr]
    if provider not in PROVIDERS:
        errs["provider"] = "Choose a provider."

    host = _text(raw, "host").strip().lower().rstrip(".") if have("host") else row.host  # type: ignore[union-attr]
    if (e := host_error(host)) is not None:
        errs["host"] = e

    port: int = 0
    if have("port"):
        p = raw.get("port")
        if p in (None, ""):
            errs["port"] = "Enter a port."
        elif isinstance(p, bool) or not re.fullmatch(r"\d+", str(p).strip()):
            errs["port"] = "Port must be a whole number."
        elif not 1 <= int(str(p).strip()) <= 65535:
            errs["port"] = "Port must be between 1 and 65535."
        else:
            port = int(str(p).strip())
    else:
        port = row.port  # type: ignore[union-attr]

    enc = (_text(raw, "encryption") or "STARTTLS") if have("encryption") else ENCRYPTION_OF.get(row.security, "STARTTLS")  # type: ignore[union-attr]
    security = ENCRYPTION.get(enc, "")
    if not security:
        errs["encryption"] = "Choose how the connection is encrypted."
    elif security == "none" and not mailer.development():
        errs["encryption"] = ("No encryption is only allowed in development, for a server on this machine "
                              "(localhost). Choose STARTTLS or SSL/TLS.")

    username = (_text(raw, "username").strip() or None) if have("username") else row.username  # type: ignore[union-attr]
    if username and len(username) > 320:
        errs["username"] = "The username can be at most 320 characters."
    elif provider == "SENDGRID" and username != "apikey":
        errs["username"] = "For SendGrid the username is the word apikey. Put the API key in the password box."

    password_raw = raw.get("password")
    password = None if password_raw in (None, "") else str(password_raw)  # never trimmed
    if password is not None and len(password) > 512:
        errs["password"] = "The password can be at most 512 characters."
    elif username and password is None:
        if for_test:
            errs["password"] = "Enter the password before testing. Unlike saving, a test cannot use the stored one."
        elif row is None or not row.password_enc:
            errs["password"] = "Enter the SMTP password."
        elif username != row.username:
            errs["password"] = "Enter the password for the new username."
        elif host != row.host:
            errs["password"] = ("Enter the password again. A stored password is only ever sent to the host it was "
                                "saved for.")
        elif (port != row.port or security != row.security) and _unreadable(row):
            errs["password"] = "Enter the password again: the stored one can no longer be read."

    from_name = re.sub(r"[\r\n\t]+", " ", _text(raw, "fromName")).strip() if have("fromName") else row.from_name  # type: ignore[union-attr]
    if not from_name:
        errs["fromName"] = "Sender name is required."
    elif len(from_name) > 120:
        errs["fromName"] = "The sender name can be at most 120 characters."

    from_email = _text(raw, "fromEmail").strip().lower() if have("fromEmail") else row.from_email  # type: ignore[union-attr]
    if not from_email:
        errs["fromEmail"] = "Enter the address mail is sent from."
    elif len(from_email) > 320 or not mailer.valid_email(from_email):
        errs["fromEmail"] = "That does not look like an email address."

    enabled = row.enabled if row is not None and "enabled" not in raw else raw.get("enabled", True)
    if not isinstance(enabled, bool):
        errs["enabled"] = "Choose whether the server is active."
    priority = raw.get("priority")
    if priority is not None and (isinstance(priority, bool) or not isinstance(priority, int) or not 0 <= priority <= MAX_PRIORITY):
        errs["priority"] = f"Priority must be a whole number from 0 to {MAX_PRIORITY}."

    if errs:
        raise _invalid(errs)
    return Clean(name, provider, host, port, security, username, password, from_name, from_email, bool(enabled), priority)


def _policy(host: str, security: str) -> None:
    problem = mailer.host_problem(host, security)
    if problem:
        raise _invalid({"encryption" if problem == mailer.NONE_NOT_LOCAL else "host": problem})


def _duplicate(db: Session, c: Clean, exclude: int | None) -> None:
    q = select(SmtpServer).where(func.lower(SmtpServer.host) == c.host, SmtpServer.port == c.port)
    q = q.where(SmtpServer.username.is_(None) if c.username is None else SmtpServer.username == c.username)
    if exclude is not None:
        q = q.where(SmtpServer.id != exclude)
    other = db.scalars(q.order_by(SmtpServer.id).limit(1)).first()
    if other is not None:
        raise ServerError(409, "SMTP_SERVER_DUPLICATE",
                          f"“{other.name}” already uses this host, port and username. Edit that server instead of "
                          "adding it twice.", {"username": f"“{other.name}” already uses this host, port and username. "
                                                           "Edit that server instead of adding it twice."})


def _config(c: Clean, password: str | None, server_id: int | None = None, name: str = "") -> mailer.SmtpConfig:
    return mailer.SmtpConfig(c.host, c.port, c.security, c.username, password if c.username else None, c.from_email,
                             c.from_name, id=server_id, name=name or c.name)


def _take(policy: str, user_id: int) -> None:
    """Raises rate_limit.RateLimited."""
    rate_limit.take([(policy, str(user_id), 1)])


def _check_before_save(cfg: mailer.SmtpConfig) -> None:
    try:
        mailer._connect_and_send(cfg, None)
    except mailer.SendFailure as exc:
        raise ServerError(400, "CHECK_FAILED", f"Saving checks the server first, and the check failed: {exc}",
                          reason=str(exc), classification=exc.classification, failedStep=exc.failed_step) from None


def _settings_event(db: Session, actor_id: int | None, server: SmtpServer | None, detail: str, name: str | None = None,
                    position: int | None = None) -> None:
    mailer.add_event(db, "SETTINGS", server.id if server is not None and server.id else None,
                     name or (server.name if server is not None else "Sending order"), detail, position=position,
                     actor_id=actor_id)


# ---------------------------------------------------------------- create, update, delete
def create(db: Session, raw: dict[str, Any], actor_id: int) -> dict[str, Any]:
    c = validate(raw)
    _policy(c.host, c.security)
    _duplicate(db, c, None)
    _take("smtp_check", actor_id)
    _check_before_save(_config(c, c.password))
    row = SmtpServer(name=c.name, provider=c.provider, host=c.host, port=c.port, security=c.security,
                     username=c.username, password_enc=crypto.encrypt(c.password) if c.username and c.password else None,
                     from_name=c.from_name, from_email=c.from_email, enabled=c.enabled,
                     priority=c.priority if c.priority is not None else (next_priority(db) if c.enabled else 100),
                     last_success_at=datetime.now(timezone.utc), consecutive_failures=0)
    db.add(row)
    db.flush()
    position = _position(db, row)
    _settings_event(db, actor_id, row, f"{row.name} was added ({rank_label(position) if position else 'inactive'}). "
                                       "The connection was checked first.", position=position)
    audit(db, actor_id, "settings.mail_server_created", "smtp_server", row.id,
          {"name": row.name, "host": row.host, "port": row.port, "provider": row.provider, "enabled": row.enabled})
    return view(row, position)


_CONNECTION = ("host", "port", "security", "username")


def update(db: Session, server_id: int, raw: dict[str, Any], actor_id: int) -> dict[str, Any]:
    if not raw:
        raise _invalid({"form": "Nothing to change."})
    row = _get(db, server_id, lock=True)
    before_pos = _position(db, row)
    c = validate(raw, row)
    changed = [k for k, v in (("name", c.name), ("provider", c.provider), ("host", c.host), ("port", c.port),
                              ("security", c.security), ("username", c.username), ("from_name", c.from_name),
                              ("from_email", c.from_email), ("enabled", c.enabled)) if getattr(row, k) != v]
    password_changed = c.password is not None and c.username is not None
    if c.priority is not None and c.priority != row.priority:
        changed.append("priority")
    connection = any(k in changed for k in _CONNECTION) or password_changed
    if any(k in changed for k in ("host", "port", "username")):
        _duplicate(db, c, row.id)
    if connection:
        _policy(c.host, c.security)
        _take("smtp_check", actor_id)
        stored = mailer.config_of(row).password
        _check_before_save(_config(c, c.password if c.password is not None else stored, row.id, c.name))
    activating = c.enabled and not row.enabled
    row.name, row.provider, row.host, row.port, row.security = c.name, c.provider, c.host, c.port, c.security
    if c.username is None:
        row.username, row.password_enc = None, None
    else:
        row.username = c.username
        if c.password is not None:
            row.password_enc = crypto.encrypt(c.password)
    row.from_name, row.from_email, row.enabled = c.from_name, c.from_email, c.enabled
    if c.priority is not None:
        row.priority = c.priority
    elif activating:
        row.priority = next_priority(db, exclude=row.id)
    if connection:  # the check just passed: these settings work
        row.last_success_at, row.consecutive_failures = datetime.now(timezone.utc), 0
    row.updated_at = datetime.now(timezone.utc)
    db.flush()
    position = _position(db, row)
    if not changed and not password_changed:
        detail = f"{row.name} was saved without changes."
    elif changed == ["enabled"] and activating:
        detail = f"{row.name} is active and was added at the end of the sending order ({rank_label(position)})."
    elif changed == ["enabled"]:
        detail = f"{row.name} is inactive and will not be used to send" + \
                 (f" (it was the {rank_label(before_pos)})." if before_pos else ".")
    else:
        names = [k.replace("_", " ") for k in changed] + (["password"] if password_changed else [])
        detail = f"{row.name} was changed: {', '.join(names)}." + (" The connection was checked first." if connection else "")
    _settings_event(db, actor_id, row, detail, position=position)
    audit(db, actor_id, "settings.mail_server_updated", "smtp_server", row.id,
          {"name": row.name, "changed": changed, "passwordChanged": password_changed})
    return view(row, position)


def delete(db: Session, server_id: int, actor_id: int) -> None:
    row = _get(db, server_id, lock=True)
    position = _position(db, row)
    name, host = row.name, row.host
    _settings_event(db, actor_id, None, f"{name} ({host}) was deleted" +
                    (f"; it was the {rank_label(position)}." if position else "."), name=name, position=position)
    db.delete(row)
    db.flush()
    audit(db, actor_id, "settings.mail_server_deleted", "smtp_server", server_id, {"name": name, "host": host})


def reorder(db: Session, ids: list[int], disable_id: int | None, actor_id: int) -> list[dict[str, Any]]:
    if not 1 <= len(ids) <= 100 or len(set(ids)) != len(ids):
        raise _invalid({"ids": "Send each active server once, 1 to 100 of them."})
    active = list(db.scalars(select(SmtpServer).where(SmtpServer.enabled.is_(True))
                             .order_by(SmtpServer.priority, SmtpServer.created_at, SmtpServer.id).with_for_update()))
    by_id = {r.id: r for r in active}
    stale = ServerError(409, "ORDER_STALE", "The server list changed. Reload and try again.")
    disabled = None
    if disable_id is not None:
        if disable_id in ids:
            raise _invalid({"disableId": "The server being deactivated cannot also be in the order."})
        disabled = by_id.get(disable_id)
        if disabled is None:
            raise stale
    if set(ids) != set(by_id) - ({disable_id} if disable_id is not None else set()):
        raise stale
    old_first = active[0].id if active else None
    if disabled is not None:
        disabled.enabled = False
        disabled.updated_at = datetime.now(timezone.utc)
    for i, sid in enumerate(ids):
        by_id[sid].priority = (i + 1) * 10
    db.flush()
    names = [by_id[s].name for s in ids]
    detail = "Sending order saved: " + " → ".join(names) + "."
    if disabled is not None:
        detail = f"{disabled.name} was deactivated. " + detail
    if old_first != ids[0]:
        detail += f" {by_id[ids[0]].name} is now Primary."
    _settings_event(db, actor_id, None, detail)
    audit(db, actor_id, "settings.mail_servers_reordered", "smtp_server", None, {"ids": ids, "disabledId": disable_id})
    return list_views(db)


# ---------------------------------------------------------------- checks and test emails
def _failure_body(exc: mailer.SendFailure) -> dict[str, Any]:
    return {"reason": str(exc), "classification": exc.classification, "failedStep": exc.failed_step}


def check(db: Session, server_id: int, actor_id: int) -> dict[str, Any]:
    """Connect, encrypt and sign in, then quit without sending. Writes health, an event and an audit entry."""
    row = _get(db, server_id)
    cfg = mailer.config_of(row)
    if not cfg.unreadable:
        _policy(cfg.host, cfg.security)
    _take("smtp_check", actor_id)
    failure: mailer.SendFailure | None = None
    try:
        mailer.attempt(cfg, None)
    except mailer.SendFailure as exc:
        failure = exc
    db.refresh(row)
    position = _position(db, row)
    mailer.add_event(db, "CONNECTION_CHECK", row.id, row.name,
                     "Connection verified." if failure is None else str(failure), ok=failure is None,
                     classification=failure.classification if failure else None, position=position, actor_id=actor_id)
    audit(db, actor_id, "settings.mail_server_checked", "smtp_server", row.id,
          {"name": row.name, "ok": failure is None, "classification": failure.classification if failure else None})
    out: dict[str, Any] = {"ok": failure is None, "checkedAt": datetime.now(timezone.utc).isoformat(),
                           "server": view(row, position)}
    return out if failure is None else {**out, **_failure_body(failure)}


def _recipient(raw: Any) -> str:
    to = str(raw or "").strip()
    if not to:
        raise _invalid({"to": "Enter an address to send the test to."})
    if len(to) > 320 or not mailer.valid_email(to):
        raise _invalid({"to": "That does not look like an email address."})
    return to.lower()


def _subject_and_note(raw: dict[str, Any]) -> tuple[str | None, str | None]:
    subject = re.sub(r"[\r\n\t]+", " ", _text(raw, "subject")).strip()[:200] or None
    note = _text(raw, "message").strip()[:2000] or None
    return subject, note


def send_server_test(db: Session, server_id: int, raw: dict[str, Any], actor_id: int) -> dict[str, Any]:
    """One real email through this server only, ignoring the order and whether it is active. Writes health."""
    row = _get(db, server_id)
    to = _recipient(raw.get("to"))
    subject, note = _subject_and_note(raw)
    cfg = mailer.config_of(row)
    if not cfg.unreadable:
        _policy(cfg.host, cfg.security)
    _take("smtp_test", actor_id)
    msg = mailer.build_test_message(cfg, to, subject, note)
    failure: mailer.SendFailure | None = None
    try:
        mailer.attempt(cfg, msg)
    except mailer.SendFailure as exc:
        failure = exc
    db.refresh(row)
    position = _position(db, row)
    mailer.add_event(db, "TEST_EMAIL", row.id, row.name, f"Test email “{msg['Subject']}” delivered." if failure is None
                     else str(failure), ok=failure is None, classification=failure.classification if failure else None,
                     position=position, recipient=to, actor_id=actor_id)
    audit(db, actor_id, "settings.mail_server_tested", "smtp_server", row.id,
          {"name": row.name, "delivered": failure is None, "classification": failure.classification if failure else None})
    out = {"ok": failure is None, "sentAt": datetime.now(timezone.utc).isoformat(), "subject": str(msg["Subject"]),
           "to": to, "server": view(row, position)}
    return out if failure is None else {**out, **_failure_body(failure)}


def send_config_test(db: Session, raw: dict[str, Any], actor_id: int) -> dict[str, Any]:
    """One real email with the settings typed in the form, saving nothing and writing no health."""
    to = _recipient(raw.get("to"))
    subject, note = _subject_and_note(raw)
    c = validate({k: v for k, v in raw.items() if k not in ("to", "subject", "message")}, for_test=True)
    _policy(c.host, c.security)
    _take("smtp_test", actor_id)
    label = f"Unsaved settings ({c.host}:{c.port})"
    cfg = _config(c, c.password, None, label)
    msg = mailer.build_test_message(cfg, to, subject, note)
    failure: mailer.SendFailure | None = None
    try:
        mailer._connect_and_send(cfg, msg)
    except mailer.SendFailure as exc:
        failure = exc
    mailer.add_event(db, "TEST_EMAIL", None, label, f"Test email “{msg['Subject']}” delivered." if failure is None
                     else str(failure), ok=failure is None, classification=failure.classification if failure else None,
                     recipient=to, actor_id=actor_id)
    audit(db, actor_id, "settings.mail_config_tested", "smtp_server", None,
          {"host": c.host, "port": c.port, "delivered": failure is None,
           "classification": failure.classification if failure else None})
    out = {"ok": failure is None, "sentAt": datetime.now(timezone.utc).isoformat(), "subject": str(msg["Subject"]),
           "to": to, "server": {"name": label, "host": c.host, "port": c.port}}
    return out if failure is None else {**out, **_failure_body(failure)}


# ---------------------------------------------------------------- the failover simulator
def simulate(db: Session, raw: dict[str, Any], actor_id: int) -> dict[str, Any]:
    """What the pool would do with the saved order: the same query and the same rules as real mail, with each
    server's outcome made up. Opens no connection and writes no health; writes one SIMULATION event."""
    to = _recipient(raw.get("to"))
    outcomes_raw = raw.get("outcomes") or {}
    if not isinstance(outcomes_raw, dict):
        raise _invalid({"outcomes": "Choose an outcome for each server."})
    active = mailer.ordered(db)
    inactive = [r for r in mailer.ordered(db, active_only=False) if not r.enabled]
    ids = {str(r.id) for r in active}
    outcomes: dict[str, str] = {}
    for k, v in outcomes_raw.items():
        if str(k) not in ids:
            raise _invalid({"outcomes": "An outcome was given for a server that is not active. Reload and try again."})
        if v not in failover.OUTCOMES:
            raise _invalid({"outcomes": "Choose one of the listed outcomes for each server."})
        outcomes[str(k)] = v

    def outcome_of(r: SmtpServer) -> failover.FailureClass | None:
        signals = failover.SIMULATED_SIGNALS[outcomes.get(str(r.id), "OK")]
        return None if signals is None else failover.classify(signals)

    plan = failover.plan_delivery(active, outcome_of)
    attempts = []
    for i, a in enumerate(plan.attempts):
        r: SmtpServer = a.server
        o = outcomes.get(str(r.id), "OK")
        nxt = active[i + 1] if a.next == "NEXT" and i + 1 < len(active) else None
        attempts.append({"serverId": r.id, "name": r.name, "host": r.host, "port": r.port, "provider": r.provider,
                         "position": a.position, "outcome": o, "classification": a.failure,
                         "reason": failover.SIMULATED_REASON.get(o), "next": a.next,
                         "nextName": nxt.name if nxt else None,
                         "why": failover.WHY_NEXT[a.failure] if a.failure else None})
    failed = sum(1 for a in plan.attempts if a.failure is not None)
    if plan.result == "DELIVERED":
        d: SmtpServer = plan.delivered_by  # type: ignore[assignment]
        pos = plan.attempts[-1].position
        title = f"Delivered by {d.name} ({rank_label(pos)})"
        body = (f"{failed} server{'s' if failed != 1 else ''} failed first; the email was sent once, by the first "
                "server that worked." if failed else "The primary server delivered it — no failover was needed.")
    elif plan.result == "REJECTED":
        title = "Not sent — the recipient address was refused"
        body = (f"{plan.attempts[-1].server.name} said the address does not exist. No other server was tried, because "
                "each would refuse it too, and the server is not marked as failing.")
    elif plan.result == "ALL_FAILED":
        title = "Not sent — every active server failed"
        body = (f"All {len(active)} active server{'s were' if len(active) != 1 else ' was'} tried once, in order. The "
                "sender gets an error and nothing is retried in a loop.")
    else:
        title = "Not sent — there are no active servers"
        body = "Nothing was attempted. Activate or add a server, then try again."
    if inactive:
        body += f" {len(inactive)} inactive server{'s were' if len(inactive) != 1 else ' was'} skipped."
    chain = " → ".join(f"{a['name']} {'✓' if a['next'] == 'DELIVERED' else '✕'}" for a in attempts)
    last = plan.attempts[-1] if plan.attempts else None
    mailer.add_event(db, "SIMULATION", last.server.id if last else None, last.server.name if last else "No active servers",
                     f"{title}. {chain}".strip() if chain else f"{title}.", ok=plan.result == "DELIVERED",
                     classification=last.failure if last else None, position=last.position if last else None,
                     recipient=to, actor_id=actor_id)
    return {"result": plan.result, "deliveredBy": plan.delivered_by.id if plan.delivered_by is not None else None,
            "attempts": attempts, "skipped": [{"serverId": r.id, "name": r.name} for r in inactive],
            "verdict": {"title": title, "body": body}}


# ---------------------------------------------------------------- activity
def events(db: Session, filter_: str, cursor: int | None, limit: int) -> dict[str, Any]:
    if filter_ not in FILTERS:
        raise _invalid({"filter": "Unknown filter."})

    def scoped(q, f):  # noqa: ANN001
        spec = FILTERS[f]
        if spec is None:
            return q
        types, ok = spec
        q = q.where(SmtpEvent.type.in_(types))
        return q if ok is None else q.where(SmtpEvent.ok.is_(ok))

    q = scoped(select(SmtpEvent), filter_)
    if cursor is not None:
        q = q.where(SmtpEvent.id < cursor)
    rows = list(db.scalars(q.order_by(SmtpEvent.id.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    out: dict[str, Any] = {
        "items": [{"id": e.id, "type": e.type, "ok": e.ok, "serverId": e.server_id, "serverName": e.server_name,
                   "classification": e.classification, "position": e.position, "detail": e.detail,
                   "recipient": e.recipient if e.type in ("TEST_EMAIL", "SIMULATION") else None,
                   "createdAt": _iso(e.created_at)} for e in rows],
        "nextCursor": rows[-1].id if more and rows else None,
    }
    if cursor is None:
        out["counts"] = {f: db.scalar(scoped(select(func.count(SmtpEvent.id)), f)) or 0 for f in FILTERS}
    return out


# ---------------------------------------------------------------- scheduled jobs (the worker, app/worker/runner.py)
def _meta(db: Session, key: str) -> str | None:
    return db.execute(text("SELECT value FROM app_meta WHERE key = :k"), {"k": key}).scalar()


def _set_meta(db: Session, key: str, value: str) -> None:
    db.execute(text("INSERT INTO app_meta (key, value) VALUES (:k, :v) ON CONFLICT (key) DO UPDATE SET value = :v"),
               {"k": key, "v": value})


def run_due(now: datetime | None = None, stopping: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """Run whatever is due, once across every process: the health check every 15 minutes and the history clean-up
    once a day from 03:15 server time. Returns what ran."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone()
    health_ids: list[int] = []
    health_due = cleanup_due = False
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        if not db.execute(text("SELECT pg_try_advisory_xact_lock(:a, :b)"), {"a": LOCK[0], "b": LOCK[1]}).scalar():
            return {"health": None, "cleanup": None}
        if get_settings().smtp_health_check_enabled:
            last = _meta(db, HEALTH_KEY)
            if last is None or now - datetime.fromisoformat(last) >= HEALTH_EVERY - timedelta(seconds=5):
                health_due = True
                _set_meta(db, HEALTH_KEY, now.isoformat())
                idle = now - HEALTH_IDLE
                health_ids = list(db.scalars(
                    select(SmtpServer.id).where(SmtpServer.enabled.is_(True))
                    .where((SmtpServer.last_success_at.is_(None)) | (SmtpServer.last_success_at < idle))
                    .where((SmtpServer.last_failure_at.is_(None)) | (SmtpServer.last_failure_at < idle))
                    .order_by(SmtpServer.priority, SmtpServer.created_at, SmtpServer.id).limit(HEALTH_MAX)))
        if local.time() >= CLEANUP_AT and _meta(db, CLEANUP_KEY) != local.date().isoformat():
            cleanup_due = True
            _set_meta(db, CLEANUP_KEY, local.date().isoformat())
    checked = health_check(health_ids, stopping) if health_due else None
    removed = cleanup(now) if cleanup_due else None
    return {"health": checked, "cleanup": removed}


def health_check(ids: list[int], stopping: Callable[[], bool] = lambda: False) -> int:
    """Check each server (connect, encrypt, sign in). Health is always written; an event only when the status
    changes or on a server's first check, so the history is not flooded. One bad server never stops the run."""
    done = 0
    for sid in ids:
        if stopping():
            break
        try:
            with session_scope() as db:
                row = db.get(SmtpServer, sid)
                if row is None or not row.enabled:
                    continue
                before = status_of(row, _unreadable(row))
                cfg = mailer.config_of(row)
            failure: mailer.SendFailure | None = None
            try:
                mailer.attempt(cfg, None)
            except mailer.SendFailure as exc:
                failure = exc
            after = "WORKING" if failure is None else "FAILING"
            if before != after:
                with session_scope() as db:
                    row = db.get(SmtpServer, sid)
                    if row is not None:
                        mailer.add_event(db, "CONNECTION_CHECK", sid, row.name,
                                         "Scheduled check: connection verified." if failure is None
                                         else f"Scheduled check: {failure}", ok=failure is None,
                                         classification=failure.classification if failure else None,
                                         position=_position(db, row))
            done += 1
        except Exception:  # noqa: BLE001 - one bad server never stops the run
            log.exception("scheduled check of mail server %s failed", sid)
    if done:
        mailer.invalidate()
    return done


def cleanup(now: datetime | None = None) -> int:
    """Remove history older than 90 days, 1000 rows at a time."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=KEEP_EVENTS_DAYS)
    removed = 0
    while True:
        with session_scope() as db:
            n = db.execute(text("DELETE FROM smtp_events WHERE id IN (SELECT id FROM smtp_events WHERE created_at < :t "
                                "ORDER BY id LIMIT :n)"), {"t": cutoff, "n": CLEANUP_BATCH}).rowcount or 0
        removed += n
        if n < CLEANUP_BATCH:
            break
    if removed:
        log.info("outgoing mail history: removed %s events older than %s days", removed, KEEP_EVENTS_DAYS)
    return removed
