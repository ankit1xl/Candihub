# featureos:scheduled-reports-module@1.0.10
"""When a scheduled report goes out, and which dates each send covers (owner: B3, contract §4.1; spec "When it is
sent", parts 11, 72).

* The schedule is the report's own wall clock: "every Monday at 9:00" stays 9:00 in the report's zone through
  daylight saving. A time skipped by a clock change runs at the first valid minute after it; a time that happens twice
  runs once, the first time (the same rule as Email settings: ``app.services.email_schedule.from_zone``).
* Daily goes on the ticked weekdays; weekly on one weekday; monthly on a day of the month, where 29-31 mean the last
  day of a shorter month.
* A period is a closed range BEFORE the send, in the report's zone: daily = the previous calendar day, weekly = the
  previous Monday to Sunday, monthly = the previous calendar month. Two sends for the same slot cover the same dates,
  which is what makes one run per period, and a retry, safe.

Every function here is pure (no database), so the unit tests cover the clock changes directly.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.reports.model import Period, ScheduleDef
from app.services.email_schedule import canonical, clock, from_zone, valid_zone, zone

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
MONTHS_SHORT = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
DAYS_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
FALLBACK_ZONE = "UTC"


def _utc(at: datetime) -> datetime:
    if at.tzinfo is None:
        raise ValueError("a time zone-aware time is expected")
    return at.astimezone(timezone.utc)


def _tz(name: str) -> ZoneInfo:
    return zone(name if valid_zone(name) else FALLBACK_ZONE)


def zone_name(name: str) -> str:
    """The zone as stored and shown: its current IANA name (old names accepted), UTC when it is not a zone."""
    return canonical(name) if valid_zone(name) else FALLBACK_ZONE


def _hm(time_of_day: str) -> tuple[int, int]:
    h, m = time_of_day.split(":")
    return int(h), int(m)


def _last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _month_add(year: int, month: int, n: int) -> tuple[int, int]:
    k = year * 12 + (month - 1) + n
    return k // 12, k % 12 + 1


def _days(s: ScheduleDef) -> frozenset[int]:
    days = {d for d in (s.weekdays or []) if isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7}
    if s.cadence == "weekly":
        return frozenset(sorted(days)[:1])
    return frozenset(days)


def next_runs(s: ScheduleDef, after: datetime, count: int = 3) -> list[datetime]:
    """The next ``count`` send times strictly after ``after``, in UTC (part 11: the screen shows three real dates).

    A schedule that cannot run (daily or weekly with no day) has none."""
    after = _utc(after)
    if count <= 0:
        return []
    tz = _tz(s.zone)
    h, m = _hm(s.time) if _valid_time(s.time) else (9, 0)
    local = after.astimezone(tz)
    out: list[datetime] = []
    if s.cadence == "monthly":
        want = min(max(int(s.month_day or 1), 1), 31)
        year, month = local.year, local.month
        for k in range(-1, count + 3):
            y, mo = _month_add(year, month, k)
            at = from_zone(date(y, mo, min(want, _last_day(y, mo))), h, m, tz)
            if at > after and (not out or at > out[-1]):
                out.append(at)
                if len(out) == count:
                    break
        return out
    days = _days(s)
    if not days:
        return []
    start = local.date() - timedelta(days=1)  # a skipped time can move past midnight
    for k in range(7 * count + 9):
        day = start + timedelta(days=k)
        if day.isoweekday() not in days:
            continue
        at = from_zone(day, h, m, tz)
        if at > after and (not out or at > out[-1]):
            out.append(at)
            if len(out) == count:
                break
    return out


def next_run(s: ScheduleDef, after: datetime) -> datetime | None:
    runs = next_runs(s, after, 1)
    return runs[0] if runs else None


def latest_slot(s: ScheduleDef, since: datetime, now: datetime, cap: int = 400) -> datetime | None:
    """The latest send time in ``[since, now]``: after a pause (the server was down), only the newest missed slot is
    sent, never a backlog of old periods."""
    since, now = _utc(since), _utc(now)
    found: datetime | None = since if since <= now else None
    cursor = since
    for _ in range(cap):
        nxt = next_run(s, cursor)
        if nxt is None or nxt > now:
            break
        found, cursor = nxt, nxt
    return found


def _valid_time(t: object) -> bool:
    if not isinstance(t, str) or len(t) != 5 or t[2] != ":":
        return False
    try:
        h, m = _hm(t)
    except ValueError:
        return False
    return 0 <= h <= 23 and m in (0, 15, 30, 45)


# ---------------------------------------------------------------- periods
def zone_label(zone_: str, at: datetime) -> str:
    """"Asia/Kolkata (GMT+5:30)", "Europe/London (GMT)", "America/New_York (GMT-4)" at the moment ``at``."""
    name = zone_name(zone_)
    off = _utc(at).astimezone(_tz(name)).utcoffset() or timedelta(0)
    minutes = int(off.total_seconds() // 60)
    if minutes == 0:
        return f"{name} (GMT)"
    sign = "+" if minutes > 0 else "-"
    h, m = divmod(abs(minutes), 60)
    return f"{name} (GMT{sign}{h}{f':{m:02d}' if m else ''})"


def _midnight(day: date, tz: ZoneInfo) -> datetime:
    return from_zone(day, 0, 0, tz)


def day_label(day: date) -> str:
    """"Tue 18 Nov 2026"."""
    return f"{DAYS_SHORT[day.isoweekday() - 1]} {day.day} {MONTHS_SHORT[day.month - 1]} {day.year}"


def range_label(first: date, last: date) -> str:
    """Both days inclusive: "5–11 Oct 2026", "29 Sep – 5 Oct 2026", "29 Dec 2025 – 4 Jan 2026"."""
    if first == last:
        return day_label(first)
    if first.year != last.year:
        return (f"{first.day} {MONTHS_SHORT[first.month - 1]} {first.year} – "
                f"{last.day} {MONTHS_SHORT[last.month - 1]} {last.year}")
    if first.month != last.month:
        return f"{first.day} {MONTHS_SHORT[first.month - 1]} – {last.day} {MONTHS_SHORT[last.month - 1]} {last.year}"
    return f"{first.day}–{last.day} {MONTHS_SHORT[last.month - 1]} {last.year}"


def month_label(day: date) -> str:
    """"September 2026"."""
    return f"{MONTHS[day.month - 1]} {day.year}"


def _period(first: date, end_day: date, cadence: str, tz_name: str) -> Period:
    """The local days ``[first, end_day)`` as a Period. The zone's label is its offset when the period starts, so a
    period rebuilt from a stored run reads exactly as it did when it was sent."""
    tz = _tz(tz_name)
    start, end = _midnight(first, tz), _midnight(end_day, tz)
    last = end_day - timedelta(days=1)
    if cadence == "daily":
        label = day_label(first)
    elif cadence == "monthly" and first.day == 1 and end_day == date(*_month_add(first.year, first.month, 1), 1):
        label = month_label(first)
    else:
        label = range_label(first, last)
    name = zone_name(tz_name)
    return Period(start=start.isoformat(), end=end.isoformat(), label=label, zone=name,
                  zone_label=zone_label(name, start))


def period_for(cadence: str, due_at: datetime, zone_: str) -> Period:
    """The closed range before a send at ``due_at``, in the report's zone (spec "When it is sent")."""
    tz = _tz(zone_)
    today = _utc(due_at).astimezone(tz).date()
    if cadence == "daily":
        return _period(today - timedelta(days=1), today, cadence, zone_)
    if cadence == "weekly":
        monday = today - timedelta(days=today.isoweekday() - 1)
        return _period(monday - timedelta(days=7), monday, cadence, zone_)
    if cadence == "monthly":
        first = today.replace(day=1)
        y, m = _month_add(first.year, first.month, -1)
        return _period(date(y, m, 1), first, cadence, zone_)
    raise ValueError(f"unknown cadence {cadence!r}")


def _local_day(iso: str, tz: ZoneInfo) -> date:
    return datetime.fromisoformat(iso).astimezone(tz).date()


def previous_period(p: Period, cadence: str) -> Period:
    """The period of the same kind immediately before ``p`` (the comparison, parts 105, 137): the day, the week or
    the calendar month before."""
    tz = _tz(p.zone)
    first = _local_day(p.start, tz)
    if cadence == "monthly":
        y, m = _month_add(first.year, first.month, -1)
        return _period(date(y, m, 1), first, cadence, p.zone)
    length = (_local_day(p.end, tz) - first).days or 1
    return _period(first - timedelta(days=length), first, cadence, p.zone)


def preview_period(s: ScheduleDef, now: datetime) -> tuple[Period, datetime]:
    """What the preview and a test show: the period of the next send, and when that send goes. A schedule with no
    next send (no day ticked yet) shows the period a send right now would cover."""
    at = next_run(s, now) or _utc(now)
    return period_for(s.cadence, at, s.zone), at


def period_between(start: datetime, end: datetime, zone_: str, cadence: str | None = None) -> Period:
    """A stored run's period rebuilt for display: its label follows the range's shape (one day, a calendar month,
    or a range of days)."""
    tz = _tz(zone_)
    first, end_day = _utc(start).astimezone(tz).date(), _utc(end).astimezone(tz).date()
    if end_day <= first:
        end_day = first + timedelta(days=1)
    if cadence is None:
        if (end_day - first).days == 1:
            cadence = "daily"
        elif first.day == 1 and end_day == date(*_month_add(first.year, first.month, 1), 1):
            cadence = "monthly"
        else:
            cadence = "weekly"
    return _period(first, end_day, cadence, zone_)


def when_display(at: datetime, zone_: str) -> str:
    """"Mon 15 Dec 2026, 9:00 AM" in the report's zone (the list's next send, the page's "sent on")."""
    local = _utc(at).astimezone(_tz(zone_))
    return f"{day_label(local.date())}, {clock(f'{local.hour:02d}:{local.minute:02d}')}"


def date_display(at: datetime, zone_: str) -> str:
    """"15 Dec 2026" in the report's zone (the date a link stops working)."""
    d = _utc(at).astimezone(_tz(zone_)).date()
    return f"{d.day} {MONTHS_SHORT[d.month - 1]} {d.year}"
