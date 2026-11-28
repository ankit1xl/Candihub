"""Employment duration calculations (pure functions, no AI).

* Dates are handled at month precision. A month index is ``year * 12 + (month - 1)``.
* Intervals are inclusive: Jan 2022 – Dec 2025 = 48 months.
* Year-only dates use July as the midpoint so that over/under-estimates cancel out on
  average; such roles are flagged with ``date_precision = 'year'``.
* Overlapping or concurrent roles are merged before summing, so time is never counted twice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

_PRESENT = {"present", "current", "now", "today", "ongoing", "till date", "to date", "currently"}
_YM = re.compile(r"^(\d{4})-(\d{1,2})$")
_Y = re.compile(r"^(\d{4})$")


@dataclass(frozen=True)
class ParsedDate:
    value: date | None
    precision: str  # month | year | unknown
    is_present: bool = False


def parse_cv_date(raw: str | None) -> ParsedDate:
    if raw is None:
        return ParsedDate(None, "unknown")
    s = str(raw).strip().lower()
    if not s:
        return ParsedDate(None, "unknown")
    if s in _PRESENT:
        return ParsedDate(None, "month", is_present=True)
    m = _YM.match(s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1950 <= y <= 2100 and 1 <= mo <= 12:
            return ParsedDate(date(y, mo, 1), "month")
        return ParsedDate(None, "unknown")
    m = _Y.match(s)
    if m:
        y = int(m.group(1))
        if 1950 <= y <= 2100:
            return ParsedDate(date(y, 7, 1), "year")
    return ParsedDate(None, "unknown")


def month_index(d: date) -> int:
    return d.year * 12 + (d.month - 1)


def months_inclusive(start: date, end: date) -> int:
    return max(0, month_index(end) - month_index(start) + 1)


@dataclass(frozen=True)
class Interval:
    start: int  # month index, inclusive
    end: int  # month index, inclusive


def role_interval(start: date | None, end: date | None, is_current: bool, today: date) -> Interval | None:
    """Interval for a role, or None when the duration cannot be determined."""
    if start is None:
        return None
    end_d = today if is_current else end
    if end_d is None:
        return None
    s, e = month_index(start), month_index(end_d)
    today_idx = month_index(today)
    e = min(e, today_idx)  # never count the future
    if e < s:
        return None
    return Interval(s, e)


def merge_intervals(intervals: list[Interval]) -> list[Interval]:
    ordered = sorted(intervals, key=lambda i: (i.start, i.end))
    merged: list[Interval] = []
    for iv in ordered:
        if merged and iv.start <= merged[-1].end + 1:
            last = merged[-1]
            merged[-1] = Interval(last.start, max(last.end, iv.end))
        else:
            merged.append(iv)
    return merged


def total_months(intervals: list[Interval]) -> int:
    """Union length of the intervals in months (overlaps counted once)."""
    return sum(iv.end - iv.start + 1 for iv in merge_intervals(intervals))


@dataclass
class RoleDates:
    start_date: date | None
    end_date: date | None
    is_current: bool
    date_precision: str
    duration_months: int | None


def resolve_role_dates(start_raw: str | None, end_raw: str | None, today: date) -> RoleDates:
    start = parse_cv_date(start_raw)
    end = parse_cv_date(end_raw)
    is_current = end.is_present
    precision = "month"
    if "unknown" in (start.precision, end.precision if not end.is_present else "month"):
        precision = "unknown"
    elif "year" in (start.precision, end.precision):
        precision = "year"
    iv = role_interval(start.value, end.value, is_current, today)
    duration = (iv.end - iv.start + 1) if iv else None
    return RoleDates(start.value, end.value, is_current, precision if iv else "unknown", duration)
