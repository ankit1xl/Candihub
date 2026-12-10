# featureos:scheduled-reports-module@1.0.10
"""Sentences shared by every output and by the list row: the schedule in words, and the row's one-line summary
(part 56). One function each, so the list, the editor's summary, the e-mail's why line and the page never compose the
same sentence twice."""

from __future__ import annotations

from app.reports.model import ReportDefinition, ScheduleDef

WEEKDAYS: tuple[str, ...] = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SHEET_WORDS: dict[str, str] = {"by_job": "by job", "by_company": "by company", "by_person": "by person",
                               "login_history": "login history"}


def clock(hhmm: str) -> str:
    """"09:00" → "9:00 AM", "13:45" → "1:45 PM", "00:15" → "12:15 AM"."""
    try:
        h, m = (int(x) for x in hhmm.split(":", 1))
    except (ValueError, AttributeError):
        return hhmm
    suffix = "AM" if h < 12 else "PM"
    return f"{(h % 12) or 12}:{m:02d} {suffix}"


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def join_words(items: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _days(weekdays: list[int]) -> str:
    days = sorted({d for d in weekdays if 1 <= d <= 7})
    if len(days) == 7 or not days:
        return "Every day"
    if days == [1, 2, 3, 4, 5]:
        return "Every weekday"
    if days == [6, 7]:
        return "Every Saturday and Sunday"
    return "Every " + join_words([WEEKDAYS[d - 1] for d in days])


def zone_words(zone: str) -> str:
    return f"{zone or 'UTC'} time"


def schedule_words(s: ScheduleDef) -> str:
    """"Every Monday at 9:00 AM, Asia/Kolkata time" — the why line of the e-mail and the page, and the editor."""
    at = f"at {clock(s.time)}, {zone_words(s.zone)}"
    if s.cadence == "daily":
        return f"{_days(s.weekdays)} {at}"
    if s.cadence == "weekly":
        day = s.weekdays[0] if s.weekdays and 1 <= s.weekdays[0] <= 7 else 1
        return f"Every {WEEKDAYS[day - 1]} {at}"
    day = s.month_day if 1 <= s.month_day <= 31 else 1
    last = " (the last day in shorter months)" if day >= 29 else ""
    return f"Every month on the {ordinal(day)}{last} {at}"


def formats_words(pdf: bool, xlsx: bool) -> str:
    if pdf and xlsx:
        return "PDF + Excel"
    if xlsx:
        return "Excel"
    if pdf:
        return "PDF"
    return "No files"


def summary_line(d: ReportDefinition, *, owner_name: str, by_you: bool, companies: int, people_picked: int) -> str:
    """The list row's second line, and the editor's summary (part 56), from one function:

    "2 parts, by job, by person · 2 companies · 3 people picked · PDF + Excel attached · by you"

    The parts counted, the breakdowns named after them; in a company report the companies and picked people (part
    160); the formats by name, attached or as a link; who owns it."""
    n = len(d.parts)
    head = "No parts" if n == 0 else f"{n} part" + ("" if n == 1 else "s")
    sheets = [SHEET_WORDS.get(s, s.replace("_", " ")) for s in d.sheets]
    bits = [", ".join([head, *sheets])]
    if d.mode == "companies":
        bits.append(f"{companies} compan{'y' if companies == 1 else 'ies'}")
        if people_picked:
            bits.append(f"{people_picked} {'person' if people_picked == 1 else 'people'} picked")
    fmt = formats_words(d.formats.pdf, d.formats.xlsx)
    if d.formats.pdf or d.formats.xlsx:
        fmt += " attached" if d.formats.attach else " as a link"
    bits.append(fmt)
    bits.append("by you" if by_you else f"by {owner_name.strip() or 'an admin'}")
    return " · ".join(bits)
