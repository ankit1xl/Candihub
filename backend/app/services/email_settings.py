# featureos:mail-summary@1.0.0
"""Email settings: what the screen reads and saves (spec §6.2, §6.7–§6.9, §10, §11, §12, §14, §16, §17).

* Every call acts on the signed-in person. Another person's sent email is "not found" (404), unless the reader is
  the top admin (super admin), who also owns "Default for everyone" and may list everyone's sent emails.
* Saving runs in ONE transaction and applies §10 through the schedule rows' own fields, which the summary jobs
  (app/services/email_summary.py) then act on:
    - Summary → Now / Off: ``flush_at = now`` (one last summary is owed), ``next_run_at = NULL``.
    - Summary → another schedule or time zone: ``next_run_at`` recomputed, ``period_start`` kept.
    - Now / Off → Summary: ``period_start = now``, ``next_run_at`` = the next run.
    - Default for everyone changed: every schedule row made from the default (``is_own = false``) is handled the
      same way; rows a person saved as their own are never touched.
* Two saves at once cannot create duplicate rows: the person's row (or, for the default, its app_settings row) is
  locked first, and rows are created with ON CONFLICT DO NOTHING against the unique indexes and then read again
  under FOR UPDATE, so a row the email gate creates at the same moment is picked up, not duplicated.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import AppSetting, Company, EmailPrefDelivery, EmailPrefEvent, EmailPrefPerson, EmailPrefQueue
from app.models import EmailPrefSetting, User
from app.services import email_delivery, email_kinds, email_prefs, mailer
from app.services.email_kinds import CONSOLIDATED, EmailKind
from app.services.email_schedule import (DELIVERIES, MESSAGES, Schedule, canonical, clock, next_run,
                                         next_runs, schedule_errors, valid_zone, words, zone)

PAGE_SIZE = 25
EVENTS_PAGE_SIZE = 25
MAX_QUERY = 200
TYPES = ("IMMEDIATE", "CONSOLIDATED")
STATUSES = ("PENDING", "SENT", "RETRYING", "FAILED", "SKIPPED")
NOT_FOUND_TEXT = "This email is no longer available."
NOT_ALLOWED_TEXT = MESSAGES["delivery"]  # "This email cannot be changed."
FORBIDDEN_TEXT = "You do not have permission to perform this action"
ALREADY_SENT_TEXT = "This email has already been sent."
_SCHEDULE_FIELDS = ("frequency", "everyHours", "timeOfDay", "weekdays", "sendWhenEmpty")


class SettingsError(Exception):
    """A request the screen made that cannot be done; becomes ``{detail, code, fields?}`` with ``status``."""

    def __init__(self, status: int, code: str, detail: str, fields: dict[str, str] | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.fields = status, code, detail, fields or {}

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"detail": self.detail, "code": self.code}
        if self.fields:
            out["fields"] = self.fields
        return out


def invalid(fields: dict[str, str]) -> SettingsError:
    first = next(iter(fields.values()), "Check the highlighted fields.")
    return SettingsError(422, "INVALID", first, fields)


def not_found() -> SettingsError:
    return SettingsError(404, "NOT_FOUND", NOT_FOUND_TEXT)


def forbidden() -> SettingsError:
    return SettingsError(403, "FORBIDDEN", FORBIDDEN_TEXT)


def is_top_admin(user: User) -> bool:
    return user.role == email_kinds.TOP_ADMIN


def iso(dt: datetime | None) -> str | None:
    """UTC, ISO 8601 with "Z" (what the screen parses)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- reading
@dataclass(frozen=True)
class Choice:
    """One kind's values as stored or sent: delivery, schedule and "send even when nothing happened"."""

    delivery: str
    schedule: Schedule
    send_when_empty: bool

    @staticmethod
    def of(row: EmailPrefSetting) -> "Choice":
        return Choice(row.delivery, Schedule.of(row), bool(row.send_when_empty))

    @staticmethod
    def of_effective(e: email_prefs.Effective) -> "Choice":
        return Choice(e.delivery, e.schedule, e.send_when_empty)

    def compact(self) -> str:
        """For the audit log: "Now", "Off" or "Summary", then the schedule (kept even when not on Summary)."""
        label = {"IMMEDIATE": "Now", "CONSOLIDATED": "Summary", "DISABLED": "Off"}.get(self.delivery, self.delivery)
        return f"{label}; {words(self.schedule)}" + ("; even when empty" if self.send_when_empty else "")


def _choice_json(key: str, c: Choice) -> dict[str, Any]:
    s = c.schedule
    return {"key": key, "delivery": c.delivery, "frequency": s.frequency, "everyHours": s.every_hours,
            "timeOfDay": s.time_of_day, "weekdays": sorted(set(s.weekdays)), "sendWhenEmpty": c.send_when_empty}


def _kind_json(kind: EmailKind, eff: email_prefs.Effective, tz: str, now: datetime) -> dict[str, Any]:
    runs = next_runs(eff.schedule, tz, now, 3) if eff.delivery == CONSOLIDATED else []
    return {**email_kinds.describe(kind), **_choice_json(kind.key, Choice.of_effective(eff)), "source": eff.source,
            "nextRuns": [iso(r) for r in runs]}


def person_zone(db: Session, user_id: int) -> str | None:
    p = email_prefs.person(db, user_id)
    return canonical(p.time_zone) if p is not None and valid_zone(p.time_zone) else None


def settings_view(db: Session, user: User) -> dict[str, Any]:
    """GET /email-settings: the kinds this person can receive, with what applies and the next three summaries."""
    kinds = email_kinds.ordinary(user)
    eff = email_prefs.effective_all(db, user.id, kinds)
    tz = email_prefs.zone_for(db, user.id)
    p = email_prefs.person(db, user.id)
    now = _now()
    return {
        "product": mailer.PRODUCT,
        "email": user.email,
        "isTopAdmin": is_top_admin(user),
        "timeZone": person_zone(db, user.id),
        "hasOwnSettings": bool(p is not None and p.has_own_settings),
        "kinds": [_kind_json(k, eff[k.key], tz, now) for k in kinds],
        "important": [{"key": k.key, "name": k.name, "description": k.description} for k in email_kinds.important(user)],
    }


def people_on_default(db: Session) -> int:
    """Active accounts that never saved their own choices: "Default for everyone" applies to them."""
    own = select(EmailPrefPerson.user_id).where(EmailPrefPerson.user_id == User.id,
                                                EmailPrefPerson.has_own_settings.is_(True))
    return int(db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True), ~own.exists())) or 0)


def default_view(db: Session) -> dict[str, Any]:
    """GET /email-settings/default (top admin): every kind with a choice, the default's own zone, people on it."""
    kinds = email_kinds.every_ordinary()
    eff = email_prefs.effective_all(db, None, kinds)
    dz = email_prefs.default_zone(db)
    tz = dz or email_prefs.FALLBACK_ZONE
    now = _now()
    return {"product": mailer.PRODUCT, "timeZone": dz, "peopleOnDefault": people_on_default(db),
            "kinds": [_kind_json(k, eff[k.key], tz, now) for k in kinds]}


def recommended(kinds: Iterable[EmailKind]) -> dict[str, Any]:
    """What "Use recommended settings" fills in: the recommended choice, daily at 6:00 PM. Nothing is saved."""
    return {"kinds": [_choice_json(k.key, Choice(email_kinds.recommended_delivery(k), Schedule(), False)) for k in kinds]}


# ---------------------------------------------------------------- validation (§16)
def parse_zone(raw: Any, field: str = "timeZone") -> tuple[str | None, dict[str, str]]:
    if not valid_zone(raw):
        return None, {field: MESSAGES["timeZone"]}
    return canonical(raw), {}


def parse_schedule(raw: dict[str, Any], consolidated: bool, prefix: str = "") -> tuple[Choice | None, dict[str, str]]:
    """A schedule (and "send even when nothing happened") from the API's camelCase fields, with field errors."""
    errors = {f"{prefix}{k}": v for k, v in schedule_errors(raw, consolidated).items()}
    swe = raw.get("sendWhenEmpty", False)
    if not isinstance(swe, bool):
        errors[f"{prefix}sendWhenEmpty"] = "Choose on or off."
    if errors:
        return None, errors
    s = Schedule(raw["frequency"], int(raw["everyHours"]), raw["timeOfDay"], tuple(sorted(set(raw["weekdays"]))))
    return Choice(str(raw.get("delivery") or "IMMEDIATE"), s, swe), {}


def parse_save(body: Any, kinds: list[EmailKind]) -> tuple[str, dict[str, Choice]]:
    """Check a SettingsSave against the kinds the saver may set. Raises 409 NOT_ALLOWED for an important kind or a
    choice the kind does not allow, 422 INVALID (with every field error) for anything else."""
    if not isinstance(body, dict):
        raise invalid({"kinds": "Send the settings as an object."})
    items = body.get("kinds")
    if not isinstance(items, list) or len(items) > 100:
        raise invalid({"kinds": "Send the emails as a list."})
    allowed_kinds = {k.key: k for k in kinds}
    errors: dict[str, str] = {}
    conflicts: dict[str, str] = {}
    out: dict[str, Choice] = {}
    zone_name, zerr = parse_zone(body.get("timeZone"))
    errors.update(zerr)
    for i, raw in enumerate(items):
        p = f"kinds.{i}."
        if not isinstance(raw, dict):
            errors[f"{p}key"] = MESSAGES["key"]
            continue
        key = raw.get("key")
        known = email_kinds.get(key) if isinstance(key, str) else None
        if known is not None and known.important:
            conflicts[f"{p}key"] = NOT_ALLOWED_TEXT
            continue
        kind = allowed_kinds.get(key) if isinstance(key, str) else None
        if kind is None or key in out:
            errors[f"{p}key"] = MESSAGES["key"]
            continue
        delivery = raw.get("delivery")
        if delivery not in DELIVERIES:
            errors[f"{p}delivery"] = MESSAGES["delivery"]
            continue
        if delivery not in kind.allowed:
            conflicts[f"{p}delivery"] = NOT_ALLOWED_TEXT
            continue
        choice, serr = parse_schedule(raw, delivery == CONSOLIDATED, p)
        if serr:
            errors.update(serr)
            continue
        assert choice is not None
        out[key] = Choice(delivery, choice.schedule, choice.send_when_empty)
    if conflicts:
        raise SettingsError(409, "NOT_ALLOWED", NOT_ALLOWED_TEXT, conflicts)
    if errors:
        raise invalid(errors)
    assert zone_name is not None
    return zone_name, out


# ---------------------------------------------------------------- §10 on one schedule row
def _unclaimed_since(db: Session, user_id: int, kind_key: str) -> datetime | None:
    """The time of the oldest event still waiting in this person's queue for this kind, if any."""
    return db.scalar(select(func.min(EmailPrefEvent.occurred_at)).select_from(EmailPrefQueue)
                     .join(EmailPrefEvent, EmailPrefEvent.id == EmailPrefQueue.event_id)
                     .where(EmailPrefQueue.user_id == user_id, EmailPrefQueue.kind_key == kind_key,
                            EmailPrefQueue.delivery_id.is_(None)))


def apply_change(db: Session, row: EmailPrefSetting, new: Choice, old_zone: str, new_zone: str, now: datetime) -> None:
    """Store ``new`` on ``row`` and set period_start / next_run_at / flush_at by §10 (the row's current values are
    the "before")."""
    old = Choice.of(row)
    was_summary = old.delivery == CONSOLIDATED
    if new.delivery == CONSOLIDATED:
        if was_summary and row.period_start is not None:
            # Summary → Summary: queued events stay for the next summary; only the times move.
            if old.schedule != new.schedule or old_zone != new_zone or row.next_run_at is None:
                row.next_run_at = next_run(new.schedule, new_zone, now)
        elif row.flush_at is not None and row.period_start is not None:
            # Back to Summary before the owed last summary went out: the events before it simply wait for the next
            # summary of the same period (nothing is lost, nothing is sent twice).
            row.flush_at = None
            row.next_run_at = next_run(new.schedule, new_zone, now)
        else:
            # Now / Off → Summary: the period starts when saved.
            row.period_start = now
            row.next_run_at = next_run(new.schedule, new_zone, now)
    else:
        if was_summary:
            waiting = _unclaimed_since(db, row.user_id, row.kind_key) if row.user_id is not None else None
            if row.period_start is not None or waiting is not None:
                row.flush_at = now  # one last summary is owed (the flush job sends it, then clears period_start)
                if row.period_start is None:
                    row.period_start = waiting
            else:
                row.period_start = None
        row.next_run_at = None
    row.delivery = new.delivery
    row.frequency = new.schedule.frequency
    row.every_hours = new.schedule.every_hours
    row.time_of_day = new.schedule.time_of_day
    row.weekdays = list(new.schedule.weekdays)
    row.send_when_empty = new.send_when_empty
    row.updated_at = now


def _rezone(row: EmailPrefSetting, old_zone: str, new_zone: str, now: datetime) -> None:
    """A time zone change: every next summary moves to the new zone; nothing queued is touched."""
    if old_zone != new_zone and row.delivery == CONSOLIDATED and row.period_start is not None:
        row.next_run_at = next_run(Schedule.of(row), new_zone, now)
        row.updated_at = now


def _person_rows(db: Session, user_id: int) -> dict[str, EmailPrefSetting]:
    return {r.kind_key: r for r in db.scalars(
        select(EmailPrefSetting).where(EmailPrefSetting.user_id == user_id).order_by(EmailPrefSetting.kind_key)
        .with_for_update().execution_options(populate_existing=True))}


def _insert_missing(db: Session, user_id: int, missing: dict[str, Choice], now: datetime) -> None:
    """Rows for kinds the person has none for, holding the values that applied until now (the "before" of §10).
    ON CONFLICT DO NOTHING: a row the gate created meanwhile wins and is read back under lock."""
    for key, c in missing.items():
        db.execute(pg_insert(EmailPrefSetting).values(
            user_id=user_id, kind_key=key, delivery=c.delivery, frequency=c.schedule.frequency,
            every_hours=c.schedule.every_hours, time_of_day=c.schedule.time_of_day, weekdays=list(c.schedule.weekdays),
            send_when_empty=c.send_when_empty, is_own=False, created_at=now, updated_at=now,
        ).on_conflict_do_nothing(index_elements=["user_id", "kind_key"], index_where=EmailPrefSetting.user_id.isnot(None)))


# ---------------------------------------------------------------- saving own settings
def save_own(db: Session, user: User, body: Any) -> dict[str, Any]:
    """PUT /email-settings. Returns the audit details (the kinds that changed); the caller commits."""
    kinds = email_kinds.ordinary(user)
    new_zone, chosen = parse_save(body, kinds)
    now = _now()
    # The person's row first, locked: two saves of the same person run one after the other.
    db.execute(pg_insert(EmailPrefPerson).values(user_id=user.id, has_own_settings=False, created_at=now, updated_at=now)
               .on_conflict_do_nothing(index_elements=["user_id"]))
    person = db.scalars(select(EmailPrefPerson).where(EmailPrefPerson.user_id == user.id).with_for_update()
                        .execution_options(populate_existing=True)).one()
    old_zone = email_prefs.zone_for(db, user.id)
    before = email_prefs.effective_all(db, user.id, kinds)
    rows = _person_rows(db, user.id)
    missing = {k.key: Choice.of_effective(before[k.key]) for k in kinds if k.key not in rows}
    if missing:
        _insert_missing(db, user.id, missing, now)
        rows = _person_rows(db, user.id)

    changed: dict[str, dict[str, str]] = {}
    for k in kinds:
        row = rows[k.key]
        old_choice = Choice.of_effective(before[k.key])
        new = chosen.get(k.key, old_choice)
        if not row.is_own:
            row.is_own = True  # a schedule row made from the default becomes the person's own, keeping its period
        apply_change(db, row, new, old_zone, new_zone, now)
        if new != old_choice:
            changed[k.key] = {"from": old_choice.compact(), "to": new.compact()}
    seen = {k.key for k in kinds}
    for key, row in rows.items():  # kinds the person cannot receive today keep their choice, in the new zone
        if key not in seen:
            _rezone(row, old_zone, new_zone, now)

    person.time_zone = new_zone
    person.has_own_settings = True
    person.updated_at = now
    db.flush()
    return {"kinds": changed, "timeZoneChanged": old_zone != new_zone}


# ---------------------------------------------------------------- saving the default for everyone
def _lock_default(db: Session, now: datetime) -> AppSetting:
    db.execute(pg_insert(AppSetting).values(key=email_prefs.DEFAULT_KEY, value={}, updated_at=now)
               .on_conflict_do_nothing(index_elements=["key"]))
    return db.scalars(select(AppSetting).where(AppSetting.key == email_prefs.DEFAULT_KEY).with_for_update()
                      .execution_options(populate_existing=True)).one()


def save_default(db: Session, admin: User, body: Any) -> dict[str, Any]:
    """PUT /email-settings/default. Returns the audit details; the caller commits."""
    kinds = email_kinds.every_ordinary()
    new_zone, chosen = parse_save(body, kinds)
    now = _now()
    setting = _lock_default(db, now)
    old_default_zone = email_prefs.default_zone(db)
    before = email_prefs.effective_all(db, None, kinds)
    rows = email_prefs.default_rows(db)
    news: dict[str, Choice] = {}
    audit_kinds: dict[str, dict[str, str]] = {}
    for k in kinds:
        old = Choice.of_effective(before[k.key])
        new = chosen.get(k.key, old)
        news[k.key] = new
        audit_kinds[k.key] = {"from": old.compact(), "to": new.compact()}
        values = dict(delivery=new.delivery, frequency=new.schedule.frequency, every_hours=new.schedule.every_hours,
                      time_of_day=new.schedule.time_of_day, weekdays=list(new.schedule.weekdays),
                      send_when_empty=new.send_when_empty, is_own=True, period_start=None, next_run_at=None,
                      flush_at=None, updated_at=now)
        if k.key in rows:
            for name, value in values.items():
                setattr(rows[k.key], name, value)
        else:
            db.execute(pg_insert(EmailPrefSetting).values(user_id=None, kind_key=k.key, created_at=now, **values)
                       .on_conflict_do_update(index_elements=["kind_key"], index_where=EmailPrefSetting.user_id.is_(None),
                                              set_=values))
    setting.value = {"timeZone": new_zone}
    setting.updated_by = admin.id
    setting.updated_at = now

    # Everyone on the default: their schedule rows made from it (is_own = false) follow it, by §10. People whose own
    # zone is unknown use the default's zone, so a zone change moves their next summaries.
    zones = {p.user_id: p.time_zone for p in db.scalars(select(EmailPrefPerson))}
    old_fallback = old_default_zone or email_prefs.FALLBACK_ZONE

    def zones_of(user_id: int) -> tuple[str, str]:
        own = zones.get(user_id)
        if valid_zone(own):
            z = canonical(own)  # type: ignore[arg-type]
            return z, z
        return old_fallback, new_zone

    followers = db.scalars(select(EmailPrefSetting).where(
        EmailPrefSetting.user_id.isnot(None),
        or_(EmailPrefSetting.is_own.is_(False),
            and_(EmailPrefSetting.delivery == CONSOLIDATED, ~select(EmailPrefPerson.user_id).where(
                EmailPrefPerson.user_id == EmailPrefSetting.user_id, EmailPrefPerson.time_zone.isnot(None)).exists())))
        .order_by(EmailPrefSetting.user_id, EmailPrefSetting.kind_key).with_for_update()
        .execution_options(populate_existing=True)).all()
    for row in followers:
        old_zone, zone_now = zones_of(row.user_id)  # type: ignore[arg-type]
        if not row.is_own and row.kind_key in news:
            apply_change(db, row, news[row.kind_key], old_zone, zone_now, now)
        else:
            _rezone(row, old_zone, zone_now, now)
    db.flush()
    details: dict[str, Any] = {"kinds": audit_kinds,
                               "changed": [k for k, v in audit_kinds.items() if v["from"] != v["to"]],
                               "peopleOnDefault": people_on_default(db)}
    if old_default_zone != new_zone:
        details["timeZone"] = {"from": old_default_zone, "to": new_zone}
    return details


# ---------------------------------------------------------------- one kind for "Send me a test" and the preview
def test_kind(user: User, key: str) -> EmailKind:
    kind = email_kinds.get(key)
    if kind is None:
        raise SettingsError(404, "NOT_FOUND", MESSAGES["key"])
    if kind.important:
        raise SettingsError(409, "NOT_ALLOWED", NOT_ALLOWED_TEXT)
    if not kind.receivable(user):
        raise SettingsError(404, "NOT_FOUND", MESSAGES["key"])
    return kind


def parse_test(raw: dict[str, Any]) -> tuple[Schedule, bool, str]:
    """A TestRequest (or the preview's query): schedule, send-when-empty and zone; 422 INVALID with field errors."""
    choice, errors = parse_schedule(raw, True)
    zone_name, zerr = parse_zone(raw.get("timeZone"))
    errors.update(zerr)
    if errors:
        raise invalid(errors)
    assert choice is not None and zone_name is not None
    return choice.schedule, choice.send_when_empty, zone_name


def preview_query(frequency: str | None, every_hours: str | None, time_of_day: str | None, weekdays: str | None,
                  send_when_empty: str | None, time_zone: str | None) -> dict[str, Any]:
    """The preview's query string as the TestRequest body it stands for (wrong values stay wrong, for the checks)."""
    def number(v: str | None) -> Any:
        try:
            return int(v) if v is not None and v.strip().lstrip("-").isdigit() else v
        except ValueError:
            return v

    days: Any
    if weekdays is None or weekdays.strip() == "":
        days = []
    else:
        parts = [number(p.strip()) for p in weekdays.split(",")]
        days = parts if all(isinstance(p, int) for p in parts) else None
    swe: Any = {"true": True, "false": False, None: False, "": False}.get(
        send_when_empty.lower() if isinstance(send_when_empty, str) else send_when_empty, send_when_empty)
    return {"frequency": frequency, "everyHours": number(every_hours), "timeOfDay": time_of_day, "weekdays": days,
            "sendWhenEmpty": swe, "timeZone": time_zone}


# ---------------------------------------------------------------- sent emails (§6.7, §6.8)
def _ordinary_keys() -> list[str]:
    return [k.key for k in email_kinds.every_ordinary()]


def _zone_of(d: EmailPrefDelivery, person_zone_name: str) -> str:
    """The zone an email's times are shown in: the one it was sent in (summaries), else its person's (Now emails)."""
    return canonical(d.time_zone) if valid_zone(d.time_zone) else person_zone_name  # type: ignore[return-value]


def _person_zones(db: Session, user_ids: set[int]) -> dict[int, str]:
    """zone_for for many people in one query: their own zone, else the default's, else UTC."""
    if not user_ids:
        return {}
    fallback = email_prefs.default_zone(db) or email_prefs.FALLBACK_ZONE
    own = {p.user_id: p.time_zone for p in db.scalars(select(EmailPrefPerson).where(EmailPrefPerson.user_id.in_(user_ids)))}
    return {uid: (canonical(own[uid]) if valid_zone(own.get(uid)) else fallback) for uid in user_ids}  # type: ignore[misc]


def _sent_json(d: EmailPrefDelivery, owner: tuple[int, str] | None, zone_name: str) -> dict[str, Any]:
    kind = email_kinds.get(d.kind_key)
    return {
        "id": d.id,
        "kindKey": d.kind_key,
        "kindName": kind.name if kind else d.kind_key,
        "type": d.type,
        "subject": d.subject,
        "periodStart": iso(d.period_start),
        "periodEnd": iso(d.period_end),
        "timeZone": zone_name,
        "eventCount": d.event_count,
        "uniqueCount": d.unique_count,
        "uniqueLabel": kind.unique_label if kind else "people",
        "status": email_delivery.status_for_api(d.status),
        "attempts": d.attempts,
        "maxAttempts": email_delivery.MAX_ATTEMPTS,
        "scheduledFor": iso(d.scheduled_for),
        "sentAt": iso(d.sent_at),
        "createdAt": iso(d.created_at),
        "to": d.to_email,
        "person": {"id": owner[0], "name": owner[1]} if owner else None,
    }


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def sent_page(db: Session, user: User, q: str | None, type_: str | None, status: str | None, person: str | None,
              page: int) -> dict[str, Any]:
    person = person or "me"
    errors: dict[str, str] = {}
    if person not in ("me", "all"):
        errors["person"] = "Choose me or all."
    if type_ and type_ not in TYPES:
        errors["type"] = "Choose Now or Summary."
    if status and status not in STATUSES:
        errors["status"] = "Choose a status."
    if errors:
        raise invalid(errors)
    if person == "all" and not is_top_admin(user):
        raise forbidden()
    where = [EmailPrefDelivery.kind_key.in_(_ordinary_keys())]
    if person == "me":
        where.append(EmailPrefDelivery.user_id == user.id)
    if type_:
        where.append(EmailPrefDelivery.type == type_)
    if status == "PENDING":
        where.append(EmailPrefDelivery.status.in_(("PENDING", "SENDING")))
    elif status:
        where.append(EmailPrefDelivery.status == status)
    text = (q or "").strip()[:MAX_QUERY]
    if text:
        pattern = _like(text)
        names = [k.key for k in email_kinds.every_ordinary() if text.lower() in k.name.lower()]
        match = [EmailPrefDelivery.subject.ilike(pattern, escape="\\")]
        if names:
            match.append(EmailPrefDelivery.kind_key.in_(names))
        if person == "all":
            match.append(EmailPrefDelivery.to_email.ilike(pattern, escape="\\"))
        where.append(or_(*match))
    total = int(db.scalar(select(func.count()).select_from(EmailPrefDelivery).where(*where)) or 0)
    rows = db.execute(
        select(EmailPrefDelivery, User.id, User.full_name).outerjoin(User, User.id == EmailPrefDelivery.user_id)
        .where(*where).order_by(EmailPrefDelivery.created_at.desc(), EmailPrefDelivery.id.desc())
        .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    zones = _person_zones(db, {d.user_id for d, _, _ in rows if d.user_id is not None and not valid_zone(d.time_zone)})
    fallback = email_prefs.default_zone(db) or email_prefs.FALLBACK_ZONE
    return {"items": [_sent_json(d, (uid, name) if uid is not None else None,
                                 _zone_of(d, zones.get(d.user_id, fallback) if d.user_id is not None else fallback))
                      for d, uid, name in rows],
            "total": total, "page": page, "pageSize": PAGE_SIZE}


def delivery_for(db: Session, user: User, delivery_id: int) -> EmailPrefDelivery:
    """The person's own delivery of an ordinary kind (any person's for the top admin); else 404."""
    d = db.get(EmailPrefDelivery, delivery_id) if 0 < delivery_id < 2**63 else None
    if d is None or d.kind_key not in _ordinary_keys():
        raise not_found()
    if d.user_id != user.id and not is_top_admin(user):
        raise not_found()
    return d


def sent_one(db: Session, user: User, d: EmailPrefDelivery) -> dict[str, Any]:
    owner = db.get(User, d.user_id) if d.user_id is not None else None
    return _sent_json(d, (owner.id, owner.full_name) if owner else None, _detail_zone(db, d))


def _detail_zone(db: Session, d: EmailPrefDelivery) -> str:
    return _zone_of(d, email_prefs.zone_for(db, d.user_id) if d.user_id is not None
                    else email_prefs.default_zone(db) or email_prefs.FALLBACK_ZONE)


def _when(dt: datetime, tz_name: str) -> str:
    """"25 Nov 2026, 6:00 PM" in the email's zone (as the email shows it)."""
    local = dt.astimezone(zone(tz_name))
    return f"{local.day} {local.strftime('%b')} {local.year}, {clock(f'{local.hour:02d}:{local.minute:02d}')}"


# Records an event can point at, by subject_type: when one is gone, the event keeps its stored values and loses its
# link (§8.5 step 4). Unknown types keep their link.
_RECORDS = {"user": User, "company": Company}


def _record_gone(db: Session, e: EmailPrefEvent) -> bool:
    model = _RECORDS.get(e.subject_type or "")
    if model is None or e.subject_id is None:
        return False
    try:
        rid = int(e.subject_id)
    except ValueError:
        return True
    return db.get(model, rid) is None


def _event_json(db: Session, kind: EmailKind | None, e: EmailPrefEvent, tz_name: str) -> dict[str, Any]:
    values: dict[str, str] = {}
    details = e.details if isinstance(e.details, dict) else {}
    for col in (kind.columns if kind else ()):
        if col.key == "occurred_at":
            values[col.key] = _when(e.occurred_at, tz_name)
        elif col.key in details and details[col.key] is not None:
            values[col.key] = str(details[col.key])
    link = e.link_path if e.link_path and not _record_gone(db, e) else None
    return {"id": e.id, "occurredAt": iso(e.occurred_at), "values": values, "linkPath": link}


def sent_detail(db: Session, user: User, delivery_id: int, page: int) -> dict[str, Any]:
    d = delivery_for(db, user, delivery_id)
    kind = email_kinds.get(d.kind_key)
    tz_name = _detail_zone(db, d)
    base = (select(EmailPrefEvent).join(EmailPrefQueue, EmailPrefQueue.event_id == EmailPrefEvent.id)
            .where(EmailPrefQueue.delivery_id == d.id)
            .order_by(EmailPrefEvent.occurred_at.desc(), EmailPrefEvent.id.desc()))
    start = (page - 1) * EVENTS_PAGE_SIZE
    if kind is None or not kind.receivable(user):
        events, total = [], 0
    elif kind.can_see is None:  # everyone who receives the kind sees every event: page in the database
        total = int(db.scalar(select(func.count()).select_from(EmailPrefQueue)
                              .where(EmailPrefQueue.delivery_id == d.id)) or 0)
        events = list(db.scalars(base.offset(start).limit(EVENTS_PAGE_SIZE)))
    else:  # checked one by one (§17): only the events this reader may still see
        visible = [e for e in db.scalars(base) if kind.visible_to(user, e)]
        total = len(visible)
        events = visible[start:start + EVENTS_PAGE_SIZE]
    return {
        **sent_one(db, user, d),
        "lastError": d.last_error,
        "skipReason": d.skip_reason,
        "nextAttemptAt": iso(d.next_attempt_at),
        "columns": [{"label": c.label, "key": c.key} for c in (kind.columns if kind else ())],
        "events": {"items": [_event_json(db, kind, e, tz_name) for e in events], "total": total, "page": page,
                   "pageSize": EVENTS_PAGE_SIZE},
    }

