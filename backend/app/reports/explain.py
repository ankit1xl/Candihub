# featureos:scheduled-reports-module@1.0.10
"""How every number of a report is written down (parts 127-139): one place for the display of counts, rates and
durations, the one formula format, the fair comparison, the verdict rules, and the dates in the report's zone.

Every output places what this module wrote; none of them formats a number again (contract §3.2).

* Counts: ``1,204``. Rates: ``57%`` (a rate that is not exactly 0 or 1 never prints as ``0%`` or ``100%``).
  Durations as people say them: ``45 min``, ``3 h 12 min``, ``4 days 2 h``, ``89 days`` (part 134).
* Unknown is ``—`` and is never zero (part 139).
* The formula format (part 129): ``<Name> = <words> (<number>) <operator> <words> (<number>) = <result>``.
  :func:`formula_problem` is the check the unit tests run over every formula a report can carry.
* A change against the period before only where that period is real and the earlier figure is 10 or more
  (parts 105, 137).
* Oversight verdicts (part 82): rates under 78% need attention, under 88% are watched, else on track; overdue
  shares of 10% or more need attention, any overdue is watched, none is on track; nothing to divide is not counted.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.reports import model as m
from app.services.email_schedule import zone as _zone

DASH = "—"
TARGET = 0.88          # on track from here (part 82)
WATCH = 0.78           # watched from here, needs attention below
SHARE_ALERT = 0.10     # an overdue share from here needs attention
MIN_FOR_PERCENT = 10   # no percentage change when the earlier figure is under this (part 137)
NO_FAIR_CHANGE = "No change shown: the earlier figure was missing or under 10, so a % would mislead."
UTC = timezone.utc

OPERATORS = ("÷", "×", "+", "−", "-")


# ---------------------------------------------------------------- numbers
def is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def count(n: int | float | None) -> str:
    """``1,204``; ``—`` for unknown."""
    if not is_number(n):
        return DASH
    return f"{int(round(n)):,}"


def ratio(part: int | float | None, whole: int | float | None) -> float | None:
    """part ÷ whole, or None when there is nothing to divide (never 0 and never 100% from missing data)."""
    if not is_number(part) or not is_number(whole) or whole <= 0:
        return None
    return part / whole


def rate(r: float | None) -> str:
    """``57%``. 0.996 prints ``99%`` and 0.004 prints ``<1%``: a rounded 100% or 0% would say something untrue."""
    if not is_number(r):
        return DASH
    if r <= 0:
        return "0%"
    if r >= 1:
        return f"{int(round(r * 100)):,}%"
    pct = int(math.floor(r * 100 + 0.5))
    if pct >= 100:
        return "99%"
    if pct <= 0:
        return "<1%"
    return f"{pct}%"


def duration(seconds: float | None) -> str:
    """Durations as people say them (part 134): never a raw count of minutes."""
    if not is_number(seconds):
        return DASH
    if seconds < 10:
        tenths = max(0.0, round(float(seconds), 1))
        return f"{tenths:.1f}".rstrip("0").rstrip(".") + " s"
    s = int(round(seconds))
    if s < 60:
        return f"{s} s"
    minutes = s // 60
    if minutes < 60:
        return f"{minutes} min"
    hours, mins = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {mins} min" if mins else f"{hours} h"
    days, hrs = divmod(hours, 24)
    if days < 10:
        unit = "day" if days == 1 else "days"
        return f"{days} {unit} {hrs} h" if hrs else f"{days} {unit}"
    return f"{days} days"


def age(seconds: float | None) -> str:
    """How long ago, the same way: ``Just now`` under a minute."""
    if is_number(seconds) and seconds < 60:
        return "Just now"
    return duration(seconds)


def plural(n: int | float | None, word: str, many: str | None = None) -> str:
    """``1 CV`` / ``3 CVs`` / ``— CVs``."""
    many = many or (word + "s")
    return f"{count(n)} {word if n == 1 else many}"


def display(value: Any, unit: str) -> str:
    if unit == "rate":
        return rate(value)
    if unit == "duration":
        return duration(value)
    if unit == "text":
        return DASH if value is None or value == "" else str(value)
    return count(value)


# ---------------------------------------------------------------- the one formula format (part 129)
def formula(name: str, *terms: Any, result: str) -> str:
    """``formula("Read rate", ("CVs read", 16), "÷", ("CVs received", 28), result="57%")`` →
    ``Read rate = CVs read (16) ÷ CVs received (28) = 57%``. A term is ``(words, number)``; numbers are formatted
    as counts unless already text."""
    out: list[str] = []
    for t in terms:
        if isinstance(t, tuple):
            words, value = t
            shown = value if isinstance(value, str) else count(value)
            out.append(f"{words} ({shown})")
        else:
            out.append(str(t))
    return f"{name} = {' '.join(out)} = {result}"


_BARE = re.compile(r"(^|[=:]\s*|^\s*)[-−]?\d[\d,.]*\s*%?\s*[÷×+−*/]\s*\(?\d")
_LEADING_NUMBER = re.compile(r"^\s*[-−]?\d")
_SHAPE = re.compile(r"^[^\d=][^=]* = .+ = .+$")


def formula_problem(text: str | None) -> str | None:
    """Why ``text`` breaks the formula format, or None. Required test (part 129): no formula starts with a bare
    number, and no number takes part in a calculation without its words."""
    if text is None:
        return None
    first = text.split("\n", 1)[0]
    if _LEADING_NUMBER.match(first):
        return "starts with a bare number"
    if not _SHAPE.match(first):
        return "is not '<Name> = <words> (<number>) … = <result>'"
    if _BARE.search(first):
        return "has a bare 'number operator number'"
    # Every number before the final result must sit in brackets after its words.
    body = first.split(" = ", 1)[1].rsplit(" = ", 1)[0]
    outside = re.sub(r"\([^()]*\)", "", body)
    if re.search(r"(?<![\w-])\d", outside):
        return "has a number outside '<words> (<number>)'"
    return None


# ---------------------------------------------------------------- comparisons (parts 105, 137)
def count_change(current: int | float | None, previous: int | float | None) -> str | None:
    """``↑ 16%``, ``↓ 23%``, ``same`` — or the fair-comparison sentence when the earlier figure is missing or under
    10. None when there is nothing to compare (the caller passes previous=None without a previous period)."""
    if not is_number(current):
        return None
    if not is_number(previous) or previous < MIN_FOR_PERCENT:
        return NO_FAIR_CHANGE
    if current == previous:
        return "same"
    pct = (current - previous) / previous * 100
    shown = max(1, int(round(abs(pct))))
    return f"{'↑' if pct > 0 else '↓'} {shown:,}%"


def rate_change(current: float | None, previous: float | None) -> str | None:
    """A change of a rate, in percentage points (a % of a % would mislead)."""
    if not is_number(current) or not is_number(previous):
        return None
    pts = int(round((current - previous) * 100))
    if pts == 0:
        return "same"
    return f"{'↑' if pts > 0 else '↓'} {abs(pts)} pts"


def duration_change(current: float | None, previous: float | None) -> str | None:
    if not is_number(current) or not is_number(previous):
        return None
    diff = current - previous
    if abs(diff) < 60:
        return "same"
    return f"{'↑' if diff > 0 else '↓'} {duration(abs(diff))}"


def week_line(current: float | None, before: float | None, *, unit: str = "rate") -> str:
    """Line 2 of a board tile: the change on seven days before the period ended (part 77)."""
    if not is_number(before):
        return "Nothing to compare with last week"
    if unit == "rate":
        pts = int(round(((current or 0) - before) * 100)) if is_number(current) else None
        if pts is None:
            return f"Last week: {rate(before)}"
        if pts == 0:
            return f"No change on last week ({rate(before)})"
        return f"{'Up' if pts > 0 else 'Down'} {abs(pts)} pts on last week ({rate(before)})"
    if not is_number(current):
        return f"Last week: {count(before)}"
    diff = int(current - before)
    if diff == 0:
        return f"No change on last week ({count(before)})"
    return f"{'Up' if diff > 0 else 'Down'} {abs(diff):,} on last week ({count(before)})"


# ---------------------------------------------------------------- verdicts (part 82)
def rate_verdict(r: float | None) -> m.Verdict:
    if not is_number(r):
        return "Not counted"
    if r >= TARGET:
        return "On track"
    if r >= WATCH:
        return "Watch"
    return "Needs attention"


def share_verdict(part: int | None, whole: int | None) -> m.Verdict:
    """An overdue share: 10% or more needs attention, any is watched, none is on track."""
    if not is_number(part) or not is_number(whole) or whole <= 0:
        return "Not counted"
    if part <= 0:
        return "On track"
    if part / whole >= SHARE_ALERT:
        return "Needs attention"
    return "Watch"


_RANK = {"Not counted": -1, "On track": 0, "Watch": 1, "Needs attention": 2}
VERDICT_TONE: dict[str, m.Tone] = {"Needs attention": "alert", "Watch": "warn", "On track": "ok", "Not counted": "slate"}


def worst(verdicts: list[m.Verdict]) -> m.Verdict:
    best: m.Verdict = "Not counted"
    for v in verdicts:
        if _RANK[v] > _RANK[best]:
            best = v
    return best


def verdict_tone(v: m.Verdict) -> m.Tone:
    return VERDICT_TONE[v]


# ---------------------------------------------------------------- figures
def figure(key: str, label: str, value: Any, *, unit: m.Unit = "count", counts: str, source: str,
           formula_text: str | None = None, why_zero: str | None = None, why_none: str | None = None,
           previous: Any = None, compare: bool = False, tone: m.Tone | None = None) -> m.Figure:
    """A figure with its display, its explanation and — only when ``compare`` (a real previous period) — its change.

    ``why_zero`` is printed when the value is 0 (part 138), ``why_none`` when it is unknown (part 139); every zero
    and every dash gets a reason, a generic one when the caller had nothing better."""
    why = None
    if value is None:
        why = why_none or "Not known: Candihub holds nothing to work this out from in this period."
    elif is_number(value) and value == 0:
        why = why_zero or f"None in this period: nothing was recorded for “{label}” between these dates."
    delta = prev_shown = None
    if compare:
        if unit == "rate":
            delta = rate_change(value, previous)
        elif unit == "duration":
            delta = duration_change(value, previous)
        elif unit == "count":
            delta = count_change(value, previous)
        prev_shown = display(previous, unit) if previous is not None else None
    else:
        previous = None
    return m.Figure(key=key, label=label, value=value, display=display(value, unit), unit=unit,
                    previous=previous, previous_display=prev_shown, delta_display=delta, tone=tone,
                    explain=m.Explain(counts=counts, formula=formula_text, why=why, source=source))


# ---------------------------------------------------------------- dates in the report's zone (part 72)
def tz(zone_name: str):
    try:
        return _zone(zone_name)
    except Exception:  # noqa: BLE001 — a zone the server no longer knows: UTC, and the report still renders
        return UTC


def parse(iso: str) -> datetime:
    d = datetime.fromisoformat(iso)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def local(at: datetime, zone_name: str) -> datetime:
    return at.astimezone(tz(zone_name))


def _clock(d: datetime) -> str:
    h = d.hour % 12 or 12
    return f"{h}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"


def day(at: datetime | date, zone_name: str | None = None) -> str:
    """``Mon 16 Nov 2026``."""
    d = local(at, zone_name) if isinstance(at, datetime) and zone_name else at
    return f"{d:%a} {d.day} {d:%b %Y}"


def clock(at: datetime, zone_name: str) -> str:
    """``6:41 PM``."""
    return _clock(local(at, zone_name))


def when(at: datetime, zone_name: str) -> str:
    """``Mon 17 Nov 2026, 9:00 AM``."""
    d = local(at, zone_name)
    return f"{d:%a} {d.day} {d:%b %Y}, {_clock(d)}"


def wall_iso(at: datetime, zone_name: str) -> str:
    """The zone's wall-clock time without an offset (Excel dates carry no zone)."""
    return local(at, zone_name).replace(tzinfo=None, microsecond=0).isoformat()


def local_iso(at: datetime | None, zone_name: str) -> str | None:
    """An instant as ISO in the report's zone (with its offset)."""
    return None if at is None else local(at, zone_name).replace(microsecond=0).isoformat()


def range_label(start: datetime, end_exclusive: datetime, zone_name: str) -> str:
    """``12 Nov – 19 Nov 2026`` (inclusive dates); one day reads ``Thu 12 Nov 2026``."""
    a = local(start, zone_name).date()
    b = (local(end_exclusive, zone_name) - timedelta(microseconds=1)).date()
    if b <= a:
        return day(a)
    if a.year == b.year:
        return f"{a.day} {a:%b} – {b.day} {b:%b %Y}"
    return f"{a.day} {a:%b %Y} – {b.day} {b:%b %Y}"


def short_day(d: date) -> str:
    return f"{d.day} {d:%b}"
