# featureos:scheduled-reports-module@1.0.10
"""People in a report: staff accounts by full name only, never an e-mail address (contract §0.2).

Candihub switches accounts off; it never deletes them. Every person column that may point at nobody is read with an
outer join, and the cell says what the record has (parts 118-120):

=========================  ==========================================================================
The record has             The cell reads
=========================  ==========================================================================
a live account             the account's current full name
no account (FK emptied)    ``Deleted member`` — Candihub keeps no name on the record
an e-mailed CV, no person  ``HR inbox`` (it came in by e-mail; nobody uploaded it)
=========================  ==========================================================================

A per-person breakdown keys on ``user:<id>``; a record without an account keys on ``former:<kept name>`` and, with
no kept name, on ``former:`` — Candihub keeps no name, so those records share the one ``Deleted member`` row.

Sections that name a person, with the column each reads (reported for part 118): CVs received (candidate_documents.
uploaded_by), Jobs and the By job sheet (job_descriptions.created_by), Shortlists (shortlist_candidates.added_by),
Team activity / By person / Login history (users, audit_logs.user_id), the Summary board's Chase first (the job's
created_by). Nothing in a report links to a person, and nothing mails one (part 122).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import tenancy

DELETED = "Deleted member"
HR_INBOX = "HR inbox"
OWNER_GONE = "The person who set this report up no longer has an account, so it stopped."
COMPANY_OFF = "The company this report belongs to is switched off, so it stopped."
REPORT_ROLES = ("super_admin", "developer")
ROLE_WORD = {"super_admin": "Super admin", "developer": "Developer", "recruiter": "Recruiter", "employee": "Employee"}
STAFF_ROLES = ("developer", "recruiter", "employee")   # a company's team members (the super admin has no company)


def role_word(role: str | None) -> str:
    return ROLE_WORD.get(role or "", (role or "—").replace("_", " ").capitalize())


def name_of(user_id: int | None, names: dict[int, str], kept: str | None = None) -> str:
    """The cell for a person column (part 119): never blank, ``null``, ``Unknown`` or an id."""
    if user_id is not None and names.get(user_id):
        return names[user_id]
    if kept and kept.strip():
        return kept.strip()
    return DELETED


def key_of(user_id: int | None, kept: str | None = None) -> str:
    """The grouping key (part 120): the account where there is one, else the kept name."""
    if user_id is not None:
        return f"user:{user_id}"
    return f"former:{(kept or '').strip()}"


@dataclass(frozen=True)
class Staff:
    id: int
    name: str
    role: str
    company_id: int
    company: str
    is_active: bool
    created_at: datetime
    switched_off_at: datetime | None = None   # from the audit log; None also when the date was not kept


def staff(db: Session, company_ids: list[int] | None, *, user_ids: Iterable[int] | None = None) -> list[Staff]:
    """Team members of the companies (every company for None), A→Z by company then name. ``user_ids`` narrows to
    those accounts. Switched-off accounts are included with the date they were switched off, where the log has it."""
    where = ["u.role = ANY(:roles)", "u.company_id IS NOT NULL"]
    params: dict = {"roles": list(STAFF_ROLES)}
    if company_ids is not None:
        where.append("u.company_id = ANY(:cids)")
        params["cids"] = list(company_ids)
    if user_ids is not None:
        where.append("u.id = ANY(:uids)")
        params["uids"] = list(user_ids)
    with tenancy.scoped(db, tenancy.SYSTEM):
        rows = db.execute(text(
            "SELECT u.id, u.full_name, u.role, u.company_id, c.name, u.is_active, u.created_at "
            "FROM users u JOIN companies c ON c.id = u.company_id "
            f"WHERE {' AND '.join(where)} ORDER BY lower(c.name), c.id, lower(u.full_name), u.id"), params).all()
        off = switched_off_dates(db, [r[0] for r in rows if not r[5]])
    return [Staff(r[0], (r[1] or "").strip() or DELETED, r[2], r[3], r[4], bool(r[5]), r[6], off.get(r[0]))
            for r in rows]


def switched_off_dates(db: Session, user_ids: list[int]) -> dict[int, datetime]:
    """When each account was last switched off: the latest ``user.updated`` audit entry setting ``is_active`` false.
    Only the flag is read from the entry's details; nothing else of them reaches a report."""
    if not user_ids:
        return {}
    with tenancy.scoped(db, tenancy.SYSTEM):
        rows = db.execute(text(
            "SELECT DISTINCT ON (entity_id) entity_id, created_at FROM audit_logs "
            "WHERE entity_type = 'user' AND entity_id = ANY(:ids) AND action = 'user.updated' "
            "AND details ->> 'is_active' = 'false' ORDER BY entity_id, created_at DESC"),
            {"ids": [str(i) for i in user_ids]}).all()
    return {int(r[0]): r[1] for r in rows}


def names(db: Session, user_ids: Iterable[int | None]) -> dict[int, str]:
    ids = sorted({int(i) for i in user_ids if i is not None})
    if not ids:
        return {}
    with tenancy.scoped(db, tenancy.SYSTEM):
        rows = db.execute(text("SELECT id, full_name FROM users WHERE id = ANY(:ids)"), {"ids": ids}).all()
    return {r[0]: (r[1] or "").strip() for r in rows if (r[1] or "").strip()}


def owner_problem(db: Session, owner_id: int | None, company_id: int | None) -> str | None:
    """Why a report's owner can no longer send it (parts 121, 122), or None. The owner must still have an account
    that is switched on and allowed the page: a developer of the report's company for a company report, the super
    admin for a platform report (``company_id`` None). A company report also stops when its company is switched off
    or gone (the one rule; a platform report has no company and is unaffected)."""
    if owner_id is None:
        return OWNER_GONE
    with tenancy.scoped(db, tenancy.SYSTEM):
        row = db.execute(text("SELECT role, company_id, is_active FROM users WHERE id = :i"), {"i": owner_id}).first()
        company_on = None if company_id is None else db.execute(
            text("SELECT is_active FROM companies WHERE id = :c"), {"c": company_id}).scalar()
    if row is None or not row[2] or row[0] not in REPORT_ROLES:
        return OWNER_GONE
    if company_id is None:
        return None if row[0] == "super_admin" else OWNER_GONE
    if not company_on:
        return COMPANY_OFF
    return None if row[0] == "developer" and row[1] == company_id else OWNER_GONE


def left_line(s: Staff, zone: str) -> str | None:
    """``Left on Mon 16 Nov 2026`` for a switched-off person (part 163); ``Switched off (date not kept)``."""
    from app.reports import explain

    if s.is_active:
        return None
    return f"Left on {explain.day(s.switched_off_at, zone)}" if s.switched_off_at else "Switched off (date not kept)"
