# featureos:mail-summary@1.0.0
"""Which choice applies to a person and a kind (spec §11), and which time zone their summaries use (§0.6, §6.9).

First match wins: the person's own row (is_own) → the "Default for everyone" row (user_id NULL) → the mode
(EMAIL_SUMMARY_DEFAULT_MODE). Shared by the gate, the summary job and the API, so all three read choices one way.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSetting, EmailPrefPerson, EmailPrefSetting
from app.services import email_kinds
from app.services.email_schedule import Schedule, canonical, valid_zone

DEFAULT_KEY = "email_settings_default"  # app_settings: {"timeZone": "Asia/Kolkata"}, the default's own zone
FALLBACK_ZONE = "UTC"


@dataclass(frozen=True)
class Effective:
    delivery: str
    schedule: Schedule
    send_when_empty: bool
    source: Literal["own", "default", "mode"]


def _of(row: EmailPrefSetting, source: Literal["own", "default"]) -> Effective:
    return Effective(row.delivery, Schedule.of(row), bool(row.send_when_empty), source)


def mode(kind: email_kinds.EmailKind) -> Effective:
    return Effective(email_kinds.mode_delivery(kind), Schedule(), False, "mode")


def default_rows(db: Session) -> dict[str, EmailPrefSetting]:
    return {r.kind_key: r for r in db.scalars(select(EmailPrefSetting).where(EmailPrefSetting.user_id.is_(None)))}


def own_rows(db: Session, user_id: int) -> dict[str, EmailPrefSetting]:
    """The person's own choices (not the schedule rows the job made from the default)."""
    return {r.kind_key: r for r in db.scalars(
        select(EmailPrefSetting).where(EmailPrefSetting.user_id == user_id, EmailPrefSetting.is_own.is_(True)))}


def effective_all(db: Session, user_id: int | None, kinds: Iterable[email_kinds.EmailKind]) -> dict[str, Effective]:
    """For every kind given: what applies to this person. ``user_id`` None: what the default gives (the default tab)."""
    own = own_rows(db, user_id) if user_id is not None else {}
    default = default_rows(db)
    out: dict[str, Effective] = {}
    for kind in kinds:
        if kind.key in own:
            out[kind.key] = _of(own[kind.key], "own")
        elif kind.key in default:
            out[kind.key] = _of(default[kind.key], "default")
        else:
            out[kind.key] = mode(kind)
    return out


def effective(db: Session, user_id: int, kind: email_kinds.EmailKind) -> Effective:
    return effective_all(db, user_id, [kind])[kind.key]


def person(db: Session, user_id: int) -> EmailPrefPerson | None:
    return db.get(EmailPrefPerson, user_id)


def default_zone(db: Session) -> str | None:
    row = db.get(AppSetting, DEFAULT_KEY)
    z = (row.value or {}).get("timeZone") if row is not None and isinstance(row.value, dict) else None
    return canonical(z) if valid_zone(z) else None


def zone_for(db: Session, user_id: int) -> str:
    """The zone a person's summaries use: their own, else the default's, else UTC."""
    p = person(db, user_id)
    if p is not None and valid_zone(p.time_zone):
        return canonical(p.time_zone)  # type: ignore[arg-type]
    return default_zone(db) or FALLBACK_ZONE
