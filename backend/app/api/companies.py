"""Companies (super admin): create, rename, switch off and on, delete, and their totals.

The super admin sees how much each company holds, never what: every number comes from
:func:`app.services.companies.counts`, which returns aggregates only.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.auth import _company_of, end_view, new_account, session_out
from app.models import Company
from app.security import DB, SUPER_ADMIN, CurrentSession, CurrentUser, SuperAdmin, client_ip, create_token, set_session_cookie
from app.services import company_profile, companies
from app.services.audit import PLATFORM, audit

router = APIRouter(tags=["companies"])
log = logging.getLogger("ats")
# Room above the 2 MB limit, so an oversized logo gets a plain "larger than 2 MB" from the profile check.
LOGO = 2 * company_profile.LOGO_MAX_DATA_URL


class OwnerIn(BaseModel):
    """The company's first account: a developer, who runs the company from the inside."""
    model_config = ConfigDict(extra="forbid")
    full_name: str = Field(max_length=200)
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region: str | None = Field(default=None, max_length=8)
    legal_name: str | None = Field(default=None, max_length=400)
    website: str | None = Field(default=None, max_length=400)
    support_email: str | None = Field(default=None, max_length=400)
    support_phone: str | None = Field(default=None, max_length=100)
    office_address: str | None = Field(default=None, max_length=600)
    vat_number: str | None = Field(default=None, max_length=100)
    brand_color: str | None = Field(default=None, max_length=20)
    tagline: str | None = Field(default=None, max_length=400)
    logo: str | None = Field(default=None, max_length=LOGO)  # a data: URL; null removes the logo (when editing)


class CompanyIn(ProfileIn):
    name: str = Field(max_length=200)
    owner: OwnerIn


class CompanyUpdateIn(ProfileIn):
    name: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class CompanyDeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_name: str = Field(max_length=200)


def _get(db, company_id: int) -> Company:
    c = db.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    return c


def _fail(exc: companies.CompanyError) -> HTTPException:
    return HTTPException(exc.status, str(exc))


@router.get("/companies")
def list_companies(_: SuperAdmin, db: DB):
    rows = db.execute(select(Company).order_by(Company.name, Company.id)).scalars().all()
    totals = companies.counts(db, [c.id for c in rows])
    return {"items": [companies.company_out(c, totals[c.id]) for c in rows], "total": len(rows)}


@router.get("/companies/regions")
def list_regions(_: SuperAdmin):
    return {"items": company_profile.regions_out(), "default": company_profile.DEFAULT_REGION}


@router.post("/companies", status_code=201)
def create_company(body: CompanyIn, admin: SuperAdmin, db: DB, request: Request):
    """A new company and its first developer, together: if either is refused, neither is saved."""
    profile = body.model_dump(include=set(company_profile.PROFILE_FIELDS))
    try:
        c = companies.create(db, body.name, admin.id, region=body.region or company_profile.DEFAULT_REGION,
                             profile=profile, logo=body.logo)
    except companies.CompanyError as exc:
        raise _fail(exc) from None
    owner = new_account(db, admin, c.id, body.owner.email, body.owner.full_name, "developer", body.owner.password)
    audit(db, admin.id, "company.created", "company", c.id,
          {"name": c.name, "region": c.region, "owner": owner.email,
           "profile": sorted(k for k, v in profile.items() if v is not None) + (["logo"] if c.logo_type else [])},
          client_ip(request), company_id=PLATFORM)
    db.commit()
    log.info("Company %s (%s) created by %s", c.id, c.name, admin.email)
    return companies.company_out(c, companies.counts(db, [c.id])[c.id])


@router.get("/companies/{company_id}")
def get_company(company_id: int, _: SuperAdmin, db: DB):
    c = _get(db, company_id)
    return companies.company_out(c, companies.counts(db, [c.id])[c.id])


@router.patch("/companies/{company_id}")
def update_company(company_id: int, body: CompanyUpdateIn, admin: SuperAdmin, db: DB, request: Request):
    c = _get(db, company_id)
    sent = body.model_fields_set
    changes: dict[str, object] = {}
    try:
        if body.name is not None and companies.clean_name(body.name) != c.name:
            changes["name"] = {"from": c.name, "to": companies.clean_name(body.name)}
            companies.rename(db, c, body.name)
        if "region" in sent:
            code, currency = company_profile.region(body.region)
            if code != c.region:
                changes["region"] = {"from": c.region, "to": code}
                c.region, c.currency = code, currency
        fields = company_profile.clean_profile(body.model_dump(include=sent & set(company_profile.PROFILE_FIELDS)))
        for name, value in fields.items():
            if value != getattr(c, name):
                changes[name] = {"from": getattr(c, name), "to": value}
                setattr(c, name, value)
        if "logo" in sent:
            had = c.logo_type is not None
            company_profile.set_logo(c, body.logo)
            if body.logo is not None:
                changes["logo"] = "replaced" if had else "added"
            elif had:
                changes["logo"] = "removed"
    except companies.CompanyError as exc:
        raise _fail(exc) from None
    except company_profile.ProfileError as exc:
        raise HTTPException(400, str(exc)) from None
    if body.is_active is not None and body.is_active != c.is_active:
        c.is_active = body.is_active
        changes["is_active"] = body.is_active
    if changes:
        action = ("company.deactivated" if changes.get("is_active") is False
                  else "company.activated" if changes.get("is_active") is True else "company.updated")
        audit(db, admin.id, action, "company", c.id, {"name": c.name, **changes}, client_ip(request),
              company_id=PLATFORM)
        db.commit()
    else:
        db.rollback()
    return companies.company_out(c, companies.counts(db, [c.id])[c.id])


# An SVG opened on its own must not run anything: no scripts, no outside requests, a sandboxed document.
LOGO_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


@router.post("/companies/{company_id}/view")
def start_view(company_id: int, session: CurrentSession, request: Request, response: Response, db: DB):
    """The super admin opens a company read-only: its records, as its employees see them, and nothing can change.
    Recorded in the platform's log and in the company's own. Viewing another company first leaves the current one."""
    if session.user.role != SUPER_ADMIN:
        raise HTTPException(403, "You do not have permission to perform this action")
    c = db.get(Company, company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    ip = client_ip(request)
    if session.viewing is not None and session.viewing.id != c.id:
        end_view(db, session, ip, "switched")
    if session.viewing is None or session.viewing.id != c.id:
        details = {"company": c.name}
        audit(db, session.user.id, "company.view_started", "company", c.id, details, ip, company_id=PLATFORM)
        audit(db, session.user.id, "company.view_started", "company", c.id, details, ip, company_id=c.id)
        since = datetime.now(timezone.utc)
    else:
        since = session.view_since or datetime.now(timezone.utc)
    db.commit()
    set_session_cookie(response, create_token(session.user, view=c.id, view_since=since, expires=session.expires),
                       session.expires)
    return session_out(session.user, _company_of(db, session.user), c, since.replace(microsecond=0))


@router.get("/companies/{company_id}/logo")
def company_logo(company_id: int, user: CurrentUser, db: DB):
    """The logo, for the super admin and for the company's own people. Anyone else is told it does not exist."""
    if user.role != SUPER_ADMIN and user.company_id != company_id:
        raise HTTPException(404, "No logo")
    row = db.execute(select(Company.logo, Company.logo_type).where(Company.id == company_id)).first()
    if row is None or row.logo is None or row.logo_type not in company_profile.LOGO_TYPES:
        raise HTTPException(404, "No logo")
    ext = company_profile.LOGO_TYPES[row.logo_type]
    return Response(content=bytes(row.logo), media_type=row.logo_type, headers={
        # The address changes with every new logo, so the browser may keep this one for a day.
        "Cache-Control": "private, max-age=86400",
        "Content-Security-Policy": LOGO_CSP,
        "Content-Disposition": f'inline; filename="logo.{ext}"',
        "Cross-Origin-Resource-Policy": "same-origin",
    })


@router.delete("/companies/{company_id}")
def delete_company(company_id: int, body: CompanyDeleteIn, admin: SuperAdmin, db: DB, request: Request):
    """Permanently erase a company: its candidates, CVs, jobs, scores, inboxes, settings, audit trail and accounts."""
    c = _get(db, company_id)
    if " ".join(body.confirm_name.split()).lower() != c.name.lower():
        raise HTTPException(400, "Type the company's name exactly to confirm")
    name = c.name
    result = companies.delete(db, c)
    audit(db, admin.id, "company.deleted", "company", company_id,
          {"name": name, "removed": result["counts"], "files_removed": len(result["files"])}, client_ip(request),
          company_id=PLATFORM)
    db.commit()
    companies.remove_files(result["files"])
    log.info("Company %s (%s) deleted by %s", company_id, name, admin.email)
    return {"ok": True, "removed": result["counts"]}
