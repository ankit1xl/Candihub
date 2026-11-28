"""Minimal, explicit SQL migration runner.

Migrations are numbered ``NNN_name.sql`` files in ``app/migrations``. Each file is
applied once inside a transaction and recorded in ``schema_migrations``.
"""

import logging
from pathlib import Path

from sqlalchemy import text

from app.config import get_settings
from app.db import engine

log = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def run_migrations() -> list[str]:
    settings = get_settings()
    applied_now: list[str] = []
    with engine.begin() as conn:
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
            conn.exec_driver_sql(sql)
            conn.execute(text("INSERT INTO schema_migrations (version) VALUES (:v)"), {"v": version})
            applied_now.append(version)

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


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Applied:", run_migrations() or "nothing (up to date)")
