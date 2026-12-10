# featureos:sign-in-code@1.0.0 featureos:mail-summary@1.0.0
import logging
import unicodedata
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app import tenancy
from app.config import get_settings
from app.models import Company, User
from app.security import (
    ALL_ROLES,
    DB,
    SUPER_ADMIN,
    CurrentSession,
    CurrentUser,
    Manager,
    Session_,
    company_switched_off,
    managed_company,
    clear_session_cookie,
    client_ip,
    create_token,
    hash_password,
    set_session_cookie,
    read_session,
    validate_password_strength,
    verify_password,
    viewer,
    viewing_company,
)
from app.services import company_profile, login_code, rate_limit
from app.services.audit import PLATFORM, audit

router = APIRouter(tags=["auth"])
log = logging.getLogger("ats")

# Checked when the email is unknown or the account is switched off, so a failed sign-in takes as long as one with a
# real account and the response time does not reveal which emails exist. It matches no password.
_TIMING_HASH = "$2b$12$Imo.pknsJFgMM1BG1c90uOKQEN6sIDh4q9hv/TjJrbvuh83hS4tui"


ENV_MANAGED = "The super admin's sign-in is set in the server's environment (.env): change SUPER_ADMIN_{} there and restart"


def env_managed(u: User) -> bool:
    """The super admin's email and password come from SUPER_ADMIN_* in the environment."""
    return u.role == "super_admin" and get_settings().super_admin_from_env


def user_out(u: User, company: Company | None = None) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active,
            "created_at": u.created_at, "last_login_at": u.last_login_at, "managed_by_env": env_managed(u),
            "company_id": u.company_id,
            "company": {"id": company.id, "name": company.name, "logo_url": company_profile.logo_url(company)}
            if company is not None else None}


def _company_of(db, u: User) -> Company | None:
    return db.get(Company, u.company_id) if u.company_id is not None else None


def _account_company(u: User) -> int | object:
    """Account events go to the account's company log, or to the platform log for the super admin."""
    return u.company_id if u.company_id is not None else PLATFORM


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: DB):
    email = body.email.strip().lower()
    ip = client_ip(request)
    # Every attempt counts before the password is checked, so attempts sent at the same moment cannot get past the
    # limit together. The same limits apply to unknown emails, so they reveal nothing either.
    try:
        held = rate_limit.take([
            ("login_account_ip", rate_limit.login_key(email, ip), 1),
            ("login_account", email, 1),
            ("login_ip", ip or "unknown", 1),
        ])
    except rate_limit.RateLimited as exc:
        log.warning("Sign-in blocked (%s) for %s from %s", exc.policy.name, email[:200], ip)
        raise rate_limit.http_error(exc) from None
    user = db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
    if user is None or not user.is_active:
        verify_password(body.password, _TIMING_HASH)
        ok = False
    else:
        ok = verify_password(body.password, user.password_hash)
    if not ok:
        audit(db, user.id if user else None, "auth.login_failed", "user", user.id if user else None,
              {"email": email[:200]}, ip, company_id=_account_company(user) if user else PLATFORM)
        db.commit()
        raise HTTPException(401, "Invalid email or password")
    # Right password: this attempt does not count, and neither do the user's own earlier typos from this address.
    rate_limit.release(held)
    rate_limit.clear("login_account_ip", rate_limit.login_key(email, ip))
    return start_session(db, user, response, ip, "password")


def start_session(db, user: User, response: Response, ip: str | None, method: str) -> dict:
    """The one way a sign-in becomes a session (password and email code alike): stamp, audit, cookie."""
    if company_switched_off(db, user):
        raise HTTPException(403, "Your company's access to Candihub is switched off. Contact your administrator.")
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, user.id, "auth.login", "user", user.id, None if method == "password" else {"method": method}, ip,
          company_id=_account_company(user))
    db.commit()
    set_session_cookie(response, create_token(user))
    return user_out(user, _company_of(db, user))


# ---------------------------------------------------------------- sign in with an email code ("Try another way")
class LoginCodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=320)


class LoginCodeVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=320)
    code: str = Field(max_length=20)
    # Accepted for the spec's request shape. Candihub sessions always last as long as a password sign-in's.
    rememberMe: bool = False  # noqa: N815


def _code_error(exc: login_code.LoginCodeError) -> JSONResponse:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
    return JSONResponse({"detail": exc.message, "code": exc.code}, status_code=exc.status, headers=headers)


@router.get("/auth/login/code")
def login_code_available():
    """Whether the sign-in page offers "Email me a sign-in code"."""
    return {"available": login_code.available()}


@router.post("/auth/login/code", status_code=202)
def request_login_code(body: LoginCodeIn, request: Request, db: DB):
    """Email a 6-digit code to an active account. The same answer for every address, real or not."""
    try:
        return login_code.request_code(db, body.email, client_ip(request))
    except login_code.LoginCodeError as exc:
        return _code_error(exc)


@router.post("/auth/login/code/verify")
def verify_login_code(body: LoginCodeVerifyIn, request: Request, response: Response, db: DB):
    """Check the code; when it is right, sign in exactly as the password sign-in does."""
    ip = client_ip(request)
    try:
        user, code_id = login_code.verify(db, body.email, body.code, ip)
    except login_code.LoginCodeError as exc:
        if exc.code in ("INVALID_LOGIN_CODE", "LOGIN_CODE_ATTEMPTS_EXHAUSTED"):
            audit(db, None, "auth.login_code_failed", "user", None, {"email": login_code.normalise(body.email)[:200]}, ip)
            db.commit()
        return _code_error(exc)
    out = start_session(db, user, response, ip, "email_code")
    login_code.send_receipt(user.email, ip, user_id=user.id, code_id=code_id)  # after the sign-in is committed
    return out


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: DB):
    # Signing out ends a company view too: put that on record. Signing out itself never fails.
    try:
        session = read_session(request, db)
        if session.viewing is not None:
            tenancy.bind(db, tenancy.PLATFORM)
            end_view(db, session, client_ip(request), "sign_out")
            db.commit()
    except HTTPException:
        pass
    except Exception:  # noqa: BLE001 - the record is best effort, the sign-out is not
        db.rollback()
        log.exception("Could not record the end of a company view at sign-out")
    clear_session_cookie(response)
    return {"ok": True}


def view_out(c: Company) -> dict:
    return {"id": c.id, "name": c.name, "logo_url": company_profile.logo_url(c), "is_active": c.is_active}


def session_out(user: User, company: Company | None, viewing: Company | None = None, since: datetime | None = None) -> dict:
    """The signed-in account as the app should treat it. While the super admin views a company, that is the
    company's read-only member (an employee of it), with ``viewing`` saying so and ``real_role`` who it really is."""
    if viewing is None:
        return {**user_out(user, company), "viewing": None, "real_role": user.role}
    return {**user_out(viewer(user, viewing), viewing), "real_role": SUPER_ADMIN,
            "viewing": {"company": view_out(viewing), "since": since}}


@router.get("/auth/me")
def me(request: Request, user: CurrentUser, db: DB):
    if (c := viewing_company(user)) is not None:
        return session_out(user, c, c, getattr(request.state, "view_since", None))
    return session_out(user, _company_of(db, user))


def end_view(db, session: Session_, ip: str | None, reason: str) -> None:
    """Record the end of a company view in the platform's log and in the company's (the caller commits)."""
    c = session.viewing
    if c is None:
        return
    since = session.view_since
    details = {"company": c.name, "reason": reason}
    if since is not None:
        details["seconds"] = max(0, int((datetime.now(timezone.utc) - since).total_seconds()))
    audit(db, session.user.id, "company.view_ended", "company", c.id, details, ip, company_id=PLATFORM)
    audit(db, session.user.id, "company.view_ended", "company", c.id, details, ip, company_id=c.id)


@router.post("/auth/view/exit")
def exit_view(session: CurrentSession, request: Request, response: Response, db: DB):
    """Leave the read-only company view: back to the platform, the session's end unchanged."""
    user = session.user
    if session.viewing is not None:
        end_view(db, session, client_ip(request), "exit")
        db.commit()
        set_session_cookie(response, create_token(user, expires=session.expires), session.expires)
    return session_out(user, _company_of(db, user))


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


@router.post("/auth/change-password")
def change_password(body: PasswordChangeIn, user: CurrentUser, db: DB):
    if env_managed(user):
        raise HTTPException(400, ENV_MANAGED.format("PASSWORD"))
    # A stolen session must not become a way to guess the password: wrong current passwords are limited too.
    try:
        held = rate_limit.take([("password_change", str(user.id), 1)])
    except rate_limit.RateLimited as exc:
        raise rate_limit.http_error(exc) from None
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    rate_limit.release(held)
    validate_password_strength(body.new_password)
    user.password_hash = hash_password(body.new_password)
    audit(db, user.id, "auth.password_changed", "user", user.id, company_id=_account_company(user))
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- user management
# The super admin manages the accounts of every company; a developer manages those of their own company. Accounts
# belong to one company for good, and there is only ever one super admin.
COMPANY_ROLES = "^(developer|recruiter|employee)$"


class UserCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    role: str = Field(pattern=COMPANY_ROLES)
    password: str = Field(max_length=200)
    company_id: int | None = Field(default=None, ge=1)  # the super admin names it; a developer's is their own


class UserUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    full_name: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, pattern=COMPANY_ROLES)
    is_active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


def _visible_users(db, actor: User, company_id: int | None):
    """The accounts ``actor`` may manage: a developer's own company; for the super admin every account, or one
    company's when ``company_id`` is given."""
    stmt = select(User)
    if actor.role == SUPER_ADMIN:
        if company_id is not None:
            managed_company(db, actor, company_id)  # 404 for a company that does not exist
            stmt = stmt.where(User.company_id == company_id)
    else:
        c = managed_company(db, actor, company_id)
        stmt = stmt.where(User.company_id == c.id)
    return stmt


def _managed_user(db, actor: User, user_id: int) -> User:
    u = db.get(User, user_id)
    # A developer never learns that an account of another company exists.
    if u is None or (actor.role != SUPER_ADMIN and (u.company_id is None or u.company_id != actor.company_id)):
        raise HTTPException(404, "User not found")
    return u


@router.get("/users")
def list_users(
    actor: Manager, db: DB, q: str | None = Query(None, max_length=200),
    role: str | None = Query(None, max_length=100), active: bool | None = None,
    company_id: int | None = Query(None, ge=1),
    limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0),
):
    stmt = _visible_users(db, actor, company_id)
    if text := search_text(q):
        stmt = stmt.where(or_(User.full_name.ilike(like(text), escape=LIKE_ESCAPE),
                              User.email.ilike(like(text), escape=LIKE_ESCAPE)))
    if roles := csv_values(role, ALL_ROLES, "role"):
        stmt = stmt.where(User.role.in_(roles))
    if active is not None:
        stmt = stmt.where(User.is_active.is_(active))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    # The super admin first, then everyone else in the order they were added.
    rows = db.execute(stmt.order_by((User.role != SUPER_ADMIN), User.id).limit(limit).offset(offset)).scalars().all()
    companies = {c.id: c for c in db.execute(select(Company).where(
        Company.id.in_({u.company_id for u in rows if u.company_id is not None}))).scalars()}
    return {"items": [user_out(u, companies.get(u.company_id)) for u in rows], "total": total}


def new_account(db, actor: User, company_id: int, email: str, full_name: str, role: str, password: str) -> User:
    """Add an account to a company (checked like every other account) and audit it in that company's log.
    The caller commits."""
    email = email.strip().lower()
    full_name = " ".join(full_name.split())
    if not full_name:
        raise HTTPException(400, "Enter the person's name")
    if any(unicodedata.category(ch).startswith("C") for ch in full_name):
        raise HTTPException(400, "The name contains characters that are not allowed")
    if "@" not in email or email.startswith("@") or email.endswith("@") or any(ch.isspace() for ch in email):
        raise HTTPException(400, "Enter a valid email address")
    if db.execute(select(User.id).where(func.lower(User.email) == email)).first():
        raise HTTPException(409, "A user with this email already exists")
    validate_password_strength(password)
    u = User(email=email, full_name=full_name, role=role, company_id=company_id, password_hash=hash_password(password))
    db.add(u)
    db.flush()
    audit(db, actor.id, "user.created", "user", u.id, {"role": u.role, "email": u.email}, company_id=company_id)
    return u


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, actor: Manager, db: DB):
    company = managed_company(db, actor, body.company_id)
    u = new_account(db, actor, company.id, body.email, body.full_name, body.role, body.password)
    db.commit()
    return user_out(u, company)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, actor: Manager, db: DB):
    u = _managed_user(db, actor, user_id)
    if u.role == SUPER_ADMIN and (body.role is not None or body.is_active is False):
        raise HTTPException(400, "The super admin's role can't be changed and the account can't be deactivated")
    if u.id == actor.id and (body.role is not None and body.role != u.role or body.is_active is False):
        raise HTTPException(400, "You can't change your own role or deactivate your own account")
    if u.role != SUPER_ADMIN and u.company_id is None and body.is_active:
        raise HTTPException(400, "This account belongs to no company and can't be switched back on")
    if env_managed(u) and body.password is not None:
        raise HTTPException(400, ENV_MANAGED.format("PASSWORD"))
    if env_managed(u) and body.full_name is not None and (get_settings().super_admin_name or "").strip():
        raise HTTPException(400, ENV_MANAGED.format("NAME"))
    if body.full_name is not None and not body.full_name.strip():
        raise HTTPException(400, "Enter the person's name")
    changes = body.model_dump(exclude_none=True)
    if "password" in changes:
        validate_password_strength(changes["password"])
        u.password_hash = hash_password(changes.pop("password"))
        changes["password"] = "reset"
    if "full_name" in changes:
        changes["full_name"] = changes["full_name"].strip()
    for k in ("full_name", "role", "is_active"):
        if k in changes:
            setattr(u, k, changes[k])
    audit(db, actor.id, "user.updated", "user", u.id, changes, company_id=_account_company(u))
    db.commit()
    return user_out(u, _company_of(db, u))
