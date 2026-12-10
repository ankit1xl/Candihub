# featureos:scheduled-reports-module@1.0.10
"""The rules a report must pass before it is saved, turned on or sent (owner: B3, contract §4.2; spec "Validation",
"What makes a report sendable", parts 14, 57, 155, 157, 171, 173).

``ReportDefinition.from_json`` checks SHAPES (a list is a list); this module checks RULES and words each refusal as one
sentence keyed by the field it is about, so the builder shows it beside that field (parts 53, 57, 167). Field keys:
name, subject, note, mode, parts, companies, people, sheets, login.date_from, login.date_to, recipients,
recipients.<i>, schedule.weekdays, schedule.month_day, schedule.time, schedule.zone, formats, row_limit.

``normalise`` is applied first and never refuses: trimmed text, lower-case addresses, a part that no longer exists
dropped (spec: "A section that no longer exists is dropped on load, not an error", part 22), the row limit falling
back to the default, the zone under its current name.

Everything is re-checked on the server; the browser's checks are only for the person typing.
"""

from __future__ import annotations

import copy
import re
from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Company, ScheduledReport, User
from app.reports import catalogue
from app.reports.model import (COMPANY_ONLY_SHEETS, DEFAULT_ROW_LIMIT, EXTRA_SHEETS, LOGIN_CUSTOM_MAX_DAYS,
                               MAX_COMPANIES, MAX_NAME, MAX_NOTE, MAX_PICKED_PEOPLE, MAX_RECIPIENTS, MAX_SUBJECT,
                               ROW_LIMITS, ReportDefinition)
from app.services import mailer
from app.services.email_schedule import canonical, valid_zone

if TYPE_CHECKING:  # B1's builder.Viewer: user_id, role, company_id, name
    from app.reports.builder import Viewer

# ---------------------------------------------------------------- the sentences
NO_PARTS = "Choose at least one part or one Excel breakdown."
NO_FORMAT = "Choose PDF, Excel, or both."
SHEETS_NEED_EXCEL = "The breakdowns are Excel sheets — tick Excel."
PDF_NEEDS_PART = "The PDF needs at least one part. Tick a part in step 1, or untick PDF in step 4 to send Excel only."
NAME_MISSING = "Give the report a name."
NAME_LONG = f"The name can be {MAX_NAME} characters at most."
ONE_LINE = "Keep it on one line."
SUBJECT_LONG = f"The subject can be {MAX_SUBJECT} characters at most (the date and time are added after it)."
NOTE_LONG = f"The note can be {MAX_NOTE} characters at most."
COMPANIES_NONE = "Choose at least one company."
COMPANIES_MANY = f"A report can cover at most {MAX_COMPANIES} companies."
COMPANIES_TWICE = "A company is chosen twice."
COMPANY_GONE = "A chosen company no longer exists. Remove it from the list."
OWN_COMPANY_ONLY = "A developer's report can only be about its own company."
PEOPLE_MANY = f"A report can pick at most {MAX_PICKED_PEOPLE} people in total. Choose All people for a large company."
PEOPLE_NONE = "Tick at least one person at {company}, or choose All people."
PEOPLE_ELSEWHERE = "A picked person is not a team member of {company}."
LOGIN_ONLY_COMPANIES = "Login history is only for a report about chosen companies."
SHEETS_ONLY_COMPANIES = "{sheets} only for a report about chosen companies."
DATE_FROM_MISSING = "Choose the first date."
DATE_TO_MISSING = "Choose the last date."
DATE_BAD = "Enter a real date."
DATE_REVERSED = "The last date is before the first date."
DATE_LONG = f"Custom dates can cover at most {LOGIN_CUSTOM_MAX_DAYS} days."
RECIPIENTS_NONE = "Add at least one address. A report with no one to send it to cannot be turned on."
RECIPIENTS_MANY = (f"A report can go to at most {MAX_RECIPIENTS} addresses. For more, send it to one mailing-list "
                   "address that your mail team manages.")
RECIPIENT_BAD = "{address} is not an e-mail address. Check it for a typo."
RECIPIENT_TWICE = "{address} is already on the list."
DAILY_NO_DAY = "Choose at least one day."
WEEKLY_ONE_DAY = "Choose the day it goes out."
MONTH_DAY_BAD = "Choose a day of the month from 1 to 31."
TIME_BAD = "Choose a time, in steps of 15 minutes."
ZONE_BAD = "Choose a time zone."
NAME_TAKEN = "A report called “{name}” already exists."
UNAVAILABLE = "{parts} {verb} only for the super admin, so this report cannot carry {them}."

_LINE_BREAK = re.compile(r"[\r\n  ]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TIME = re.compile(r"^([01][0-9]|2[0-3]):(00|15|30|45)$")
MAX_RECIPIENT_NAME = 200


# ---------------------------------------------------------------- normalising (never refuses)
def _clean(text: str) -> str:
    return _CONTROL.sub("", text or "").strip()


def normalise(d: ReportDefinition) -> ReportDefinition:
    """A copy with the harmless differences taken out (see the module docstring)."""
    d = copy.deepcopy(d)
    d.name = _clean(d.name)
    d.subject = _clean(d.subject)
    d.note = _CONTROL.sub("", d.note or "").strip()
    seen: set[str] = set()
    parts: list[str] = []
    for key in d.parts:
        if key in catalogue.BY_KEY and key not in seen:  # a part that no longer exists is dropped (part 22)
            seen.add(key)
            parts.append(key)
    d.parts = parts
    d.sheets = [s for i, s in enumerate(d.sheets) if s in EXTRA_SHEETS and s not in d.sheets[:i]]
    if d.row_limit not in ROW_LIMITS:
        d.row_limit = DEFAULT_ROW_LIMIT
    for r in d.recipients:
        r.address = (r.address or "").strip().lower()
        r.name = _clean(r.name or "")[:MAX_RECIPIENT_NAME] or None
    d.login.columns = [c for i, c in enumerate(d.login.columns) if c not in d.login.columns[:i]]
    if valid_zone(d.schedule.zone):
        d.schedule.zone = canonical(d.schedule.zone)
    if d.schedule.cadence in ("daily", "weekly"):
        d.schedule.weekdays = sorted(set(d.schedule.weekdays))
    return d


def unavailable_parts(viewer: "Viewer", d: ReportDefinition) -> list[str]:
    """Labels of the ticked parts this role cannot carry (parts 5, 157), in the order they were ticked."""
    return [catalogue.BY_KEY[k].label for k in d.parts if k in catalogue.BY_KEY and not catalogue.allowed(viewer.role, k)]


def unavailable_sentence(labels: list[str]) -> str:
    many = len(labels) > 1
    joined = labels[0] if not many else ", ".join(labels[:-1]) + " and " + labels[-1]
    return UNAVAILABLE.format(parts=joined, verb="are" if many else "is", them="them" if many else "it")


# ---------------------------------------------------------------- the rules
def _iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(DATE_BAD) from None


def format_errors(d: ReportDefinition) -> dict[str, str]:
    """The four format rules of part 57, each pointing at its field."""
    errors: dict[str, str] = {}
    if not d.parts and not d.sheets:
        errors["parts"] = NO_PARTS
    if not d.formats.pdf and not d.formats.xlsx:
        errors["formats"] = NO_FORMAT
    elif d.sheets and not d.formats.xlsx:
        errors["formats"] = SHEETS_NEED_EXCEL
    elif d.formats.pdf and not d.parts and d.sheets:
        errors["formats"] = PDF_NEEDS_PART
    return errors


def rules(viewer: "Viewer", d: ReportDefinition, *, require_recipients: bool = True) -> dict[str, str]:
    """Every rule that needs no database. ``d`` is expected to be normalised."""
    errors: dict[str, str] = {}
    # name, subject, note (step 4)
    if not d.name:
        errors["name"] = NAME_MISSING
    elif len(d.name) > MAX_NAME:
        errors["name"] = NAME_LONG
    elif _LINE_BREAK.search(d.name):
        errors["name"] = ONE_LINE
    if len(d.subject) > MAX_SUBJECT:
        errors["subject"] = SUBJECT_LONG
    elif _LINE_BREAK.search(d.subject):
        errors["subject"] = ONE_LINE
    if len(d.note) > MAX_NOTE:
        errors["note"] = NOTE_LONG
    # who it is about (step 1, question A)
    if d.mode == "companies":
        ids = [c.id for c in d.companies]
        if not ids:
            errors["companies"] = COMPANIES_NONE
        elif len(ids) > MAX_COMPANIES:
            errors["companies"] = COMPANIES_MANY
        elif len(set(ids)) != len(ids):
            errors["companies"] = COMPANIES_TWICE
        elif viewer.role != catalogue.TOP_ROLE and any(i != viewer.company_id for i in ids):
            errors["companies"] = OWN_COMPANY_ONLY
        picked = sum(len(c.people) for c in d.companies if isinstance(c.people, list))
        if picked > MAX_PICKED_PEOPLE:
            errors["people"] = PEOPLE_MANY
    # parts and sheets (questions B and C), and the format rules (part 57)
    errors.update(format_errors(d))
    company_only = [s for s in d.sheets if s in COMPANY_ONLY_SHEETS]
    if d.mode != "companies" and company_only:
        if "login_history" in company_only:
            errors["sheets"] = LOGIN_ONLY_COMPANIES
        else:
            names = {"by_company": "By company", "by_person": "By person"}
            listed = [names[s] for s in company_only if s in names]
            errors["sheets"] = SHEETS_ONLY_COMPANIES.format(
                sheets=(" and ".join(listed) + (" are" if len(listed) > 1 else " is")))
    if "login_history" in d.sheets and d.login.dates == "custom":
        try:
            first = _iso_date(d.login.date_from)
        except ValueError:
            errors["login.date_from"], first = DATE_BAD, None
        else:
            if first is None:
                errors["login.date_from"] = DATE_FROM_MISSING
        try:
            last = _iso_date(d.login.date_to)
        except ValueError:
            errors["login.date_to"], last = DATE_BAD, None
        else:
            if last is None:
                errors["login.date_to"] = DATE_TO_MISSING
        if first is not None and last is not None:
            if last < first:
                errors["login.date_to"] = DATE_REVERSED
            elif (last - first).days + 1 > LOGIN_CUSTOM_MAX_DAYS:
                errors["login.date_to"] = DATE_LONG
    # who gets it (step 2)
    if not d.recipients:
        if require_recipients:
            errors["recipients"] = RECIPIENTS_NONE
    elif len(d.recipients) > MAX_RECIPIENTS:
        errors["recipients"] = RECIPIENTS_MANY
    seen: set[str] = set()
    for i, r in enumerate(d.recipients[:MAX_RECIPIENTS + 1]):
        if not mailer.valid_email(r.address) or len(r.address) > 320:
            errors[f"recipients.{i}"] = RECIPIENT_BAD.format(address=r.address or "This")
        elif r.address in seen:
            errors[f"recipients.{i}"] = RECIPIENT_TWICE.format(address=r.address)
        seen.add(r.address)
    # when (step 3)
    s = d.schedule
    days = s.weekdays or []
    if any(isinstance(x, bool) or not 1 <= x <= 7 for x in days):
        errors["schedule.weekdays"] = DAILY_NO_DAY if s.cadence == "daily" else WEEKLY_ONE_DAY
    elif s.cadence == "daily" and not days:
        errors["schedule.weekdays"] = DAILY_NO_DAY
    elif s.cadence == "weekly" and len(set(days)) != 1:
        errors["schedule.weekdays"] = WEEKLY_ONE_DAY
    if s.cadence == "monthly" and not 1 <= s.month_day <= 31:
        errors["schedule.month_day"] = MONTH_DAY_BAD
    if not isinstance(s.time, str) or not _TIME.match(s.time):
        errors["schedule.time"] = TIME_BAD
    if not valid_zone(s.zone):
        errors["schedule.zone"] = ZONE_BAD
    return errors


def scope_company_id(viewer: "Viewer") -> int | None:
    """The scope a report of this person belongs to: the developer's company, or the platform (None)."""
    return None if viewer.role == catalogue.TOP_ROLE else viewer.company_id


def name_taken(db: Session, viewer: "Viewer", name: str, report_id: int | None) -> bool:
    """A name is unique per scope, trimmed and case-insensitive (the database's unique index, said in words)."""
    cid = scope_company_id(viewer)
    q = select(func.count(ScheduledReport.id)).where(
        func.lower(func.btrim(ScheduledReport.name)) == name.strip().lower(),
        ScheduledReport.company_id.is_(None) if cid is None else ScheduledReport.company_id == cid)
    if report_id is not None:
        q = q.where(ScheduledReport.id != report_id)
    return bool(db.execute(q).scalar_one())


def validate(db: Session | None, viewer: "Viewer", d: ReportDefinition, *, report_id: int | None,
             require_recipients: bool = True, check_name: bool = True) -> dict[str, str]:
    """Field errors of a definition, {} when it can be saved. ``d`` is expected to be normalised. Without a database
    (``db`` None, the unit tests) the checks that read rows are skipped. ``check_name`` False: the preview of a report
    whose id is not known does not compare its name with the saved ones (the save does)."""
    errors = rules(viewer, d, require_recipients=require_recipients)
    if db is None:
        return errors
    if check_name and "name" not in errors and name_taken(db, viewer, d.name, report_id):
        errors["name"] = NAME_TAKEN.format(name=d.name)
    if d.mode == "companies" and d.companies and "companies" not in errors:
        ids = [c.id for c in d.companies]
        found = {c.id: c for c in db.execute(select(Company).where(Company.id.in_(ids))).scalars()}
        if any(i not in found for i in ids):
            errors["companies"] = COMPANY_GONE
        elif "people" not in errors:
            for c in d.companies:
                if c.people == "all":
                    continue
                name = found[c.id].name
                if not c.people:
                    errors["people"] = PEOPLE_NONE.format(company=name)
                    break
                n = db.execute(select(func.count(User.id)).where(
                    User.id.in_(set(c.people)), User.company_id == c.id, User.role != "super_admin")).scalar_one()
                if n != len(set(c.people)):
                    errors["people"] = PEOPLE_ELSEWHERE.format(company=name)
                    break
    return errors


def is_name_taken_only(errors: dict[str, str], d: ReportDefinition) -> bool:
    """The one refusal answered 409 NAME_TAKEN rather than 422 (contract §4.2)."""
    return list(errors) == ["name"] and errors["name"] == NAME_TAKEN.format(name=d.name)


# ---------------------------------------------------------------- recipients that are accounts
def resolve_recipients(db: Session, viewer: "Viewer", d: ReportDefinition) -> None:
    """Mark each address that is an account of the report's scope with its user id (and its name when none was
    typed); any other address is an outside recipient (user_id None). Never trusted from the browser."""
    addresses = [r.address for r in d.recipients if r.address]
    if not addresses:
        return
    q = select(User).where(func.lower(User.email).in_(addresses))
    cid = scope_company_id(viewer)
    if cid is not None:
        q = q.where(User.company_id == cid)
    accounts: dict[str, User] = {}
    for u in db.execute(q).scalars():
        key = (u.email or "").lower()
        if key not in accounts or (u.is_active and not accounts[key].is_active):
            accounts[key] = u
    for r in d.recipients:
        u = accounts.get(r.address)
        r.user_id = u.id if u is not None else None
        if u is not None and not r.name:
            r.name = u.full_name


def parse(raw: Any) -> ReportDefinition:
    """The posted definition, shape-checked (ValueError with the reason when it cannot be read)."""
    if not isinstance(raw, dict):
        raise ValueError("The report could not be read: an object is expected.")
    try:
        return ReportDefinition.from_json(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"The report could not be read: {exc}") from None
