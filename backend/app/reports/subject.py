# featureos:scheduled-reports-module@1.0.10
"""The subject every report e-mail arrives with, and the names of its files (parts 62-64, 161).

What was typed — or the report's name — then `` – <date> – <time>``: the period's own label (the day for a daily
report, the week covered for a weekly one, the month for a monthly one; the same label the body, the PDF and the
workbook print, part 72) and the time the e-mail was made, in the report's zone. A report about exactly one company
starts with that company's name, never twice. A test keeps ``[Test] `` in front. The builder's "People will see" line
comes from this same function (part 64)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.reports.model import CADENCE_WORD, Period, ReportDefinition, ReportModel
from app.reports.words import clock

SEP = " – "                      # a spaced en dash between the base, the date and the time
TEST_PREFIX = "[Test] "
COMPANY_SEP = " · "
_CADENCE = re.compile(r"\b(daily|weekly|monthly)\b", re.IGNORECASE)
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Subject:
    text: str                    # what this e-mail's subject line says (a test keeps "[Test] " in front)
    people_will_see: str         # what recipients of a real send see (part 64)
    notes: list[str] = field(default_factory=list)   # why something was added in front (part 161)
    cadence_notice: str | None = None                # 'Changed to "Weekly" in the name and subject …' (part 63)


def zone_of(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _clean(text: str) -> str:
    return _SPACES.sub(" ", (text or "").replace("\r", " ").replace("\n", " ")).strip()


def follow_cadence(text: str, cadence: str) -> str:
    """Every whole-word Daily / Weekly / Monthly becomes the schedule's word, keeping its case (part 63)."""
    word = CADENCE_WORD.get(cadence, "").lower()
    if not word:
        return text

    def swap(m: re.Match[str]) -> str:
        old = m.group(0)
        if old.isupper():
            return word.upper()
        if old[0].isupper():
            return word.capitalize()
        return word

    return _CADENCE.sub(swap, text or "")


def cadence_notice(name: str, subject: str, cadence: str) -> str | None:
    """One line saying what changed, or None when neither field holds another cadence's word."""
    changed = [label for label, value in (("name", name), ("subject", subject))
               if value and follow_cadence(value, cadence) != value]
    if not changed:
        return None
    where = " and ".join(changed)
    return f'Changed to "{CADENCE_WORD.get(cadence, cadence)}" in the {where} to match the schedule.'


def _with_company(base: str, company: str | None) -> tuple[str, list[str]]:
    company = _clean(company or "")
    if not company:
        return base, []
    if company.casefold() in base.casefold():
        return base, [f"{company} is already in the subject, so it is not added again."]
    return f"{company}{COMPANY_SEP}{base}", [
        f"“{company}{COMPANY_SEP.rstrip()}” is added in front because this report is about exactly one company."]


def subject_for(d: ReportDefinition, *, period: Period, send_at: datetime, single_company: str | None,
                test: bool) -> Subject:
    cadence = d.schedule.cadence
    base = follow_cadence(_clean(d.subject) or _clean(d.name) or "Report", cadence)
    base, notes = _with_company(base, single_company)
    at = send_at if send_at.tzinfo else send_at.replace(tzinfo=timezone.utc)
    local = at.astimezone(zone_of(period.zone))
    full = f"{base}{SEP}{period.label}{SEP}{clock(local.strftime('%H:%M'))}"
    return Subject(text=(TEST_PREFIX + full) if test else full, people_will_see=full, notes=notes,
                   cadence_notice=cadence_notice(d.name, d.subject, cadence))


def slug(text: str, limit: int = 60) -> str:
    """Lower case, ASCII, words joined by hyphens: "Acme Ltd · Weekly report" → "acme-ltd-weekly-report"."""
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return s[:limit].rstrip("-")


def _period_stamp(model: ReportModel) -> str:
    try:
        start = datetime.fromisoformat(model.period.start)
    except ValueError:
        return slug(model.period.label) or "period"
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    local = start.astimezone(zone_of(model.period.zone))
    return local.strftime("%Y-%m") if model.cadence == "monthly" else local.strftime("%Y-%m-%d")


def file_names(model: ReportModel) -> tuple[str, str]:
    """("acme-weekly-report-2026-11-16.pdf", "….xlsx"): name, period, lower case, no spaces, so an inbox sorts them;
    one company's name leads, never twice (part 161)."""
    name = slug(follow_cadence(model.report_name, model.cadence)) or "report"
    company = slug(model.single_company or "", 40)
    if company and company not in name:
        name = f"{company}-{name}"
    stem = f"{name}-{_period_stamp(model)}"
    return f"{stem}.pdf", f"{stem}.xlsx"
