# featureos:mail-summary@1.0.0
"""The gate: the one place that reads a person's choice before an email leaves (spec §8, Appendix B).

It sits inside ``mailer.send_now`` and ``mailer.send_detached`` (the only two ways product mail is sent; ``deliver``
stays the raw transport), so no send can miss it. :func:`route` decides, in this order:

1. An important kind (sign-in codes, export links) or a test → send now, reading nothing: no settings, no cache, no
   database. A broken settings table can never hold back a sign-in code (§8.2).
2. No kind key (or one the catalogue does not know) → send now, and one warning line, so it gets one.
3. No recipient account, an unknown or closed account, or one that cannot receive the kind → send now, as today.
4. The person's choice for the kind (own row → "Default for everyone" → the mode; cached for at most 60 seconds per
   process, :func:`invalidate` clears it):
   * Now: the event, the person's queue row and an IMMEDIATE delivery (the message stored) in one transaction; the
     caller then sends that delivery (app/services/email_delivery.py), so Sent emails lists it. A retried send of the
     same event finds the delivery already there and sends nothing a second time.
   * Summary: the event and the queue row in one transaction; no email. A person on Summary by default gets their
     schedule row (is_own = false) with their first event.
   * Off: nothing is stored and nothing is sent.
5. Anything that goes wrong while reading or writing → send now, as today, and one error line (§8.4).

Events hold only what the single email showed (§17): never a code, link token, password, IP address or browser text.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import tenancy
from app.db import session_scope
from app.models import EmailPrefSetting, User
from app.services import email_kinds, email_prefs
from app.services.email_schedule import Schedule, next_run

log = logging.getLogger("ats.email")

CACHE_SECONDS = 60.0
DETAILS_MAX_BYTES = 2048
RETRY_SAFETY = timedelta(minutes=1)  # a Now delivery whose first try never happened is sent by the job after this


@dataclass
class EventIn:
    """One activity that would have been one email. ``dedupe_key`` comes from the activity (``comment:{id}``), never
    from the current time: the same activity submitted twice is one event. ``details`` are the values the single
    email showed, as plain text (at most 2 KB)."""

    dedupe_key: str
    occurred_at: datetime
    details: dict[str, str] = field(default_factory=dict)
    actor_user_id: int | None = None
    company_id: int | None = None
    subject_type: str | None = None
    subject_id: str | None = None
    unique_key: str | None = None
    link_path: str | None = None


@dataclass(frozen=True)
class Decision:
    """``send``: send the message now as today. ``handled``: nothing more to do (queued, Off, or already sent).
    ``delivery``: send the stored IMMEDIATE delivery ``delivery_id`` through email_delivery."""

    action: Literal["send", "handled", "delivery"]
    delivery_id: int | None = None


SEND = Decision("send")
HANDLED = Decision("handled")


# ---------------------------------------------------------------- the choice cache
_cache: dict[tuple[int, str], tuple[float, email_prefs.Effective]] = {}
_cache_lock = threading.Lock()
_generation = 0


def invalidate(user_id: int | None = None) -> None:
    """Forget cached choices: one person's, or everyone's (None). Called after every save of own settings and of
    "Default for everyone"."""
    global _generation
    with _cache_lock:
        _generation += 1
        if user_id is None:
            _cache.clear()
        else:
            for key in [k for k in _cache if k[0] == user_id]:
                del _cache[key]


def _choice(db: Session, user_id: int, kind: email_kinds.EmailKind) -> email_prefs.Effective:
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get((user_id, kind.key))
        if hit is not None and now - hit[0] < CACHE_SECONDS:
            return hit[1]
        generation = _generation
    value = email_prefs.effective(db, user_id, kind)
    with _cache_lock:
        if generation == _generation:  # not stored when a save cleared the cache meanwhile
            _cache[(user_id, kind.key)] = (now, value)
    return value


# ---------------------------------------------------------------- the gate
def route(kind: str | None, to: str, user_id: int | None, event: EventIn | None, test: bool, *,
          subject: str = "", text_body: str = "", html: str = "", where: str = "") -> Decision:
    """What to do with one email to one address. Never raises."""
    k = email_kinds.get(kind)
    if test or (k is not None and k.important):
        return SEND  # first line: reads nothing (§8.2)
    if k is None:
        log.warning("An email was sent without a kind key%s%s; give it one (app/services/email_kinds.py)",
                     f" ({kind!r} is not in the catalogue)" if kind else "", f" at {where}" if where else "")
        return SEND
    if user_id is None:
        return SEND
    try:
        return _route(k, to, user_id, event, subject, text_body, html)
    except Exception:  # noqa: BLE001 - the gate never holds back an email: send now, as before it existed (§8.4)
        log.error("The email gate failed for %s; the email is sent now", k.key, exc_info=True)
        return SEND


def _route(kind: email_kinds.EmailKind, to: str, user_id: int, event: EventIn | None, subject: str, text_body: str,
           html: str) -> Decision:
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        user = db.get(User, user_id)
        if user is None or not user.is_active or not kind.receivable(user):
            return SEND
        choice = _choice(db, user_id, kind)
        if choice.delivery == email_kinds.DISABLED:
            return HANDLED
        if event is None:
            log.warning("An email of kind %s was sent without its event; it is sent now", kind.key)
            return SEND
        if choice.delivery == email_kinds.CONSOLIDATED:
            event_id = _store_event(db, kind, event)
            db.execute(text("INSERT INTO email_pref_queue (event_id, user_id, kind_key) VALUES (:e, :u, :k) "
                            "ON CONFLICT (event_id, user_id) DO NOTHING"), {"e": event_id, "u": user_id, "k": kind.key})
            _ensure_schedule(db, user_id, kind, choice, event.occurred_at, now)
            return HANDLED
        # Now: the event, the queue row and the delivery, so Sent emails lists it.
        event_id = _store_event(db, kind, event)
        delivery_id = db.execute(text(
            "INSERT INTO email_pref_deliveries (user_id, to_email, kind_key, type, event_count, unique_count, "
            "scheduled_for, status, attempts, next_attempt_at, subject, body_text, body_html, dedupe_key) "
            "VALUES (:u, :to, :k, 'IMMEDIATE', 1, 1, :now, 'PENDING', 0, :next, :s, :t, :h, :d) "
            "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"),
            {"u": user_id, "to": to, "k": kind.key, "now": now, "next": now + RETRY_SAFETY, "s": subject, "t": text_body,
             "h": html, "d": _now_key(user_id, event.dedupe_key)}).scalar()
        if delivery_id is None:
            return HANDLED  # this event already went to this person: a retried send sends nothing twice
        queued = db.execute(text("INSERT INTO email_pref_queue (event_id, user_id, kind_key, delivery_id) "
                                 "VALUES (:e, :u, :k, :d) ON CONFLICT (event_id, user_id) DO NOTHING RETURNING id"),
                            {"e": event_id, "u": user_id, "k": kind.key, "d": delivery_id}).scalar()
        if queued is None:  # queued before (under Summary): it goes out now unless an email already took it
            queued = db.execute(text("UPDATE email_pref_queue SET delivery_id = :d WHERE event_id = :e AND user_id = :u "
                                     "AND delivery_id IS NULL RETURNING id"),
                                {"e": event_id, "u": user_id, "d": delivery_id}).scalar()
        if queued is None:
            db.execute(text("DELETE FROM email_pref_deliveries WHERE id = :d"), {"d": delivery_id})
            return HANDLED
        return Decision("delivery", int(delivery_id))


def _now_key(user_id: int, event_key: str) -> str:
    key = f"now:{user_id}:{event_key}"
    return key[:200]


def clean_details(details: dict[str, str] | None) -> dict[str, str]:
    """Plain-text values, cut so the whole stays under 2 KB."""
    out: dict[str, str] = {}
    for k, v in (details or {}).items():
        out[str(k)[:40]] = " ".join(str(v if v is not None else "").split())[:300]
    while out and len(json.dumps(out, ensure_ascii=False).encode()) > DETAILS_MAX_BYTES - 64:
        longest = max(out, key=lambda key: len(out[key]))
        if len(out[longest]) <= 20:
            break
        out[longest] = out[longest][: len(out[longest]) // 2] + "…"
    return out


def _store_event(db: Session, kind: email_kinds.EmailKind, event: EventIn) -> int:
    """Insert the event, or reuse the one already stored with the same dedupe key. Returns its id."""
    occurred = event.occurred_at if event.occurred_at.tzinfo else event.occurred_at.replace(tzinfo=timezone.utc)
    link = event.link_path if event.link_path and event.link_path.startswith("/") else None
    return int(db.execute(text(
        "INSERT INTO email_pref_events (kind_key, company_id, occurred_at, actor_user_id, subject_type, subject_id, "
        "unique_key, details, link_path, dedupe_key) "
        "VALUES (:k, :c, :o, :a, :st, :si, :uk, CAST(:d AS jsonb), :l, :key) "
        "ON CONFLICT (dedupe_key) DO UPDATE SET dedupe_key = EXCLUDED.dedupe_key RETURNING id"),
        {"k": kind.key, "c": event.company_id, "o": occurred, "a": event.actor_user_id,
         "st": (event.subject_type or None) and event.subject_type[:40],
         "si": (event.subject_id or None) and str(event.subject_id)[:80],
         "uk": (event.unique_key or None) and event.unique_key[:200],
         "d": json.dumps(clean_details(event.details), ensure_ascii=False), "l": link and link[:500],
         "key": event.dedupe_key[:200]}).scalar_one())


def _ensure_schedule(db: Session, user_id: int, kind: email_kinds.EmailKind, choice: email_prefs.Effective,
                     occurred_at: datetime, now: datetime) -> None:
    """The person's schedule row must be running for a queued event to go out. On Summary by default with no row
    yet: create it (is_own = false, the default's schedule) with the first event. A row on Summary that is not
    running (no next run) is started, so nothing queued can get stuck."""
    row = db.execute(select(EmailPrefSetting).where(EmailPrefSetting.user_id == user_id,
                                                     EmailPrefSetting.kind_key == kind.key).with_for_update()).scalar_one_or_none()
    if row is not None and row.delivery == email_kinds.CONSOLIDATED and row.next_run_at is not None:
        return
    zone = email_prefs.zone_for(db, user_id)
    start = min(occurred_at if occurred_at.tzinfo else occurred_at.replace(tzinfo=timezone.utc), now)
    if row is None:
        if choice.source == "own":  # own rows are made by the settings page; nothing to create here
            return
        s = choice.schedule
        db.execute(text(
            "INSERT INTO email_pref_settings (user_id, kind_key, delivery, frequency, every_hours, time_of_day, weekdays, "
            "send_when_empty, is_own, period_start, next_run_at) "
            "VALUES (:u, :k, 'CONSOLIDATED', :f, :h, :t, CAST(:w AS smallint[]), :e, false, :ps, :n) "
            "ON CONFLICT (user_id, kind_key) WHERE user_id IS NOT NULL DO NOTHING"),
            {"u": user_id, "k": kind.key, "f": s.frequency, "h": s.every_hours, "t": s.time_of_day,
             "w": list(s.weekdays), "e": choice.send_when_empty, "ps": start, "n": next_run(s, zone, now)})
        return
    if row.delivery != email_kinds.CONSOLIDATED:
        if row.is_own:
            return  # the choice read says Summary but the own row does not: a save is on its way; the cache follows
        # A row the job made from the default, while the default says Summary again: take the default's schedule.
        s = choice.schedule
        row.delivery, row.frequency, row.every_hours, row.time_of_day = (email_kinds.CONSOLIDATED, s.frequency,
                                                                         s.every_hours, s.time_of_day)
        row.weekdays, row.send_when_empty = list(s.weekdays), choice.send_when_empty
    row.period_start = row.period_start or start
    row.next_run_at = next_run(Schedule.of(row), zone, now)
    db.flush()
