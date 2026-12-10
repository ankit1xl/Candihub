# featureos:global-header@1.0.0
"""Administrative CLI (run on the server, from the backend folder).

    python -m app.cli migrate
    python -m app.cli create-super-admin               # only when there is no super admin yet
    python -m app.cli transfer-super-admin <email>     # hand the super admin role to another active account

There is exactly one super admin, in no company. Transferring switches the current super admin's account off; the
new super admin leaves its company.
When SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD are set in the environment (.env), the super admin is managed
there instead (applied on every start of the API) and these two commands refuse to run.
"""

from __future__ import annotations

import getpass
import sys

from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_scope
from app.migrate import run_migrations
from app.models import User
from app.security import hash_password
from app.services.audit import PLATFORM, audit
from app.services.super_admin import promote, retire


ENV_NOTE = ("The super admin is set by SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD in backend/.env (or the server's "
            "environment). Change them there and restart the API.")


def create_super_admin() -> None:
    if get_settings().super_admin_from_env:
        sys.exit(ENV_NOTE)
    run_migrations()
    with session_scope() as db:
        existing = db.execute(select(User).where(User.role == "super_admin")).scalar_one_or_none()
        if existing is not None:
            sys.exit(f"A super admin already exists ({existing.email}). "
                     "Use: python -m app.cli transfer-super-admin <email>")
    email = input("Super admin email: ").strip().lower()
    if "@" not in email:
        sys.exit("Enter a valid email address")
    name = input("Full name: ").strip() or "Super admin"
    password = getpass.getpass("Password (min 10 chars, letters + numbers/symbols): ")
    if len(password) < 10 or password.isalpha() or password.isdigit():
        sys.exit("Password is too weak")
    with session_scope() as db:
        if db.execute(select(User.id).where(func.lower(User.email) == email)).first():
            sys.exit("A user with this email already exists. Use transfer-super-admin to promote it.")
        db.add(User(email=email, full_name=name, role="super_admin", password_hash=hash_password(password)))
    print(f"Super admin {email} created.")


def transfer_super_admin(email: str) -> None:
    if get_settings().super_admin_from_env:
        sys.exit(ENV_NOTE)
    run_migrations()
    email = email.strip().lower()
    with session_scope() as db:
        target = db.execute(select(User).where(func.lower(User.email) == email)).scalar_one_or_none()
        if target is None:
            sys.exit(f"No account with the email {email}. Create it in Settings → Users or with create-super-admin.")
        # A former super admin (switched off, in no company) can take the role back; any other switched-off account
        # is switched on by its company's developer first.
        if not target.is_active and not (target.role != "super_admin" and target.company_id is None):
            sys.exit(f"{email} is deactivated. Activate it first.")
        current = db.execute(select(User).where(User.role == "super_admin")).scalar_one_or_none()
        if current is not None and current.id == target.id:
            sys.exit(f"{email} is already the super admin.")
        if current is not None:
            retire(current)
            db.flush()  # free the one-super-admin slot before promoting
        left = target.company_id
        promote(target)
        audit(db, None, "user.super_admin_transferred", "user", target.id,
              {"from": current.email if current else None, "to": target.email, "left_company": left},
              company_id=PLATFORM)
    print(f"{email} is now the super admin." + (f" {current.email}'s account is switched off." if current else ""))


def main() -> None:
    from app.services.search import install_index_hooks

    install_index_hooks()  # accounts created here appear in global search at once
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "migrate":
        print("Applied:", run_migrations() or "nothing (up to date)")
    elif cmd in ("create-super-admin", "create-admin"):
        create_super_admin()
    elif cmd == "transfer-super-admin" and len(sys.argv) == 3:
        transfer_super_admin(sys.argv[2])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
