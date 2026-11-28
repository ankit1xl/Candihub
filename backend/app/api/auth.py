from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app.config import get_settings
from app.models import User
from app.security import (
    DB,
    ROLES,
    CurrentUser,
    SuperAdmin,
    clear_session_cookie,
    client_ip,
    create_token,
    hash_password,
    set_session_cookie,
    validate_password_strength,
    verify_password,
)
from app.services.audit import audit

router = APIRouter(tags=["auth"])


ENV_MANAGED = "The super admin's sign-in is set in the server's environment (.env): change SUPER_ADMIN_{} there and restart"


def env_managed(u: User) -> bool:
    """The super admin's email and password come from SUPER_ADMIN_* in the environment."""
    return u.role == "super_admin" and get_settings().super_admin_from_env


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active,
            "created_at": u.created_at, "last_login_at": u.last_login_at, "managed_by_env": env_managed(u)}


class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: DB):
    user = db.execute(select(User).where(func.lower(User.email) == body.email.strip().lower())).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        audit(db, user.id if user else None, "auth.login_failed", "user", user.id if user else None,
              {"email": body.email.strip().lower()[:200]}, client_ip(request))
        db.commit()
        raise HTTPException(401, "Invalid email or password")
    user.last_login_at = datetime.now(timezone.utc)
    audit(db, user.id, "auth.login", "user", user.id, ip=client_ip(request))
    db.commit()
    set_session_cookie(response, create_token(user))
    return user_out(user)


@router.post("/auth/logout")
def logout(response: Response):
    clear_session_cookie(response)
    return {"ok": True}


@router.get("/auth/me")
def me(user: CurrentUser):
    return user_out(user)


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(max_length=200)


@router.post("/auth/change-password")
def change_password(body: PasswordChangeIn, user: CurrentUser, db: DB):
    if env_managed(user):
        raise HTTPException(400, ENV_MANAGED.format("PASSWORD"))
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    validate_password_strength(body.new_password)
    user.password_hash = hash_password(body.new_password)
    audit(db, user.id, "auth.password_changed", "user", user.id)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- user management (super admin)
# Accounts the super admin creates are recruiters or (read-only) users; there is only ever one super admin.
class UserCreateIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    full_name: str = Field(min_length=1, max_length=200)
    role: str = Field(pattern="^(recruiter|viewer)$")
    password: str = Field(max_length=200)


class UserUpdateIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, pattern="^(recruiter|viewer)$")
    is_active: bool | None = None
    password: str | None = Field(default=None, max_length=200)


@router.get("/users")
def list_users(
    _: SuperAdmin, db: DB, q: str | None = Query(None, max_length=200),
    role: str | None = Query(None, max_length=100), active: bool | None = None,
    limit: int = Query(25, ge=1, le=200), offset: int = Query(0, ge=0),
):
    stmt = select(User)
    if text := search_text(q):
        stmt = stmt.where(or_(User.full_name.ilike(like(text), escape=LIKE_ESCAPE),
                              User.email.ilike(like(text), escape=LIKE_ESCAPE)))
    if roles := csv_values(role, ROLES, "role"):
        stmt = stmt.where(User.role.in_(roles))
    if active is not None:
        stmt = stmt.where(User.is_active.is_(active))
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    # The super admin first, then everyone else in the order they were added.
    rows = db.execute(stmt.order_by((User.role != "super_admin"), User.id).limit(limit).offset(offset)).scalars()
    return {"items": [user_out(u) for u in rows], "total": total}


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, admin: SuperAdmin, db: DB):
    email = body.email.strip().lower()
    if not body.full_name.strip():
        raise HTTPException(400, "Enter the person's name")
    if "@" not in email:
        raise HTTPException(400, "Enter a valid email address")
    if db.execute(select(User.id).where(func.lower(User.email) == email)).first():
        raise HTTPException(409, "A user with this email already exists")
    validate_password_strength(body.password)
    u = User(email=email, full_name=body.full_name.strip(), role=body.role, password_hash=hash_password(body.password))
    db.add(u)
    db.flush()
    audit(db, admin.id, "user.created", "user", u.id, {"role": u.role})
    db.commit()
    return user_out(u)


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UserUpdateIn, admin: SuperAdmin, db: DB):
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, "User not found")
    if u.role == "super_admin" and (body.role is not None or body.is_active is False):
        raise HTTPException(400, "The super admin's role can't be changed and the account can't be deactivated")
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
    audit(db, admin.id, "user.updated", "user", u.id, changes)
    db.commit()
    return user_out(u)
