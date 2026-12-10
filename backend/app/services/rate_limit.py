# featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10
"""Rate limiting for sign-in and for requests that start AI work.

* Sliding windows: a policy allows ``limit`` units in any ``window`` seconds. Each counted request is one row in
  ``rate_limit_hits`` (with its cost, e.g. the number of CVs in an upload), so the limits hold across every API
  process and survive restarts.
* Atomic: checking and recording happen in one transaction that holds a PostgreSQL advisory lock per
  (bucket, key). Requests sent at the same moment cannot slip past a limit together.
* Independent of the request's own transaction: a hit is committed at once, so a request that fails later still
  counts. Sign-in removes its own hit again when the password was right (see ``release``).
* Over the limit: :class:`RateLimited` carries the seconds until enough earlier hits leave the window, which the
  API returns as ``Retry-After`` with a plain message.

``RATE_LIMITS_ENABLED=false`` in the environment switches every limit off (for emergencies only).
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import text

from app.config import get_settings
from app.db import engine

log = logging.getLogger("ats")

LOCK_NAMESPACE = 724002  # pg_advisory_xact_lock(namespace, hashtext(bucket:key)); 724001 is the migration lock
MAX_KEY_LENGTH = 300
RETENTION_SECONDS = 24 * 3600  # longer than every window below
CLEANUP_EVERY_SECONDS = 600


@dataclass(frozen=True)
class Policy:
    name: str
    limit: int
    window: int  # seconds
    what: str  # plain words for the message: "Too many {what}"
    unit: str | None = None  # for policies whose cost is a count of things ("CVs")


def _p(name: str, limit: int, window: int, what: str, unit: str | None = None) -> Policy:
    return Policy(name, limit, window, what, unit)


MINUTES = 60
POLICIES: dict[str, Policy] = {p.name: p for p in (
    # Sign-in. Every attempt counts until the password turns out right; a correct sign-in removes its own hit
    # and the earlier misses from the same address for that account (a user's own typos).
    _p("login_account_ip", 5, 15 * MINUTES, "sign-in attempts for this account"),  # typos from one place
    _p("login_account", 20, 15 * MINUTES, "sign-in attempts for this account"),    # one account, many addresses
    _p("login_ip", 30, 15 * MINUTES, "sign-in attempts from this network"),        # one address, many accounts
    _p("password_change", 5, 15 * MINUTES, "wrong current passwords"),              # per signed-in user
    # Sign in with an email code (app/services/login_code.py), counted for every address asked about.
    _p("login_code_cooldown", 1, 60, "codes for this address"),                      # one code a minute
    _p("login_code_hourly", 5, 60 * MINUTES, "codes for this address"),              # five codes an hour
    _p("login_code_route", 30, 60 * MINUTES, "sign-in code requests from this network"),  # per address + network
    # Requests that start AI work, per user.
    _p("ai_summary", 30, 10 * MINUTES, "AI summary requests"),
    _p("cv_upload", 1000, 60 * MINUTES, "CV uploads", unit="CVs"),  # cost = number of files; at least one full batch
    _p("ai_retry", 60, 10 * MINUTES, "retries"),
    _p("jd_ai", 30, 10 * MINUTES, "job description requests"),
    _p("mailbox_check", 20, 10 * MINUTES, "mailbox checks"),
    _p("mailbox_fetch", 10, 60 * MINUTES, "requests to fetch older CVs"),
    _p("rejection_test", 10, 60 * MINUTES, "test e-mails"),
    _p("ai_key", 10, 10 * MINUTES, "API key checks"),
    _p("mail_check", 10, 10 * MINUTES, "mail server checks"),
    _p("smtp_check", 30, 60 * MINUTES, "mail server checks"),  # featureos:multi-smtp@1.0.0
    _p("smtp_test", 10, 60 * MINUTES, "test emails"),
    _p("reembed", 3, 60 * MINUTES, "re-embedding requests"),
    # Global search (palette and results page), per user. The palette waits 150 ms after typing, so normal typing
    # stays well under it.
    _p("search", 30, 10, "searches"),
    # Export anywhere: rows for a file (preview or export) and large exports kept for 24 hours, per user
    _p("export", 60, 10 * MINUTES, "exports"),
    _p("export_artefact", 20, 60 * MINUTES, "large exports"),
    # Page performance (featureos:page-performance@1.2.0): the browser's batched reports of page opens, per user,
    # and the super admin's test e-mails and fix prompts
    _p("perf_track", 120, MINUTES, "page performance reports"),
    _p("perf_test_email", 10, 60 * MINUTES, "test e-mails"),
    _p("perf_prompt", 60, 10 * MINUTES, "fix prompts"),
    # Email settings (featureos:mail-summary@1.0.0): "Send me a test" of a summary, per person. The API answers
    # with its own message, "You can send 5 tests an hour." (app/api/email_settings.py)
    _p("email_summary_test", 5, 60 * MINUTES, "test summaries"),
    # Scheduled reports (featureos:scheduled-reports-module@1.0.10): signed-in actions per person, and the public
    # page, its files and its stop link per network address (app/api/reports.py)
    _p("report_test", 10, 60 * MINUTES, "test reports"),
    _p("report_send_now", 10, 60 * MINUTES, "reports sent now"),
    _p("report_preview", 120, 10 * MINUTES, "report previews"),
    _p("report_size_check", 120, 10 * MINUTES, "size checks"),
    _p("report_write", 120, 10 * MINUTES, "report changes"),
    _p("report_public_page", 120, 10 * MINUTES, "report page views"),
    _p("report_public_file", 60, 10 * MINUTES, "report downloads"),
    _p("report_stop", 20, 10 * MINUTES, "stop requests"),
)}


class RateLimited(Exception):
    def __init__(self, policy: Policy, retry_after: int, cost: int = 1, remaining: int = 0):
        self.policy = policy
        self.retry_after = max(1, int(retry_after))
        self.cost = cost
        self.remaining = max(0, remaining)
        super().__init__(message_for(policy, self.retry_after, cost, self.remaining))


def wait_text(seconds: int) -> str:
    """'45 seconds', '1 minute', '12 minutes', '1 hour', '2 hours'. Rounds up, so the user never retries too early."""
    seconds = max(1, int(math.ceil(seconds)))
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = math.ceil(seconds / 60)
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = math.ceil(minutes / 60)
    return f"{hours} hour{'s' if hours != 1 else ''}"


def period_text(window: int) -> str:
    """'hour', '2 hours', '10 minutes'."""
    if window % 3600 == 0:
        hours = window // 3600
        return "hour" if hours == 1 else f"{hours} hours"
    return wait_text(window)


def message_for(policy: Policy, retry_after: int, cost: int = 1, remaining: int = 0) -> str:
    unit = policy.unit or policy.what
    if cost > policy.limit:
        return f"At most {policy.limit} {unit} are allowed per {period_text(policy.window)}. Send fewer at once"
    if policy.unit and cost > 1 and remaining > 0:
        return (f"Only {remaining} more {policy.unit} can be sent right now, and this has {cost}. "
                f"Send fewer, or try again in {wait_text(retry_after)}")
    return f"Too many {policy.what}. Try again in {wait_text(retry_after)}"


def retry_after_seconds(hits: Sequence[tuple[float, int]], limit: int, window: int, cost: int) -> float:
    """Seconds until ``cost`` more units fit.

    ``hits`` are (age in seconds, cost) for the hits inside the window, oldest first. Hits leave the window in that
    order; this returns when enough of them have left. Pure, so it is unit tested without a database.
    """
    used = sum(c for _, c in hits)
    must_free = used + cost - limit
    if must_free <= 0:
        return 0.0
    freed = 0
    for age, c in hits:
        freed += c
        if freed >= must_free:
            return max(0.0, window - age)
    return float(window)  # cost alone exceeds the limit; callers reject that case before asking


def _clip(key: str) -> str:
    return (key or "unknown")[:MAX_KEY_LENGTH]


_last_cleanup = 0.0
_cleanup_lock = threading.Lock()


def _maybe_cleanup(conn) -> None:
    global _last_cleanup
    now = time.monotonic()
    with _cleanup_lock:
        if now - _last_cleanup < CLEANUP_EVERY_SECONDS:
            return
        _last_cleanup = now
    conn.execute(text("DELETE FROM rate_limit_hits WHERE at < now() - make_interval(secs => :s)"), {"s": RETENTION_SECONDS})


def enabled() -> bool:
    return get_settings().rate_limits_enabled


def take(items: Sequence[tuple[str, str, int]]) -> list[int]:
    """Count one request against several (policy name, key, cost) buckets at once, or none of them.

    Raises :class:`RateLimited` (for the bucket that has to wait longest) without recording anything when any
    bucket is full. Returns the ids of the recorded hits, for :func:`release`.
    """
    if not enabled() or not items:
        return []
    resolved = [(POLICIES[name], _clip(key), int(cost)) for name, key, cost in items]
    for policy, _key, cost in resolved:
        if cost < 1:
            raise ValueError("cost must be at least 1")
        if cost > policy.limit:
            raise RateLimited(policy, policy.window, cost)

    with engine.begin() as conn:
        # Lock in a fixed order so two requests touching the same buckets cannot deadlock.
        for policy, key, _ in sorted(resolved, key=lambda r: (r[0].name, r[1])):
            conn.execute(text("SELECT pg_advisory_xact_lock(:ns, hashtext(:k))"), {"ns": LOCK_NAMESPACE, "k": f"{policy.name}:{key}"})
        worst: tuple[float, Policy, int, int] | None = None
        for policy, key, cost in resolved:
            rows = conn.execute(text(
                "SELECT EXTRACT(EPOCH FROM (now() - at))::float8 AS age, cost FROM rate_limit_hits "
                "WHERE bucket = :b AND key = :k AND at > now() - make_interval(secs => :w) ORDER BY at, id"),
                {"b": policy.name, "k": key, "w": policy.window}).all()
            hits = [(float(r.age), int(r.cost)) for r in rows]
            wait = retry_after_seconds(hits, policy.limit, policy.window, cost)
            if wait > 0 and (worst is None or wait > worst[0]):
                worst = (wait, policy, cost, policy.limit - sum(c for _, c in hits))
        if worst is not None:
            raise RateLimited(worst[1], math.ceil(worst[0]), worst[2], worst[3])
        ids = [conn.execute(text("INSERT INTO rate_limit_hits (bucket, key, cost) VALUES (:b, :k, :c) RETURNING id"),
                            {"b": policy.name, "k": key, "c": cost}).scalar_one() for policy, key, cost in resolved]
        _maybe_cleanup(conn)
    return ids


def release(ids: Sequence[int]) -> None:
    """Remove hits again (a sign-in whose password was right)."""
    if ids:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM rate_limit_hits WHERE id = ANY(:ids)"), {"ids": list(ids)})


def clear(name: str, key: str) -> None:
    """Forget every hit of one bucket (a user's own earlier typos once they sign in)."""
    if enabled():
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM rate_limit_hits WHERE bucket = :b AND key = :k"), {"b": name, "k": _clip(key)})


def http_error(exc: RateLimited) -> HTTPException:
    return HTTPException(429, str(exc), headers={"Retry-After": str(exc.retry_after)})


def enforce(name: str, key: str | int, cost: int = 1) -> None:
    """Count a request of the signed-in user; raise HTTP 429 with Retry-After when the limit is reached."""
    try:
        take([(name, str(key), cost)])
    except RateLimited as exc:
        log.info("Rate limit %s reached for %s (retry in %ss)", name, key, exc.retry_after)
        raise http_error(exc) from None


def login_key(email: str, ip: str | None) -> str:
    return f"{email}|{ip or 'unknown'}"
