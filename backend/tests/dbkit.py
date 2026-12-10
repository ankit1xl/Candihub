"""Shared helpers for the integration tests: schema resets, companies and sessions inside a company.

* ``engine`` here is the database owner's engine (``app.db.owner_engine``). Tests use it for schema resets and for
  raw checks, which must see every company's rows (the owner is not held by row-level security on the test
  database, where it is a superuser). The application itself always runs as ``candihub_app``.
* ``company_session`` is ``session_scope`` inside a company (1XL Infra unless told otherwise), for fixtures that
  add candidates, jobs or other company records directly.
* ``member`` builds a ``User`` that belongs to a company (every account but the super admin does).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text

from app import tenancy
from app.db import owner_engine as engine
from app.db import session_scope
from app.models import Company, User

DEFAULT_COMPANY = "1XL Infra"


def reset_schema() -> None:
    """Drop and recreate the test database's schema. Refuses any database whose name does not end in "_test": a
    helper imported from outside tests/ (where conftest.py does not switch DATABASE_URL) once wiped the dev database."""
    name = engine.url.database or ""
    if not name.endswith("_test"):
        raise RuntimeError(f"reset_schema refused: {name!r} is not a test database (its name must end in _test)")
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")


def company_id(name: str = DEFAULT_COMPANY) -> int:
    with engine.connect() as conn:
        cid = conn.execute(text("SELECT id FROM companies WHERE lower(name) = lower(:n)"), {"n": name}).scalar()
    if cid is None:
        raise LookupError(f"No company named {name}")
    return int(cid)


def add_company(name: str, active: bool = True) -> int:
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        from app.services import companies

        c = companies.create(db, name, None)
        c.is_active = active
        db.flush()
        return c.id


@contextmanager
def company_session(cid: int | None = None) -> Iterator:
    with tenancy.use(tenancy.company(cid or company_id())), session_scope() as db:
        yield db


def member(company: int | None = None, **kw) -> User:
    """A ``User`` in ``company`` (1XL Infra by default); the super admin gets no company."""
    if kw.get("role") != "super_admin" and "company_id" not in kw:
        kw["company_id"] = company or company_id()
    return User(**kw)


def in_company(conn, cid: int | None = None) -> None:
    """Raw SQL in ``conn``'s transaction writes as ``cid`` (1XL Infra by default): new rows take that company."""
    conn.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(cid or company_id())})
