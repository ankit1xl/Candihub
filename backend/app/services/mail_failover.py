# featureos:multi-smtp@1.0.0
"""How a failed mail server is recognised and what happens next. Pure: no database, no network.

Real mail (app/services/mailer.py) and the failover simulator (app/services/mail_servers.py) both go through
:func:`classify`, :func:`decide` and :func:`plan_delivery`, so a rehearsal can never disagree with a real send.

Three classes, decided by what the server actually answered:

* ``TRANSIENT``      nothing answered in time, the connection was refused or dropped, or a 4xx "try later": next server.
* ``SERVER_FATAL``   sign-in refused, encryption failed, the sender address refused, the stored password unreadable:
                     next server, and this one is flagged.
* ``MESSAGE_FATAL``  the recipient or the message itself was refused (550, 553, 554…): stop. Every server would say
                     the same, and the server is not flagged, because it did nothing wrong.

The reply code decides first (a 550 arrives together with a library error), an unlisted 5xx falls through to the
error code, and anything unknown is transient: an unknown failure moves on rather than drops the email.
"""

from __future__ import annotations

import re
import smtplib
import socket
import ssl
from dataclasses import dataclass, field
from typing import Callable, Generic, Literal, Sequence, TypeVar

FailureClass = Literal["TRANSIENT", "SERVER_FATAL", "MESSAGE_FATAL"]
Next = Literal["DELIVERED", "NEXT", "STOP"]
Step = Literal["connect", "encryption", "sign_in", "send"]

MESSAGE_FATAL_CODES = frozenset({501, 510, 511, 550, 551, 553, 554})
SERVER_FATAL_CODES = frozenset({530, 534, 535, 538})
AUTH_CODES = SERVER_FATAL_CODES
# ESENDER (this server refused the sender address) is this project's own: each server has its own "Send from", so a
# refused sender is a problem with that server's settings, and the next server may well accept its own.
SERVER_FATAL_ERRORS = frozenset({"EAUTH", "ESOCKET", "ETLS", "EDNS_INVALID", "ESENDER", "ECREDENTIAL"})
TRANSIENT_ERRORS = frozenset({"ECONNREFUSED", "ECONNRESET", "ETIMEDOUT", "ETIMEOUT", "ENOTFOUND", "EHOSTUNREACH",
                              "ENETUNREACH", "EPIPE", "EAI_AGAIN", "ECONNECTION", "EENVELOPE"})

REASON_LIMIT = 500


@dataclass(frozen=True)
class Signals:
    """What a failure carries: the SMTP reply code and a library-style error code."""

    response_code: int | None = None
    error_code: str | None = None


def classify(s: Signals) -> FailureClass:
    if s.response_code is not None:
        if s.response_code in MESSAGE_FATAL_CODES:
            return "MESSAGE_FATAL"
        if s.response_code in SERVER_FATAL_CODES:
            return "SERVER_FATAL"
        if 400 <= s.response_code < 500:
            return "TRANSIENT"
        # an unlisted 5xx falls through to the error code
    if s.error_code is not None:
        if s.error_code in SERVER_FATAL_ERRORS:
            return "SERVER_FATAL"
        if s.error_code in TRANSIENT_ERRORS:
            return "TRANSIENT"
    return "TRANSIENT"


def decide(failure: FailureClass | None) -> Next:
    if failure is None:
        return "DELIVERED"
    return "STOP" if failure == "MESSAGE_FATAL" else "NEXT"


S = TypeVar("S")


@dataclass
class Attempt(Generic[S]):
    server: S
    position: int
    failure: FailureClass | None
    next: Next


@dataclass
class Plan(Generic[S]):
    result: Literal["DELIVERED", "REJECTED", "ALL_FAILED", "NO_SERVERS"]
    delivered_by: S | None
    attempts: list[Attempt[S]] = field(default_factory=list)


def plan_delivery(servers: Sequence[S], outcome_of: Callable[[S], FailureClass | None]) -> Plan[S]:
    """Each server is tried at most once, in order; the first success ends it and a message problem stops it.
    ``outcome_of`` is called lazily, so a real send stops opening connections as soon as one delivers."""
    attempts: list[Attempt[S]] = []
    for i, server in enumerate(servers):
        failure = outcome_of(server)
        nxt = decide(failure)
        attempts.append(Attempt(server, i + 1, failure, nxt))
        if nxt == "DELIVERED":
            return Plan("DELIVERED", server, attempts)
        if nxt == "STOP":
            return Plan("REJECTED", None, attempts)
    return Plan("ALL_FAILED" if servers else "NO_SERVERS", None, attempts)


# ---------------------------------------------------------------- the simulator's outcomes
OUTCOMES = ("OK", "TIMEOUT", "UNAVAILABLE_421", "AUTH_535", "TLS", "RECIPIENT_550")
SIMULATED_SIGNALS: dict[str, Signals | None] = {
    "OK": None,
    "TIMEOUT": Signals(error_code="ETIMEDOUT"),
    "UNAVAILABLE_421": Signals(response_code=421),
    "AUTH_535": Signals(response_code=535, error_code="EAUTH"),
    "TLS": Signals(error_code="ESOCKET"),
    "RECIPIENT_550": Signals(response_code=550, error_code="EENVELOPE"),
}
SIMULATED_REASON = {
    "TIMEOUT": "Connection timed out after 10 seconds — the server never answered.",
    "UNAVAILABLE_421": "421 Service not available — the server is busy or restarting.",
    "AUTH_535": "535 Authentication failed — the username or password was refused.",
    "TLS": "TLS handshake failed — check the port and encryption match (465 = SSL/TLS, 587 = STARTTLS).",
    "RECIPIENT_550": "550 Recipient address rejected — no such mailbox.",
}
WHY_NEXT = {
    "TRANSIENT": "a temporary problem, so the next server is tried",
    "SERVER_FATAL": "a problem with this server's settings, so it is flagged and the next server is tried",
    "MESSAGE_FATAL": "the recipient address itself was refused — every server would say the same, so no other server is tried",
}


# ---------------------------------------------------------------- real failures (smtplib)
def _reply_text(exc: smtplib.SMTPResponseException) -> str:
    raw = exc.smtp_error
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    return re.sub(r"\s+", " ", text).strip()


def signals_of(exc: BaseException, step: Step) -> Signals:
    """The reply code and an error code for an exception raised while talking to a server at ``step``."""
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return Signals(error_code="ESENDER")
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [c for c, _ in exc.recipients.values()] if exc.recipients else []
        return Signals(response_code=codes[0] if codes else 550, error_code="EENVELOPE")
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return Signals(response_code=exc.smtp_code, error_code="EAUTH")
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return Signals(error_code="EAUTH" if step == "sign_in" else "ETLS")
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return Signals(error_code="ECONNRESET")
    if isinstance(exc, smtplib.SMTPResponseException):
        code = exc.smtp_code if isinstance(exc.smtp_code, int) and exc.smtp_code > 0 else None
        if code is None:
            return Signals(error_code="ECONNECTION")
        if step == "sign_in" and code >= 500 and code not in MESSAGE_FATAL_CODES:
            return Signals(response_code=code, error_code="EAUTH")
        return Signals(response_code=code)
    if isinstance(exc, ssl.SSLError | ssl.CertificateError):
        return Signals(error_code="ETLS")
    if isinstance(exc, socket.gaierror):
        return Signals(error_code="EAI_AGAIN" if exc.errno == socket.EAI_AGAIN else "ENOTFOUND")
    if isinstance(exc, TimeoutError | socket.timeout):
        return Signals(error_code="ETIMEDOUT")
    if isinstance(exc, ConnectionRefusedError):
        return Signals(error_code="ECONNREFUSED")
    if isinstance(exc, ConnectionResetError | ConnectionAbortedError):
        return Signals(error_code="ECONNRESET")
    if isinstance(exc, BrokenPipeError):
        return Signals(error_code="EPIPE")
    if isinstance(exc, OSError):
        return Signals(error_code="EHOSTUNREACH" if getattr(exc, "errno", None) in (113, 10065) else "ECONNECTION")
    return Signals()


def failed_step(s: Signals, step: Step) -> Literal["connect", "encryption", "sign_in"]:
    """Which step of a connection check a failure belongs to, as the check dialog shows it."""
    if s.error_code in ("EAUTH", "ECREDENTIAL") or (s.response_code in AUTH_CODES):
        return "sign_in"
    if s.error_code in ("ESOCKET", "ETLS"):
        return "encryption"
    if step in ("encryption", "sign_in"):
        return step
    return "connect"


def reason_of(exc: BaseException, cfg_host: str, cfg_port: int) -> str:
    """A plain sentence for the super admin, with the server's own reply where there is one."""
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return f"The mail server refused the sender address. Use an address this account may send from ({exc.smtp_code} {_reply_text(exc)})"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        replies = [f"{c} {r.decode('utf-8', 'replace') if isinstance(r, bytes) else r}" for c, r in exc.recipients.values()]
        return "The mail server refused the recipient address" + (f" ({re.sub(chr(10), ' ', replies[0]).strip()})" if replies else "")
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return f"The mail server rejected the username or password ({exc.smtp_code} {_reply_text(exc)})"
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return f"The mail server does not support this ({exc})"
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return f"{cfg_host}:{cfg_port} closed the connection unexpectedly"
    if isinstance(exc, smtplib.SMTPResponseException):
        return f"The mail server answered {exc.smtp_code} {_reply_text(exc)}".strip()
    if isinstance(exc, ssl.CertificateError):  # a subclass of SSLError: first
        return "The server's certificate could not be verified. Check the host name"
    if isinstance(exc, ssl.SSLError):
        return f"A secure connection could not be made ({getattr(exc, 'reason', None) or 'TLS error'}). Check the port and security"
    if isinstance(exc, socket.gaierror):
        return f"{cfg_host} could not be found. Check the host name"
    if isinstance(exc, TimeoutError | socket.timeout):
        return f"Could not reach {cfg_host}:{cfg_port} (timed out). Check the host and port"
    if isinstance(exc, OSError):
        return f"Could not reach {cfg_host}:{cfg_port} ({exc.__class__.__name__}). Check the host and port"
    if isinstance(exc, smtplib.SMTPException):
        return f"The mail server answered with an error ({exc.__class__.__name__})"
    return f"Sending failed ({exc.__class__.__name__})"


def redact(text: str, secrets: Sequence[str | None]) -> str:
    """Every secret of 4 characters or more is replaced (servers often quote what they were given), then cut."""
    out = text or ""
    for secret in sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True):
        out = re.sub(re.escape(secret), "[redacted]", out, flags=re.IGNORECASE)
    out = re.sub(r"[\r\n\t]+", " ", out).strip()
    return out if len(out) <= REASON_LIMIT else out[: REASON_LIMIT - 1] + "…"
