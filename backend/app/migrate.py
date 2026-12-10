"""Minimal, explicit SQL migration runner.

Migrations are numbered ``NNN_name.sql`` files in ``app/migrations``. Each file is
applied once inside a transaction and recorded in ``schema_migrations``.
"""

import logging
from pathlib import Path

from sqlalchemy import text

from app.config import get_settings
from app.db import APP_ROLE, owner_engine

log = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def run_migrations() -> list[str]:
    settings = get_settings()
    applied_now: list[str] = []
    with owner_engine.begin() as conn:
        # Serialise concurrent start-ups (API + separate worker process).
        conn.execute(text("SELECT pg_advisory_xact_lock(724001)"))
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        )
        done = {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = path.stem
            if version in done:
                continue
            sql = path.read_text(encoding="utf-8").replace("{{EMBEDDING_DIM}}", str(int(settings.embedding_dimensions)))
            log.info("Applying migration %s", version)
            run_script(conn, sql)
            conn.execute(text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": version})
            applied_now.append(version)

        grant_app_role(conn)

        # Record / verify the embedding configuration the vector columns were created with.
        row = conn.execute(text("SELECT value FROM app_meta WHERE key = 'embedding_dimensions'")).first()
        if row is None:
            conn.execute(
                text("INSERT INTO app_meta (key, value) VALUES ('embedding_dimensions', :d), ('embedding_model', :m)"),
                {"d": str(settings.embedding_dimensions), "m": settings.embedding_model},
            )
        elif int(row[0]) != settings.embedding_dimensions:
            raise RuntimeError(
                f"This version of the app stores {settings.embedding_dimensions}-dimension embeddings but the database "
                f"vector columns were created with {row[0]} dimensions. Migrate the vector columns before upgrading."
            )
    return applied_now


def run_script(conn, sql: str) -> None:
    """Run a SQL script as written: without parameters, so '%' (LIKE patterns, format('%I')) needs no escaping."""
    cur = conn.connection.cursor()
    try:
        cur.execute(sql)
    finally:
        cur.close()


def grant_app_role(conn) -> None:
    """The application role (migration 015) may read and write every table, including tables added later, but not
    change the schema. A database user that is not a superuser also needs to be allowed to switch to it."""
    run_script(conn, f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                GRANT USAGE ON SCHEMA public TO {APP_ROLE};
                GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE};
                GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE};
                GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {APP_ROLE};
                IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)
                   AND (SELECT rolbypassrls FROM pg_roles WHERE rolname = current_user)
                   AND NOT pg_has_role(current_user, '{APP_ROLE}', 'SET') THEN
                    EXECUTE format('GRANT {APP_ROLE} TO %I WITH INHERIT FALSE, SET TRUE', current_user);
                END IF;
            END IF;
        END $$;
    """)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Applied:", run_migrations() or "nothing (up to date)")
