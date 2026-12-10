# featureos:mail-summary@1.0.0
"""Summary schedules: when each summary is due, in the person's own time zone (spec §9, Appendix B).

Times are wall-clock times in the person's zone: "Daily at 6:00 PM" stays 6:00 PM through daylight saving.
A time skipped by daylight saving runs at the first valid minute after it; a time that happens twice runs once, the
first time. Every N hours runs at local hours divisible by N, counted from midnight.

The screen has the same function (frontend/src/lib/emailSchedule.ts); both are checked against the shared cases in
frontend/src/lib/emailSchedule.vectors.json, so the "Next summaries" the dialog shows are the times the server uses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, available_timezones

FREQUENCIES = ("HOURLY", "EVERY_N_HOURS", "DAILY", "WEEKLY")
EVERY_HOURS = (2, 3, 4, 6, 8, 12)
MINUTES = (0, 15, 30, 45)
DELIVERIES = ("IMMEDIATE", "CONSOLIDATED", "DISABLED")
DEFAULT_TIME = "18:00"  # the first switch to Summary: daily at 6:00 PM (§0.6)
DEFAULT_WEEKDAYS = (1, 2, 3, 4, 5)
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_TIME = re.compile(r"^([01][0-9]|2[0-3]):(00|15|30|45)$")

# Old zone names, shown and stored under the current name (Appendix B). Both are accepted.
RENAMED: dict[str, str] = {
    "Asia/Calcutta": "Asia/Kolkata", "Asia/Saigon": "Asia/Ho_Chi_Minh", "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Rangoon": "Asia/Yangon", "Europe/Kiev": "Europe/Kyiv", "Atlantic/Faeroe": "Atlantic/Faroe",
    "America/Buenos_Aires": "America/Argentina/Buenos_Aires", "Etc/UTC": "UTC", "Etc/GMT": "UTC", "GMT": "UTC",
    "Universal": "UTC", "Zulu": "UTC", "Etc/Universal": "UTC", "Etc/Zulu": "UTC", "UCT": "UTC", "Etc/UCT": "UTC",
}


def canonical(zone: str) -> str:
    return RENAMED.get(zone, zone)


@lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    return frozenset(available_timezones()) | {"UTC"}


def valid_zone(zone: Any) -> bool:
    """A real IANA zone (old names accepted). Not "localtime", "Factory" or a file path."""
    if not isinstance(zone, str) or not zone or len(zone) > 64 or zone in ("localtime", "Factory"):
        return False
    return zone in _zones() or canonical(zone) in _zones()


@lru_cache(maxsize=512)
def zone(name: str) -> ZoneInfo:
    return ZoneInfo(canonical(name))


@dataclass(frozen=True)
class Schedule:
    frequency: str = "DAILY"
    every_hours: int = 4
    time_of_day: str = DEFAULT_TIME
    weekdays: tuple[int, ...] = field(default=DEFAULT_WEEKDAYS)

    @staticmethod
    def of(row: Any) -> "Schedule":
        """From an EmailPrefSetting row (or anything with the same attributes)."""
        return Schedule(row.frequency, int(row.every_hours), row.time_of_day, tuple(sorted(set(row.weekdays or ()))))


def _hm(time_of_day: str) -> tuple[int, int]:
    h, m = time_of_day.split(":")
    return int(h), int(m)


def from_zone(day: date, hour: int, minute: int, tz: ZoneInfo) -> datetime:
    """The UTC instant of a wall-clock time. Twice that day (clocks back): the first. Skipped (clocks forward): the
    first valid minute after it."""
    wall = datetime(day.year, day.month, day.day, hour, minute)
    first = wall.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
    if first.astimezone(tz).replace(tzinfo=None) == wall:
        return first
    for step in range(1, 24 * 60 + 1):  # inside a gap: walk forward to the first minute that exists
        w = wall + timedelta(minutes=step)
        u = w.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
        if u.astimezone(tz).replace(tzinfo=None) == w:
            return u
    return first  # no zone has a gap of a day; kept for safety


def _times(s: Schedule) -> list[tuple[int, int]]:
    if s.frequency == "HOURLY":
        return [(h, 0) for h in range(24)]
    if s.frequency == "EVERY_N_HOURS":
        return [(h, 0) for h in range(24) if h % s.every_hours == 0]
    return [_hm(s.time_of_day)]


def next_runs(s: Schedule, tz_name: str, after: datetime, count: int = 3) -> list[datetime]:
    """The next ``count`` run times strictly after ``after``, in UTC. Weekly with no day: none."""
    if after.tzinfo is None:
        raise ValueError("after must be timezone-aware")
    if s.frequency == "WEEKLY" and not s.weekdays:
        return []
    tz = zone(tz_name)
    local = after.astimezone(tz)
    start = date(local.year, local.month, local.day) - timedelta(days=1)  # a skipped time can move past midnight
    out: list[datetime] = []
    times = _times(s)
    for k in range(7 * count + 9):
        day = start + timedelta(days=k)
        if s.frequency == "WEEKLY" and day.isoweekday() not in s.weekdays:
            continue
        for h, m in times:
            at = from_zone(day, h, m, tz)
            if at > after and (not out or at > out[-1]):
                out.append(at)
                if len(out) == count:
                    return out
    return out


def next_run(s: Schedule, tz_name: str, after: datetime) -> datetime | None:
    runs = next_runs(s, tz_name, after, 1)
    return runs[0] if runs else None


def clock(time_of_day: str) -> str:
    """"18:00" → "6:00 PM" (Candihub shows 12-hour times)."""
    h, m = _hm(time_of_day)
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def words(s: Schedule) -> str:
    """The schedule in words: Every hour · Every 4 hours · Daily at 6:00 PM · Weekdays at 9:00 AM · Mon, Wed at …"""
    if s.frequency == "HOURLY":
        return "Every hour"
    if s.frequency == "EVERY_N_HOURS":
        return f"Every {s.every_hours} hours"
    at = clock(s.time_of_day)
    if s.frequency == "DAILY":
        return f"Daily at {at}"
    days = sorted(set(s.weekdays))
    if days == [1, 2, 3, 4, 5]:
        return f"Weekdays at {at}"
    if days == [6, 7]:
        return f"Weekends at {at}"
    if days == [1, 2, 3, 4, 5, 6, 7]:
        return f"Every day at {at}"
    return f"{', '.join(DAY_NAMES[d - 1] for d in days)} at {at}"


# ---------------------------------------------------------------- validation (spec §16)
MESSAGES = {
    "delivery": "This email cannot be changed.",
    "frequency": "Choose how often.",
    "everyHours": "Choose 2, 3, 4, 6, 8 or 12 hours.",
    "timeOfDay": "Choose a time.",
    "weekdays": "Choose at least one day.",
    "timeZone": "Choose a time zone.",
    "key": "Unknown email.",
}


def schedule_errors(raw: dict[str, Any], consolidated: bool) -> dict[str, str]:
    """Field errors for one kind's schedule, keyed as in the API (everyHours, timeOfDay, weekdays, frequency).
    The schedule is kept even when not on Summary, so it is always checked; "at least one day" only for a weekly
    Summary."""
    errors: dict[str, str] = {}
    if raw.get("frequency") not in FREQUENCIES:
        errors["frequency"] = MESSAGES["frequency"]
    hours = raw.get("everyHours")
    if isinstance(hours, bool) or hours not in EVERY_HOURS:
        errors["everyHours"] = MESSAGES["everyHours"]
    t = raw.get("timeOfDay")
    if not isinstance(t, str) or not _TIME.match(t):
        errors["timeOfDay"] = MESSAGES["timeOfDay"]
    days = raw.get("weekdays")
    if (not isinstance(days, list) or any(isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 7 for d in days)
            or len(set(days)) != len(days)
            or (consolidated and raw.get("frequency") == "WEEKLY" and not days)):
        errors["weekdays"] = MESSAGES["weekdays"]
    return errors
