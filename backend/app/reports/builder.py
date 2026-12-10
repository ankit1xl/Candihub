# featureos:scheduled-reports-module@1.0.10
"""The one report-model builder: every figure in the preview, the e-mail, the PDF, the workbook and the public page
comes from :func:`build_report` (contract §5; parts 13, 23, 49, 50, 72, 86, 87).

* It reads only (``tenancy.SYSTEM`` for the read, every query filtered by :func:`scope_company_ids`), and the same
  inputs give the same numbers.
* A developer's report covers its own company, whatever its definition says (part 49). The super admin's covers every
  company (the whole business) or the chosen ones, with a per-company breakdown in every section (part 50).
* The exclusion list (``catalogue.EXCLUDED``) is applied first: no query selects a column on it, and every report
  says what is never in it (part 2).
* A part that no longer exists, or that the role may not carry, is left out and said once (part 22, 157); a part that
  fails to read is left out with a note instead of failing the send (part 22).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import tenancy
from app.reports import board as bd
from app.reports import catalogue
from app.reports import data as dt
from app.reports import explain as ex
from app.reports import login_history as lh
from app.reports import model as m
from app.reports import people as pp
from app.reports.model import Period, ReportDefinition, ReportModel, RunKind

UTC = timezone.utc
PLATFORM_WORKSPACE = f"{m.PRODUCT} platform"


@dataclass(frozen=True)
class Viewer:
    user_id: int | None
    role: Literal["super_admin", "developer"]
    company_id: int | None      # the developer's company; None for the super admin
    name: str                   # full name


@dataclass(frozen=True)
class BuildContext:
    definition: ReportDefinition
    viewer: Viewer              # the owner for sends; the signed-in person for preview/test
    kind: RunKind
    period: Period
    previous: Period | None     # set when definition.compare
    now: datetime               # aware UTC
    zone: str


# ---------------------------------------------------------------- scope
def _chosen(d: ReportDefinition) -> list[m.CompanyChoice]:
    seen: set[int] = set()
    out = []
    for c in d.companies:
        if c.id not in seen:
            seen.add(c.id)
            out.append(c)
    return out


def scope_company_ids(db: Session, ctx: BuildContext) -> list[int] | None:
    """The companies a report may read: None = every company (the super admin's whole business). A developer gets its
    own company, whatever the definition says; chosen companies that no longer exist are left out."""
    v = ctx.viewer
    if v.role != "super_admin":
        return [v.company_id] if v.role == "developer" and v.company_id else []
    if ctx.definition.mode != "companies":
        return None
    ids = [c.id for c in _chosen(ctx.definition)]
    if not ids:
        return []
    with tenancy.scoped(db, tenancy.SYSTEM):
        found = {r[0] for r in db.execute(text("SELECT id FROM companies WHERE id = ANY(:ids)"), {"ids": ids}).all()}
    return [i for i in ids if i in found]


def _picked(ctx: BuildContext, ids: list[int] | None) -> dict[int, list[int]]:
    if ctx.definition.mode != "companies" or ids is None:
        return {}
    allowed = set(ids)
    out: dict[int, list[int]] = {}
    for c in _chosen(ctx.definition):
        if c.id in allowed and isinstance(c.people, list):
            out[c.id] = sorted({int(u) for u in c.people})
    return out


def _companies(db: Session, ids: list[int] | None) -> list[dt.CompanyRow]:
    sql = "SELECT id, name, is_active, created_at FROM companies"
    params: dict[str, Any] = {}
    if ids is not None:
        sql += " WHERE id = ANY(:ids)"
        params["ids"] = ids
    rows = db.execute(text(sql + " ORDER BY lower(name), id"), params).all()
    return [dt.CompanyRow(r[0], r[1], bool(r[2]), r[3]) for r in rows]


def _frame(db: Session, ctx: BuildContext) -> tuple[dt.Frame, list[str]]:
    d = ctx.definition
    ids = scope_company_ids(db, ctx)
    companies = _companies(db, ids)
    left_out: list[str] = []
    if ctx.viewer.role == "super_admin" and d.mode == "companies":
        found = {c.id for c in companies}
        left_out = [f"A chosen company that is no longer in {m.PRODUCT} (number {c.id})"
                    for c in _chosen(d) if c.id not in found]
    previous = ctx.previous if d.compare else None
    f = dt.Frame(company_ids=ids, companies=companies, picked=_picked(ctx, ids),
                 start=ex.parse(ctx.period.start), end=ex.parse(ctx.period.end),
                 prev_start=ex.parse(previous.start) if previous else None,
                 prev_end=ex.parse(previous.end) if previous else None,
                 now=ctx.now, zone=ctx.zone, period=ctx.period,
                 row_limit=d.row_limit if d.row_limit in m.ROW_LIMITS else m.DEFAULT_ROW_LIMIT, mode=d.mode)
    return f, left_out


def _covers(f: dt.Frame, ctx: BuildContext, left_out: list[str]) -> m.Covers:
    """The one line every output prints (part 160)."""
    if f.company_ids is None:
        line = f"Covers: every company ({ex.count(len(f.companies))}) · Products: all"
        return m.Covers(line=line, companies=[], left_out=[])
    covered = [m.CoveredCompany(c.id, c.name, len(f.picked[c.id]) if c.id in f.picked else "all") for c in f.companies]
    parts = [f"{c.name} ({'all people' if c.people == 'all' else ex.plural(c.people, 'person', 'people')})"
             for c in covered]
    line = f"Covers: {', '.join(parts) if parts else 'no company'} · Products: all"
    return m.Covers(line=line, companies=covered, left_out=left_out)


def _workspace(f: dt.Frame, ctx: BuildContext) -> str:
    if ctx.viewer.role == "developer":
        return f.companies[0].name if f.companies else m.PRODUCT
    if ctx.definition.mode == "companies" and len(f.companies) == 1:
        return f.companies[0].name
    return PLATFORM_WORKSPACE


# ---------------------------------------------------------------- the extra sheets
SHEET_INFO = {
    "by_job": ("By job", "One row per job: who added it, its status, candidates scored, matches by band, shortlisted "
                         "and rejection e-mails."),
    "by_company": ("By company", "One row per chosen company: people, active, new, switched off, gone quiet, CVs "
                                 "and jobs."),
    "by_person": ("By person", "One row per team member: role, company, status, last sign-in, joined and switched "
                               "off, with login counts. Names only — never an e-mail address."),
    "login_history": ("Login history", "Every login of each person — which day, what time — with a count per "
                                       "product and a total under each person."),
}
COMPANY_ONLY_REFUSAL = {
    "by_company": "By company is only for a report about chosen companies.",
    "by_person": "By person is only for a report about chosen companies.",
    "login_history": "Login history is only for a report about chosen companies.",
}


def _by_job(db: Session, f: dt.Frame) -> m.Sheet:
    js, total = dt.jobs_facts(db, f, people=True)
    rf = dt.rejection_facts(db, f)
    per: dict[int | None, dt.RejectionCounts] = {}
    for (_c, jid, _b), v in rf.items():
        per.setdefault(jid, dt.RejectionCounts(sent_pp=None, failed_pp=None)).add(v)
    cols = [m.Column("job", "Job", "text", "The job's title as the team wrote it."), dt.company_col(),
            m.Column("added_by", "Added by", "text", "The team member who added it; Deleted member where the account "
                                                     "is gone."),
            m.Column("status", "Status", "text", "Where the job stands now; see the code guide."),
            m.Column("added_on", "Added on", "date", "The day it was added."),
            m.Column("scored", "Candidates scored", "count", "Candidates with a score for the job."),
            *[m.Column(k, label, "count", f"{rule}.") for k, label, rule in dt.BANDS],
            m.Column("shortlisted", "Shortlisted", "count", "On the job's shortlist now."),
            m.Column("shortlisted_p", "Shortlisted in the period", "count", "Added to the shortlist in the period."),
            m.Column("rej_sent", "Rejection e-mails sent", "count", "Sent for this job, all time."),
            m.Column("rej_overdue", "Rejection e-mails past due day", "count", "Past their due day and not sent, now.")]
    rows = []
    for j in sorted(js, key=lambda j: (f.company(j.company_id).lower(), j.title.lower(), j.id)):
        r = per.get(j.id)
        rows.append([j.title, f.company(j.company_id), j.added_by, dt.JOB_STATUS.get(j.status, j.status),
                     ex.local_iso(j.created_at, f.zone), j.scored, j.strong, j.good, j.partial, j.weak, j.shortlisted,
                     j.shortlisted_in_period, r.sent if r else 0, r.overdue if r else 0])
    t = dt.table(f, "by_job", "By job", cols, rows, "jobs", codes=[*dt.JOB_CODES, *dt.BAND_CODES], limit=0,
                 capped_at=total if total > len(js) else None)
    about = m.About(what=SHEET_INFO["by_job"][1], source="Jobs & matching (job_descriptions, candidate_job_scores, "
                    "shortlists, mail_rejections)", one_row="One job",
                    measured="Counts per job; scores and statuses as they stand now, shortlisting in the period")
    return m.Sheet("by_job", "By job", about, t)


def _by_company(db: Session, f: dt.Frame) -> m.Sheet:
    t = bd.by_company_table(f, dt.company_facts(db, f))
    about = m.About(what=SHEET_INFO["by_company"][1], source="Companies, Settings → Users, the sign-in log, Candidates "
                    "and Jobs & matching", one_row="One chosen company",
                    measured="People counted once; active = signed in during the 30 days before the period ended. "
                             "Candihub keeps no revenue, renewals or licences, so those columns do not exist.")
    return m.Sheet("by_company", "By company", about, t)


def _report_people(db: Session, f: dt.Frame) -> list[lh.Person]:
    return [lh.Person(s, picked=s.company_id in f.picked) for s in dt.report_staff(db, f)]


def _by_person(db: Session, f: dt.Frame, d: ReportDefinition, ctx: BuildContext) -> m.Sheet:
    tf = dt.team_facts(db, f)
    dates = lh.dates_for(d.login, ctx.period, ctx.now, f.zone)
    kinds = d.login.kinds if d.login.kinds in lh.KINDS else "successful"
    tot = lh.totals(db, [s.id for s in tf.staff], dates.start, dates.end, kinds, f.zone)
    people = [p for p in _report_people(db, f)
              if p.staff.is_active or p.picked or tot.get(p.staff.id)
              or (p.staff.switched_off_at is not None and p.staff.switched_off_at >= f.start)]
    cols = [m.Column("name", "Name", "text", "The team member's full name (never an e-mail address)."),
            dt.company_col(), m.Column("role", "Role", "text", "Developer, Recruiter or Employee."),
            m.Column("status", "Status", "text", "Active, Gone quiet or Left; see “Why this status”."),
            m.Column("why", "Why this status", "text", "The rule behind the status, with this person's dates."),
            m.Column("last", "Last sign-in", "datetime", "The latest sign-in before the period ended."),
            m.Column("joined", "Joined", "date", "The day the account was made."),
            m.Column("left", "Switched off on", "date", "The day the account was switched off, where it was kept.")]
    if kinds in ("successful", "both"):
        cols += [m.Column("logins", "Logins (total)", "count", f"Successful sign-ins, {dates.label}."),
                 m.Column("logins_by_product", "Logins by product", "text", "The same count per product.")]
    if kinds in ("failed", "both"):
        cols += [m.Column("failed", "Failed (total)", "count", f"Refused passwords, {dates.label}."),
                 m.Column("failed_by_product", "Failed by product", "text", "The same count per product.")]
    rows = []
    for p in people:
        s = p.staff
        last = tf.last.get(s.id)
        if not s.is_active:
            status = lh.status_of(s, f.zone)
            why = "Switched off by a developer or the super admin; Candihub keeps the account."
        elif tf.active(s):
            status, why = "Active", f"Signed in on {ex.day(last, f.zone)}, within the last 30 days."
        else:
            status = "Gone quiet"
            why = (f"No sign-in since {ex.day(last, f.zone)} — more than 30 days before the period ended."
                   if last else "Has never signed in.")
        t = tot.get(s.id, lh.Totals())
        row: list[m.Cell] = [s.name, s.company, pp.role_word(s.role), status, why, ex.local_iso(last, f.zone),
                             ex.local_iso(s.created_at, f.zone), ex.local_iso(s.switched_off_at, f.zone)]
        if kinds in ("successful", "both"):
            row += [t.logins, f"{m.PRODUCT} {ex.count(t.logins)}" if t.logins else "No logins"]
        if kinds in ("failed", "both"):
            row += [t.failed, f"{m.PRODUCT} {ex.count(t.failed)}" if t.failed else "No failed logins"]
        rows.append(row)
    tab = dt.table(f, "by_person", "By person", cols, rows, "people", limit=0,
                   codes=[m.Code("Active", "Signed in during the 30 days before the period ended."),
                          m.Code("Gone quiet", "Switched on, with no sign-in in those 30 days."),
                          m.Code("Left on <date>", "Switched off on that day (Candihub never deletes an account).")])
    about = m.About(what=SHEET_INFO["by_person"][1],
                    source="Settings → Users and the sign-in log of the chosen companies",
                    one_row="One team member of a chosen company (picked people only, where people were picked)",
                    measured=f"Login counts cover {dates.label} ({lh.KINDS_LABEL[kinds].lower()}), the same as the "
                             "Login history sheet. A person with none reads 0.")
    return m.Sheet("by_person", "By person", about, tab)


def _login_sheet(db: Session, f: dt.Frame, d: ReportDefinition, ctx: BuildContext) -> m.Sheet:
    wanted = d.formats.xlsx
    cap = m.LOGIN_PAGE_ROWS if ctx.kind == "preview" else m.LOGIN_ROW_CAP
    built = lh.build(db, _report_people(db, f), d.login, ctx.period, ctx.now, f.zone, with_rows=wanted, cap=cap)
    if ctx.kind == "preview" and wanted and built.history.total_rows > cap:
        built.history.note = ((built.history.note or "") + f" The preview reads the first {ex.count(cap)} logins; the "
                              f"file that is sent lists up to {ex.count(m.LOGIN_ROW_CAP)}.").strip()
    return m.Sheet("login_history", "Login history", lh.about(), None, built.history)


def _sheet_empty(s: m.Sheet, f: dt.Frame, db: Session) -> bool:
    if s.login is not None:
        return s.login.total_rows == 0
    if s.key == "by_job":
        js, _ = dt.jobs_facts(db, f, people=True)
        return not any(f.start <= j.created_at < f.end or j.shortlisted_in_period for j in js)
    tf = dt.team_facts(db, f)
    moved = any(f.start <= x.created_at < f.end or (x.switched_off_at is not None and f.start <= x.switched_off_at < f.end)
                for x in tf.staff)
    signed_in = any(tf.in_period.values())
    if s.key == "by_company":
        return not (moved or signed_in or any(d["cvs"] for d in dt.company_facts(db, f).values()))
    if s.key == "by_person":
        return not (moved or signed_in)
    return False


# ---------------------------------------------------------------- the model
def build_report(db: Session, ctx: BuildContext) -> ReportModel:
    """The report model of one send or one preview. Read-only; same inputs → same numbers."""
    d = ctx.definition
    notes: list[str] = []
    with tenancy.scoped(db, tenancy.SYSTEM):
        f, left_out = _frame(db, ctx)
        if left_out:
            notes.append(f"{ex.plural(len(left_out), 'chosen company', 'chosen companies')} no longer "
                         f"{'exists' if len(left_out) == 1 else 'exist'} in {m.PRODUCT} and "
                         f"{'was' if len(left_out) == 1 else 'were'} left out.")
        sections: list[m.Section] = []
        seen: set[str] = set()
        unknown: list[str] = []
        locked: list[str] = []
        failed: list[str] = []
        for key in d.parts:
            if key in seen:
                continue
            seen.add(key)
            part = catalogue.BY_KEY.get(key)
            if part is None or key not in dt.SECTIONS:
                unknown.append(key)
                continue
            if not catalogue.allowed(ctx.viewer.role, key):
                locked.append(part.label)
                continue
            try:
                with db.begin_nested():
                    sections.append(dt.SECTIONS[key](db, f, part))
            except Exception:  # noqa: BLE001 — one part that cannot be read never stops the send (part 22)
                import logging

                logging.getLogger("ats.reports").exception("Report part %s could not be read", key)
                failed.append(part.label)
        if unknown:
            notes.append(f"This report named {ex.plural(len(unknown), 'part')} that no longer "
                         f"{'exists' if len(unknown) == 1 else 'exist'} in {m.PRODUCT}; "
                         f"{'it was' if len(unknown) == 1 else 'they were'} left out.")
        if locked:
            notes.append(f"Left out because only the super admin may carry {'it' if len(locked) == 1 else 'them'}: "
                         f"{', '.join(locked)}.")
        if failed:
            notes.append(f"Could not be read this time and left out: {', '.join(failed)}.")
        sheets: list[m.Sheet] = []
        for key in m.EXTRA_SHEETS:
            if key not in d.sheets:
                continue
            if key in m.COMPANY_ONLY_SHEETS and d.mode != "companies":
                notes.append(COMPANY_ONLY_REFUSAL[key])
                continue
            try:
                with db.begin_nested():
                    if key == "by_job":
                        sheets.append(_by_job(db, f))
                    elif key == "by_company":
                        sheets.append(_by_company(db, f))
                    elif key == "by_person":
                        sheets.append(_by_person(db, f, d, ctx))
                    else:
                        sheets.append(_login_sheet(db, f, d, ctx))
            except Exception:  # noqa: BLE001
                import logging

                logging.getLogger("ats.reports").exception("Report sheet %s could not be read", key)
                notes.append(f"The {SHEET_INFO[key][0]} sheet could not be read this time and was left out.")
        if f.picked:
            notes.append("Where people were picked, parts about what a person did count only those people; the "
                         "company's own counts (CVs from the HR inbox, candidates, matches, rejection e-mails) stay "
                         "the whole company's.")
        covers = _covers(f, ctx, left_out)
        workspace = _workspace(f, ctx)
        name = d.name.strip() or "Untitled report"
        cadence = d.schedule.cadence if d.schedule.cadence in m.CADENCES else "weekly"
        made = ctx.now
        subtitle = (f"{covers.line} · {m.CADENCE_WORD[cadence]} report · {ctx.period.label} · Made "
                    f"{ex.when(made, ctx.zone)} ({ctx.period.zone_label})")
        title = f"{workspace} — {name}"
        about = bd._about(f, workspace, covers.line, name, made)
        with db.begin_nested():
            if d.mode == "companies":
                board = bd.company_board(db, f, title=title, subtitle=subtitle, about=about)
            else:
                board = bd.track_board(db, f, title=title, subtitle=subtitle, about=about)
        if any(n for n in notes):
            board.notes = board.notes + [["Report notes", " ".join(notes)]]
        empty_sections = all(s.empty for s in sections)
        empty_sheets = all(_sheet_empty(s, f, db) for s in sheets)
        empty = (bool(sections) or bool(sheets)) and empty_sections and empty_sheets
        if not sections and not sheets:
            empty = True
        if d.mode == "companies" and not f.companies:
            empty = True
            notes.append("Every chosen company is gone, so there is nothing to report.")
    single = f.companies[0].name if d.mode == "companies" and len(f.companies) == 1 else None
    return ReportModel(
        schema_version=m.SCHEMA_VERSION, product=m.PRODUCT, scope_word=m.SCOPE_WORD, kind=ctx.kind,
        workspace=workspace, report_name=name, cadence=cadence, cadence_word=m.CADENCE_WORD[cadence], mode=d.mode,
        period=ctx.period, previous=ctx.previous if d.compare else None, made_at=made.astimezone(UTC).isoformat(),
        made_at_display=ex.when(made, ctx.zone), owner_name=ctx.viewer.name, covers=covers, note=d.note.strip(),
        sections=sections, sheets=sheets, board=board, formats=d.formats, empty=empty,
        excluded=list(catalogue.EXCLUDED), notes=notes, single_company=single)


# ---------------------------------------------------------------- the builder's options (catalogue part)
def _start_definition(s: catalogue.Start, viewer: Viewer, zone: str) -> dict[str, Any]:
    parts = [p for p in s.parts if catalogue.allowed(viewer.role, p)]
    companies: list[m.CompanyChoice] = []
    if s.mode == "companies" and viewer.role == "developer" and viewer.company_id:
        companies = [m.CompanyChoice(viewer.company_id, "all")]
    weekdays = {"daily": [1, 2, 3, 4, 5], "weekly": [1], "monthly": [1]}[s.cadence]
    d = ReportDefinition(name=s.label, mode=s.mode, companies=companies, parts=parts, sheets=list(s.sheets),
                         schedule=m.ScheduleDef(cadence=s.cadence, weekdays=weekdays, month_day=1, time="09:00", zone=zone),
                         formats=m.Formats(pdf="pdf" in s.formats and bool(parts), xlsx="xlsx" in s.formats or not parts,
                                           attach=True), start=s.key)
    return m.to_json(d)


def options_out(db: Session, viewer: Viewer, zone: str = "UTC") -> dict[str, Any]:
    """The catalogue part of ReportOptions: built per role (part 48) — the developer is offered the parts that mean
    something inside one company; the super admin also the platform parts, each marked with its lock (part 5)."""
    groups = []
    for g in catalogue.GROUPS:
        parts = [{"key": p.key, "label": p.label, "group": p.group, "line": p.line, "company_line": p.company_line,
                  "source": p.source, "one_row": p.one_row, "measured": p.measured, "locked": False,
                  "locked_reason": p.locked_reason, "per_person": p.per_person}
                 for p in catalogue.parts_for(viewer.role) if p.group == g]
        if parts:
            groups.append({"label": g, "parts": parts})
    sheets = [{"key": k, "label": SHEET_INFO[k][0], "line": SHEET_INFO[k][1], "company_only": k in m.COMPANY_ONLY_SHEETS,
               "personal": k in m.PERSONAL_SHEETS} for k in m.EXTRA_SHEETS]
    custom = ReportDefinition(start="custom", schedule=m.ScheduleDef(zone=zone))
    starts = [{"key": "custom", "label": "Custom report", "line": "Start empty and pick every part yourself.",
               "definition": m.to_json(custom)}]
    starts += [{"key": s.key, "label": s.label, "line": s.line, "definition": _start_definition(s, viewer, zone)}
               for s in catalogue.STARTS if viewer.role in s.roles]
    return {"groups": groups, "sheets": sheets, "starts": starts, "excluded": list(catalogue.EXCLUDED),
            "login_columns": list(lh.LOGIN_COLUMN_OPTIONS), "login_not_kept": lh.NOT_KEPT}


# ---------------------------------------------------------------- the size check (part 179)
def login_size(db: Session, ctx: BuildContext) -> dict[str, Any]:
    """≈ how many logins of how many people the next e-mail's Login history sheet would list: one count query over
    the per-person index (part 188)."""
    d = ctx.definition
    if d.mode != "companies":
        return {"rows": 0, "people": 0, "capped": False, "message": COMPANY_ONLY_REFUSAL["login_history"]}
    with tenancy.scoped(db, tenancy.SYSTEM):
        f, _left = _frame(db, ctx)
        staff = dt.report_staff(db, f)
        dates = lh.dates_for(d.login, ctx.period, ctx.now, ctx.zone)
        kinds = d.login.kinds if d.login.kinds in lh.KINDS else "successful"
        rows = lh.size(db, [s.id for s in staff], dates.start, dates.end, kinds)
    people = sum(1 for s in staff if s.is_active or s.company_id in f.picked)
    noun = "failed login" if kinds == "failed" else "login"
    message = (f"≈ {ex.plural(rows, noun)} of {ex.plural(people, 'person', 'people')} would be in the next email's "
               f"sheet ({dates.short}).")
    capped = rows > m.LOGIN_ROW_CAP
    if capped:
        message += (f" That is over the {ex.count(m.LOGIN_ROW_CAP)}-row cap: the sheet would list the first "
                    f"{ex.count(m.LOGIN_ROW_CAP)} and the totals would still count every login. Choose shorter dates "
                    "or fewer companies to list them all.")
    return {"rows": rows, "people": people, "capped": capped, "message": message}


def owner_problem(db: Session, owner_id: int | None, company_id: int | None) -> str | None:
    """Why a report's owner can no longer send it, or None (B3's sweep calls this; parts 121, 122)."""
    return pp.owner_problem(db, owner_id, company_id)
