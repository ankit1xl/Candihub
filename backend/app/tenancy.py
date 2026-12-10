"""Which company's data a database transaction may see.

Every table with a company's hiring data has row-level security (migration 015): a transaction sees and writes only
rows whose ``company_id`` equals ``app.company_id``, unless ``app.scope`` is ``system``. This module sets those two
values for every transaction, from the session's *tenant*:

* ``company(id)``: a signed-in member of that company, or background work done for it.
* ``PLATFORM``: the super admin. Sees no company rows at all, except account entries in the search index.
* ``company(id, read_only=True)``: the super admin viewing one company (a read-only "company view"). Sees that
  company's rows like a member would, but every transaction is read-only (``transaction_read_only``), so PostgreSQL
  itself refuses any change.
* ``SYSTEM``: background code that has to look across companies (claiming the next queued job, counting rows for the
  platform overview, deleting a company). Used for single, narrow statements only, never to answer a member's request.
* no tenant: sees nothing (fail closed).

A session takes its tenant from :func:`bind` (request handlers, after sign-in) or, when created, from the ambient
tenant of the running code (:func:`use`, :func:`set_ambient`): worker threads set it per job, and the request's
async dependency sets it so that sessions opened deeper in a request inherit it. The values are applied with
``set_config(..., true)`` (transaction-local) at the start of every transaction and immediately when changed, so they
can never leak into another request through the connection pool.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Tenant:
    scope: str  # "company", "platform" or "system"
    company_id: int | None = None
    read_only: bool = False  # the super admin's company view: no transaction may write

    def __post_init__(self):
        if self.scope == "company":
            if not isinstance(self.company_id, int) or isinstance(self.company_id, bool) or self.company_id <= 0:
                raise ValueError("A company tenant needs a positive company id")
        elif self.scope in ("platform", "system"):
            if self.company_id is not None:
                raise ValueError(f"The {self.scope} tenant has no company")
            if self.read_only:
                raise ValueError("Only a company tenant can be read-only")
        else:
            raise ValueError(f"Unknown tenant scope {self.scope!r}")


PLATFORM = Tenant("platform")
SYSTEM = Tenant("system")


def company(company_id: int, read_only: bool = False) -> Tenant:
    return Tenant("company", int(company_id), read_only)


_ambient: ContextVar[Tenant | None] = ContextVar("candihub_tenant", default=None)


def ambient() -> Tenant | None:
    return _ambient.get()


def set_ambient(tenant: Tenant | None) -> None:
    """For a request's async dependency: the request runs in its own task, so this ends with the request."""
    _ambient.set(tenant)


@contextmanager
def use(tenant: Tenant | None) -> Iterator[None]:
    """Run a block (in this thread / task) for ``tenant``: sessions created inside it start with that tenant."""
    token = _ambient.set(tenant)
    try:
        yield
    finally:
        _ambient.reset(token)


def current(db: Session) -> Tenant | None:
    return db.info.get("tenant")


def company_id(db: Session) -> int | None:
    t = current(db)
    return t.company_id if t is not None and t.scope == "company" else None


def apply(connection, tenant: Tenant | None) -> None:
    """Set the row-level security context on ``connection`` for the rest of its current transaction.

    A read-only tenant also makes the transaction read-only. That is never undone inside the transaction (PostgreSQL
    only allows going back to read-write before the first query), so a later switch, say to ``SYSTEM`` for one
    count, still cannot write."""
    connection.exec_driver_sql(
        "SELECT set_config('app.company_id', %(c)s, true), set_config('app.scope', %(s)s, true)",
        {"c": str(tenant.company_id) if tenant is not None and tenant.company_id else "",
         "s": tenant.scope if tenant is not None else ""},
    )
    if tenant is not None and tenant.read_only:
        connection.exec_driver_sql("SET LOCAL transaction_read_only = on")


def read_only(db: Session) -> bool:
    """Whether the session works for the super admin's read-only company view."""
    t = current(db)
    return t is not None and t.read_only


def bind(db: Session, tenant: Tenant | None) -> None:
    """Give the session a tenant, effective immediately (also inside an open transaction) and for later ones."""
    db.info["tenant"] = tenant
    if db.in_transaction():
        apply(db.connection(), tenant)


@contextmanager
def scoped(db: Session, tenant: Tenant | None) -> Iterator[Session]:
    """Temporarily switch the session's tenant (for example ``SYSTEM`` for one aggregate query)."""
    previous = current(db)
    bind(db, tenant)
    try:
        yield db
    finally:
        bind(db, previous)


def on_session_begin(session: Session, _transaction, connection) -> None:
    """SQLAlchemy ``after_begin`` hook: every transaction starts with the session's tenant."""
    tenant = session.info.get("tenant")
    if tenant is not None:
        apply(connection, tenant)
