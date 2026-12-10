# featureos:scheduled-reports-module@1.0.10
"""The shared types of scheduled reports (contract: reports-contract.md §3).

Two shapes live here:

* ``ReportDefinition`` — the builder's form, as saved in ``scheduled_reports.definition`` and as posted to the
  preview. Its JSON keys are the API's (camelCase is not used: the API speaks snake_case like the rest of Candihub).
* ``ReportModel`` — everything one send shows, built once by ``app.reports.builder.build_report`` and drawn by every
  output: the e-mail, the PDF, the workbook, the builder's preview and the public page. It is stored as the run's
  ``snapshot`` so the public page shows the send as it was sent. Every date in it is already an ISO string and every
  figure carries its display text, so drawing never computes a number again.

Both round-trip through JSON: ``to_json(x)`` and ``ReportModel.from_json(d)`` / ``ReportDefinition.from_json(d)``.
The TypeScript mirror is frontend/src/lib/reports.ts; keep the two in step.

Privacy: no field here holds a candidate's name, e-mail, phone, address or document text. People rows are staff
accounts, by full name only.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass, field
from typing import Any, Literal, Union

SCHEMA_VERSION = 1
DEFINITION_VERSION = 1

PRODUCT = "Candihub"
SCOPE_WORD = "company"          # the project's word for a customer organisation (part 3)
SCOPE_WORD_PLURAL = "companies"

# ---------------------------------------------------------------- the form's vocabulary
Cadence = Literal["daily", "weekly", "monthly"]
CADENCES: tuple[str, ...] = ("daily", "weekly", "monthly")
CADENCE_WORD: dict[str, str] = {"daily": "Daily", "weekly": "Weekly", "monthly": "Monthly"}

Mode = Literal["business", "companies"]       # part 155: the whole business, or chosen companies
ROW_LIMITS: tuple[int, ...] = (5, 10, 25, 0)  # "Table rows: up to 5 / 10 / 25 / all" (0 = all)
DEFAULT_ROW_LIMIT = 10

# Extra Excel sheets (step 1, question C). by_company / by_person / login_history exist only in a company report
# (parts 159, 171); by_job is offered in both modes.
ExtraSheet = Literal["by_job", "by_company", "by_person", "login_history"]
EXTRA_SHEETS: tuple[str, ...] = ("by_job", "by_company", "by_person", "login_history")
COMPANY_ONLY_SHEETS: frozenset[str] = frozenset({"by_company", "by_person", "login_history"})
PERSONAL_SHEETS: frozenset[str] = frozenset({"by_person", "login_history"})  # tagged "names" (staff names only)

LoginDates = Literal["report", "last_30", "custom"]
LoginKinds = Literal["successful", "failed", "both"]
LoginColumn = Literal["method"]                # "Signed in with": password or e-mail code. Nothing else is kept.
LOGIN_COLUMNS: tuple[str, ...] = ("method",)
LOGIN_CUSTOM_MAX_DAYS = 366
LOGIN_ROW_CAP = 20_000      # rows read into the workbook (part 184)
LOGIN_PAGE_ROWS = 2_000     # rows the public page shows (part 186)

MAX_COMPANIES = 50          # part 155 caps
MAX_PICKED_PEOPLE = 500
MAX_RECIPIENTS = 50
MAX_NOTE = 500
MAX_NAME = 120
MAX_SUBJECT = 150           # counts the typed text only; the date, time and prefixes are added after
ATTACH_LIMIT_BYTES = 8 * 1024 * 1024   # above this the files go as links, not attachments
LINK_WINDOW_DAYS = 30       # the public page and the file links work this long after a send

Tone = Literal["ok", "warn", "alert", "grey", "brand", "slate"]
Unit = Literal["count", "rate", "duration", "text"]
RunKind = Literal["scheduled", "send_now", "test", "preview"]
Verdict = Literal["Needs attention", "Watch", "On track", "Not counted"]


# ---------------------------------------------------------------- the definition (the builder's form)
@dataclass
class CompanyChoice:
    """One chosen company (company mode). ``people`` "all" stays live; a list is an exact, fixed set of user ids."""

    id: int
    people: Union[Literal["all"], list[int]] = "all"


@dataclass
class LoginFilter:
    """The Login history sheet's filter (parts 172-176). Products: Candihub is the only product, so none is chosen."""

    dates: LoginDates = "report"
    date_from: str | None = None     # ISO date, custom only
    date_to: str | None = None       # ISO date, inclusive, custom only
    kinds: LoginKinds = "successful"
    columns: list[LoginColumn] = field(default_factory=list)


@dataclass
class Recipient:
    address: str                     # lower-case
    name: str | None = None
    user_id: int | None = None       # set when the address is a Candihub account of the report's scope


@dataclass
class ScheduleDef:
    """Daily on chosen weekdays; weekly on one weekday; monthly on a day of the month (29-31: the last day of a shorter
    month). ``time`` is "HH:MM" on a 15-minute step, in ``zone`` (an IANA name)."""

    cadence: Cadence = "weekly"
    weekdays: list[int] = field(default_factory=lambda: [1])   # ISO 1=Mon..7=Sun; weekly: exactly one
    month_day: int = 1
    time: str = "09:00"
    zone: str = "UTC"


@dataclass
class Formats:
    pdf: bool = True
    xlsx: bool = False
    attach: bool = True              # attach the files (over 8 MB they go as links whatever this says)


@dataclass
class ReportDefinition:
    version: int = DEFINITION_VERSION
    name: str = ""
    subject: str = ""                # empty: the name is the subject's base
    note: str = ""                   # up to 500 characters, printed under the greeting
    mode: Mode = "business"
    companies: list[CompanyChoice] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)          # section keys from catalogue.py, in catalogue order
    row_limit: int = DEFAULT_ROW_LIMIT
    sheets: list[ExtraSheet] = field(default_factory=list)
    login: LoginFilter = field(default_factory=LoginFilter)
    recipients: list[Recipient] = field(default_factory=list)
    schedule: ScheduleDef = field(default_factory=ScheduleDef)
    formats: Formats = field(default_factory=Formats)
    compare: bool = True             # compare with the period before
    skip_empty: bool = True          # skip a send when every part is empty
    start: str = "custom"            # the starting point it was made from (part 8)

    @staticmethod
    def from_json(data: dict[str, Any]) -> "ReportDefinition":
        return _load(ReportDefinition, data)


# ---------------------------------------------------------------- the report model
@dataclass
class Explain:
    """Every number explains itself (parts 127-138)."""

    counts: str                      # what it counts, in one line ("CVs that arrived in the period")
    formula: str | None = None       # the fixed format: "Read rate = read (16) ÷ received (28) = 57%" (part 129)
    why: str | None = None           # why a zero is zero, or why the figure is "—" (parts 138, 139)
    source: str = ""                 # where it comes from, for the ⓘ and the About box


@dataclass
class Figure:
    key: str
    label: str
    value: float | int | None        # None prints "—" (null is not zero)
    display: str                     # "1,204", "57%", "2 h 5 min", "—"
    unit: Unit = "count"
    previous: float | int | None = None
    previous_display: str | None = None
    delta_display: str | None = None  # only against a real previous period of the same length (parts 105, 137)
    tone: Tone | None = None
    explain: Explain = field(default_factory=lambda: Explain(counts=""))


@dataclass
class Code:
    code: str
    meaning: str


@dataclass
class Column:
    key: str
    label: str
    kind: Literal["text", "count", "rate", "duration", "date", "datetime"] = "text"
    note: str = ""                   # what the heading means (part 131); the workbook puts it in a cell note


Cell = Union[str, int, float, None]


@dataclass
class Table:
    key: str
    title: str
    columns: list[Column]
    rows: list[list[Cell]]           # raw values; rates are 0-1, durations seconds, dates ISO strings
    display: list[list[str]] = field(default_factory=list)   # the same rows as printed ("—" for None)
    total_rows: int = 0              # rows that exist before the row limit or the cap
    note: str | None = None          # "Showing 10 of 42 jobs (Table rows: up to 10)." / cap notes
    codes: list[Code] = field(default_factory=list)          # every code in the table, explained (part 132)


@dataclass
class About:
    """The About box of a section, a sheet or the report (part 130)."""

    what: str                        # what the reader gets
    source: str                      # where it comes from (table or query, in words)
    one_row: str                     # what one row is
    measured: str                    # how it is measured


@dataclass
class Standing:
    """A standing bar with counts in its legend (part 106): parts of one whole."""

    label: str
    parts: list[StandingPart]


@dataclass
class StandingPart:
    label: str
    count: int
    tone: Tone


@dataclass
class FunnelStep:
    """Each a subset of the one before; printed as counts, never percentages (part 107)."""

    label: str
    count: int


@dataclass
class Section:
    key: str                         # catalogue key
    label: str
    group: str                       # catalogue group label
    line: str                        # the one plain line from the catalogue
    summary: str                     # the sentence for the e-mail's facts table
    about: About
    figures: list[Figure] = field(default_factory=list)      # e-mail tiles, four to a row
    standing: Standing | None = None
    funnel: list[FunnelStep] | None = None
    table: Table | None = None       # detail rows (row limit applied); also the section's detail sheet
    empty: bool = False              # nothing happened in the period (skip-when-empty looks at every section)
    empty_line: str | None = None    # "No CVs arrived in this period."
    notes: list[str] = field(default_factory=list)


@dataclass
class LoginGroup:
    """One person on the Login history sheet: their rows, then a count per product and a total (parts 181-182)."""

    person: str                      # full name, or "Deleted member"
    company: str
    role: str
    status: str                      # Active / Switched off / Deleted member
    rows: list[list[Cell]]           # one row per login: date-time (ISO, report zone), result, method (if chosen)
    per_product: list[list[Cell]]    # [["Candihub", 12]]
    total: int


@dataclass
class LoginHistory:
    date_from: str
    date_to: str
    dates_label: str                 # "Same dates as the report: 5–11 Oct 2026"
    kinds_label: str                 # "Successful logins"
    columns: list[Column]
    groups: list[LoginGroup]
    total_rows: int                  # exact total, even when capped (part 184)
    capped: bool
    summary: list[list[Cell]]        # the summary block above: people, logins, failed, days with a login…
    note: str | None = None


@dataclass
class Sheet:
    key: str                         # "section:<key>", "by_job", "by_company", "by_person", "login_history"
    title: str                       # the tab name (31 characters at most, unique)
    about: About
    table: Table | None = None
    login: LoginHistory | None = None


@dataclass
class BoardTile:
    slot: int                        # 1-6
    label: str
    display: str                     # the figure as printed ("57%", "12", "—")
    value: float | int | None
    line1: str
    line2: str
    line2_warning: bool = False
    tone: Tone = "slate"
    explain: Explain = field(default_factory=lambda: Explain(counts=""))


@dataclass
class BoardChart:
    """One of the six pictures. ``data`` is the payload of its ``kind`` (contract §3.3). The writer draws the SVG;
    an empty chart is never drawn: ``data`` then carries its calm empty state."""

    slot: int                        # 1-6
    kind: str                        # donut funnel by_group weeks how_late by_type | activity_by_company
                                     # people_standing joined_left quiet_by_company products coming_up
    title: str
    subtitle: str
    data: dict[str, Any]


@dataclass
class KeyPoint:
    mark: Literal["dot", "up", "square"]
    tone: Tone
    text: str


@dataclass
class OversightRow:
    check: str
    value: str                       # "57%" or "12 of 28 (43%)" or "— nothing … yet"
    rate: float | None               # 0-1 when it is a rate
    result: Verdict


@dataclass
class Board:
    """The Summary sheet (parts 75-88; company board part 162). Built once; the workbook and the preview draw it."""

    mode: Literal["track", "company"]
    title: str                       # "<Workspace> — <Report name>"
    badge: Verdict | None            # None on a company board
    subtitle: str                    # "<Covers> · <Cadence> report · <period> · Made <when> (<zone>)"
    tiles: list[BoardTile]
    charts: list[BoardChart]
    at_a_glance: list[list[str]]     # Card · Figure · What it counts · Formula with numbers
    key_points: list[KeyPoint]
    chase_first: list[list[Cell]]    # Person · Group · A overdue · B overdue · What to chase (track board only)
    oversight: list[OversightRow]
    oversight_worst: Verdict | None
    measure_tables: list[Table]
    breakdown: Table | None
    about: list[list[str]]           # Setting · Value
    notes: list[list[str]]           # Topic · What it means


@dataclass
class Period:
    start: str                       # ISO instant, inclusive
    end: str                         # ISO instant, exclusive
    label: str                       # "Tue 18 Nov 2026" · "5–11 Oct 2026" · "September 2026"
    zone: str                        # IANA name
    zone_label: str                  # "Asia/Kolkata (GMT+5:30)"


@dataclass
class Covers:
    line: str                        # "Covers: Acme (3 people), Beta (all people) · Products: all" (part 160)
    companies: list[CoveredCompany] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)   # chosen companies that are gone (part 163)


@dataclass
class CoveredCompany:
    id: int
    name: str
    people: Union[Literal["all"], int]


@dataclass
class ReportModel:
    schema_version: int
    product: str
    scope_word: str
    kind: RunKind
    workspace: str                   # the company's name, or "Candihub platform"
    report_name: str
    cadence: Cadence
    cadence_word: str                # Daily / Weekly / Monthly
    mode: Mode
    period: Period
    previous: Period | None          # the period before, when compare is on
    made_at: str                     # ISO instant
    made_at_display: str             # "Mon 17 Nov 2026, 9:00 AM"
    owner_name: str
    covers: Covers
    note: str
    sections: list[Section]
    sheets: list[Sheet]
    board: Board
    formats: Formats
    empty: bool                      # every section empty: a skip-when-empty report is not sent
    excluded: list[str] = field(default_factory=list)   # what is never in a report, said once (part 2)
    notes: list[str] = field(default_factory=list)      # caps, left-out companies, unavailable parts
    single_company: str | None = None                   # exactly one company: its name leads subject and files (161)

    @staticmethod
    def from_json(data: dict[str, Any]) -> "ReportModel":
        return _load(ReportModel, data)


def to_json(obj: Any) -> Any:
    """A dataclass (or list/dict of them) as plain JSON values."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_json(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, (list, tuple)):
        return [to_json(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): to_json(v) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------- loading JSON back into the dataclasses
_HINTS: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    if cls not in _HINTS:
        _HINTS[cls] = typing.get_type_hints(cls, globalns=globals())
    return _HINTS[cls]


def _load(tp: Any, value: Any) -> Any:
    origin = typing.get_origin(tp)
    if tp is Any:
        return value
    if origin in (Union, types.UnionType):
        args = typing.get_args(tp)
        if value is None:
            if type(None) in args:
                return None
            raise ValueError("a value is required")
        errors: list[str] = []
        for arg in args:
            if arg is type(None):
                continue
            try:
                return _load(arg, value)
            except (TypeError, ValueError) as exc:
                errors.append(str(exc))
        raise ValueError("; ".join(errors) or "unexpected value")
    if origin is Literal:
        if value not in typing.get_args(tp):
            raise ValueError(f"{value!r} is not one of {typing.get_args(tp)}")
        return value
    if origin is list:
        if not isinstance(value, list):
            raise ValueError("a list is expected")
        (item,) = typing.get_args(tp) or (Any,)
        return [_load(item, v) for v in value]
    if origin is dict:
        if not isinstance(value, dict):
            raise ValueError("an object is expected")
        return dict(value)
    if dataclasses.is_dataclass(tp):
        if not isinstance(value, dict):
            raise ValueError(f"an object is expected for {tp.__name__}")
        hints = _hints(tp)
        kwargs = {}
        for f in dataclasses.fields(tp):
            if f.name in value:
                kwargs[f.name] = _load(hints[f.name], value[f.name])
        return tp(**kwargs)
    if tp is bool:
        if not isinstance(value, bool):
            raise ValueError("true or false is expected")
        return value
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("a whole number is expected")
        return value
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("a number is expected")
        return value
    if tp is str:
        if not isinstance(value, str):
            raise ValueError("text is expected")
        return value
    if tp is type(None):
        if value is not None:
            raise ValueError("null is expected")
        return None
    raise TypeError(f"cannot load {tp!r}")
