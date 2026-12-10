# featureos:page-performance@1.2.0
"""Database engines and sessions.

* ``engine``: the application's connections. If the configured database user ignores row-level security (a superuser
  or a BYPASSRLS role, as on the development database), every connection switches to the ``candihub_app`` role, which
  does not; see migration 015 and :mod:`app.tenancy`.
* ``owner_engine``: connections as the configured user itself, without that switch. Only the migration runner and the
  test suite's schema resets use it (they change the schema, which the application role may not).
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import NullPool

from app import tenancy
from app.config import get_settings

APP_ROLE = "candihub_app"

_settings = get_settings()

engine = create_engine(
    _settings.database_url,
    pool_size=10,
    max_overflow=10,
    pool_pre_ping=True,
    future=True,
)

owner_engine = create_engine(_settings.database_url, poolclass=NullPool, future=True)


class AppRoleMissing(RuntimeError):
    pass


@event.listens_for(engine, "connect")
def _use_app_role(dbapi_conn, _record) -> None:
    """Every application connection is subject to row-level security, whatever user it signed in as."""
    cur = dbapi_conn.cursor()
    try:
        cur.execute("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = session_user")
        row = cur.fetchone()
        if row and row[0]:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,))
            if cur.fetchone() is None:
                raise AppRoleMissing(
                    f"The database user ignores row-level security and the role {APP_ROLE} does not exist. Run the "
                    "migrations (python -m app.cli migrate) as a user that may create roles, or connect as a user "
                    "without SUPERUSER / BYPASSRLS.")
            cur.execute(f'SET ROLE "{APP_ROLE}"')
    finally:
        cur.close()
    dbapi_conn.commit()


class TenantSession(Session):
    """A session starts with the ambient tenant of the code that opened it (see :mod:`app.tenancy`)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.info.setdefault("tenant", tenancy.ambient())


SessionLocal = sessionmaker(bind=engine, class_=TenantSession, autoflush=False, expire_on_commit=False)
event.listen(SessionLocal, "after_begin", tenancy.on_session_begin)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for workers and scripts."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def verify_row_level_security() -> None:
    """Refuse to run unless the application's connections are really kept apart by company (fail closed)."""
    with engine.connect() as conn:
        user, bypass = conn.exec_driver_sql(
            "SELECT current_user, rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user").one()
        if bypass:
            raise RuntimeError(f"The database role {user} ignores row-level security; company data would not be isolated")
        unforced = [r[0] for r in conn.exec_driver_sql(
            "SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' "
            "AND c.relname IN ('candidates', 'candidate_documents', 'job_descriptions', 'mail_connections', "
            "'mail_messages', 'processing_jobs', 'candidate_job_scores', 'search_documents', 'company_settings', "
            "'perf_loads') "
            "AND NOT (c.relrowsecurity AND c.relforcerowsecurity)")]
        if unforced:
            raise RuntimeError(f"Row-level security is not in force on: {', '.join(unforced)}")
        leaked = conn.exec_driver_sql("SELECT count(*) FROM candidates").scalar_one()  # no tenant: must see nothing
        if leaked:
            raise RuntimeError("A connection without a company context can read company data")
        conn.rollback()
