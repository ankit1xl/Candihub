"""Authentication (bcrypt + JWT in an httpOnly cookie) and role-based access control."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated

import bcrypt
import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app import tenancy
from app.models import Company, User

COOKIE_NAME = "ats_session"
SUPER_ADMIN = "super_admin"
# Roles inside a company, in ascending privilege. The super admin stands outside them: it runs the platform and sees
# no company's records, so it passes none of these checks.
ROLES = ("employee", "recruiter", "developer")
ALL_ROLES = (*ROLES, SUPER_ADMIN)
ROLE_LABELS = {"employee": "Employee", "recruiter": "Recruiter", "developer": "Developer", SUPER_ADMIN: "Super admin"}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("ascii"))
    except ValueError:
        return False


def validate_password_strength(password: str) -> None:
    if len(password) < 10:
        raise HTTPException(400, "Password must be at least 10 characters long")
    if password.isalpha() or password.isdigit():
        raise HTTPException(400, "Password must mix letters with numbers or symbols")


def create_token(user: User, *, view: int | None = None, view_since: datetime | None = None,
                 expires: datetime | None = None) -> str:
    """A session for ``user``. ``view``: the company the super admin is viewing read-only, since ``view_since``.
    ``expires``: keep an existing session's end (starting or ending a view never extends a session)."""
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user.id), "role": user.role, "cid": user.company_id, "iat": now,
               "exp": expires or now + timedelta(minutes=s.jwt_expiry_minutes)}
    if view is not None:
        if user.role != SUPER_ADMIN:
            raise ValueError("Only the super admin can view a company")
        payload["view"] = int(view)
        payload["view_since"] = int((view_since or now).timestamp())
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def set_session_cookie(response, token: str, expires: datetime | None = None) -> None:
    s = get_settings()
    max_age = s.jwt_expiry_minutes * 60
    if expires is not None:
        max_age = max(1, int((expires - datetime.now(timezone.utc)).total_seconds()))
    response.set_cookie(
        COOKIE_NAME, token, httponly=True, secure=s.cookie_secure, samesite="lax", max_age=max_age, path="/",
    )


def clear_session_cookie(response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/")


def _company(db: Session, company_id: int | None) -> Company | None:
    return db.get(Company, company_id) if company_id is not None else None


def company_switched_off(db: Session, user: User) -> bool:
    """A member of a deactivated (or deleted) company may not use the app."""
    if user.role == SUPER_ADMIN:
        return False
    c = _company(db, user.company_id)
    return c is None or not c.is_active


class Session_:
    """A checked session: the account, and the company it is viewing read-only (the super admin only)."""

    def __init__(self, user: User, payload: dict, viewing: Company | None):
        self.user = user
        self.payload = payload
        self.viewing = viewing

    @property
    def expires(self) -> datetime:
        return datetime.fromtimestamp(int(self.payload["exp"]), timezone.utc)

    @property
    def view_since(self) -> datetime | None:
        v = self.payload.get("view_since")
        return datetime.fromtimestamp(int(v), timezone.utc) if isinstance(v, int) else None


def read_session(request: Request, db: Session) -> Session_:
    """The session behind the request, checked, before any company context is bound."""
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        payload = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, TypeError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired. Please sign in again.") from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")
    # A session is issued for one role in one company: when either changes, it ends.
    if payload.get("role") != user.role or payload.get("cid") != user.company_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your account was changed. Please sign in again.")
    if company_switched_off(db, user):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your company's access to Candihub is switched off")
    viewing = None
    view = payload.get("view")
    # Only the super admin's sessions can carry a view; a company that is gone ends it (back to the platform).
    if user.role == SUPER_ADMIN and isinstance(view, int) and not isinstance(view, bool) and view > 0:
        viewing = db.get(Company, view)
    return Session_(user, payload, viewing)


# Requests that may change something while the super admin views a company: none, except leaving.
VIEW_ALLOWED_WRITES = frozenset({"/api/auth/logout", "/api/auth/view/exit"})
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
VIEW_READ_ONLY = "This is a read-only view of {}: nothing can be changed. Exit the company view to make changes"


def viewer(user: User, company: Company) -> User:
    """The super admin as a read-only member of ``company``: an employee (the read-only role) that is never saved.
    Every company check then treats it like that company's employee; nothing it does can write."""
    v = User(id=user.id, email=user.email, full_name=user.full_name, password_hash=user.password_hash, role="employee",
             company_id=company.id, is_active=True, created_at=user.created_at, last_login_at=user.last_login_at)
    v.viewing_company = company  # plain attribute (not a column): marks the read-only view
    return v


def viewing_company(user: User) -> Company | None:
    return getattr(user, "viewing_company", None)


def get_current_user(request: Request, db: Annotated[Session, Depends(get_db)]) -> User:
    """The signed-in account. Its company context is bound to the request's session (row-level security).

    While the super admin views a company, this is a read-only stand-in (see :func:`viewer`): requests that would
    change something are refused here, and the database transaction is read-only as well."""
    session = read_session(request, db)
    user = session.user
    if session.viewing is not None:
        if request.method not in READ_METHODS and request.url.path not in VIEW_ALLOWED_WRITES:
            raise HTTPException(status.HTTP_403_FORBIDDEN, VIEW_READ_ONLY.format(session.viewing.name))
        user = viewer(user, session.viewing)
        request.state.view_since = session.view_since
    tenancy.bind(db, tenant_of(user))
    return user


def current_session(request: Request, db: Annotated[Session, Depends(get_db)]) -> Session_:
    """For starting and leaving a company view: the session as it is, bound to the platform (sees no company rows)."""
    session = read_session(request, db)
    tenancy.bind(db, tenant_of(session.user) if session.user.role != SUPER_ADMIN else tenancy.PLATFORM)
    tenancy.set_ambient(tenancy.current(db))
    return session


def tenant_of(user: User) -> tenancy.Tenant:
    if (c := viewing_company(user)) is not None:
        return tenancy.company(c.id, read_only=True)
    if user.role == SUPER_ADMIN:
        return tenancy.PLATFORM
    if user.company_id is None:  # cannot happen for an active account (database check), refuse rather than guess
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account disabled")
    return tenancy.company(user.company_id)


async def signed_in(user: Annotated[User, Depends(get_current_user)]) -> User:
    """Sessions opened anywhere while this request runs start with the same company context."""
    tenancy.set_ambient(tenant_of(user))
    return user


def has_role(user: User, minimum: str) -> bool:
    """Company role check: ``minimum`` is employee, recruiter or developer. The super admin never passes it."""
    return user.role in ROLES and ROLES.index(user.role) >= ROLES.index(minimum)


def require_role(minimum: str):
    if minimum == SUPER_ADMIN:
        def dep(user: Annotated[User, Depends(signed_in)]) -> User:
            if user.role != SUPER_ADMIN:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to perform this action")
            return user

        return dep
    if minimum not in ROLES:
        raise ValueError(f"Unknown role {minimum}")

    def dep(user: Annotated[User, Depends(signed_in)]) -> User:
        if not has_role(user, minimum):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to perform this action")
        return user

    return dep


def require_manager(user: Annotated[User, Depends(signed_in)]) -> User:
    """A company's developer, or the super admin (who then names the company it acts on)."""
    if user.role not in ("developer", SUPER_ADMIN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to perform this action")
    return user


def managed_company(db: Session, user: User, company_id: int | None) -> Company:
    """The company a developer or the super admin is working on.

    A developer always works on their own company (naming another one is treated as not found). The super admin must
    name one. The session then works inside that company (row-level security), for this request only."""
    if user.role == SUPER_ADMIN:
        if company_id is None:
            raise HTTPException(400, "Choose a company")
        with tenancy.scoped(db, None):
            c = db.get(Company, company_id)
        if c is None:
            raise HTTPException(404, "Company not found")
        tenancy.bind(db, tenancy.company(c.id))
        return c
    if user.role != "developer" or user.company_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to perform this action")
    if company_id is not None and company_id != user.company_id:
        raise HTTPException(404, "Company not found")
    c = db.get(Company, user.company_id)
    if c is None:
        raise HTTPException(404, "Company not found")
    return c


CurrentUser = Annotated[User, Depends(signed_in)]
Member = Annotated[User, Depends(require_role("employee"))]
Recruiter = Annotated[User, Depends(require_role("recruiter"))]
Developer = Annotated[User, Depends(require_role("developer"))]
SuperAdmin = Annotated[User, Depends(require_role(SUPER_ADMIN))]
Manager = Annotated[User, Depends(require_manager)]
DB = Annotated[Session, Depends(get_db)]
CurrentSession = Annotated[Session_, Depends(current_session)]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
