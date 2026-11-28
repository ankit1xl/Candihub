"""Keep the one super admin in line with the environment (.env).

When SUPER_ADMIN_EMAIL and SUPER_ADMIN_PASSWORD are set (ADMIN_EMAIL / ADMIN_PASSWORD are accepted
aliases), every start of the API:

* creates the super admin if that account does not exist,
* promotes an existing account with that email (re-activating it if needed),
* updates the password when it no longer matches the environment,
* hands the role over when the email changed: the previous super admin becomes a recruiter.

Each change is written to the audit log. Nothing happens when the values are not set.
"""

from __future__ import annotations

import logging

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import User
from app.security import hash_password, verify_password
from app.services.audit import audit

log = logging.getLogger("ats")
_LOCK = 724002  # one process at a time (API and a separate worker may start together)


class SuperAdminConfigError(RuntimeError):
    pass


def password_problem(password: str) -> str | None:
    if len(password) < 10:
        return "must be at least 10 characters long"
    if password.isalpha() or password.isdigit():
        return "must mix letters with numbers or symbols"
    return None


def sync_super_admin(db: Session, s: Settings) -> list[str]:
    """Apply the environment's super admin. Returns what changed (for logs and tests)."""
    email = (s.super_admin_email or "").strip().lower()
    password = s.super_admin_password or ""
    if not email and not password:
        return []
    if not email or not password:
        raise SuperAdminConfigError("Set both SUPER_ADMIN_EMAIL and SUPER_ADMIN_PASSWORD (or neither).")
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise SuperAdminConfigError("SUPER_ADMIN_EMAIL is not a valid email address.")
    problem = password_problem(password)
    if problem:
        if s.environment != "development":
            raise SuperAdminConfigError(f"SUPER_ADMIN_PASSWORD {problem}.")
        log.warning("SUPER_ADMIN_PASSWORD %s — allowed in development only.", problem)

    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK})
    changes: list[str] = []
    target = db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
    current = db.execute(select(User).where(User.role == "super_admin")).scalar_one_or_none()

    if current is not None and (target is None or current.id != target.id):
        current.role = "recruiter"
        db.flush()  # free the one-super-admin slot before promoting
        audit(db, None, "user.super_admin_transferred", "user", current.id,
              {"from": current.email, "to": email, "source": "environment"})
        changes.append(f"{current.email} is now a recruiter")

    if target is None:
        target = User(email=email, full_name=(s.super_admin_name or "").strip() or "Super admin",
                      role="super_admin", password_hash=hash_password(password))
        db.add(target)
        db.flush()
        audit(db, None, "user.created", "user", target.id, {"role": "super_admin", "source": "environment"})
        changes.append(f"created super admin {email}")
    else:
        updated: dict[str, object] = {}
        if target.role != "super_admin":
            updated["role"] = "super_admin"
            target.role = "super_admin"
        if not target.is_active:
            updated["is_active"] = True
            target.is_active = True
        if not verify_password(password, target.password_hash):
            target.password_hash = hash_password(password)
            updated["password"] = "updated from environment"
        name = (s.super_admin_name or "").strip()
        if name and target.full_name != name:
            updated["full_name"] = name
            target.full_name = name
        if updated:
            db.flush()
            audit(db, None, "user.updated", "user", target.id, {**updated, "source": "environment"})
            changes.append(f"super admin {email}: " + ", ".join(sorted(updated)))
    return changes
