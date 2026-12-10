# featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0
"""Export anywhere: the rows behind every Export button.

Files are built in the browser (ExcelJS, pdf-lib, fflate, hyparquet-writer and small helpers). The server's part is
the part that has to be trusted:

* **Which rows.** Each source reuses the list endpoint its screen calls, with the same parameters, so "Current filter"
  is exactly what the screen shows, in the screen's order (the record id is always the final tiebreak there).
* **Which columns.** Every requested column must exist on the source and be visible to the caller's role; anything
  else is refused, whatever the request asked for.
* **How many.** At most ``MAX_ROWS`` rows; a bigger export is refused, never silently cut.
* **Full values.** Lists the screen trims (a candidate's skills) are filled in whole; nothing is shortened.
* **Who.** Every request is rate limited and written to the audit log (source, scope, format, columns, rows).

Large exports are built in a background worker in the browser, then uploaded and kept for 24 hours
(``export_artefacts``); the bell and an e-mail bring the link, which needs the same sign-in as the app.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Candidate, CandidateSkill, ExportArtefact, JobDescription, Skill, User

FORMATS = ("xlsx", "csv", "tsv", "json", "ndjson", "xml", "pdf", "html", "md", "sql", "parquet", "zip")
SCOPES = ("filtered", "all", "selected")
SCOPE_LABEL = {"filtered": "Current filter", "all": "All records", "selected": "Selected rows"}
MAX_ROWS = 50_000
MAX_SELECTED = 1_000
PAGE = 500
ARTEFACT_TTL = timedelta(hours=24)
MAX_ARTEFACT_BYTES = 200 * 1024 * 1024
ROLE_ORDER = ("employee", "recruiter", "developer", "super_admin")  # column visibility rank
APP_VERSION = "1.0.0"
COLUMN_TYPES = ("text", "id", "int", "number", "percent", "datetime", "bool", "list")


class ExportError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Col:
    key: str
    label: str
    type: str = "text"
    min_role: str = "employee"


@dataclass
class Source:
    key: str
    name: str
    item_label: str
    min_role: str
    columns: tuple[Col, ...]
    parse: Callable[[dict[str, str]], dict[str, Any]]  # the screen's query parameters, validated
    unfiltered: Callable[[dict[str, Any]], dict[str, Any]]  # the same, with every filter removed ("All records")
    fetch: Callable[[Session, User, dict[str, Any], int, int], tuple[list[dict], int]]  # (limit, offset) -> items, total
    row: Callable[[Session, list[dict]], list[dict[str, Any]]]  # a page of items -> one dict per row, by column key
    sort_label: Callable[[dict[str, Any]], str]
    title: Callable[[Session, dict[str, Any]], str] | None = None
    group_by: str | None = None
    selectable: bool = False  # offers "Selected rows"
    id_key: str = "id"
    platform: bool = False  # the super admin may export it too (account and audit data only, never a company's records)

    def scopes(self) -> tuple[str, ...]:
        return SCOPES if self.selectable else ("filtered", "all")


def role_allows(role: str, minimum: str) -> bool:
    return role in ROLE_ORDER and ROLE_ORDER.index(role) >= ROLE_ORDER.index(minimum)


def source_allowed(src: Source, user: User) -> bool:
    """The super admin exports platform sources only (accounts, audit log); company members need the source's rank."""
    if user.role == "super_admin":
        return src.platform
    return user.company_id is not None and role_allows(user.role, src.min_role)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60] or "export"


# ---------------------------------------------------------------- parameter helpers
def _str(params: dict[str, str], key: str, max_len: int = 200) -> str | None:
    v = params.get(key)
    if v is None or v == "":
        return None
    if not isinstance(v, str) or len(v) > max_len:
        raise ExportError(422, f"Filter {key} is not valid")
    return v


def _choice(params: dict[str, str], key: str, allowed: tuple[str, ...], default: str) -> str:
    v = _str(params, key) or default
    if v not in allowed:
        raise ExportError(422, f"Filter {key} is not valid")
    return v


def _int(params: dict[str, str], key: str, lo: int | None = None, hi: int | None = None) -> int | None:
    v = _str(params, key, 20)
    if v is None:
        return None
    try:
        n = int(v)
    except ValueError:
        raise ExportError(422, f"Filter {key} is not valid") from None
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        raise ExportError(422, f"Filter {key} is not valid")
    return n


def _float(params: dict[str, str], key: str, lo: float, hi: float) -> float | None:
    v = _str(params, key, 20)
    if v is None:
        return None
    try:
        n = float(v)
    except ValueError:
        raise ExportError(422, f"Filter {key} is not valid") from None
    if not lo <= n <= hi:
        raise ExportError(422, f"Filter {key} is not valid")
    return n


def _bool(params: dict[str, str], key: str) -> bool | None:
    v = _str(params, key, 10)
    if v is None:
        return None
    if v not in ("true", "false"):
        raise ExportError(422, f"Filter {key} is not valid")
    return v == "true"


def _human(value: str | None) -> str:
    return (value or "").replace("_", " ").strip().capitalize()


def _years(months: int | None, known: bool = True) -> float | None:
    return round(months / 12, 1) if months is not None and known else None


# ---------------------------------------------------------------- sources
def _candidates() -> Source:
    from app.api.candidates import list_candidates

    sorts = {"recent": "Newest first", "name": "Name A to Z", "experience": "Most experience"}

    def parse(p):
        return {"q": _str(p, "q"), "skill": _str(p, "skill", 400), "min_experience_months": _int(p, "min_experience_months", 0, 1200),
                "status": _choice(p, "status", ("active", "archived", "all"), "active"),
                "sort": _choice(p, "sort", tuple(sorts), "recent")}

    def fetch(db, user, kw, limit, offset):
        r = list_candidates(user, db, q=kw["q"], skill=kw["skill"], min_experience_months=kw["min_experience_months"],
                            status=kw["status"], sort=kw["sort"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        ids = [i["id"] for i in items]
        phones = dict(db.execute(select(Candidate.id, Candidate.phone).where(Candidate.id.in_(ids))).all()) if ids else {}
        skills: dict[int, list[str]] = {i: [] for i in ids}
        if ids:  # the screen shows 12; the file gets every skill, in the screen's order
            for cid, name in db.execute(
                select(CandidateSkill.candidate_id, Skill.name).join(Skill, Skill.id == CandidateSkill.skill_id)
                .where(CandidateSkill.candidate_id.in_(ids))
                .order_by(CandidateSkill.candidate_id, CandidateSkill.evidence_status, CandidateSkill.evidence_count.desc(), Skill.name)
            ):
                skills[cid].append(name)
        return [{
            "id": c["id"], "name": c["full_name"], "email": c["email"], "phone": phones.get(c["id"]), "location": c["location"],
            "current_title": c["current_title"], "experience_years": _years(c["total_experience_months"], c["experience_known"]),
            "skills": skills.get(c["id"], []), "status": _human(c["status"]), "cv_status": _human(c["processing_status"]),
            "uploaded_at": c["uploaded_at"], "updated_at": c["updated_at"],
        } for c in items]

    return Source(
        key="candidates", name="Candidates", item_label="Columns", min_role="employee", parse=parse,
        unfiltered=lambda kw: {**kw, "q": None, "skill": None, "min_experience_months": None, "status": "all"},
        fetch=fetch, row=row, sort_label=lambda kw: sorts[kw["sort"]], group_by="status",
        columns=(Col("id", "Candidate ID", "int"), Col("name", "Name"), Col("email", "Email"), Col("phone", "Phone", "id"),
                 Col("location", "Location"), Col("current_title", "Current title"),
                 Col("experience_years", "Experience (years)", "number"), Col("skills", "Skills", "list"),
                 Col("status", "Status"), Col("cv_status", "CV status"), Col("uploaded_at", "Uploaded", "datetime"),
                 Col("updated_at", "Updated", "datetime")),
    )


MANDATORY_LABEL = {"met": "Met", "none": "No mandatory requirements", "requires_verification": "Needs verification",
                   "missing_evidence": "Missing evidence", "not_met": "Not met"}
CRITERIA = (("required_skills", "Required skills"), ("responsibilities", "Responsibilities"),
            ("experience", "Relevant experience score"), ("preferred_skills", "Preferred skills"), ("education", "Education"))


def _job_scores() -> Source:
    from app.api.matching import MANDATORY_STATUSES, job_scores
    from app.matching import config as MC

    bands = tuple(k for _, k, _ in MC.BANDS)

    def parse(p):
        job_id = _int(p, "job_id", 1)
        if job_id is None:
            raise ExportError(422, "Filter job_id is required")
        mandatory = _str(p, "mandatory")
        band = _str(p, "band", 100)
        for v, allowed in ((mandatory, MANDATORY_STATUSES), (band, bands)):
            if v and any(x not in allowed for x in v.split(",")):
                raise ExportError(422, "Filter is not valid")
        return {"job_id": job_id, "mandatory": mandatory, "band": band, "min_score": _float(p, "min_score", 0, 100),
                "q": _str(p, "q")}

    def fetch(db, user, kw, limit, offset):
        r = job_scores(kw["job_id"], user, db, limit=limit, offset=offset, mandatory=kw["mandatory"], min_score=kw["min_score"],
                       band=kw["band"], q=kw["q"])
        return r["results"], r["total"]

    def row(db, items):
        out = []
        for r in items:
            crit = r.get("criteria") or {}
            out.append({
                "rank": r["rank"], "candidate_id": r["candidate_id"], "candidate": r["candidate_name"],
                "current_role": r.get("current_role"), "location": r.get("location"),
                "score": r["documented_match_score"], "score_upper": r.get("score_upper_bound"), "band": r["band_label"],
                "mandatory": MANDATORY_LABEL.get(r.get("mandatory_requirement_status") or "", _human(r.get("mandatory_requirement_status"))),
                "relevant_experience_years": _years(r.get("relevant_experience_months")),
                "total_experience_years": _years(r.get("total_experience_months")),
                **{f"c_{k}": (crit[k]["score"] if k in crit and crit[k].get("applicable") else None) for k, _ in CRITERIA},
                "shortlisted": bool(r.get("shortlisted")),
            })
        return out

    def title(db, kw):
        job = db.get(JobDescription, kw["job_id"])
        if job is None:
            raise ExportError(404, "Job not found")
        return f"Candidate scores · {job.title}"

    return Source(
        key="job-scores", name="Candidate scores", item_label="Columns", min_role="employee", parse=parse,
        unfiltered=lambda kw: {"job_id": kw["job_id"], "mandatory": None, "band": None, "min_score": None, "q": None},
        fetch=fetch, row=row, sort_label=lambda kw: "Rank (best score first)", title=title, group_by="band",
        selectable=True, id_key="candidate_id",
        columns=(Col("rank", "Rank", "int"), Col("candidate_id", "Candidate ID", "int"), Col("candidate", "Candidate"),
                 Col("current_role", "Current role"), Col("location", "Location"), Col("score", "Score", "number"),
                 Col("score_upper", "Score if unknowns are confirmed", "number"), Col("band", "Match band"),
                 Col("mandatory", "Mandatory requirements"), Col("relevant_experience_years", "Relevant experience (years)", "number"),
                 Col("total_experience_years", "Total experience (years)", "number"),
                 *[Col(f"c_{k}", label, "number") for k, label in CRITERIA], Col("shortlisted", "Shortlisted", "bool")),
    )


def _jobs() -> Source:
    from app.api.jobs import JOB_STATUSES, list_jobs

    sorts = {"recent": "Newest first", "updated": "Recently updated", "title": "Title A to Z"}
    labels = {"draft": "Draft", "processing": "Extracting requirements", "review": "Needs review", "embedding": "Preparing search",
              "ready": "Ready", "failed": "Failed", "archived": "Archived"}

    def parse(p):
        status = _str(p, "status")
        if status and any(x not in JOB_STATUSES for x in status.split(",")):
            raise ExportError(422, "Filter status is not valid")
        return {"status": status, "include_archived": bool(_bool(p, "include_archived")), "q": _str(p, "q"),
                "sort": _choice(p, "sort", tuple(sorts), "recent")}

    def fetch(db, user, kw, limit, offset):
        r = list_jobs(user, db, status=kw["status"], include_archived=kw["include_archived"], q=kw["q"], sort=kw["sort"],
                      limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{
            "id": j["id"], "title": j["title"], "department": j.get("department"), "location": j.get("location"),
            "status": labels.get(j["status"], _human(j["status"])),
            "min_experience_years": _years(j.get("min_experience_months")), "experience_mandatory": bool(j.get("experience_mandatory")),
            "required_groups": (j.get("requirement_counts") or {}).get("required_skill", 0),
            "preferred_groups": (j.get("requirement_counts") or {}).get("preferred_skill", 0),
            "responsibilities": (j.get("requirement_counts") or {}).get("responsibility", 0),
            "shortlisted": j.get("shortlisted", 0), "created_at": j.get("created_at"), "updated_at": j.get("updated_at"),
            "confirmed_at": j.get("confirmed_at"),
        } for j in items]

    return Source(
        key="jobs", name="Job descriptions", item_label="Columns", min_role="employee", parse=parse,
        unfiltered=lambda kw: {**kw, "status": None, "include_archived": True, "q": None},
        fetch=fetch, row=row, sort_label=lambda kw: sorts[kw["sort"]], group_by="status",
        columns=(Col("id", "Job ID", "int"), Col("title", "Title"), Col("department", "Department"), Col("location", "Location"),
                 Col("status", "Status"), Col("min_experience_years", "Minimum experience (years)", "number"),
                 Col("experience_mandatory", "Experience is mandatory", "bool"), Col("required_groups", "Required skill groups", "int"),
                 Col("preferred_groups", "Preferred skill groups", "int"), Col("responsibilities", "Responsibilities", "int"),
                 Col("shortlisted", "Shortlisted candidates", "int"), Col("created_at", "Created", "datetime"),
                 Col("updated_at", "Updated", "datetime"), Col("confirmed_at", "Confirmed", "datetime")),
    )


def _pipeline() -> Source:
    from app.api.pipeline import CV_FILTERS, list_cvs

    def parse(p):
        view = _choice(p, "view", ("received", "ignored"), "received")
        status = _str(p, "status")
        if status and any(x not in CV_FILTERS[view] for x in status.split(",")):
            raise ExportError(422, "Filter status is not valid")
        return {"view": view, "status": status, "q": _str(p, "q"), "mailbox": _int(p, "mailbox", 1)}

    def fetch(db, user, kw, limit, offset):
        r = list_cvs(user, db, view=kw["view"], status=kw["status"], q=kw["q"], mailbox=kw["mailbox"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{
            "id": a["id"], "received_at": a["received_at"], "from_name": a.get("from_name"), "from_address": a.get("from_address"),
            "subject": a.get("subject"), "filename": a.get("filename"), "status": _human(a.get("status")),
            "candidate_id": a.get("candidate_id"), "candidate": a.get("candidate_name"), "current_role": a.get("current_role"),
            "job_scores": [f"{s.get('job_title')}: {round(s.get('score') or 0)}" for s in (a.get("scores") or [])
                           if s.get("job_title") is not None],
            "cv_likeness": a.get("cv_score"), "cv_band": _human(a.get("cv_band")), "note": a.get("note"),
            "mailbox": a.get("mailbox"),
        } for a in items]

    return Source(
        key="pipeline", name="Pipeline", item_label="Columns", min_role="employee", parse=parse,
        unfiltered=lambda kw: {**kw, "status": None, "q": None, "mailbox": None},
        fetch=fetch, row=row, sort_label=lambda kw: "Newest e-mail first", group_by="status",
        title=lambda db, kw: "Pipeline · CVs received" if kw["view"] == "received" else "Pipeline · Skipped attachments",
        columns=(Col("id", "Attachment ID", "int"), Col("received_at", "Received", "datetime"), Col("from_name", "From"),
                 Col("from_address", "From address"), Col("subject", "Subject"), Col("filename", "Attachment"),
                 Col("status", "Status"), Col("candidate_id", "Candidate ID", "int"), Col("candidate", "Candidate"),
                 Col("current_role", "Current role"), Col("job_scores", "Job scores", "list"),
                 Col("cv_likeness", "CV likeness (0 to 100)", "int"), Col("cv_band", "CV check"), Col("note", "Note"),
                 Col("mailbox", "Mailbox")),
    )


def _documents() -> Source:
    from app.api.documents import DOC_STATUSES, list_documents

    def parse(p):
        status = _str(p, "status", 300)
        if status and any(x not in DOC_STATUSES for x in status.split(",")):
            raise ExportError(422, "Filter status is not valid")
        source = _str(p, "source")
        if source and source not in ("upload", "email"):
            raise ExportError(422, "Filter source is not valid")
        return {"status": status, "source": source, "q": _str(p, "q")}

    def fetch(db, user, kw, limit, offset):
        r = list_documents(user, db, status=kw["status"], batch_id=None, batch_ids=None, pending=False, source=kw["source"],
                           q=kw["q"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{
            "id": d["id"], "filename": d["filename"], "candidate_id": d.get("candidate_id"), "candidate": d.get("candidate_name"),
            "status": _human(d["status"]), "source": "Gmail inbox" if d.get("source") == "email" else "Upload",
            "size_bytes": d.get("file_size"), "pages": d.get("page_count"), "ocr": bool(d.get("used_ocr")),
            "version": d.get("version_number"), "error": d.get("error_message"), "uploaded_at": d.get("created_at"),
            "processed_at": d.get("processed_at"),
        } for d in items]

    return Source(
        key="documents", name="Uploaded documents", item_label="Columns", min_role="employee", parse=parse,
        unfiltered=lambda kw: {"status": None, "source": None, "q": None},
        fetch=fetch, row=row, sort_label=lambda kw: "Newest first", group_by="status",
        columns=(Col("id", "Document ID", "int"), Col("filename", "File"), Col("candidate_id", "Candidate ID", "int"),
                 Col("candidate", "Candidate"), Col("status", "Status"), Col("source", "Source"), Col("size_bytes", "Size (bytes)", "int"),
                 Col("pages", "Pages", "int"), Col("ocr", "Read with OCR", "bool"), Col("version", "CV version", "int"),
                 Col("error", "Error"), Col("uploaded_at", "Uploaded", "datetime"), Col("processed_at", "Processed", "datetime")),
    )


def _processing() -> Source:
    from app.api.admin import PROCESSING_STATUSES, PROCESSING_TYPES, processing_jobs

    def parse(p):
        status, job_type = _str(p, "status"), _str(p, "job_type")
        for v, allowed in ((status, PROCESSING_STATUSES), (job_type, PROCESSING_TYPES)):
            if v and any(x not in allowed for x in v.split(",")):
                raise ExportError(422, "Filter is not valid")
        return {"status": status, "job_type": job_type, "q": _str(p, "q")}

    def fetch(db, user, kw, limit, offset):
        r = processing_jobs(user, db, status=kw["status"], job_type=kw["job_type"], q=kw["q"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{
            "id": j["id"], "job_type": _human(j["job_type"]), "item": j.get("label"), "status": _human(j["status"]),
            "attempts": j.get("attempts"), "max_attempts": j.get("max_attempts"), "error": j.get("last_error"),
            "created_at": j.get("created_at"), "updated_at": j.get("updated_at"), "completed_at": j.get("completed_at"),
        } for j in items]

    return Source(
        key="processing", name="Processing jobs", item_label="Columns", min_role="employee", parse=parse,
        unfiltered=lambda kw: {"status": None, "job_type": None, "q": None},
        fetch=fetch, row=row, sort_label=lambda kw: "Newest first", group_by="status",
        columns=(Col("id", "Job ID", "int"), Col("job_type", "Type"), Col("item", "File or job"), Col("status", "Status"),
                 Col("attempts", "Attempts", "int"), Col("max_attempts", "Maximum attempts", "int"), Col("error", "Last error"),
                 Col("created_at", "Created", "datetime"), Col("updated_at", "Updated", "datetime"),
                 Col("completed_at", "Completed", "datetime")),
    )


def _users() -> Source:
    from app.api.auth import list_users

    from fastapi import HTTPException

    from app.security import ROLE_LABELS as roles

    def parse(p):
        role = _str(p, "role", 100)
        if role and any(x not in roles for x in role.split(",")):
            raise ExportError(422, "Filter role is not valid")
        return {"q": _str(p, "q"), "role": role, "active": _bool(p, "active"), "company_id": _int(p, "company_id", 1)}

    def fetch(db, user, kw, limit, offset):
        try:
            r = list_users(user, db, q=kw["q"], role=kw["role"], active=kw["active"], company_id=kw["company_id"],
                           limit=limit, offset=offset)
        except HTTPException as exc:
            raise ExportError(exc.status_code, str(exc.detail)) from None
        return r["items"], r["total"]

    def row(db, items):
        return [{"id": u["id"], "name": u["full_name"], "email": u["email"], "role": roles.get(u["role"], u["role"]),
                 "company": (u.get("company") or {}).get("name"),
                 "active": bool(u["is_active"]), "created_at": u.get("created_at"), "last_login_at": u.get("last_login_at")}
                for u in items]

    return Source(
        key="users", name="User accounts", item_label="Columns", min_role="developer", platform=True, parse=parse,
        unfiltered=lambda kw: {"q": None, "role": None, "active": None, "company_id": kw.get("company_id")},
        fetch=fetch, row=row, sort_label=lambda kw: "Super admin first, then oldest account first", group_by="role",
        columns=(Col("id", "User ID", "int"), Col("name", "Name"), Col("email", "Email"), Col("role", "Role"),
                 Col("company", "Company"), Col("active", "Active", "bool"), Col("created_at", "Created", "datetime"),
                 Col("last_login_at", "Last sign-in", "datetime")),
    )


def _details(d: Any) -> str | None:
    """Audit details are a small key/value object per entry: "key: value; key: value" (nested keys dotted)."""
    if not d:
        return None
    if not isinstance(d, dict):
        return str(d)
    parts: list[str] = []

    def walk(prefix: str, v: Any) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(f"{prefix}.{k}" if prefix else str(k), x)
        elif isinstance(v, list):
            parts.append(f"{prefix}: {'; '.join(str(x) for x in v)}")
        else:
            parts.append(f"{prefix}: {v}")

    walk("", d)
    return "; ".join(parts)


def _audit() -> Source:
    from app.api.admin import audit_logs
    from app.api.listing import PERIODS

    def parse(p):
        period = _str(p, "period", 10)
        if period and period != "all" and period not in PERIODS:
            raise ExportError(422, "Filter period is not valid")
        return {"action": _str(p, "action", 100), "user_id": _int(p, "user_id", 0), "period": period, "q": _str(p, "q")}

    def fetch(db, user, kw, limit, offset):
        r = audit_logs(user, db, limit=limit, offset=offset, action=kw["action"], user_id=kw["user_id"], period=kw["period"], q=kw["q"])
        return r["items"], r["total"]

    def row(db, items):
        return [{"id": a["id"], "at": a["created_at"], "user": a.get("user") or ("System" if a.get("user_id") is None else None),
                 "action": a["action"], "entity_type": a.get("entity_type"), "entity_id": a.get("entity_id"),
                 "details": _details(a.get("details")), "ip_address": a.get("ip_address")} for a in items]

    return Source(
        key="audit-log", name="Audit log", item_label="Columns", min_role="developer", platform=True, parse=parse,
        unfiltered=lambda kw: {"action": None, "user_id": None, "period": None, "q": None},
        fetch=fetch, row=row, sort_label=lambda kw: "Newest first", group_by=None,
        columns=(Col("id", "Entry ID", "int"), Col("at", "When", "datetime"), Col("user", "User"), Col("action", "Action"),
                 Col("entity_type", "Record type"), Col("entity_id", "Record ID", "id"), Col("details", "Details"),
                 Col("ip_address", "IP address", "id")),
    )


# ---------------------------------------------------------------- page performance (featureos:page-performance@1.2.0)
# The super admin's console tables. Figures only: no page, API call or command ever carries a record's values.
def _perf_scope(p: dict[str, str]) -> dict[str, Any]:
    from app.perf import stats

    org = _str(p, "organization", 20) or "all"
    if org != "all" and not org.isdigit():
        raise ExportError(422, "Filter organization is not valid")
    return {"organization": org, "period": _choice(p, "period", stats.PERIODS, "today"),
            "compare": _choice(p, "compare", stats.COMPARES, "previous"), "tz": _str(p, "tz", 64)}


def _perf_sort(p: dict[str, str], allowed: tuple[str, ...], default: str) -> dict[str, Any]:
    return {"sort": _choice(p, "sort", allowed, default), "dir": _choice(p, "dir", ("asc", "desc"), "desc")}


def _perf_when(v: str | None) -> datetime | None:
    return datetime.fromisoformat(v) if v else None


def _perf_title(name: str):
    def title(db, kw):
        from app.models import Company

        org = kw.get("organization") or "all"
        company = db.get(Company, int(org)) if org.isdigit() else None
        return f"{name} — {company.name}" if company else name
    return title


def _perf_pages() -> Source:
    from app.api.performance import PAGE_SORTS, pages_list

    def parse(p):
        measured = _bool(p, "measured")
        return {**_perf_scope(p), "q": _str(p, "q"), "status": _str(p, "status", 12), "kind": _str(p, "kind", 12),
                "measured": True if measured is None else measured, **_perf_sort(p, PAGE_SORTS, "p95")}

    def fetch(db, user, kw, limit, offset):
        r = pages_list(user, db, organization=kw["organization"], period=kw["period"], compare=kw["compare"], tz=kw["tz"],
                       q=kw["q"], status=kw["status"], measured=kw["measured"], kind=kw["kind"], sort=kw["sort"],
                       dir=kw["dir"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{"page": i["name"], "route": i["route"], "kind": i["kind"], "loads": i["loads"], "users": i["users"],
                 "avg": i["avg"], "p50": i["p50"], "p95": i["p95"], "p99": i["p99"], "total": i["total"], "ttfb": i["ttfb"],
                 "lcp": i["lcp"], "errors": i["errors"], "status": _human(i["status"]),
                 "resolve": (i.get("resolve") or {}).get("text") or "Not worked out on this server",
                 "last_at": _perf_when(i["lastAt"])} for i in items]

    return Source(
        key="perf-pages", name="Page performance — pages", item_label="Columns", min_role="super_admin", platform=True,
        parse=parse, unfiltered=lambda kw: {**kw, "q": None, "status": None, "kind": None, "measured": False},
        fetch=fetch, row=row, sort_label=lambda kw: f"By {kw['sort']} ({kw['dir']})", title=_perf_title("Page performance — pages"),
        id_key="route",
        columns=(Col("page", "Page"), Col("route", "Route", "id"), Col("kind", "Type"), Col("loads", "Page loads", "int"),
                 Col("users", "Users", "int"), Col("avg", "Average open (ms)", "number"), Col("p50", "Typical open, P50 (ms)", "number"),
                 Col("p95", "Slowest 5 of 100, P95 (ms)", "number"), Col("p99", "Slowest 1 of 100, P99 (ms)", "number"),
                 Col("total", "Waited in total (ms)", "number"), Col("ttfb", "TTFB P95 (ms)", "number"),
                 Col("lcp", "LCP P75 (ms)", "number"), Col("errors", "Loads with a failed request (%)", "number"),
                 Col("resolve", "How to resolve"), Col("last_at", "Last accessed", "datetime"), Col("status", "Status")),
    )


def _perf_organizations() -> Source:
    from app.api.performance import ORG_SORTS, organizations

    def parse(p):
        return {**_perf_scope(p), "q": _str(p, "q"), "status": _str(p, "status", 12), **_perf_sort(p, ORG_SORTS, "p95")}

    def fetch(db, user, kw, limit, offset):
        r = organizations(user, db, organization="all", period=kw["period"], compare=kw["compare"], tz=kw["tz"], q=kw["q"],
                          status=kw["status"], sort=kw["sort"], dir=kw["dir"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{"id": i["id"], "name": i["name"], "loads": i["loads"], "users": i["users"], "avg": i["avg"], "p95": i["p95"],
                 "p99": i["p99"], "errors": i["errors"], "slowest": (i.get("slowest") or {}).get("name"),
                 "candidates": i["candidates"], "jobs": i["jobs"], "incidents": i["incidents"], "status": _human(i["status"])}
                for i in items]

    return Source(
        key="perf-organizations", name="Page performance — organizations", item_label="Columns", min_role="super_admin",
        platform=True, parse=parse, unfiltered=lambda kw: {**kw, "q": None, "status": None}, fetch=fetch, row=row,
        sort_label=lambda kw: f"By {kw['sort']} ({kw['dir']})",
        columns=(Col("id", "Company ID", "int"), Col("name", "Organization"), Col("loads", "Page loads", "int"),
                 Col("users", "Users", "int"), Col("avg", "Average open (ms)", "number"), Col("p95", "P95 (ms)", "number"),
                 Col("p99", "P99 (ms)", "number"), Col("errors", "Loads with a failed request (%)", "number"),
                 Col("slowest", "Slowest page"), Col("candidates", "Active candidates", "int"), Col("jobs", "Open jobs", "int"),
                 Col("incidents", "Open incidents", "int"), Col("status", "Status")),
    )


def _perf_incidents() -> Source:
    from app.api.performance import INCIDENT_SORTS, incidents

    def parse(p):
        return {"organization": _perf_scope(p)["organization"], "q": _str(p, "q"), "status": _str(p, "status", 16),
                "severity": _str(p, "severity", 10), **_perf_sort(p, INCIDENT_SORTS, "started")}

    def fetch(db, user, kw, limit, offset):
        r = incidents(user, db, organization=kw["organization"], q=kw["q"], status=kw["status"], severity=kw["severity"],
                      sort=kw["sort"], dir=kw["dir"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{"id": i["id"], "title": i["title"], "page": i["page"], "route": i["route"], "company": i["company"],
                 "severity": _human(i["severity"]), "status": _human(i["status"]), "started": _perf_when(i["startedAt"]),
                 "resolved": _perf_when(i["resolvedAt"]), "minutes": round(i["duration"] / 60), "peak": i["peak"],
                 "threshold": i["threshold"], "affected": i["affected"], "cause": i["cause"], "assignees": i["assignees"]}
                for i in items]

    return Source(
        key="perf-incidents", name="Page performance — incidents", item_label="Columns", min_role="super_admin", platform=True,
        parse=parse, unfiltered=lambda kw: {**kw, "q": None, "status": None, "severity": None}, fetch=fetch, row=row,
        sort_label=lambda kw: f"By {kw['sort']} ({kw['dir']})",
        columns=(Col("id", "Incident", "int"), Col("title", "Title"), Col("page", "Page"), Col("route", "Route", "id"),
                 Col("company", "Organization"), Col("severity", "Severity"), Col("status", "Status"),
                 Col("started", "Started", "datetime"), Col("resolved", "Resolved", "datetime"), Col("minutes", "Duration (min)", "int"),
                 Col("peak", "Peak P95 (ms)", "number"), Col("threshold", "Threshold (ms)", "number"),
                 Col("affected", "Affected loads", "int"), Col("cause", "Suspected cause"), Col("assignees", "Assigned to", "list")),
    )


def _perf_alerts() -> Source:
    from app.api.performance import alerts

    def parse(p):
        return {"organization": _perf_scope(p)["organization"], "q": _str(p, "q"), "type": _str(p, "type", 12),
                "delivery": _str(p, "delivery", 12), "dir": _choice(p, "dir", ("asc", "desc"), "desc")}

    def fetch(db, user, kw, limit, offset):
        r = alerts(user, db, organization=kw["organization"], q=kw["q"], type=kw["type"], delivery=kw["delivery"],
                   incident=None, dir=kw["dir"], limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{"id": a["id"], "at": _perf_when(a["at"]), "kind": _human(a["kind"]), "page": a["page"], "route": a["route"],
                 "company": a["company"], "incident": a["incidentId"], "recipients": a["recipients"],
                 "delivery": _human(a["delivery"]), "error": a["error"]} for a in items]

    return Source(
        key="perf-alerts", name="Page performance — alerts", item_label="Columns", min_role="super_admin", platform=True,
        parse=parse, unfiltered=lambda kw: {**kw, "q": None, "type": None, "delivery": None}, fetch=fetch, row=row,
        sort_label=lambda kw: "Newest first" if kw["dir"] == "desc" else "Oldest first",
        columns=(Col("id", "Alert", "int"), Col("at", "When", "datetime"), Col("kind", "Type"), Col("page", "Page"),
                 Col("route", "Route", "id"), Col("company", "Organization"), Col("incident", "Incident", "int"),
                 Col("recipients", "Recipients", "list"), Col("delivery", "Delivery"), Col("error", "Error")),
    )


def _perf_api_calls() -> Source:
    from app.api.performance import API_SORTS, page_api_calls

    def parse(p):
        route = _str(p, "page", 120)
        if not route:
            raise ExportError(422, "Filter page is not valid")
        return {**_perf_scope(p), "route": route, "q": _str(p, "q"), "filter": _choice(p, "filter", ("", "slow", "errors"), ""),
                **_perf_sort(p, API_SORTS, "avg")}

    def fetch(db, user, kw, limit, offset):
        r = page_api_calls(user, db, route=kw["route"], organization=kw["organization"], period=kw["period"],
                           compare=kw["compare"], tz=kw["tz"], q=kw["q"], filter=kw["filter"], sort=kw["sort"], dir=kw["dir"],
                           limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{"endpoint": i["endpoint"], "per_load": i["perLoad"], "calls": i["calls"], "avg": i["avg"], "p95": i["p95"],
                 "fb": i["fb"], "server": i["server"], "db": i["db"], "kb": i["kb"], "errors": i["errors"],
                 "status": _human(i["status"])} for i in items]

    return Source(
        key="perf-api-calls", name="Page performance — API calls", item_label="Columns", min_role="super_admin", platform=True,
        parse=parse, unfiltered=lambda kw: {**kw, "q": None, "filter": ""}, fetch=fetch, row=row,
        sort_label=lambda kw: f"By {kw['sort']} ({kw['dir']})", title=lambda db, kw: f"API calls of {kw['route']}",
        id_key="endpoint",
        columns=(Col("endpoint", "Endpoint", "id"), Col("per_load", "Per load", "number"), Col("calls", "Calls", "int"),
                 Col("avg", "Average (ms)", "number"), Col("p95", "P95 (ms)", "number"), Col("fb", "First byte (ms)", "number"),
                 Col("server", "API time (ms)", "number"), Col("db", "Database (ms)", "number"), Col("kb", "Size (KB)", "number"),
                 Col("errors", "Errors", "int"), Col("status", "Status")),
    )


def _perf_commands() -> Source:
    from app.api.performance import CMD_SORTS, page_commands

    def parse(p):
        route = _str(p, "page", 120)
        if not route:
            raise ExportError(422, "Filter page is not valid")
        return {**_perf_scope(p), "route": route, "q": _str(p, "q"), "filter": _choice(p, "filter", ("", "over"), ""),
                **_perf_sort(p, CMD_SORTS, "avg")}

    def fetch(db, user, kw, limit, offset):
        r = page_commands(user, db, route=kw["route"], organization=kw["organization"], period=kw["period"],
                          compare=kw["compare"], tz=kw["tz"], q=kw["q"], filter=kw["filter"], sort=kw["sort"], dir=kw["dir"],
                          limit=limit, offset=offset)
        return r["items"], r["total"]

    def row(db, items):
        return [{"label": i["label"], "endpoint": i["endpoint"], "avg": i["avg"], "max": i["max"], "runs": i["runs"],
                 "share": i["share"] * 100, "status": _human(i["status"])} for i in items]

    return Source(
        key="perf-commands", name="Page performance — database commands", item_label="Columns", min_role="super_admin",
        platform=True, parse=parse, unfiltered=lambda kw: {**kw, "q": None, "filter": ""}, fetch=fetch, row=row,
        sort_label=lambda kw: f"By {kw['sort']} ({kw['dir']})", title=lambda db, kw: f"Database commands of {kw['route']}",
        id_key="label",
        columns=(Col("label", "Command", "id"), Col("endpoint", "Behind"), Col("avg", "Average (ms)", "number"),
                 Col("max", "Max (ms)", "number"), Col("runs", "Seen", "int"), Col("share", "Share of database time (%)", "number"),
                 Col("status", "Status")),
    )


_REGISTRY: dict[str, Source] | None = None


def sources() -> dict[str, Source]:
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = {s.key: s for s in (_candidates(), _job_scores(), _jobs(), _pipeline(), _documents(), _processing(),
                                        _users(), _audit(), _perf_pages(), _perf_organizations(), _perf_incidents(),
                                        _perf_alerts(), _perf_api_calls(), _perf_commands())}
    return _REGISTRY


def get_source(key: str, user: User) -> Source:
    src = sources().get(key)
    if src is None or not source_allowed(src, user):
        raise ExportError(404, "Nothing to export here")  # a source the role cannot open is "not found", not "forbidden"
    return src


def visible_columns(src: Source, user: User) -> list[Col]:
    return [c for c in src.columns if role_allows(user.role, c.min_role)]


def column_meta(src: Source, user: User) -> list[dict]:
    return [{"key": c.key, "label": c.label, "type": c.type, "locked": not role_allows(user.role, c.min_role)} for c in src.columns]


def _source_name(db: Session, src: Source, kw: dict[str, Any]) -> str:
    return src.title(db, kw) if src.title else src.name


def exported_by(user: User) -> str:
    """"Name <email>", or the e-mail alone when the account's name has no letters or digits (say "..." or blank)."""
    name = " ".join((user.full_name or "").split())
    return f"{name} <{user.email}>" if any(ch.isalnum() for ch in name) else user.email


def counts(db: Session, user: User, src: Source, params: dict[str, str], selected: int) -> dict:
    kw = src.parse(params)
    name = _source_name(db, src, kw)
    _, filtered = src.fetch(db, user, kw, 1, 0)
    _, everything = src.fetch(db, user, src.unfiltered(kw), 1, 0)
    return {"name": name, "slug": slugify(name), "filtered": filtered, "all": everything,
            "selected": min(selected, MAX_SELECTED) if src.selectable else 0}


# ---------------------------------------------------------------- the rows
def _value(v: Any, ctype: str) -> Any:
    """JSON-safe, typed: numbers stay numbers, datetimes become ISO 8601 with an offset, empty stays empty."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if ctype == "list":
        return [str(x) for x in v] if isinstance(v, (list, tuple)) else [str(v)]
    if ctype in ("int",):
        return int(v)
    if ctype in ("number", "percent"):
        return float(v)
    if ctype == "bool":
        return bool(v)
    return str(v)


def dataset(db: Session, user: User, key: str, scope: str, params: dict[str, str], ids: list[int],
            columns: list[str], fmt: str, filters: list[dict], tz: str, limit: int | None = None) -> dict:
    """``limit`` serves the preview of a very large export: the first rows only, with the whole count kept."""
    src = get_source(key, user)
    if scope not in src.scopes():
        raise ExportError(422, f"{SCOPE_LABEL.get(scope, scope)} is not available here")
    if fmt not in FORMATS:
        raise ExportError(422, "Unknown format")
    if not columns:
        raise ExportError(422, f"Pick at least one {src.item_label.lower()[:-1]}")
    by_key = {c.key: c for c in src.columns}
    chosen: list[Col] = []
    for k in columns:
        c = by_key.get(k)
        if c is None or not role_allows(user.role, c.min_role):
            raise ExportError(422, f"Column {k} is not available")  # never written, whatever the request asked for
        if c not in chosen:
            chosen.append(c)
    kw = src.parse(params)
    if scope == "all":
        kw = src.unfiltered(kw)
    wanted: set[int] | None = None
    if scope == "selected":
        if not ids or len(ids) > MAX_SELECTED:
            raise ExportError(422, "Select at least one row")
        wanted = {int(i) for i in ids}
        kw = src.unfiltered(kw)

    rows: list[dict] = []
    offset, total = 0, None
    while True:
        items, total = src.fetch(db, user, kw, PAGE, offset)
        if scope != "selected" and total > MAX_ROWS:
            raise ExportError(422, f"This export has {total:,} rows; the limit is {MAX_ROWS:,}. Narrow the filter and try again")
        if wanted is not None:
            items = [i for i in items if i.get(src.id_key) in wanted]
        if limit is not None:
            items = items[: max(0, limit - len(rows))]
        rows.extend(src.row(db, items))
        offset += PAGE
        if offset >= total or (wanted is not None and len(rows) >= len(wanted)) or (limit is not None and len(rows) >= limit):
            break
    whole = len(wanted) if wanted is not None else total  # the whole export, when a preview read only part of it
    name = _source_name(db, src, kw)
    clean_filters = [{"label": str(f.get("label", ""))[:80], "value": str(f.get("value", ""))[:200]}
                     for f in (filters or [])[:20] if isinstance(f, dict) and f.get("label")]
    group = src.group_by if src.group_by and any(c.key == src.group_by for c in chosen) else None
    return {
        "source": {"key": src.key, "name": name, "slug": slugify(name), "itemLabel": src.item_label},
        "columns": [{"key": c.key, "label": c.label, "type": c.type} for c in chosen],
        "rows": [[_value(r.get(c.key), c.type) for c in chosen] for r in rows],
        "groupBy": group,
        "total": whole if limit is not None else len(rows),
        "summary": {
            "source": name, "scope": SCOPE_LABEL[scope], "filters": clean_filters if scope == "filtered" else [],
            "sort": src.sort_label(kw), "rows": whole if limit is not None else len(rows), "columns": [c.label for c in chosen],
            "exportedBy": exported_by(user), "generatedAt": datetime.now(timezone.utc).isoformat(),
            "timezone": tz[:64] if tz else "UTC", "appVersion": APP_VERSION,
        },
    }


# ---------------------------------------------------------------- background artefacts
SAFE_FILENAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,120}\.(xlsx|csv|tsv|json|ndjson|xml|pdf|html|md|sql|parquet|zip)$")
MIME = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "csv": "text/csv", "tsv": "text/tab-separated-values",
        "json": "application/json", "ndjson": "application/x-ndjson", "xml": "application/xml", "pdf": "application/pdf",
        "html": "text/html", "md": "text/markdown", "sql": "application/sql", "parquet": "application/vnd.apache.parquet",
        "zip": "application/zip"}


def save_artefact(db: Session, user: User, source: str, filename: str, data: bytes, rows: int) -> ExportArtefact:
    from app.services import storage

    if not SAFE_FILENAME.match(filename):
        raise ExportError(422, "File name is not valid")
    if not data:
        raise ExportError(422, "The file is empty")
    if len(data) > MAX_ARTEFACT_BYTES:
        raise ExportError(413, "The file is larger than 200 MB")
    get_source(source, user)
    aid = uuid.uuid4()
    path = storage.save_unique(data, "exports", f"{aid}.bin")
    art = ExportArtefact(id=aid, user_id=user.id, company_id=user.company_id, source=source, filename=filename, mime_type=MIME[filename.rsplit(".", 1)[1]],
                         size=len(data), rows=max(0, int(rows)), storage_path=path,
                         expires_at=datetime.now(timezone.utc) + ARTEFACT_TTL)
    db.add(art)
    db.flush()
    db.refresh(art)  # read the times back from the database, so every response states them the same way
    return art


def get_artefact(db: Session, user: User, artefact_id: str) -> ExportArtefact:
    try:
        aid = uuid.UUID(artefact_id)
    except ValueError:
        raise ExportError(404, "Export not found") from None
    art = db.get(ExportArtefact, aid)
    if art is None or art.user_id != user.id or art.company_id != user.company_id:
        raise ExportError(404, "Export not found")  # someone else's export is "not found", never "forbidden"
    if art.expires_at <= datetime.now(timezone.utc):
        raise ExportError(410, "This export has expired. Exports are kept for 24 hours; export it again")
    return art


def remove_expired(db: Session, now: datetime | None = None) -> int:
    from app.services import storage

    now = now or datetime.now(timezone.utc)
    old = db.execute(select(ExportArtefact).where(ExportArtefact.expires_at <= now)).scalars().all()
    for a in old:
        storage.delete_file(a.storage_path)
    if old:
        db.execute(delete(ExportArtefact).where(ExportArtefact.id.in_([a.id for a in old])))
    return len(old)
