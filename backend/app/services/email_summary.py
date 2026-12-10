# featureos:mail-summary@1.0.0
"""Summaries: the email (spec §7) and the job that builds and sends them (§8.5, §15).

* :func:`render` builds one summary: subject ``Candihub | {kind title} Summary | {date}``, then "Hello", the facts
  (email, period, total, unique count when it differs), the rows newest first (50 at most, then "And N more."), the
  "View all" button to the summary in Sent emails, and the footer. Text and HTML carry the same content; every value
  is escaped. Times are in the person's zone, 12-hour.
* :func:`run_due` is the job, once a minute from the worker, under ``pg_try_advisory_xact_lock(724006, 1)``:
  1. a row still SENDING after its lease becomes FAILED (never resent by itself);
  2. every due Summary row (oldest first, 500 a tick) gets one summary: the period ends at the latest scheduled time
     reached (one catch-up after downtime, never one per missed time); the delivery is created with the dedupe key
     ``{user}:{kind}:{end}`` and claims every unclaimed queue row of that person and kind whose event is before the
     end, in one transaction. Nothing claimed (and "Send even when nothing happened" off) → no email. Events the
     person may no longer see are dropped; a closed account's summary is SKIPPED. Then the email is sent;
  3. the last summary owed after a change from Summary to Now or Off (``flush_at``);
  4. Now emails and summaries whose next try is due (+1, +5, +15 minutes);
  5. once a day, retention: events and their queue rows 90 days after their email (or after they were stored, when
     never claimed), delivery rows after 365 days, 1,000 at a time.
  One row's error never stops the others. Two runs at the same time send one email: the lock, the dedupe key, the
  row lock and the send lease each make sure of it.
* :func:`preview` and :func:`send_test` (Email settings → Send me a test): the person's own events of the last 24
  hours, or three rows marked "Example". A test goes to the person's own address only, takes nothing from the queue
  and stores no delivery.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import tenancy
from app.config import get_settings
from app.db import session_scope
from app.models import EmailPrefEvent, EmailPrefQueue, EmailPrefSetting, User
from app.services import email_delivery, email_kinds, email_prefs, mailer
from app.services.email_schedule import Schedule, clock, next_run, zone

log = logging.getLogger("ats.email")

LOCK = (724006, 1)  # 724001 migrations, 724002 rate limits, 724003 search, 724004 perf, 724005 outgoing mail
BATCH = 500
MAX_ROWS = 50
FLUSH_GRACE = timedelta(seconds=60)  # the choice cache of other processes (≤ 60 s): their last events are included
RETENTION_KEY = "email_summary_retention"
KEEP_EVENTS = timedelta(days=90)
KEEP_DELIVERIES = timedelta(days=365)
RETENTION_BATCH = 1000
TEST_PREFIX = "TEST · "
EMPTY = "Nothing happened in this period."
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
_JUNK = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")


# ---------------------------------------------------------------- formatting
def _utc(dt: datetime) -> datetime:
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _local(dt: datetime, tz: str) -> datetime:
    return _utc(dt).astimezone(zone(tz))


def fmt_time(dt: datetime, tz: str) -> str:
    """"25 Nov 2026, 6:00 PM" in the zone."""
    d = _local(dt, tz)
    return f"{d.day} {MONTHS[d.month - 1][:3]} {d.year}, {clock(f'{d.hour:02d}:{d.minute:02d}')}"


def _day(d: Any) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def date_label(start: datetime, end: datetime, tz: str) -> str:
    """The subject's date: the local date of the period's end ("25 November 2026"); a period over several days shows
    them all ("16–22 November 2026", "30 November – 2 December 2026")."""
    last = _local(end - timedelta(microseconds=1), tz).date()
    first = _local(start, tz).date()
    if end - start <= timedelta(hours=26) or first >= last:
        return _day(last)
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}–{last.day} {MONTHS[last.month - 1]} {last.year}"
    if first.year == last.year:
        return f"{first.day} {MONTHS[first.month - 1]} – {last.day} {MONTHS[last.month - 1]} {last.year}"
    return f"{_day(first)} – {_day(last)}"


def clean_subject(subject: str) -> str:
    """No control characters or line breaks in a subject (they could add headers)."""
    return " ".join(_JUNK.sub(" ", subject or "").split())[:400]


def subject_for(kind: email_kinds.EmailKind, start: datetime, end: datetime, tz: str, test: bool = False) -> str:
    s = clean_subject(f"{mailer.PRODUCT} | {kind.title} Summary | {date_label(start, end, tz)}")
    return clean_subject(TEST_PREFIX + s) if test else s


def _first_name(user: User) -> str:
    """The first word of the stored name that has a letter in it ("..." or "-" is no name: "Hello,")."""
    for word in _JUNK.sub(" ", user.full_name or "").split():
        if any(ch.isalpha() for ch in word):
            return word[:60]
    return ""


def unique_value(kind: email_kinds.EmailKind, event: Any) -> str:
    """What makes two events "the same person" (or the same record) for the unique count."""
    if kind.unique_by == "record":
        if event.unique_key:
            return f"key:{event.unique_key}"
        if event.subject_id:
            return f"{event.subject_type}:{event.subject_id}"
        return f"event:{event.id}"
    if event.actor_user_id is not None:
        return f"user:{event.actor_user_id}"
    return f"key:{event.unique_key}" if event.unique_key else f"event:{event.id}"


def _value(column: email_kinds.Column, event: Any, tz: str) -> str:
    if column.key == "occurred_at":
        return fmt_time(event.occurred_at, tz)
    raw = (event.details or {}).get(column.key)
    return " ".join(_JUNK.sub(" ", str(raw)).split()) if raw not in (None, "") else "—"


def _base_url() -> str:
    return get_settings().public_app_url.rstrip("/")


@dataclass
class _Example:
    """A sample row for a preview or test when the person had nothing in the last 24 hours."""

    id: int
    occurred_at: datetime
    details: dict[str, str] = field(default_factory=dict)
    actor_user_id: int | None = None
    unique_key: str | None = None
    subject_type: str | None = None
    subject_id: str | None = None
    link_path: str | None = None
    company_id: int | None = None


def _examples(kind: email_kinds.EmailKind, user: User, now: datetime) -> list[_Example]:
    details = {c.key: "Example" for c in kind.columns if c.key != "occurred_at"}
    return [_Example(id=-i, occurred_at=now - timedelta(hours=i), details=dict(details), actor_user_id=user.id)
            for i in (1, 2, 3)]


# ---------------------------------------------------------------- the email
def render(kind: email_kinds.EmailKind, user: User, events: Sequence[Any], *, period_start: datetime,
           period_end: datetime, tz: str, delivery_id: int | None = None, test: bool = False,
           example: bool = False) -> tuple[str, str, str]:
    """(subject, text, html) of one summary. ``events``: what goes in, in any order (shown newest first)."""
    esc = mailer.escape
    rows = sorted(events, key=lambda e: (_utc(e.occurred_at), e.id), reverse=True)
    total = len(rows)
    unique = len({unique_value(kind, e) for e in rows})
    subject = subject_for(kind, period_start, period_end, tz, test)
    first = _first_name(user)
    hello = f"Hello {first}," if first else "Hello,"
    intro = f"Here is your “{kind.name}” summary."
    covers = f"{fmt_time(period_start, tz)} – {fmt_time(period_end, tz)} ({tz})"
    facts: list[tuple[str, str]] = [("Email", kind.name), ("Covers", covers), ("Total", str(total))]
    if unique != total:
        facts.append((f"Unique {kind.unique_label}", str(unique)))
    base = _base_url()
    view_all = f"{base}/email-settings/sent/{delivery_id}" if delivery_id is not None else f"{base}/email-settings/sent"
    settings_url = f"{base}/email-settings"
    button = f"View all {total} in {mailer.PRODUCT}"
    reason = f"You get this because “{kind.name}” is set to Summary. Change this in Email settings."
    shown = rows[:MAX_ROWS]
    more = total - len(shown)
    columns = list(kind.columns) or [email_kinds.Column("When", "occurred_at")]
    link_col = next((i for i, c in enumerate(columns) if c.key != "occurred_at"), 0)

    # ---- text
    lines = [hello, "", intro, ""] + [f"{k}: {v}" for k, v in facts] + [""]
    if example:
        lines += ["These rows are examples: nothing happened in the last 24 hours.", ""]
    if total == 0:
        lines += [EMPTY, ""]
    for e in shown:
        values = " · ".join(f"{c.label}: {_value(c, e, tz)}" for c in columns)
        link = f" ({base}{e.link_path})" if getattr(e, "link_path", None) else ""
        lines.append(f"- {values}{link}")
    if shown:
        lines.append("")
    if more > 0:
        lines += [f"And {more} more.", ""]
    if total > 0:
        lines += [f"{button}: {view_all}", ""]
    lines += [reason, settings_url]
    text_body = "\n".join(lines) + "\n"

    # ---- html
    cell = "padding:6px 8px 6px 0;border-top:1px solid #e6e6e8;vertical-align:top"
    fact_rows = "".join(f'<tr><td style="{cell};color:#56565e;width:120px">{esc(k)}</td>'
                        f'<td style="{cell};font-weight:600">{esc(v)}</td></tr>' for k, v in facts)
    parts = [f'<p style="margin:0 0 12px">{esc(hello)}</p>',
             f'<p style="margin:0 0 16px">{esc(intro)}</p>',
             f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
             f'style="margin:0 0 20px;font-size:14px;line-height:20px">{fact_rows}</table>']
    if example:
        parts.append('<p style="margin:0 0 12px;color:#56565e;font-size:14px">These rows are examples: nothing happened '
                     'in the last 24 hours.</p>')
    if total == 0:
        parts.append(f'<p style="margin:0 0 16px;color:#56565e">{esc(EMPTY)}</p>')
    if shown:
        head = "".join(f'<th align="left" style="padding:0 8px 6px 0;font-weight:600;color:#56565e;font-size:12px">'
                       f'{esc(c.label)}</th>' for c in columns)
        body = []
        for e in shown:
            cells = []
            for i, c in enumerate(columns):
                value = esc(_value(c, e, tz))
                if i == link_col and getattr(e, "link_path", None):
                    value = (f'<a href="{esc(base + e.link_path)}" style="color:#0d8a7e;text-decoration:none">'
                             f'{value}</a>')
                cells.append(f'<td style="{cell}">{value}</td>')
            body.append(f"<tr>{''.join(cells)}</tr>")
        parts.append(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                     f'style="margin:0 0 16px;font-size:14px;line-height:20px"><tr>{head}</tr>{"".join(body)}</table>')
    if more > 0:
        parts.append(f'<p style="margin:0 0 16px;color:#56565e">{esc(f"And {more} more.")}</p>')
    if total > 0:
        parts.append(f'<p style="margin:0"><a href="{esc(view_all)}" style="display:inline-block;background:#0c8276;'
                     'color:#ffffff;text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600">'
                     f'{esc(button)}</a></p>')
    html = mailer.layout(f"{kind.title} summary", "".join(parts), reason, preheader=f"Total: {total} · {covers}",
                         reason_link=("Email settings", settings_url))
    return subject, text_body, html


# ---------------------------------------------------------------- schedules
def _runs_until(s: Schedule, tz: str, after: datetime, until: datetime) -> datetime | None:
    """The latest scheduled time in (after, until]."""
    latest, t = None, after
    for _ in range(24 * 9 + 4):  # at most every hour for 8 days
        n = next_run(s, tz, t)
        if n is None or n > until:
            break
        latest = t = n
    return latest


def period_end(s: Schedule, tz: str, now: datetime, due: datetime | None) -> datetime:
    """The latest scheduled time reached: one catch-up summary after downtime, never one per missed time."""
    start = due if due is not None and now - due <= timedelta(days=8) else now - timedelta(days=8)
    latest = _runs_until(s, tz, start - timedelta(microseconds=1), now)
    return latest or due or now


def previous_run(s: Schedule, tz: str, before: datetime) -> datetime | None:
    return _runs_until(s, tz, before - timedelta(days=8), before - timedelta(microseconds=1))


def _key_time(dt: datetime) -> str:
    return _utc(dt).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------- building one summary
def _build(db: Session, user: User, kind: email_kinds.EmailKind, *, start: datetime, end: datetime, cutoff: datetime,
           tz: str, dedupe_key: str, send_when_empty: bool, now: datetime) -> int | None:
    """In the caller's transaction: create the delivery and claim the person's queued events of the kind before
    ``cutoff``. Returns the delivery id to send, or None (built by another run, empty, or the account is closed)."""
    start = min(_utc(start), _utc(end))
    delivery_id = db.execute(text(
        "INSERT INTO email_pref_deliveries (user_id, to_email, kind_key, type, period_start, period_end, time_zone, "
        "scheduled_for, status, attempts, next_attempt_at, subject, dedupe_key) "
        "VALUES (:u, :to, :k, 'CONSOLIDATED', :ps, :pe, :tz, :pe, 'PENDING', 0, :now, :s, :d) "
        "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"),
        {"u": user.id, "to": user.email, "k": kind.key, "ps": start, "pe": end, "tz": tz, "now": now,
         "s": subject_for(kind, start, end, tz), "d": dedupe_key[:200]}).scalar()
    if delivery_id is None:
        return None  # another run built it
    claimed = [int(r[0]) for r in db.execute(text(
        "UPDATE email_pref_queue q SET delivery_id = :d FROM email_pref_events e WHERE e.id = q.event_id "
        "AND q.user_id = :u AND q.kind_key = :k AND q.delivery_id IS NULL AND e.occurred_at < :cutoff "
        "RETURNING q.event_id"), {"d": delivery_id, "u": user.id, "k": kind.key, "cutoff": cutoff})]
    if not user.is_active:
        if not claimed:
            db.execute(text("DELETE FROM email_pref_deliveries WHERE id = :d"), {"d": delivery_id})
            return None
        db.execute(text("UPDATE email_pref_deliveries SET status = 'SKIPPED', skip_reason = :r, event_count = :n, "
                        "next_attempt_at = NULL, updated_at = :now WHERE id = :d"),
                   {"d": delivery_id, "r": email_delivery.ACCOUNT_CLOSED, "n": len(claimed), "now": now})
        return None
    if not kind.receivable(user):  # lost the role: nothing of this kind reaches them, not even an empty summary
        db.execute(text("DELETE FROM email_pref_deliveries WHERE id = :d"), {"d": delivery_id})  # its claims go too
        return None
    events = list(db.scalars(select(EmailPrefEvent).where(EmailPrefEvent.id.in_(claimed)))) if claimed else []
    visible = [e for e in events if kind.visible_to(user, e)]
    seen = {e.id for e in visible}
    dropped = [e.id for e in events if e.id not in seen]
    if dropped:  # about records the person may no longer see: not in their email (§8.5 step 4)
        db.execute(text("DELETE FROM email_pref_queue WHERE delivery_id = :d AND event_id = ANY(:ids)"),
                   {"d": delivery_id, "ids": dropped})
    if not visible and not send_when_empty:
        db.execute(text("DELETE FROM email_pref_deliveries WHERE id = :d"), {"d": delivery_id})
        return None
    subject, text_body, html = render(kind, user, visible, period_start=start, period_end=end, tz=tz,
                                      delivery_id=int(delivery_id))
    db.execute(text("UPDATE email_pref_deliveries SET subject = :s, body_text = :t, body_html = :h, event_count = :n, "
                    "unique_count = :q, updated_at = :now WHERE id = :d"),
               {"d": delivery_id, "s": subject, "t": text_body, "h": html, "n": len(visible),
                "q": len({unique_value(kind, e) for e in visible}), "now": now})
    return int(delivery_id)


def summarise(setting_id: int, now: datetime | None = None) -> int | None:
    """One due Summary row: build its summary, move its schedule on, then send. Returns the delivery id sent."""
    now = _utc(now or datetime.now(timezone.utc))
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        row = db.execute(select(EmailPrefSetting).where(
            EmailPrefSetting.id == setting_id, EmailPrefSetting.user_id.is_not(None),
            EmailPrefSetting.delivery == email_kinds.CONSOLIDATED, EmailPrefSetting.next_run_at <= now,
        ).with_for_update(skip_locked=True)).scalar_one_or_none()
        if row is None:
            return None  # not due any more, or another run holds it
        kind = email_kinds.get(row.kind_key)
        user = db.get(User, row.user_id)
        if kind is None or kind.important or user is None:
            log.warning("Email summaries: %s is not a kind with a choice; its schedule row is removed", row.kind_key)
            db.delete(row)
            return None
        tz = email_prefs.zone_for(db, user.id)
        schedule = Schedule.of(row)
        end = period_end(schedule, tz, now, row.next_run_at)
        start = row.period_start or row.updated_at or end
        delivery_id = _build(db, user, kind, start=start, end=end, cutoff=end, tz=tz,
                             dedupe_key=f"{user.id}:{kind.key}:{_key_time(end)}", send_when_empty=row.send_when_empty,
                             now=now)
        row.period_start = end
        row.next_run_at = next_run(schedule, tz, now)
    if delivery_id is not None:
        email_delivery.send(delivery_id, now=now)
    return delivery_id


def flush(setting_id: int, now: datetime | None = None) -> int | None:
    """The last summary owed after a change from Summary (``flush_at``): the events queued before the change (and in
    the minute after it, while other processes still had the old choice cached)."""
    now = _utc(now or datetime.now(timezone.utc))
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        row = db.execute(select(EmailPrefSetting).where(
            EmailPrefSetting.id == setting_id, EmailPrefSetting.user_id.is_not(None),
            EmailPrefSetting.flush_at <= now - FLUSH_GRACE,
        ).with_for_update(skip_locked=True)).scalar_one_or_none()
        if row is None or row.flush_at is None:
            return None
        flush_at = _utc(row.flush_at)
        kind = email_kinds.get(row.kind_key)
        user = db.get(User, row.user_id)
        delivery_id = None
        if kind is not None and not kind.important and user is not None:
            tz = email_prefs.zone_for(db, user.id)
            delivery_id = _build(db, user, kind, start=row.period_start or flush_at, end=flush_at,
                                 cutoff=flush_at + FLUSH_GRACE, tz=tz,
                                 dedupe_key=f"{user.id}:{kind.key}:{_key_time(flush_at)}", send_when_empty=False,
                                 now=now)
        row.flush_at = None
        if row.delivery != email_kinds.CONSOLIDATED:
            row.period_start = None
    if delivery_id is not None:
        email_delivery.send(delivery_id, now=now)
    return delivery_id


# ---------------------------------------------------------------- the job
def _ids(sql: str, params: dict[str, Any]) -> list[int]:
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        return [int(r[0]) for r in db.execute(text(sql), params)]


def run_due(now: datetime | None = None, stopping: Callable[[], bool] = lambda: False) -> dict[str, int] | None:
    """One tick of the job (see the module docstring). Returns what it did, or None when another process runs it."""
    now = _utc(now or datetime.now(timezone.utc))
    out = {"leasesEnded": 0, "summaries": 0, "flushed": 0, "retried": 0, "removed": 0}
    with session_scope() as lock:  # held until the tick is over, so one process runs the job at a time
        tenancy.bind(lock, tenancy.SYSTEM)
        if not lock.execute(text("SELECT pg_try_advisory_xact_lock(:a, :b)"), {"a": LOCK[0], "b": LOCK[1]}).scalar():
            return None
        try:
            out["leasesEnded"] = email_delivery.end_stale_leases(now)
        except Exception:  # noqa: BLE001
            log.exception("Email summaries: ending stale sends failed")
        for name, sql, fn in (
            ("summaries", "SELECT id FROM email_pref_settings WHERE user_id IS NOT NULL AND delivery = 'CONSOLIDATED' "
                          "AND next_run_at <= :now ORDER BY next_run_at, id LIMIT :n", summarise),
            ("flushed", "SELECT id FROM email_pref_settings WHERE user_id IS NOT NULL AND flush_at <= :due "
                        "ORDER BY flush_at, id LIMIT :n", flush),
        ):
            try:
                ids = _ids(sql, {"now": now, "due": now - FLUSH_GRACE, "n": BATCH})
            except Exception:  # noqa: BLE001
                log.exception("Email summaries: reading the due rows failed")
                continue
            for sid in ids:
                if stopping():
                    return out
                try:
                    if fn(sid, now) is not None:
                        out[name] += 1
                except Exception:  # noqa: BLE001 - one row's error never stops the others
                    log.exception("Email summaries: schedule row %s failed", sid)
        try:
            due = email_delivery.due_ids(now, BATCH)
        except Exception:  # noqa: BLE001
            log.exception("Email summaries: reading the emails to try again failed")
            due = []
        for did in due:
            if stopping():
                return out
            result = email_delivery.send_logged(did, due_only=True, now=now)
            if result is not None and result.status != "BUSY":
                out["retried"] += 1
        try:
            today = now.date().isoformat()
            if lock.execute(text("SELECT value FROM app_meta WHERE key = :k"), {"k": RETENTION_KEY}).scalar() != today:
                lock.execute(text("INSERT INTO app_meta (key, value) VALUES (:k, :v) "
                                  "ON CONFLICT (key) DO UPDATE SET value = :v"), {"k": RETENTION_KEY, "v": today})
                out["removed"] = apply_retention(now, stopping)
        except Exception:  # noqa: BLE001
            log.exception("Email summaries: retention failed")
    return out


def apply_retention(now: datetime | None = None, stopping: Callable[[], bool] = lambda: False) -> int:
    """Events (with their queue rows) 90 days after their email, or after they were stored when never claimed;
    delivery rows after 365 days. 1,000 at a time."""
    now = _utc(now or datetime.now(timezone.utc))
    removed = 0
    for sql, cutoff in (
        ("DELETE FROM email_pref_events WHERE id IN (SELECT e.id FROM email_pref_events e WHERE e.created_at < :c "
         "AND NOT EXISTS (SELECT 1 FROM email_pref_queue q JOIN email_pref_deliveries d ON d.id = q.delivery_id "
         "WHERE q.event_id = e.id AND COALESCE(d.sent_at, d.updated_at) >= :c) ORDER BY e.id LIMIT :n)",
         now - KEEP_EVENTS),
        ("DELETE FROM email_pref_deliveries WHERE id IN (SELECT id FROM email_pref_deliveries WHERE created_at < :c "
         "ORDER BY id LIMIT :n)", now - KEEP_DELIVERIES),
    ):
        while not stopping():
            with session_scope() as db:
                tenancy.bind(db, tenancy.SYSTEM)
                n = int(db.execute(text(sql), {"c": cutoff, "n": RETENTION_BATCH}).rowcount or 0)
            removed += n
            if n < RETENTION_BATCH:
                break
    if removed:
        log.info("Email summaries: retention removed %s rows", removed)
    return removed


# ---------------------------------------------------------------- preview and test (Email settings)
def _recent(db: Session, user: User, kind: email_kinds.EmailKind, since: datetime) -> list[EmailPrefEvent]:
    events = list(db.scalars(
        select(EmailPrefEvent).join(EmailPrefQueue, EmailPrefQueue.event_id == EmailPrefEvent.id)
        .where(EmailPrefQueue.user_id == user.id, EmailPrefQueue.kind_key == kind.key,
               EmailPrefEvent.occurred_at >= since)
        .order_by(EmailPrefEvent.occurred_at.desc(), EmailPrefEvent.id.desc()).limit(1000)))
    return [e for e in events if kind.visible_to(user, e)]


def _sample(db: Session, user: User, kind: email_kinds.EmailKind, schedule: Schedule, tz: str,
            test: bool) -> tuple[str, str, str, bool]:
    now = datetime.now(timezone.utc)
    end = next_run(schedule, tz, now) or now
    start = previous_run(schedule, tz, end) or end - timedelta(days=1)
    events: list[Any] = _recent(db, user, kind, now - timedelta(hours=24))
    example = not events
    if example:
        events = _examples(kind, user, now)
    subject, text_body, html = render(kind, user, events, period_start=start, period_end=end, tz=tz, test=test,
                                      example=example)
    return subject, text_body, html, example


def preview(db: Session, user: User, kind: email_kinds.EmailKind, schedule: Schedule, tz: str) -> dict[str, Any]:
    """The summary this schedule would send next, with the person's events of the last 24 hours (or examples).
    Returns {"subject", "html", "example"}; the API adds "to"."""
    subject, _text, html, example = _sample(db, user, kind, schedule, tz, test=False)
    return {"subject": subject, "html": html, "example": example}


def send_test(db: Session, user: User, kind: email_kinds.EmailKind, schedule: Schedule, tz: str) -> None:
    """The same email with "TEST · " in front of the subject, to the signed-in person's own address. Takes nothing
    from the queue and stores no delivery. Raises mailer.MailError when it cannot be sent."""
    subject, text_body, html, _example = _sample(db, user, kind, schedule, tz, test=True)
    mailer.send_now(user.email, subject, text_body, html, kind=kind.key, test=True)

