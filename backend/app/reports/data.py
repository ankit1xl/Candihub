# featureos:scheduled-reports-module@1.0.10
"""The sections of a report, read from Candihub's own tables (parts 1, 31, 49, 50, 118-120, 127-147, 156, 158).

Every query here runs inside the builder's ``tenancy.SYSTEM`` block and is filtered by the report's companies
(:class:`Frame`): a developer's report reads its own company only, whatever its definition says (part 49). Counts
only: no candidate's name, e-mail, phone, address, link or document text is selected, and staff appear by full name
(contract §0.2). Job titles and company names are the hiring business's own words and may appear.

Rules every section follows:

* null is not zero (part 139): a median or a rate with nothing behind it is ``None`` ("—") with its reason;
* every zero says why (part 138), with the latest date where one helps ("the last one arrived on …");
* a change is shown only against a real previous period of the same length (parts 105, 137);
* a person column reads the account with an outer join; no account → ``Deleted member`` (parts 118-120);
* picked people narrow only what a person did (``catalogue.Part.per_person``); company-owned counts stay the whole
  company's, and the section says so (part 158);
* lists are capped at 20,000 rows and say so (part 88).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.reports import catalogue
from app.reports import explain as ex
from app.reports import model as m
from app.reports import people as pp

UTC = timezone.utc
LIST_CAP = 20_000
ACTIVE_DAYS = 30
PENDING_DOCS = ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings")
READ_DOCS = ("completed", "duplicate", "not_cv")
JOB_PREPARING = ("draft", "processing", "review", "embedding")
JOB_READ = ("review", "embedding", "ready", "archived")
OPEN_REJECTIONS = ("scheduled", "held", "sending")
DEFAULT_REJECTION_DAYS = 14   # app/mail/rejections.DEFAULTS["days"]: a company that never saved its setting
BANDS = (("strong", "Strong match", "Score 80 or more"), ("good", "Good match", "Score 65 to 79"),
         ("partial", "Partial match", "Score 50 to 64"), ("weak", "Weak match", "Score under 50"))
BAND_LABEL = {k: label for k, label, _ in BANDS}


# ---------------------------------------------------------------- the frame every query is filtered by
@dataclass(frozen=True)
class CompanyRow:
    id: int
    name: str
    is_active: bool
    created_at: datetime


@dataclass
class Frame:
    company_ids: list[int] | None            # None: every company (the super admin's whole business)
    companies: list[CompanyRow]              # the covered companies, A→Z
    picked: dict[int, list[int]]             # company id → the picked people (company mode); absent = all people
    start: datetime
    end: datetime                            # exclusive
    prev_start: datetime | None
    prev_end: datetime | None
    now: datetime
    zone: str
    period: m.Period
    row_limit: int
    mode: str
    cache: dict[str, Any] = field(default_factory=dict)

    @property
    def multi(self) -> bool:
        """More than one company: every section carries a per-company breakdown (part 50)."""
        return self.company_ids is None or len(self.company_ids) != 1

    @property
    def compare(self) -> bool:
        return self.prev_start is not None and self.prev_end is not None

    @property
    def names(self) -> dict[int, str]:
        return {c.id: c.name for c in self.companies}

    def where(self, col: str) -> str:
        return "TRUE" if self.company_ids is None else f"{col} = ANY(:cids)"

    def person_where(self, company_col: str, user_col: str, *, keep: str | None = None) -> str:
        """Picked people narrow what a person did; ``keep`` is a condition for rows nobody did (the HR inbox)."""
        if not self.picked:
            return "TRUE"
        extra = f"({keep}) OR " if keep else ""
        return f"({extra}NOT ({company_col} = ANY(:pcids)) OR {user_col} = ANY(:puids))"

    def params(self, **kw: Any) -> dict[str, Any]:
        p: dict[str, Any] = {"s": self.start, "e": self.end, "now": self.now}
        if self.company_ids is not None:
            p["cids"] = list(self.company_ids)
        if self.picked:
            p["pcids"] = list(self.picked)
            p["puids"] = sorted({u for ids in self.picked.values() for u in ids})
        if self.compare:
            p["ps"], p["pe"] = self.prev_start, self.prev_end
        p.update(kw)
        return p

    def company(self, cid: int | None) -> str:
        return self.names.get(cid, "—") if cid is not None else "—"


def q(db: Session, sql: str, params: dict[str, Any]):
    return db.execute(text(sql), params)


# ---------------------------------------------------------------- tables
def cell_text(v: m.Cell, kind: str, zone: str) -> str:
    if v is None or v == "":
        return ex.DASH
    if kind == "count":
        return ex.count(v) if isinstance(v, (int, float)) else str(v)
    if kind == "rate":
        return ex.rate(v) if isinstance(v, (int, float)) else str(v)
    if kind == "duration":
        return ex.duration(v) if isinstance(v, (int, float)) else str(v)
    if kind in ("date", "datetime") and isinstance(v, str):
        try:
            at = ex.parse(v)
        except ValueError:
            return v
        return ex.day(at, zone) if kind == "date" else ex.when(at, zone)
    return str(v)


def table(f: Frame, key: str, title: str, columns: list[m.Column], rows: list[list[m.Cell]], noun: str, *,
          codes: list[m.Code] | None = None, limit: int | None = None, capped_at: int | None = None) -> m.Table:
    """A table with its display text, its row limit (0 = all) and its notes. ``capped_at``: the exact count when the
    read itself stopped at the cap."""
    limit = f.row_limit if limit is None else limit
    total = capped_at if capped_at is not None else len(rows)
    shown = rows[:limit] if limit else rows
    notes: list[str] = []
    if limit and len(rows) > limit:
        notes.append(f"Showing {ex.count(limit)} of {ex.count(total)} {noun} (Table rows: up to {limit}).")
    if capped_at is not None and capped_at > len(rows):
        notes.append(f"The list stops at {ex.count(LIST_CAP)} {noun}; the totals count all {ex.count(capped_at)}.")
    display = [[cell_text(v, c.kind, f.zone) for v, c in zip(r, columns)] for r in shown]
    return m.Table(key=key, title=title, columns=columns, rows=[list(r) for r in shown], display=display,
                   total_rows=total, note=" ".join(notes) or None, codes=list(codes or []))


def company_col() -> m.Column:
    return m.Column("company", "Company", "text", "The company the row belongs to.")


def _fig(f: Frame, key: str, label: str, value: Any, previous: Any = None, **kw: Any) -> m.Figure:
    return ex.figure(key, label, value, previous=previous, compare=f.compare and "no_compare" not in kw,
                     **{k: v for k, v in kw.items() if k != "no_compare"})


def _last(db: Session, f: Frame, sql: str) -> datetime | None:
    return q(db, sql, f.params()).scalar()


def _since(f: Frame, last: datetime | None, what: str, never: str) -> str:
    """The reason of a zero (part 138): nothing in these dates, with the latest date, or nothing ever."""
    if last is None:
        return never
    return f"No {what} between {f.period.label}; the last one was on {ex.day(last, f.zone)}."


def _picked_note(f: Frame, part: catalogue.Part) -> list[str]:
    if not f.picked:
        return []
    if part.per_person:
        return ["Where people were picked, this counts only what those people did; the rest of the company is left "
                "out of it."]
    return ["Kept per company: this counts the whole company even where only some people were picked."]


# ---------------------------------------------------------------- the words around each section (part 130)
WHY_IT_MATTERS = {
    "cvs_received": "Shows whether CVs keep coming in, and through which door.",
    "cv_reading": "A CV the AI has not read cannot be matched to a job; a slow or failing read holds hiring up.",
    "hr_inbox": "Shows whether the connected inboxes work and what they turn into CVs.",
    "candidates": "The size of the pool every job is matched against.",
    "duplicates": "Two records for one person split their history; each waiting pair needs a person to decide.",
    "jobs": "Shows which jobs are open and how far each has come.",
    "matches": "A job with no strong or good match needs a wider search or a second look at its requirements.",
    "shortlists": "Shortlisting is where the team's own judgement shows; a quiet period may mean stalled jobs.",
    "rejections": "Every applicant deserves an answer; e-mails past their due day are answers that are late.",
    "team": "An account nobody uses is a seat paid for and a process skipped.",
    "companies": "Shows how the platform grows and which companies have gone quiet.",
    "page_speed": "Slow pages cost the team's time; alerts show which pages need work.",
}
ELSEWHERE = {
    "cvs_received": "Candidates → the CV list and the Pipeline (same rows, same dates).",
    "cv_reading": "Processing center (same statuses; it shows what is being read right now).",
    "hr_inbox": "Pipeline (the same e-mails and attachment decisions).",
    "candidates": "Candidates (the same list; it shows on file and archived).",
    "duplicates": "Candidates → possible duplicates (the same pairs and statuses).",
    "jobs": "Jobs & matching (the same jobs and statuses).",
    "matches": "Jobs & matching → a job's candidates (the same score bands).",
    "shortlists": "Jobs & matching → a job's shortlist (the same rows).",
    "rejections": "Settings → Rejection e-mails (the same e-mails; it shows the waiting ones one by one).",
    "team": "Settings → Users (the same accounts); sign-ins come from the audit log.",
    "companies": "Companies (the same companies and team members).",
    "page_speed": "Page performance (the same page opens and alerts).",
}
DASH_MEANS = "“—” means unknown: nothing was recorded to work it out from. It is never zero."


def section(f: Frame, part: catalogue.Part, *, figures: list[m.Figure], summary: str, table_: m.Table | None,
            empty: bool, empty_line: str, standing: m.Standing | None = None, funnel: list[m.FunnelStep] | None = None,
            notes: list[str] | None = None) -> m.Section:
    line = part.company_line if f.mode == "companies" else part.line
    about = m.About(what=line + ".", source=part.source, one_row=part.one_row, measured=part.measured)
    extra = [f"Why it matters: {WHY_IT_MATTERS[part.key]}", f"Same number elsewhere in the app: {ELSEWHERE[part.key]}",
             f"What “—” means: {DASH_MEANS}"]
    if f.multi:
        extra.append("Across every company in this report, with a row per company where the table allows.")
    return m.Section(key=part.key, label=part.label, group=part.group, line=line, summary=summary, about=about,
                     figures=figures, standing=standing if standing and any(p.count for p in standing.parts) else None,
                     funnel=funnel if funnel and funnel[0].count > 0 else None, table=table_, empty=empty,
                     empty_line=empty_line if empty else None,
                     notes=[*(notes or []), *_picked_note(f, part), *extra])


def _standing(label: str, parts: list[tuple[str, int, m.Tone]]) -> m.Standing:
    return m.Standing(label, [m.StandingPart(l, int(c), t) for l, c, t in parts if c])


# ================================================================ CV intake
DOC_CODES = [
    m.Code("completed", "Read and added: the AI read the CV and it is on a candidate's record. Set by the AI reading step."),
    m.Code("duplicate", "Duplicate: the same file is already on file; it was not added twice. Set by the AI reading step."),
    m.Code("not_cv", "Not a CV: the AI check found the file is not a CV; no candidate was made. Set by the AI reading step."),
    m.Code("failed", "Could not be read: the AI reading step gave up after its tries. Set by the AI reading step."),
    m.Code("waiting", "Still being read: queued or in progress. Set by the AI reading step."),
]


def cvs_received(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    pw = f.person_where("d.company_id", "d.uploaded_by", keep="d.source = 'email'")
    rows = q(db, "SELECT d.company_id, d.source, d.uploaded_by, d.status, count(*) FROM candidate_documents d "
                 f"WHERE {f.where('d.company_id')} AND {pw} AND d.created_at >= :s AND d.created_at < :e "
                 "GROUP BY 1, 2, 3, 4", f.params()).all()
    prev = None
    if f.compare:
        prev = q(db, f"SELECT count(*) FROM candidate_documents d WHERE {f.where('d.company_id')} AND {pw} "
                     "AND d.created_at >= :ps AND d.created_at < :pe", f.params()).scalar_one()
    n = sum(r[4] for r in rows)
    uploaded = sum(r[4] for r in rows if r[1] != "email")
    emailed = n - uploaded
    by_status: dict[str, int] = defaultdict(int)
    for r in rows:
        by_status["waiting" if r[3] in PENDING_DOCS else r[3]] += r[4]
    last = _last(db, f, f"SELECT max(d.created_at) FROM candidate_documents d WHERE {f.where('d.company_id')} "
                        f"AND {pw} AND d.created_at < :e")
    why = _since(f, last, "CV arrived", "No CV has been added to Candihub yet.")
    figures = [
        _fig(f, "received", "CVs received", n, prev, counts="CV files that reached Candihub in the period, uploaded "
             "or e-mailed", source="Candidates → CVs, by the date each arrived", why_zero=why),
        _fig(f, "uploaded", "CVs uploaded by the team", uploaded, no_compare=True,
             counts="CV files a team member uploaded in the period", source="Upload CVs",
             why_zero=f"Nobody uploaded a CV between {f.period.label}." if n else why),
        _fig(f, "emailed", "CVs from the HR inbox", emailed, no_compare=True,
             counts="CV files taken in from a connected inbox in the period", source="Pipeline",
             why_zero=f"No CV came in through the HR inbox between {f.period.label}." if n else why),
        _fig(f, "added", "CVs read and added", by_status.get("completed", 0), no_compare=True,
             counts="CVs of the period now read and on a candidate's record", source="Candidates",
             formula_text=ex.formula("CVs read and added", ("CVs received", n), "−",
                                     ("duplicates, not CVs, unread and still waiting", n - by_status.get("completed", 0)),
                                     result=ex.count(by_status.get("completed", 0))),
             why_zero="None of this period's CVs has been read and added yet." if n else why),
    ]
    standing = _standing("What became of them", [
        ("Read and added", by_status.get("completed", 0), "ok"), ("Duplicate", by_status.get("duplicate", 0), "grey"),
        ("Not a CV", by_status.get("not_cv", 0), "slate"), ("Could not be read", by_status.get("failed", 0), "alert"),
        ("Still being read", by_status.get("waiting", 0), "warn")])
    # Who added them: one row per person (account, or "Deleted member"), and one for the HR inbox.
    groups: dict[tuple[int, str], dict[str, Any]] = {}
    who = pp.names(db, [r[2] for r in rows])
    for cid, source, uid, status, c in rows:
        if source == "email" and uid is None:
            key, name = "inbox", pp.HR_INBOX
        else:
            key, name = pp.key_of(uid), pp.name_of(uid, who)
        g = groups.setdefault((cid, key), {"name": name, "n": 0, "completed": 0, "duplicate": 0, "failed": 0})
        g["n"] += c
        if status in ("completed", "duplicate", "failed"):
            g[status] += c
    cols = [m.Column("who", "Added by", "text", "The team member who uploaded the CV; HR inbox for an e-mailed CV; "
                     "Deleted member where the account is gone.")]
    if f.multi:
        cols.append(company_col())
    cols += [m.Column("cvs", "CVs", "count", "CV files that arrived in the period."),
             m.Column("added", "Read and added", "count", "Read by the AI and on a candidate's record."),
             m.Column("duplicates", "Duplicates", "count", "The same file was already on file."),
             m.Column("failed", "Could not be read", "count", "The AI reading step gave up.")]
    trows = []
    for (cid, _k), g in sorted(groups.items(), key=lambda kv: (-kv[1]["n"], kv[1]["name"].lower())):
        r: list[m.Cell] = [g["name"]] + ([f.company(cid)] if f.multi else [])
        trows.append(r + [g["n"], g["completed"], g["duplicate"], g["failed"]])
    t = table(f, "cvs_received", "Who added the CVs", cols, trows, "rows", codes=DOC_CODES)
    summary = (f"{ex.plural(n, 'CV')} arrived: {ex.count(uploaded)} uploaded and {ex.count(emailed)} from the HR "
               "inbox.") if n else why
    return section(f, part, figures=figures, summary=summary, table_=t, empty=n == 0,
                   empty_line="No CVs arrived in this period.", standing=standing)


def cv_reading(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    w = f.where("d.company_id")
    agg = q(db, "SELECT d.company_id, "
                "count(*) FILTER (WHERE d.status = ANY(:rd) AND d.processed_at >= :s AND d.processed_at < :e), "
                "count(*) FILTER (WHERE d.status = 'failed' AND d.updated_at >= :s AND d.updated_at < :e), "
                "count(*) FILTER (WHERE d.status = ANY(:pend)), "
                "percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM d.processed_at - d.created_at)) "
                "  FILTER (WHERE d.status = ANY(:rd) AND d.processed_at >= :s AND d.processed_at < :e), "
                "count(*) FILTER (WHERE d.status = 'completed' AND d.processed_at >= :s AND d.processed_at < :e), "
                "count(*) FILTER (WHERE d.status = 'duplicate' AND d.processed_at >= :s AND d.processed_at < :e), "
                "count(*) FILTER (WHERE d.status = 'not_cv' AND d.processed_at >= :s AND d.processed_at < :e) "
                f"FROM candidate_documents d WHERE {w} AND (d.processed_at >= :s OR d.updated_at >= :s "
                "OR d.status = ANY(:pend)) GROUP BY d.company_id",
            f.params(rd=list(READ_DOCS), pend=list(PENDING_DOCS))).all()
    read = sum(r[1] for r in agg)
    failed = sum(r[2] for r in agg)
    waiting = sum(r[3] for r in agg)
    median = q(db, "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM d.processed_at - d.created_at)) "
                   f"FROM candidate_documents d WHERE {w} AND d.status = ANY(:rd) AND d.processed_at >= :s "
                   "AND d.processed_at < :e", f.params(rd=list(READ_DOCS))).scalar()
    prev_read = prev_failed = prev_median = None
    if f.compare:
        pr = q(db, "SELECT count(*) FILTER (WHERE d.status = ANY(:rd) AND d.processed_at >= :ps AND d.processed_at < :pe), "
                   "count(*) FILTER (WHERE d.status = 'failed' AND d.updated_at >= :ps AND d.updated_at < :pe), "
                   "percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM d.processed_at - d.created_at)) "
                   "  FILTER (WHERE d.status = ANY(:rd) AND d.processed_at >= :ps AND d.processed_at < :pe) "
                   f"FROM candidate_documents d WHERE {w} AND (d.processed_at >= :ps OR d.updated_at >= :ps)",
               f.params(rd=list(READ_DOCS))).one()
        prev_read, prev_failed, prev_median = pr[0], pr[1], (float(pr[2]) if pr[2] is not None else None)
    # The funnel: CVs that arrived in the period → read → added as a candidate (each a subset of the one before).
    fun = q(db, "SELECT count(*), count(*) FILTER (WHERE d.status = ANY(:rd) AND d.processed_at IS NOT NULL), "
                "count(*) FILTER (WHERE d.status = 'completed' AND d.processed_at IS NOT NULL AND d.candidate_id IS NOT NULL) "
                f"FROM candidate_documents d WHERE {w} AND d.created_at >= :s AND d.created_at < :e",
            f.params(rd=list(READ_DOCS))).one()
    last = _last(db, f, f"SELECT max(d.processed_at) FROM candidate_documents d WHERE {w} AND d.processed_at < :e")
    why_read = _since(f, last, "CV was read", "The AI has not read any CV yet.")
    med = float(median) if median is not None else None
    figures = [
        _fig(f, "read", "CVs read by the AI", read, prev_read, counts="CVs the AI finished reading in the period",
             source="Processing center", why_zero=why_read),
        _fig(f, "failed", "CVs that could not be read", failed, prev_failed,
             counts="CVs the AI gave up on in the period", source="Processing center",
             why_zero=f"Every CV the AI tried between {f.period.label} was read." if read else
             f"No CV failed between {f.period.label}."),
        _fig(f, "median", "Median time to read a CV", med, prev_median, unit="duration",
             counts="From the moment a CV arrived to the moment the AI finished reading it; the middle one of the "
                    "period", source="Processing center",
             formula_text=ex.formula("Median time to read", ("the middle of the read times of CVs read", read),
                                     result=ex.duration(med)) if med is not None else None,
             why_none="No CV was read in this period, so there is no time to take the middle of."),
        _fig(f, "waiting", "CVs waiting to be read now", waiting, no_compare=True,
             counts="CVs queued or being read at the time the report was made", source="Processing center",
             why_zero="Nothing is waiting: every CV that arrived has been read or given up on."),
    ]
    funnel = [m.FunnelStep("CVs received", int(fun[0])), m.FunnelStep("Read by the AI", int(fun[1])),
              m.FunnelStep("Added as a candidate", int(fun[2]))]
    if f.multi:
        cols = [company_col(),
                m.Column("read", "Read", "count", "CVs the AI finished reading in the period."),
                m.Column("failed", "Could not be read", "count", "CVs the AI gave up on in the period."),
                m.Column("median", "Median time to read", "duration", "The middle time from arrival to read."),
                m.Column("waiting", "Waiting now", "count", "Queued or being read when the report was made.")]
        trows = [[f.company(r[0]), r[1], r[2], float(r[4]) if r[4] is not None else None, r[3]]
                 for r in sorted(agg, key=lambda r: (-r[1], f.company(r[0]).lower())) if r[1] or r[2] or r[3]]
        t = table(f, "cv_reading", "CV reading by company", cols, trows, "companies", codes=DOC_CODES)
    else:
        a = agg[0] if agg else (None, 0, 0, 0, None, 0, 0, 0)
        cols = [m.Column("result", "Result", "text", "What the AI reading step decided; see the code guide."),
                m.Column("why", "Why this status", "text", "The rule that sets the result."),
                m.Column("cvs", "CVs", "count", "CVs with this result in the period (waiting: now).")]
        trows = [["Read and added", "Read, and on a candidate's record", a[5]],
                 ["Duplicate", "The same file was already on file", a[6]],
                 ["Not a CV", "The AI check found the file is not a CV", a[7]],
                 ["Could not be read", "The AI reading step gave up after its tries", a[2]],
                 ["Still being read", "Queued or in progress when the report was made", a[3]]]
        t = table(f, "cv_reading", "CV reading by result", cols, trows, "results", codes=DOC_CODES, limit=0)
    summary = (f"{ex.plural(read, 'CV')} read; {ex.count(failed)} could not be read; median time to read "
               f"{ex.duration(med)}.") if read or failed else why_read
    return section(f, part, figures=figures, summary=summary, table_=t, empty=read == 0 and failed == 0,
                   empty_line="The AI read no CV in this period.", funnel=funnel)


INBOX_CODES = [
    m.Code("connected", "Connected: Candihub reads the inbox. Set when a person connects it and while reading works."),
    m.Code("error", "Error: the last read failed; Candihub tries again. Set by the inbox reader."),
    m.Code("reauth_required", "Sign in again: Google refused the saved permission. Set by the inbox reader; a person "
                              "has to reconnect it."),
    m.Code("not_connected", "Not connected: set up but never signed in. Set when the inbox is added."),
    m.Code("pending", "Waiting for its Google app: set when the inbox is added with its own app."),
]
DECISION = {"imported": "Taken in as a CV", "duplicate": "Duplicate", "ignored": "Skipped (not a CV)",
            "rejected": "Refused (unsafe or too large)"}


def hr_inbox(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    w = f.where("x.company_id")
    msgs = q(db, f"SELECT x.company_id, x.connection_id, count(*) FROM mail_messages x WHERE {w} "
                 "AND x.created_at >= :s AND x.created_at < :e GROUP BY 1, 2", f.params()).all()
    atts = q(db, "SELECT x.company_id, m.connection_id, x.decision, count(*) FROM mail_attachments x "
                 f"JOIN mail_messages m ON m.id = x.message_id WHERE {w} AND x.created_at >= :s AND x.created_at < :e "
                 "GROUP BY 1, 2, 3", f.params()).all()
    conns = q(db, f"SELECT x.id, x.company_id, x.label, x.status, x.enabled FROM mail_connections x WHERE {w} "
                  "ORDER BY x.id", f.params()).all()
    prev = None
    if f.compare:
        prev = q(db, f"SELECT count(*) FROM mail_messages x WHERE {w} AND x.created_at >= :ps AND x.created_at < :pe",
                 f.params()).scalar_one()
    emails = sum(r[2] for r in msgs)
    dec: dict[str, int] = defaultdict(int)
    for r in atts:
        dec[r[2]] += r[3]
    connected = sum(1 for c in conns if c[3] == "connected" and c[4])
    last = _last(db, f, f"SELECT max(x.created_at) FROM mail_messages x WHERE {w} AND x.created_at < :e")
    never = "No inbox is connected, so no e-mail can arrive." if not conns else "No e-mail has reached the inboxes yet."
    why = _since(f, last, "e-mail reached the inboxes", never)
    figures = [
        _fig(f, "emails", "E-mails read from the inboxes", emails, prev, counts="E-mails Candihub read from the "
             "connected inboxes in the period", source="Pipeline", why_zero=why),
        _fig(f, "imported", "Attachments taken in as CVs", dec.get("imported", 0), no_compare=True,
             counts="Attachments of those e-mails that became CVs", source="Pipeline",
             why_zero="None of the period's attachments was a new CV." if emails else why),
        _fig(f, "duplicates", "Attachments already on file", dec.get("duplicate", 0), no_compare=True,
             counts="Attachments that were the same file as a CV on file", source="Pipeline",
             why_zero="No attachment was a copy of a CV on file." if emails else why),
        _fig(f, "connected", "Inboxes connected now", connected, no_compare=True,
             counts=f"Inboxes switched on and connected, of {ex.plural(len(conns), 'inbox', 'inboxes')} set up",
             source="Settings → Inboxes",
             formula_text=None, why_zero="No inbox is set up." if not conns else
             "Every inbox that is set up is switched off or needs a person to connect it again."),
    ]
    standing = _standing("What the attachments became", [
        (DECISION["imported"], dec.get("imported", 0), "ok"), (DECISION["duplicate"], dec.get("duplicate", 0), "grey"),
        (DECISION["ignored"], dec.get("ignored", 0), "slate"), (DECISION["rejected"], dec.get("rejected", 0), "alert")])
    per: dict[int | None, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for cid, conn, c in msgs:
        per[conn]["emails"] += c
    for cid, conn, d, c in atts:
        per[conn][d] += c
    labels: dict[int, tuple[str, int, str]] = {}
    seq: dict[int, int] = defaultdict(int)
    for cid_id, ccid, label, status, enabled in conns:
        seq[ccid] += 1
        name = (label or "").strip()
        if not name or "@" in name:          # an address is never printed
            name = f"Inbox {seq[ccid]}"
        labels[cid_id] = (name, ccid, status if enabled else "switched off")
    cols = [m.Column("inbox", "Inbox", "text", "The inbox's name in Settings (never its address).")]
    if f.multi:
        cols.append(company_col())
    cols += [m.Column("status", "Status now", "text", "Whether Candihub can read the inbox; see the code guide."),
             m.Column("emails", "E-mails", "count", "E-mails read in the period."),
             m.Column("imported", "Taken in", "count", "Attachments that became CVs."),
             m.Column("duplicate", "Duplicates", "count", "Attachments already on file."),
             m.Column("ignored", "Skipped", "count", "Attachments that were not CVs."),
             m.Column("rejected", "Refused", "count", "Attachments refused as unsafe or too large.")]
    trows = []
    for conn_id in sorted(set(per) | set(labels), key=lambda c: (-(per.get(c, {}).get("emails", 0)), c or 0)):
        name, ccid, status = labels.get(conn_id, ("Removed inbox", None, "removed"))
        d = per.get(conn_id, {})
        r: list[m.Cell] = [name] + ([f.company(ccid)] if f.multi else [])
        trows.append(r + [status.replace("_", " "), d.get("emails", 0), d.get("imported", 0), d.get("duplicate", 0),
                          d.get("ignored", 0), d.get("rejected", 0)])
    t = table(f, "hr_inbox", "Inboxes", cols, trows, "inboxes", codes=INBOX_CODES)
    summary = (f"{ex.plural(emails, 'e-mail')} reached the inboxes; {ex.plural(dec.get('imported', 0), 'attachment')} "
               "were taken in as CVs.") if emails else why
    return section(f, part, figures=figures, summary=summary, table_=t, empty=emails == 0,
                   empty_line="No e-mail reached the inboxes in this period.", standing=standing)


# ================================================================ Candidates
def candidates(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    w = f.where("x.company_id")
    rows = q(db, "SELECT x.company_id, count(*) FILTER (WHERE x.created_at >= :s AND x.created_at < :e), "
                 "count(*) FILTER (WHERE x.status = 'active'), count(*) FILTER (WHERE x.status = 'archived') "
                 f"FROM candidates x WHERE {w} GROUP BY 1", f.params()).all()
    prev = None
    if f.compare:
        prev = q(db, f"SELECT count(*) FROM candidates x WHERE {w} AND x.created_at >= :ps AND x.created_at < :pe",
                 f.params()).scalar_one()
    new = sum(r[1] for r in rows)
    on_file = sum(r[2] for r in rows)
    archived = sum(r[3] for r in rows)
    last = _last(db, f, f"SELECT max(x.created_at) FROM candidates x WHERE {w} AND x.created_at < :e")
    why = _since(f, last, "candidate was added", "No candidate is on file yet.")
    figures = [
        _fig(f, "new", "Candidates added", new, prev, counts="New candidate records made in the period",
             source="Candidates", why_zero=why),
        _fig(f, "on_file", "Candidates on file now", on_file, no_compare=True,
             counts="Candidates that are not archived, when the report was made", source="Candidates",
             why_zero="No candidate is on file." if not archived else "Every candidate is archived."),
        _fig(f, "archived", "Candidates archived now", archived, no_compare=True,
             counts="Candidates a team member archived, when the report was made", source="Candidates → Archived",
             why_zero="Nobody has archived a candidate."),
    ]
    cols = [company_col(), m.Column("new", "Added", "count", "New candidate records in the period."),
            m.Column("on_file", "On file now", "count", "Not archived, when the report was made."),
            m.Column("archived", "Archived now", "count", "Archived by a team member.")]
    trows = [[f.company(r[0]), r[1], r[2], r[3]] for r in sorted(rows, key=lambda r: (-r[1], f.company(r[0]).lower()))]
    t = table(f, "candidates", "Candidates by company", cols, trows, "companies")
    summary = f"{ex.plural(new, 'candidate')} added; {ex.count(on_file)} on file." if new else f"{why} {ex.count(on_file)} on file."
    return section(f, part, figures=figures, summary=summary, table_=t, empty=new == 0,
                   empty_line="No candidate was added in this period.",
                   notes=["On file and archived are counted as they stand now; Candihub keeps no history of them, so "
                          "they have no comparison."])


def duplicates(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    w = f.where("x.company_id")
    rows = q(db, "SELECT x.company_id, "
                 "count(*) FILTER (WHERE x.created_at >= :s AND x.created_at < :e), "
                 "count(*) FILTER (WHERE x.status = 'merged' AND x.resolved_by IS NOT NULL AND x.resolved_at >= :s AND x.resolved_at < :e), "
                 "count(*) FILTER (WHERE x.status = 'dismissed' AND x.resolved_by IS NOT NULL AND x.resolved_at >= :s AND x.resolved_at < :e), "
                 "count(*) FILTER (WHERE x.status <> 'pending' AND x.resolved_by IS NULL AND x.resolved_at >= :s AND x.resolved_at < :e), "
                 "count(*) FILTER (WHERE x.status = 'pending') "
                 f"FROM identity_matches x WHERE {w} GROUP BY 1", f.params()).all()
    prev = None
    if f.compare:
        prev = q(db, f"SELECT count(*) FROM identity_matches x WHERE {w} AND x.created_at >= :ps AND x.created_at < :pe",
                 f.params()).scalar_one()
    found, merged, dismissed, auto, waiting = (sum(r[i] for r in rows) for i in range(1, 6))
    last = _last(db, f, f"SELECT max(x.created_at) FROM identity_matches x WHERE {w} AND x.created_at < :e")
    why = _since(f, last, "possible duplicate was found", "Candihub has never found a possible duplicate here.")
    figures = [
        _fig(f, "found", "Possible duplicates found", found, prev, counts="Pairs of candidate records that may be one "
             "person, found in the period", source="Candidates → possible duplicates", why_zero=why),
        _fig(f, "merged", "Merged by a person", merged, no_compare=True,
             counts="Pairs a team member merged into one record in the period", source="Candidates → possible duplicates",
             why_zero="Nobody merged a pair in this period."),
        _fig(f, "dismissed", "Dismissed by a person", dismissed, no_compare=True,
             counts="Pairs a team member decided were two different people, in the period",
             source="Candidates → possible duplicates", why_zero="Nobody dismissed a pair in this period."),
        _fig(f, "waiting", "Waiting for a person now", waiting, no_compare=True,
             counts="Pairs nobody has decided yet, when the report was made", source="Candidates → possible duplicates",
             why_zero="No pair is waiting: every one found has been settled."),
    ]
    standing = _standing("Settled in the period, by who settled it", [
        ("Merged by a person", merged, "ok"), ("Dismissed by a person", dismissed, "slate"),
        ("Closed with no person", auto, "grey")])
    cols = [company_col(), m.Column("found", "Found", "count", "Possible duplicates found in the period."),
            m.Column("merged", "Merged by a person", "count", "A team member merged the pair."),
            m.Column("dismissed", "Dismissed by a person", "count", "A team member said they are two people."),
            m.Column("auto", "Closed with no person", "count", "Settled with no person on record (the account that "
                     "settled it is gone)."),
            m.Column("waiting", "Waiting now", "count", "Not decided yet.")]
    trows = [[f.company(r[0]), r[1], r[2], r[3], r[4], r[5]]
             for r in sorted(rows, key=lambda r: (-r[1] - r[5], f.company(r[0]).lower()))]
    t = table(f, "duplicates", "Possible duplicates by company", cols, trows, "companies")
    summary = (f"{ex.plural(found, 'possible duplicate')} found; {ex.count(merged)} merged and {ex.count(dismissed)} "
               f"dismissed by a person; {ex.count(waiting)} waiting.") if found or merged or dismissed else \
        f"{why} {ex.count(waiting)} waiting."
    return section(f, part, figures=figures, summary=summary, table_=t, empty=not (found or merged or dismissed or auto),
                   empty_line="No possible duplicate was found or settled in this period.", standing=standing,
                   notes=["Settled pairs are split by who settled them (part 141): merged by a person, dismissed by a "
                          "person, closed with no person. Candihub never settles a pair by itself, so nothing reads "
                          "as recovered on its own."])


# ================================================================ Jobs and matching
JOB_STATUS = {"draft": "Draft", "processing": "Being read by the AI", "review": "Waiting for review",
              "embedding": "Being prepared for matching", "ready": "Open", "failed": "Could not be read",
              "archived": "Archived"}
JOB_CODES = [
    m.Code("Open", "Read, confirmed by a team member and matched against candidates (status ready). Set when a person "
                   "confirms the job."),
    m.Code("Draft / Being read by the AI / Waiting for review / Being prepared for matching",
           "Not open yet: still being read or waiting for a person to confirm it. Set by the job reading step and "
           "the person who confirms it."),
    m.Code("Could not be read", "The AI could not read the job description. Set by the job reading step."),
    m.Code("Archived", "Closed by a team member; no longer matched."),
]


@dataclass
class Job:
    id: int
    company_id: int
    title: str
    status: str
    created_at: datetime
    created_by: int | None
    added_by: str
    scored: int = 0
    strong: int = 0
    good: int = 0
    partial: int = 0
    weak: int = 0
    scored_at: datetime | None = None
    shortlisted: int = 0
    shortlisted_at: datetime | None = None
    shortlisted_in_period: int = 0

    @property
    def read(self) -> bool:
        return self.status in JOB_READ or self.scored > 0

    @property
    def good_match(self) -> bool:
        return self.strong + self.good > 0


def jobs_facts(db: Session, f: Frame, *, people: bool = False) -> tuple[list[Job], int]:
    """Every job of the scope with its scores and shortlist, newest first (capped). ``people`` narrows to the jobs
    picked people added. Returns (jobs, exact count)."""
    key = f"jobs:{people}"
    if key in f.cache:
        return f.cache[key]
    pw = f.person_where("j.company_id", "j.created_by") if people else "TRUE"
    base = f"FROM job_descriptions j WHERE {f.where('j.company_id')} AND {pw}"
    total = q(db, f"SELECT count(*) {base}", f.params()).scalar_one()
    rows = q(db, "WITH js AS (SELECT j.id, j.company_id, j.title, j.status, j.created_at, j.created_by "
                 f"{base} ORDER BY j.created_at DESC, j.id DESC LIMIT :cap), "
                 "sc AS (SELECT s.job_id, count(*) n, count(*) FILTER (WHERE s.band = 'strong') strong, "
                 "count(*) FILTER (WHERE s.band = 'good') good, count(*) FILTER (WHERE s.band = 'partial') partial, "
                 "count(*) FILTER (WHERE s.band = 'weak') weak, min(s.computed_at) first_at "
                 "FROM candidate_job_scores s WHERE s.job_id IN (SELECT id FROM js) GROUP BY s.job_id), "
                 "sl AS (SELECT l.job_id, count(c.candidate_id) n, min(c.added_at) first_at, "
                 "count(c.candidate_id) FILTER (WHERE c.added_at >= :s AND c.added_at < :e) n_p "
                 "FROM shortlists l JOIN shortlist_candidates c ON c.shortlist_id = l.id "
                 "WHERE l.job_id IN (SELECT id FROM js) GROUP BY l.job_id) "
                 "SELECT js.id, js.company_id, js.title, js.status, js.created_at, js.created_by, u.full_name, "
                 "coalesce(sc.n, 0), coalesce(sc.strong, 0), coalesce(sc.good, 0), coalesce(sc.partial, 0), "
                 "coalesce(sc.weak, 0), sc.first_at, coalesce(sl.n, 0), sl.first_at, coalesce(sl.n_p, 0) "
                 "FROM js LEFT JOIN sc ON sc.job_id = js.id LEFT JOIN sl ON sl.job_id = js.id "
                 "LEFT JOIN users u ON u.id = js.created_by ORDER BY js.created_at DESC, js.id DESC",
             f.params(cap=LIST_CAP)).all()
    jobs = [Job(r[0], r[1], (r[2] or "").strip() or "Untitled job", r[3], r[4], r[5],
                pp.name_of(r[5], {r[5]: (r[6] or "").strip()} if r[5] is not None and r[6] else {}),
                r[7], r[8], r[9], r[10], r[11], r[12], r[13], r[14], r[15]) for r in rows]
    f.cache[key] = (jobs, int(total))
    return f.cache[key]


def track_a_steps(jobs: list[Job]) -> list[m.FunnelStep]:
    """Added → Read by AI → Candidates scored → Good match found → Shortlisted; a job counts at a step only when it
    reached every step before it, so each step is a subset of the one before (part 107)."""
    labels = catalogue.TRACKS.track_a_steps
    checks: list[Callable[[Job], bool]] = [lambda j: True, lambda j: j.read, lambda j: j.scored > 0,
                                           lambda j: j.good_match, lambda j: j.shortlisted > 0]
    out = []
    for i, label in enumerate(labels):
        out.append(m.FunnelStep(label, sum(1 for j in jobs if all(c(j) for c in checks[:i + 1]))))
    return out


def jobs(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    js, total = jobs_facts(db, f, people=True)
    pw = f.person_where("j.company_id", "j.created_by")
    w = f.where("j.company_id")
    counts = q(db, "SELECT count(*) FILTER (WHERE j.status = 'ready'), "
                   "count(*) FILTER (WHERE j.created_at >= :s AND j.created_at < :e), "
                   "count(*) FILTER (WHERE j.status = ANY(:prep)), count(*) FILTER (WHERE j.status = 'failed'), "
                   "count(*) FILTER (WHERE j.status = 'archived') "
                   f"FROM job_descriptions j WHERE {w} AND {pw}", f.params(prep=list(JOB_PREPARING))).one()
    ready, new, preparing, failed, archived = (int(x) for x in counts)
    prev = None
    if f.compare:
        prev = q(db, f"SELECT count(*) FROM job_descriptions j WHERE {w} AND {pw} AND j.created_at >= :ps "
                     "AND j.created_at < :pe", f.params()).scalar_one()
    last = _last(db, f, f"SELECT max(j.created_at) FROM job_descriptions j WHERE {w} AND {pw} AND j.created_at < :e")
    why_new = _since(f, last, "job was added", "No job has been added yet.")
    figures = [
        _fig(f, "open", "Jobs open now", ready, no_compare=True, counts="Jobs read, confirmed and matched against "
             "candidates, when the report was made", source="Jobs & matching",
             why_zero="No job is open: every job is a draft, waiting for review or archived." if total else
             "No job has been added yet."),
        _fig(f, "new", "Jobs added", new, prev, counts="Jobs a team member added in the period",
             source="Jobs & matching", why_zero=why_new),
        _fig(f, "preparing", "Jobs not open yet", preparing, no_compare=True,
             counts="Drafts and jobs still being read or waiting for a person to confirm them", source="Jobs & matching",
             why_zero="No job is waiting: each one is open, archived or could not be read."),
        _fig(f, "failed", "Jobs the AI could not read", failed, no_compare=True,
             counts="Job descriptions the AI could not read, when the report was made", source="Jobs & matching",
             why_zero="The AI read every job description."),
    ]
    standing = _standing("Where the jobs stand now", [("Open", ready, "ok"), ("Not open yet", preparing, "warn"),
                                                       ("Could not be read", failed, "alert"), ("Archived", archived, "grey")])
    funnel = track_a_steps([j for j in js if j.status != "archived"])
    cols = [m.Column("job", "Job", "text", "The job's title as the team wrote it.")]
    if f.multi:
        cols.append(company_col())
    cols += [m.Column("added_by", "Added by", "text", "The team member who added the job; Deleted member where the "
                      "account is gone."),
             m.Column("status", "Status", "text", "Where the job stands now; see the code guide."),
             m.Column("added_on", "Added on", "date", "The day the job was added."),
             m.Column("scored", "Candidates scored", "count", "Candidates with a score for this job."),
             m.Column("good", "Strong or good matches", "count", "Scores of 65 or more (see the band table)."),
             m.Column("shortlisted", "Shortlisted", "count", "Candidates on the job's shortlist now.")]
    order = {"ready": 0, "review": 1, "embedding": 1, "processing": 1, "draft": 1, "failed": 2, "archived": 3}
    trows = []
    for j in sorted(js, key=lambda j: (order.get(j.status, 9), -j.created_at.timestamp())):
        r: list[m.Cell] = [j.title] + ([f.company(j.company_id)] if f.multi else [])
        trows.append(r + [j.added_by, JOB_STATUS.get(j.status, j.status), ex.local_iso(j.created_at, f.zone),
                          j.scored, j.strong + j.good, j.shortlisted])
    t = table(f, "jobs", "Jobs", cols, trows, "jobs", codes=JOB_CODES, capped_at=total if total > len(js) else None)
    summary = f"{ex.plural(ready, 'job')} open; {ex.count(new)} added in the period."
    return section(f, part, figures=figures, summary=summary, table_=t, empty=new == 0,
                   empty_line="No job was added in this period.", standing=standing, funnel=funnel,
                   notes=["Status is kept as it stands now; Candihub keeps no history of a job's status."])


BAND_CODES = [m.Code(label, f"{rule}. Set by Candihub's scoring of the candidate against the job; nobody picks it "
                            "by hand. Used on Jobs & matching, in rejection e-mails and in this report.")
              for _k, label, rule in BANDS]


def matches(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    js = [j for j in jobs_facts(db, f)[0] if j.status == "ready"]
    strong, good, partial, weak = (sum(getattr(j, b) for j in js) for b in ("strong", "good", "partial", "weak"))
    with_good = sum(1 for j in js if j.good_match)
    scored_jobs = sum(1 for j in js if j.scored)
    no_open = "No job is open, so nothing is matched." if not js else None
    figures = [
        _fig(f, "strong", "Strong matches", strong, no_compare=True, counts="Candidate scores of 80 or more against "
             "the open jobs", source="Jobs & matching", why_zero=no_open or "No candidate scores 80 or more for an open job."),
        _fig(f, "good", "Good matches", good, no_compare=True, counts="Candidate scores of 65 to 79 against the open jobs",
             source="Jobs & matching", why_zero=no_open or "No candidate scores 65 to 79 for an open job."),
        _fig(f, "jobs_good", "Open jobs with a strong or good match", with_good, no_compare=True,
             counts=f"Open jobs with at least one candidate scoring 65 or more, of {ex.plural(len(js), 'open job')}",
             source="Jobs & matching",
             why_zero=no_open or "No open job has a candidate scoring 65 or more yet."),
        _fig(f, "good_rate", "Open jobs with a good match", ex.ratio(with_good, len(js)), no_compare=True, unit="rate",
             counts="Share of open jobs with at least one strong or good match", source="Jobs & matching",
             formula_text=ex.formula("Good-match rate", ("open jobs with a strong or good match", with_good), "÷",
                                     ("open jobs", len(js)), result=ex.rate(ex.ratio(with_good, len(js))))
             if js else None, why_none="No job is open, so there is nothing to divide by."),
    ]
    standing = _standing("Scores by band", [("Strong", strong, "ok"), ("Good", good, "brand"),
                                            ("Partial", partial, "warn"), ("Weak", weak, "grey")])
    cols = [m.Column("job", "Job", "text", "An open job.")]
    if f.multi:
        cols.append(company_col())
    cols += [m.Column(k, label, "count", f"Candidates in the {label.lower()} band: {rule.lower()}.")
             for k, label, rule in BANDS]
    cols.append(m.Column("scored", "Candidates scored", "count", "Every candidate with a score for this job."))
    trows = []
    for j in sorted(js, key=lambda j: (-(j.strong + j.good), -j.scored, j.title.lower())):
        r: list[m.Cell] = [j.title] + ([f.company(j.company_id)] if f.multi else [])
        trows.append(r + [j.strong, j.good, j.partial, j.weak, j.scored])
    t = table(f, "matches", "Match quality by open job", cols, trows, "open jobs", codes=BAND_CODES)
    summary = (f"{ex.count(strong)} strong and {ex.count(good)} good matches across {ex.plural(len(js), 'open job')}."
               if js else "No job is open, so nothing is matched.")
    return section(f, part, figures=figures, summary=summary, table_=t, empty=scored_jobs == 0,
                   empty_line="No open job has a scored candidate.", standing=standing,
                   notes=["The band table (part 145): Strong 80 or more · Good 65 to 79 · Partial 50 to 64 · Weak under "
                          "50. Every score has a band; none is filled in by default.",
                          "Scores are kept as they stand now (re-scored when a CV or a job changes), so they have no "
                          "comparison with an earlier period."])


def shortlists(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    pw = f.person_where("c.company_id", "c.added_by")
    w = f.where("c.company_id")
    rows = q(db, "SELECT c.company_id, c.added_by, u.full_name, count(*), count(DISTINCT l.job_id) "
                 "FROM shortlist_candidates c JOIN shortlists l ON l.id = c.shortlist_id "
                 "LEFT JOIN users u ON u.id = c.added_by "
                 f"WHERE {w} AND {pw} AND c.added_at >= :s AND c.added_at < :e GROUP BY 1, 2, 3", f.params()).all()
    tot = q(db, "SELECT count(*) FILTER (WHERE c.added_at >= :s AND c.added_at < :e), "
                "count(DISTINCT l.job_id) FILTER (WHERE c.added_at >= :s AND c.added_at < :e), count(*) "
                "FROM shortlist_candidates c JOIN shortlists l ON l.id = c.shortlist_id "
                f"WHERE {w} AND {pw}", f.params()).one()
    n, jobs_n, on_now = int(tot[0]), int(tot[1]), int(tot[2])
    prev = None
    if f.compare:
        prev = q(db, f"SELECT count(*) FROM shortlist_candidates c WHERE {w} AND {pw} AND c.added_at >= :ps "
                     "AND c.added_at < :pe", f.params()).scalar_one()
    people_n = len({pp.key_of(r[1]) for r in rows})
    last = _last(db, f, f"SELECT max(c.added_at) FROM shortlist_candidates c WHERE {w} AND {pw} AND c.added_at < :e")
    why = _since(f, last, "candidate was shortlisted", "Nobody has shortlisted a candidate yet.")
    figures = [
        _fig(f, "shortlisted", "Candidates shortlisted", n, prev, counts="Candidates added to a job's shortlist in "
             "the period", source="Jobs & matching → shortlist", why_zero=why),
        _fig(f, "jobs", "Jobs with a new shortlisted candidate", jobs_n, no_compare=True,
             counts="Jobs whose shortlist grew in the period", source="Jobs & matching", why_zero=why),
        _fig(f, "people", "Team members who shortlisted", people_n, no_compare=True,
             counts="Team members who added at least one candidate to a shortlist in the period",
             source="Jobs & matching", why_zero=why),
        _fig(f, "on_now", "On shortlists now", on_now, no_compare=True,
             counts="Candidates on any shortlist when the report was made", source="Jobs & matching",
             why_zero="Every shortlist is empty."),
    ]
    groups: dict[tuple[int, str], list[Any]] = {}
    for cid, uid, name, c, jn in rows:
        key = (cid, pp.key_of(uid))
        g = groups.setdefault(key, [pp.name_of(uid, {uid: (name or "").strip()} if uid is not None and name else {}), 0, 0])
        g[1] += c
        g[2] += jn
    cols = [m.Column("who", "Team member", "text", "Who added the candidate to the shortlist; Deleted member where "
                     "the account is gone.")]
    if f.multi:
        cols.append(company_col())
    cols += [m.Column("shortlisted", "Shortlisted", "count", "Candidates this person shortlisted in the period."),
             m.Column("jobs", "Jobs", "count", "Jobs they shortlisted for.")]
    trows = []
    for (cid, _k), g in sorted(groups.items(), key=lambda kv: (-kv[1][1], kv[1][0].lower())):
        trows.append([g[0]] + ([f.company(cid)] if f.multi else []) + [g[1], g[2]])
    t = table(f, "shortlists", "Shortlisting by team member", cols, trows, "team members")
    summary = f"{ex.plural(n, 'candidate')} shortlisted for {ex.plural(jobs_n, 'job')}." if n else why
    return section(f, part, figures=figures, summary=summary, table_=t, empty=n == 0,
                   empty_line="Nobody was shortlisted in this period.")


# ---------------------------------------------------------------- rejection e-mails (Track B)
REJECTION_CODES = [
    m.Code("Sent", "The e-mail went out from the inbox that received the CV. Set by the rejection e-mail sender."),
    m.Code("Waiting, not yet due", "Scheduled or held by a recruiter, and its due day has not come. Set when the CV "
                                   "is scored (scheduled) or by a recruiter (held)."),
    m.Code("Past its due day", "Scheduled or held, its due day has passed and it is not sent: the company's own delay "
                               "(days after the CV arrived, Settings → Rejection e-mails) is over."),
    m.Code("Skipped", "Not sent by a rule (shortlisted, archived, several people in one e-mail, a no-reply sender, "
                      "already answered, outside the chosen bands). Set by the rejection e-mail sender."),
    m.Code("Failed", "Gmail refused it after five tries. Set by the rejection e-mail sender."),
]


def due_sql(f: Frame) -> str:
    """The rejection rows of the scope with their due day: the CV's arrival plus the company's own delay (part 142)."""
    return ("SELECT r.id, r.company_id, coalesce(r.job_id, r.chosen_job_id) AS job_id, r.band, r.status, r.sent_at, "
            "r.updated_at, coalesce(mm.received_at, mm.created_at) + make_interval(days => coalesce(CASE WHEN "
            "jsonb_typeof(cs.value -> 'days') = 'number' THEN (cs.value ->> 'days')::int END, "
            f"{DEFAULT_REJECTION_DAYS})) AS due_at "
            "FROM mail_rejections r JOIN mail_messages mm ON mm.id = r.message_id "
            "LEFT JOIN company_settings cs ON cs.company_id = r.company_id AND cs.key = 'rejections' "
            f"WHERE {f.where('r.company_id')}")


@dataclass
class RejectionCounts:
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    waiting: int = 0
    overdue: int = 0
    sent_p: int = 0
    failed_p: int = 0
    skipped_p: int = 0
    due_p: int = 0
    sent_pp: int | None = None
    failed_pp: int | None = None
    buckets: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    oldest: float | None = None       # seconds late, the oldest overdue
    sent_wk: int = 0
    failed_wk: int = 0
    overdue_wk: int = 0
    total: int = 0

    def add(self, o: "RejectionCounts") -> None:
        for k in ("sent", "failed", "skipped", "waiting", "overdue", "sent_p", "failed_p", "skipped_p", "due_p",
                  "sent_wk", "failed_wk", "overdue_wk", "total"):
            setattr(self, k, getattr(self, k) + getattr(o, k))
        for k in ("sent_pp", "failed_pp"):
            if getattr(o, k) is not None:
                setattr(self, k, (getattr(self, k) or 0) + getattr(o, k))
        self.buckets = [a + b for a, b in zip(self.buckets, o.buckets)]
        if o.oldest is not None:
            self.oldest = max(self.oldest or 0, o.oldest)

    @property
    def checked_or_due(self) -> int:
        return self.sent + self.failed + self.overdue

    @property
    def rate(self) -> float | None:
        return ex.ratio(self.sent, self.checked_or_due)

    @property
    def rate_wk(self) -> float | None:
        return ex.ratio(self.sent_wk, self.sent_wk + self.failed_wk + self.overdue_wk)


def rejection_facts(db: Session, f: Frame) -> dict[tuple[int, int | None, str | None], RejectionCounts]:
    """Rejection e-mails grouped by (company, job, band): status now, the period, the period before, last week."""
    if "rejections" in f.cache:
        return f.cache["rejections"]
    wk = f.end - timedelta(days=7)
    prev = ("count(*) FILTER (WHERE status = 'sent' AND sent_at >= :ps AND sent_at < :pe), "
            "count(*) FILTER (WHERE status = 'failed' AND updated_at >= :ps AND updated_at < :pe), "
            if f.compare else "NULL, NULL, ")
    rows = q(db, f"WITH r AS ({due_sql(f)}) SELECT company_id, job_id, band, "
                 "count(*) FILTER (WHERE status = 'sent'), count(*) FILTER (WHERE status = 'failed'), "
                 "count(*) FILTER (WHERE status = 'skipped'), "
                 "count(*) FILTER (WHERE status = ANY(:open) AND due_at > :now), "
                 "count(*) FILTER (WHERE status = ANY(:open) AND due_at <= :now), "
                 "count(*) FILTER (WHERE status = 'sent' AND sent_at >= :s AND sent_at < :e), "
                 "count(*) FILTER (WHERE status = 'failed' AND updated_at >= :s AND updated_at < :e), "
                 "count(*) FILTER (WHERE status = 'skipped' AND updated_at >= :s AND updated_at < :e), "
                 "count(*) FILTER (WHERE due_at >= :s AND due_at < :e), " + prev +
                 "count(*) FILTER (WHERE status = ANY(:open) AND due_at <= :now AND :now - due_at <= interval '7 days'), "
                 "count(*) FILTER (WHERE status = ANY(:open) AND :now - due_at > interval '7 days' AND :now - due_at <= interval '30 days'), "
                 "count(*) FILTER (WHERE status = ANY(:open) AND :now - due_at > interval '30 days' AND :now - due_at <= interval '60 days'), "
                 "count(*) FILTER (WHERE status = ANY(:open) AND :now - due_at > interval '60 days'), "
                 "max(extract(epoch FROM :now - due_at)) FILTER (WHERE status = ANY(:open) AND due_at <= :now), "
                 "count(*) FILTER (WHERE status = 'sent' AND sent_at < :wk), "
                 "count(*) FILTER (WHERE status = 'failed' AND updated_at < :wk), "
                 "count(*) FILTER (WHERE due_at <= :wk AND (status = ANY(:open) OR (status = 'sent' AND sent_at > :wk) "
                 "  OR (status IN ('failed', 'skipped') AND updated_at > :wk))), count(*) "
                 "FROM r GROUP BY 1, 2, 3", f.params(open=list(OPEN_REJECTIONS), wk=wk)).all()
    out: dict[tuple[int, int | None, str | None], RejectionCounts] = {}
    for r in rows:
        out[(r[0], r[1], r[2])] = RejectionCounts(
            sent=r[3], failed=r[4], skipped=r[5], waiting=r[6], overdue=r[7], sent_p=r[8], failed_p=r[9],
            skipped_p=r[10], due_p=r[11], sent_pp=r[12], failed_pp=r[13], buckets=[r[14], r[15], r[16], r[17]],
            oldest=float(r[18]) if r[18] is not None else None, sent_wk=r[19], failed_wk=r[20], overdue_wk=r[21],
            total=r[22])
    f.cache["rejections"] = out
    return out


def rejection_total(facts: dict, pred: Callable[[tuple], bool] = lambda k: True) -> RejectionCounts:
    t = RejectionCounts(sent_pp=None, failed_pp=None)
    for k, v in facts.items():
        if pred(k):
            t.add(v)
    return t


def rejections(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    facts = rejection_facts(db, f)
    t = rejection_total(facts)
    last = _last(db, f, f"SELECT max(r.sent_at) FROM mail_rejections r WHERE {f.where('r.company_id')} "
                        "AND r.status = 'sent' AND r.sent_at < :e")
    never = "No rejection e-mail has been recorded: the feature is off, or no low-scoring CV came in by e-mail."
    why_sent = _since(f, last, "rejection e-mail was sent", never) if t.total else never
    oldest_line = f"the oldest is {ex.duration(t.oldest)} late" if t.oldest is not None else ""
    figures = [
        _fig(f, "sent", "Rejection e-mails sent", t.sent_p, t.sent_pp, counts="Applicants told they were not selected, "
             "in the period", source="Settings → Rejection e-mails", why_zero=why_sent),
        _fig(f, "waiting", "Waiting, not yet due", t.waiting, no_compare=True,
             counts="Rejection e-mails scheduled or held whose due day has not come, now",
             source="Settings → Rejection e-mails", why_zero="Nothing is waiting to go out."),
        _fig(f, "overdue", "Past their due day", t.overdue, no_compare=True, tone="alert" if t.overdue else None,
             counts=f"Rejection e-mails past their due day and not sent, now{'; ' + oldest_line if oldest_line else ''}",
             source="Settings → Rejection e-mails",
             why_zero="None is late: every e-mail whose due day passed was sent, skipped or failed."),
        _fig(f, "failed", "Rejection e-mails that failed", t.failed_p, t.failed_pp,
             counts="Rejection e-mails Gmail refused after five tries, in the period",
             source="Settings → Rejection e-mails", why_zero="No rejection e-mail failed in this period."),
    ]
    standing = _standing("Decided in the period", [("Sent", t.sent_p, "ok"), ("Skipped by a rule", t.skipped_p, "slate"),
                                                   ("Failed", t.failed_p, "alert")])
    js = {j.id: j for j in jobs_facts(db, f)[0]}
    per: dict[tuple[int, int | None], RejectionCounts] = {}
    for (cid, jid, _band), v in facts.items():
        per.setdefault((cid, jid), RejectionCounts(sent_pp=None, failed_pp=None)).add(v)
    cols = [m.Column("job", "Job applied for", "text", "The role the e-mail answers; No role chosen when none was.")]
    if f.multi:
        cols.append(company_col())
    cols += [m.Column("sent", "Sent", "count", "Sent in the period."),
             m.Column("skipped", "Skipped", "count", "Not sent by a rule, in the period."),
             m.Column("failed", "Failed", "count", "Refused by Gmail after five tries, in the period."),
             m.Column("waiting", "Waiting", "count", "Scheduled or held, due day not reached (now)."),
             m.Column("overdue", "Past due day", "count", "Due day passed and not sent (now)."),
             m.Column("oldest", "Oldest late by", "duration", "How late the oldest e-mail past its due day is.")]
    trows = []
    for (cid, jid), v in sorted(per.items(), key=lambda kv: (-kv[1].overdue, -kv[1].sent_p, kv[0][1] or 0)):
        if not (v.sent_p or v.skipped_p or v.failed_p or v.waiting or v.overdue):
            continue
        title = js[jid].title if jid in js else ("No role chosen" if jid is None else "A job that was removed")
        trows.append([title] + ([f.company(cid)] if f.multi else []) +
                     [v.sent_p, v.skipped_p, v.failed_p, v.waiting, v.overdue, v.oldest])
    table_ = table(f, "rejections", "Rejection e-mails by job", cols, trows, "jobs", codes=REJECTION_CODES)
    summary = (f"{ex.plural(t.sent_p, 'rejection e-mail')} sent; {ex.count(t.waiting)} waiting; "
               f"{ex.count(t.overdue)} past their due day.")
    return section(f, part, figures=figures, summary=summary, table_=table_,
                   empty=not (t.sent_p or t.failed_p or t.skipped_p or t.overdue),
                   empty_line="No rejection e-mail was sent, skipped or failed in this period, and none is late.",
                   standing=standing,
                   notes=["Overdue uses each company's own delay (Settings → Rejection e-mails: days after the CV "
                          f"arrived; {DEFAULT_REJECTION_DAYS} days where a company never saved it), the same rule the "
                          "sender uses — not a flat number of days.",
                          "Waiting and past-due are counted as they stand now."])


# ================================================================ Team
@dataclass
class TeamFacts:
    staff: list[pp.Staff]
    last: dict[int, datetime]            # latest sign-in before the period ended
    in_period: dict[int, int]            # sign-ins in the period
    window_start: datetime

    def active(self, s: pp.Staff) -> bool:
        at = self.last.get(s.id)
        return s.is_active and at is not None and at >= self.window_start


def report_staff(db: Session, f: Frame) -> list[pp.Staff]:
    """The report's people: every team member of the covered companies, or only the picked ones where people were
    picked (a picked person who left stays, marked, part 163)."""
    if "staff" in f.cache:
        return f.cache["staff"]
    every = pp.staff(db, f.company_ids)
    out = [s for s in every if s.company_id not in f.picked or s.id in set(f.picked[s.company_id])]
    f.cache["staff"] = out
    return out


def team_facts(db: Session, f: Frame) -> TeamFacts:
    if "team" in f.cache:
        return f.cache["team"]
    from app.reports import login_history as lh

    st = report_staff(db, f)
    ids = [s.id for s in st]
    last = lh.last_signins(db, ids, f.end)
    tot = lh.totals(db, ids, f.start, f.end, "successful", f.zone)
    tf = TeamFacts(st, last, {u: t.logins for u, t in tot.items()}, f.end - timedelta(days=ACTIVE_DAYS))
    f.cache["team"] = tf
    return tf


def team(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    tf = team_facts(db, f)
    on = [s for s in tf.staff if s.is_active]
    active = [s for s in on if tf.active(s)]
    quiet = len(on) - len(active)
    new = [s for s in tf.staff if f.start <= s.created_at < f.end]
    left_p = [s for s in tf.staff if not s.is_active and s.switched_off_at and f.start <= s.switched_off_at < f.end]
    off = [s for s in tf.staff if not s.is_active]
    prev_new = None
    if f.compare:
        prev_new = sum(1 for s in tf.staff if f.prev_start <= s.created_at < f.prev_end)
    r = ex.ratio(len(active), len(on))
    window = ex.range_label(tf.window_start, f.end, f.zone)
    figures = [
        _fig(f, "accounts", "Team members with an account", len(on), no_compare=True,
             counts="Accounts switched on, when the report was made", source="Settings → Users",
             why_zero="No team member has an account that is switched on."),
        _fig(f, "active", "Team members who signed in", len(active), no_compare=True,
             counts=f"Of {ex.plural(len(on), 'team member')}, those who signed in during the last 30 days ({window})",
             source="Settings → Users and the sign-in log",
             why_zero=f"Nobody signed in between {window}." if on else "No team member has an account."),
        _fig(f, "active_rate", "Team members active", r, no_compare=True, unit="rate",
             counts="Share of team members who signed in during the last 30 days", source="Settings → Users",
             formula_text=ex.formula("Active rate", ("team members who signed in during the last 30 days", len(active)),
                                     "÷", ("team members with an account", len(on)), result=ex.rate(r)) if on else None,
             why_none="No team member has an account, so there is nothing to divide by."),
        _fig(f, "new", "New team members", len(new), prev_new, counts="Accounts made in the period",
             source="Settings → Users", why_zero=f"Nobody joined between {f.period.label}."),
        _fig(f, "quiet", "Gone quiet", quiet, no_compare=True,
             counts="Accounts switched on with no sign-in in the last 30 days", source="Settings → Users",
             why_zero="Everyone with an account signed in during the last 30 days." if on else
             "No team member has an account."),
    ]
    standing = _standing("Where the people stand", [("Active", len(active), "ok"), ("Gone quiet", quiet, "warn"),
                                                    ("Switched off", len(off), "grey")])
    if f.multi:
        keyf: Callable[[pp.Staff], tuple] = lambda s: (s.company.lower(), s.company_id)
        first = company_col()
        label: Callable[[pp.Staff], str] = lambda s: s.company
    else:
        keyf = lambda s: (pp.STAFF_ROLES.index(s.role) if s.role in pp.STAFF_ROLES else 9, s.role)
        first = m.Column("role", "Role", "text", "The account's role; see the code guide.")
        label = lambda s: pp.role_word(s.role)
    groups: dict[tuple, list[Any]] = {}
    for s in tf.staff:
        g = groups.setdefault(keyf(s), [label(s), 0, 0, 0, 0, 0, 0])
        if s.is_active:
            g[1] += 1
            g[2 if tf.active(s) else 3] += 1
        else:
            g[4] += 1
        g[5] += 1 if f.start <= s.created_at < f.end else 0
        g[6] += tf.in_period.get(s.id, 0)
    cols = [first, m.Column("on", "Accounts on", "count", "Accounts switched on."),
            m.Column("active", "Active", "count", "Signed in during the last 30 days."),
            m.Column("quiet", "Gone quiet", "count", "Switched on, no sign-in in the last 30 days."),
            m.Column("off", "Switched off", "count", "Accounts switched off (Candihub never deletes an account)."),
            m.Column("new", "New", "count", "Accounts made in the period."),
            m.Column("logins", "Sign-ins in the period", "count", "Successful sign-ins between the report's dates.")]
    trows = [g for _k, g in sorted(groups.items())]
    codes = [m.Code("Developer", "Runs the company's Candihub: users, settings and these reports. Set by the super "
                                 "admin or another developer."),
             m.Code("Recruiter", "Works with CVs, candidates and jobs. Set by a developer."),
             m.Code("Employee", "Reads the company's hiring data. Set by a developer.")]
    t = table(f, "team", "Team by company" if f.multi else "Team by role", cols, trows,
              "companies" if f.multi else "roles", codes=codes, limit=0 if not f.multi else None)
    summary = (f"{ex.count(len(active))} of {ex.plural(len(on), 'team member')} signed in during the last 30 days."
               if on else "No team member has an account that is switched on.")
    signed_in_period = sum(1 for s in tf.staff if tf.in_period.get(s.id))
    return section(f, part, figures=figures, summary=summary, table_=t,
                   empty=not (signed_in_period or new or left_p),
                   empty_line="Nobody signed in, joined or was switched off in this period.", standing=standing,
                   notes=["Active = signed in during the 30 days before the period ended; gone quiet = switched on "
                          "with no sign-in in those 30 days; left = switched off (Candihub switches accounts off and "
                          "never deletes them).",
                          "No comparison for active people: Candihub keeps no history of who was active, so a change "
                          "would be made up (part 158)."])


# ================================================================ Platform (super admin only)
def company_facts(db: Session, f: Frame) -> dict[int, dict[str, Any]]:
    """Per company: team members on, active, CVs in the period (by source), jobs open, joined date."""
    if "companies" in f.cache:
        return f.cache["companies"]
    tf = team_facts(db, f)
    out: dict[int, dict[str, Any]] = {c.id: {"name": c.name, "is_active": c.is_active, "created_at": c.created_at,
                                             "on": 0, "active": 0, "quiet": 0, "off": 0, "new": 0, "left": 0,
                                             "cvs": 0, "uploaded": 0, "emailed": 0, "jobs_open": 0, "people": 0,
                                             "candidates": 0}
                                       for c in f.companies}
    for s in tf.staff:
        d = out.get(s.company_id)
        if d is None:
            continue
        d["people"] += 1
        if s.is_active:
            d["on"] += 1
            d["active" if tf.active(s) else "quiet"] += 1
        else:
            d["off"] += 1
            if s.switched_off_at and f.start <= s.switched_off_at < f.end:
                d["left"] += 1
        if f.start <= s.created_at < f.end:
            d["new"] += 1
    w = f.where("d.company_id")
    pw = f.person_where("d.company_id", "d.uploaded_by", keep="d.source = 'email'")
    for cid, src, n in q(db, f"SELECT d.company_id, d.source, count(*) FROM candidate_documents d WHERE {w} AND {pw} "
                             "AND d.created_at >= :s AND d.created_at < :e GROUP BY 1, 2", f.params()).all():
        if cid in out:
            out[cid]["cvs"] += n
            out[cid]["emailed" if src == "email" else "uploaded"] += n
    for cid, n in q(db, f"SELECT j.company_id, count(*) FROM job_descriptions j WHERE {f.where('j.company_id')} "
                        "AND j.status = 'ready' GROUP BY 1", f.params()).all():
        if cid in out:
            out[cid]["jobs_open"] = n
    for cid, n in q(db, f"SELECT x.company_id, count(*) FROM candidates x WHERE {f.where('x.company_id')} "
                        "AND x.status = 'active' GROUP BY 1", f.params()).all():
        if cid in out:
            out[cid]["candidates"] = n
    f.cache["companies"] = out
    return out


def companies(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    cf = company_facts(db, f)
    total = len(f.companies)
    on = sum(1 for c in f.companies if c.is_active)
    new = sum(1 for c in f.companies if f.start <= c.created_at < f.end)
    prev_new = sum(1 for c in f.companies if f.prev_start <= c.created_at < f.prev_end) if f.compare else None
    quiet = sum(1 for c in f.companies if c.is_active and cf[c.id]["on"] and not cf[c.id]["active"])
    figures = [
        _fig(f, "companies", "Companies switched on", on, no_compare=True,
             counts=f"Companies that can use Candihub, of {ex.plural(total, 'company', 'companies')} in this report",
             source="Companies", why_zero="No company in this report is switched on."),
        _fig(f, "new", "Companies that joined", new, prev_new, counts="Companies added in the period",
             source="Companies", why_zero=f"No company joined between {f.period.label}."),
        _fig(f, "off", "Companies switched off", total - on, no_compare=True,
             counts="Companies whose access is switched off, now", source="Companies",
             why_zero="Every company in this report is switched on."),
        _fig(f, "quiet", "Companies gone quiet", quiet, no_compare=True,
             counts="Companies switched on where nobody signed in during the last 30 days", source="Companies",
             why_zero="Someone signed in at every company during the last 30 days."),
    ]
    cols = [company_col(), m.Column("status", "Status", "text", "Switched on: the company can use Candihub."),
            m.Column("why", "Why this status", "text", "Who set it: the super admin switches a company on or off."),
            m.Column("on", "Team members", "count", "Accounts switched on."),
            m.Column("active", "Active", "count", "Signed in during the last 30 days."),
            m.Column("cvs", "CVs received", "count", "CVs that arrived in the period."),
            m.Column("jobs_open", "Jobs open", "count", "Jobs open now."),
            m.Column("joined", "Joined", "date", "The day the company was added.")]
    trows = []
    for c in sorted(f.companies, key=lambda c: (not c.is_active, -cf[c.id]["cvs"], c.name.lower())):
        d = cf[c.id]
        trows.append([c.name, "Switched on" if c.is_active else "Switched off",
                      "Can use Candihub" if c.is_active else "Switched off by the super admin",
                      d["on"], d["active"], d["cvs"], d["jobs_open"], ex.local_iso(c.created_at, f.zone)])
    t = table(f, "companies", "Companies", cols, trows, "companies")
    summary = f"{ex.plural(total, 'company', 'companies')}; {ex.count(new)} joined in the period."
    return section(f, part, figures=figures, summary=summary, table_=t, empty=new == 0 and not any(
        cf[c.id]["cvs"] or cf[c.id]["new"] or cf[c.id]["left"] for c in f.companies),
        empty_line="No company joined, and nothing arrived at any company, in this period.")


SEVERITY_CODES = [
    m.Code("Warning", "A page's 95th-percentile time to open stayed above its warning limit. Set by the page speed "
                      "monitor from the limits in Page performance → Settings."),
    m.Code("Slow", "Above the slow limit (a higher bar). Set by the monitor."),
    m.Code("Critical", "Above the critical limit (the highest bar). Set by the monitor."),
]


def page_speed(db: Session, f: Frame, part: catalogue.Part) -> m.Section:
    w = f.where("x.company_id")
    loads = q(db, "SELECT x.company_id, count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY x.duration_ms), "
                  "percentile_cont(0.95) WITHIN GROUP (ORDER BY x.duration_ms) FROM perf_loads x "
                  f"WHERE {w} AND x.at >= :s AND x.at < :e GROUP BY 1", f.params()).all()
    overall = q(db, "SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY x.duration_ms), "
                    f"percentile_cont(0.95) WITHIN GROUP (ORDER BY x.duration_ms) FROM perf_loads x WHERE {w} "
                    "AND x.at >= :s AND x.at < :e", f.params()).one()
    prev = None
    if f.compare:
        prev = q(db, "SELECT count(*), percentile_cont(0.5) WITHIN GROUP (ORDER BY x.duration_ms) FROM perf_loads x "
                     f"WHERE {w} AND x.at >= :ps AND x.at < :pe", f.params()).one()
    # Who settled each alert (part 141): the monitor (recovered on its own), or a person (an audit entry setting the
    # status), dismissed by a person (false positive).
    inc = q(db, "SELECT x.company_id, "
                "count(*) FILTER (WHERE x.started_at >= :s AND x.started_at < :e), "
                "count(*) FILTER (WHERE x.status IN ('open', 'investigating')), "
                "count(*) FILTER (WHERE x.status = 'resolved' AND x.resolved_at >= :s AND x.resolved_at < :e AND NOT by_person), "
                "count(*) FILTER (WHERE x.status IN ('resolved', 'closed') AND x.resolved_at >= :s AND x.resolved_at < :e AND by_person), "
                "count(*) FILTER (WHERE x.status = 'false_positive' AND x.resolved_at >= :s AND x.resolved_at < :e AND by_person), "
                "count(*) FILTER (WHERE x.status IN ('closed', 'false_positive') AND x.resolved_at >= :s AND x.resolved_at < :e AND NOT by_person) "
                "FROM (SELECT i.company_id, i.status, i.started_at, i.resolved_at, EXISTS (SELECT 1 FROM audit_logs a WHERE a.entity_type = 'incident' "
                "  AND a.entity_id = i.id::text AND a.action = 'page_performance.incident_updated' AND a.user_id IS NOT NULL "
                "  AND a.details -> 'changes' @> jsonb_build_array(jsonb_build_object('field', 'status', 'to', i.status))) AS by_person "
                f"  FROM perf_incidents i WHERE {f.where('i.company_id')} AND (i.started_at >= :s OR i.resolved_at >= :s "
                "  OR i.status IN ('open', 'investigating'))) x GROUP BY 1", f.params()).all()
    opens = int(overall[0])
    med = float(overall[1]) / 1000 if overall[1] is not None else None
    p95 = float(overall[2]) / 1000 if overall[2] is not None else None
    started = sum(r[1] for r in inc)
    open_now = sum(r[2] for r in inc)
    recovered, done, dismissed, auto = (sum(r[i] for r in inc) for i in (3, 4, 5, 6))
    settled = recovered + done + dismissed + auto
    no_opens = f"No page was opened between {f.period.label}, so there is no time to measure."
    figures = [
        _fig(f, "opens", "Pages opened", opens, prev[0] if prev else None, counts="Page opens measured in team "
             "members' browsers in the period", source="Page performance", why_zero=no_opens),
        _fig(f, "median", "Median time to open a page", med, (float(prev[1]) / 1000 if prev and prev[1] is not None else None),
             unit="duration", counts="The middle time to open a page in the period", source="Page performance",
             formula_text=ex.formula("Median time to open", ("the middle of the page-open times", opens),
                                     result=ex.duration(med)) if med is not None else None, why_none=no_opens),
        _fig(f, "p95", "95th-percentile time to open", p95, no_compare=True, unit="duration",
             counts="19 in 20 page opens were faster than this", source="Page performance",
             formula_text=ex.formula("95th percentile", ("the time 95% of the page opens were under", opens),
                                     result=ex.duration(p95)) if p95 is not None else None, why_none=no_opens),
        _fig(f, "alerts", "Slow-page alerts", started, no_compare=True,
             counts="Alerts opened in the period because a page stayed slow", source="Page performance → Incidents",
             why_zero="No page stayed slow long enough to open an alert."),
        _fig(f, "open_now", "Slow-page alerts open now", open_now, no_compare=True, tone="alert" if open_now else None,
             counts="Alerts open or being looked at when the report was made", source="Page performance → Incidents",
             why_zero="No alert is open."),
    ]
    standing = _standing("Alerts settled in the period, by who settled them", [
        ("Recovered on its own", recovered, "ok"), ("Marked done by a person", done, "brand"),
        ("Dismissed by a person", dismissed, "slate"), ("Closed automatically", auto, "grey")])
    by_company = {r[0]: r for r in loads}
    by_inc = {r[0]: r for r in inc}
    cols = [company_col(), m.Column("opens", "Pages opened", "count", "Page opens in the period."),
            m.Column("median", "Median time to open", "duration", "The middle time to open a page."),
            m.Column("p95", "95th percentile", "duration", "19 in 20 opens were faster than this."),
            m.Column("alerts", "Slow-page alerts", "count", "Alerts opened in the period."),
            m.Column("open_now", "Open now", "count", "Alerts not settled yet.")]
    trows = []
    for cid in sorted(set(by_company) | set(by_inc), key=lambda c: (-(by_company.get(c, (0, 0))[1]), f.company(c).lower())):
        lr = by_company.get(cid)
        ir = by_inc.get(cid)
        trows.append([f.company(cid), lr[1] if lr else 0,
                      float(lr[2]) / 1000 if lr and lr[2] is not None else None,
                      float(lr[3]) / 1000 if lr and lr[3] is not None else None,
                      ir[1] if ir else 0, ir[2] if ir else 0])
    t = table(f, "page_speed", "Page speed by company", cols, trows, "companies", codes=SEVERITY_CODES)
    summary = (f"Pages opened in a median of {ex.duration(med)}; {ex.plural(started, 'slow-page alert')}, "
               f"{ex.count(settled)} settled.") if opens else no_opens
    return section(f, part, figures=figures, summary=summary, table_=t, empty=opens == 0 and started == 0,
                   empty_line="No page was opened and no alert was raised in this period.", standing=standing,
                   notes=["Settled alerts are split by who settled them (part 141): recovered on its own (the "
                          "monitor saw the page fast again), marked done or dismissed by a person (from the audit "
                          "log), closed automatically (no person on record)."])


SECTIONS: dict[str, Callable[[Session, Frame, catalogue.Part], m.Section]] = {
    "cvs_received": cvs_received, "cv_reading": cv_reading, "hr_inbox": hr_inbox, "candidates": candidates,
    "duplicates": duplicates, "jobs": jobs, "matches": matches, "shortlists": shortlists, "rejections": rejections,
    "team": team, "companies": companies, "page_speed": page_speed,
}
