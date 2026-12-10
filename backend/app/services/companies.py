"""Companies: the platform's tenants (managed by the super admin).

The super admin runs the platform but never sees a company's records. Everything here that reads company data does
so under the ``SYSTEM`` scope and returns **numbers only**: counts per company, never a row, a name or a file.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import tenancy
from app.matching import config as MC
from app.models import Company, User
from app.services import company_profile, storage

ROLE_KEYS = ("developer", "recruiter", "employee")
PENDING_DOC = ("uploaded", "queued", "extracting_text", "processing_ai", "generating_embeddings")


class CompanyError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def clean_name(name: str) -> str:
    value = " ".join((name or "").split())
    if not 2 <= len(value) <= 120:
        raise CompanyError("A company name is 2 to 120 characters long")
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise CompanyError("The company name contains characters that are not allowed")
    return value


def _slug_base(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:60].strip("-")
    return slug or "company"


def _unique_slug(db: Session, name: str) -> str:
    base = _slug_base(name)
    taken = set(db.execute(select(Company.slug).where(
        (Company.slug == base) | Company.slug.like(f"{base}-%"))).scalars())
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def name_taken(db: Session, name: str, except_id: int | None = None) -> bool:
    q = select(Company.id).where(func.lower(Company.name) == name.lower())
    if except_id is not None:
        q = q.where(Company.id != except_id)
    return db.execute(q).first() is not None


def create(db: Session, name: str, user_id: int | None, region: str = company_profile.DEFAULT_REGION,
           profile: dict | None = None, logo: str | None = None) -> Company:
    """A new company with its region, optional profile and logo. Nothing is written if any value is refused."""
    value = clean_name(name)
    try:
        code, currency = company_profile.region(region)
        fields = company_profile.clean_profile(profile or {})
        c = Company(name=value, slug="", is_active=True, created_by=user_id, region=code, currency=currency, **fields)
        if logo is not None:
            company_profile.set_logo(c, logo)
    except company_profile.ProfileError as exc:
        raise CompanyError(str(exc)) from None
    if name_taken(db, value):
        raise CompanyError("A company with this name already exists", 409)
    c.slug = _unique_slug(db, value)
    db.add(c)
    db.flush()
    return c


def rename(db: Session, c: Company, name: str) -> None:
    value = clean_name(name)
    if name_taken(db, value, c.id):
        raise CompanyError("A company with this name already exists", 409)
    c.name = value


# ---------------------------------------------------------------- counts (numbers only)
def _empty() -> dict:
    return {
        "documents": {"received": 0, "evaluated": 0, "evaluated_upload": 0, "evaluated_email": 0, "duplicates": 0,
                      "failed": 0, "pending": 0, "not_cv": 0, "evaluated_last_30_days": 0},
        "candidates": {"active": 0, "archived": 0},
        "jobs": {"open": 0, "total": 0, "archived": 0},
        "scores": {"computed": 0, "strong": 0},
        "users": {r: {"active": 0, "inactive": 0} for r in ROLE_KEYS},
        "mailboxes": {"total": 0, "connected": 0, "emails_checked": 0, "last_success_at": None},
    }


def counts(db: Session, company_ids: list[int] | None = None) -> dict[int, dict]:
    """Per-company totals for the platform overview. Runs across companies (SYSTEM scope) but every query is an
    aggregate grouped by company: no record ever leaves this function."""
    ids = company_ids if company_ids is not None else list(db.execute(select(Company.id)).scalars())
    out = {cid: _empty() for cid in ids}
    if not ids:
        return out
    p = {"ids": ids}
    since = datetime.now(timezone.utc) - timedelta(days=30)
    strong_min = next(t for t, k, _ in MC.BANDS if k == "strong")
    with tenancy.scoped(db, tenancy.SYSTEM):
        for cid, status, source, n, recent in db.execute(text(
                "SELECT company_id, status, source, COUNT(*), COUNT(*) FILTER (WHERE created_at >= :since) "
                "FROM candidate_documents WHERE company_id = ANY(:ids) GROUP BY 1, 2, 3"), p | {"since": since}):
            d = out[cid]["documents"]
            if status != "not_cv":
                d["received"] += n
            if status == "completed":
                d["evaluated"] += n
                d["evaluated_email" if source == "email" else "evaluated_upload"] += n
                d["evaluated_last_30_days"] += recent
            elif status == "duplicate":
                d["duplicates"] += n
            elif status == "failed":
                d["failed"] += n
            elif status == "not_cv":
                d["not_cv"] += n
            elif status in PENDING_DOC:
                d["pending"] += n
        for cid, status, n in db.execute(text(
                "SELECT company_id, status, COUNT(*) FROM candidates WHERE company_id = ANY(:ids) GROUP BY 1, 2"), p):
            if status in ("active", "archived"):
                out[cid]["candidates"][status] += n
        for cid, status, n in db.execute(text(
                "SELECT company_id, status, COUNT(*) FROM job_descriptions WHERE company_id = ANY(:ids) GROUP BY 1, 2"), p):
            j = out[cid]["jobs"]
            if status == "ready":
                j["open"] += n
            if status == "archived":
                j["archived"] += n
            else:
                j["total"] += n
        for cid, computed, strong in db.execute(text("""
                SELECT s.company_id, COUNT(*), COUNT(*) FILTER (WHERE s.final_score >= :strong)
                FROM candidate_job_scores s
                JOIN job_descriptions j ON j.id = s.job_id AND j.status = 'ready' AND j.score_spec_hash = s.spec_hash
                JOIN candidates c ON c.id = s.candidate_id AND c.status = 'active'
                WHERE s.company_id = ANY(:ids) GROUP BY 1"""), p | {"strong": strong_min}):
            out[cid]["scores"] = {"computed": computed, "strong": strong}
        for cid, total, connected, last in db.execute(text("""
                SELECT company_id, COUNT(*),
                       COUNT(*) FILTER (WHERE refresh_token_enc IS NOT NULL AND status <> 'reauth_required'
                                        AND status <> 'pending'),
                       MAX(last_success_at)
                FROM mail_connections WHERE company_id = ANY(:ids) GROUP BY 1"""), p):
            m = out[cid]["mailboxes"]
            m.update(total=total, connected=connected, last_success_at=last)
        for cid, n in db.execute(text(
                "SELECT company_id, COUNT(*) FROM mail_messages WHERE company_id = ANY(:ids) GROUP BY 1"), p):
            out[cid]["mailboxes"]["emails_checked"] = n
    for cid, role, active, n in db.execute(
            select(User.company_id, User.role, User.is_active, func.count())
            .where(User.company_id.in_(ids)).group_by(User.company_id, User.role, User.is_active)):
        if role in ROLE_KEYS:
            out[cid]["users"][role]["active" if active else "inactive"] += n
    return out


def company_out(c: Company, totals: dict | None = None) -> dict:
    return {"id": c.id, "name": c.name, "slug": c.slug, "is_active": c.is_active, "created_at": c.created_at,
            "updated_at": c.updated_at, **company_profile.profile_out(c), "counts": totals or _empty()}


# ---------------------------------------------------------------- delete
def delete(db: Session, c: Company) -> dict:
    """Erase a company and everything it holds: records (database cascade), accounts and stored files.

    Returns the totals that were removed (for the audit log). The caller commits; files are removed after that."""
    cid = c.id
    totals = counts(db, [cid])[cid]
    with tenancy.scoped(db, tenancy.SYSTEM):
        paths = set(db.execute(text(
            "SELECT storage_path FROM candidate_documents WHERE company_id = :c AND storage_path IS NOT NULL "
            "UNION SELECT storage_path FROM job_descriptions WHERE company_id = :c AND storage_path IS NOT NULL"),
            {"c": cid}).scalars())
        paths |= set(db.execute(text(
            "SELECT storage_path FROM export_artefacts WHERE company_id = :c"), {"c": cid}).scalars())
        db.delete(c)
        db.flush()
        # A file shared with another company (only possible for files stored before companies existed) stays.
        still_used = set(db.execute(text(
            "SELECT storage_path FROM candidate_documents WHERE storage_path = ANY(:p) "
            "UNION SELECT storage_path FROM job_descriptions WHERE storage_path = ANY(:p)"),
            {"p": list(paths)}).scalars()) if paths else set()
    return {"counts": totals, "files": sorted(paths - still_used)}


def remove_files(paths: list[str]) -> None:
    for p in paths:
        storage.delete_file(p)
