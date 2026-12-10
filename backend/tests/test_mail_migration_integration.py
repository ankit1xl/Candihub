"""Migration 006: one Gmail connection becomes mailbox #1 of several, with its credentials and history intact."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

import app.migrate as migrate  # noqa: E402
from tests.dbkit import engine, in_company  # noqa: E402


def run_until(monkeypatch, last: str) -> None:
    """Apply the migrations up to and including ``last`` only."""
    old = Path(tempfile.mkdtemp(prefix="ats-mig-"))
    try:
        for f in sorted(migrate.MIGRATIONS_DIR.glob("*.sql")):
            if f.stem <= last:
                shutil.copy(f, old / f.name)
        monkeypatch.setattr(migrate, "MIGRATIONS_DIR", old)
        migrate.run_migrations()
    finally:
        monkeypatch.undo()
        shutil.rmtree(old, ignore_errors=True)


@pytest.fixture()
def fresh():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")


def test_single_connection_becomes_mailbox_one(fresh, monkeypatch):
    run_until(monkeypatch, "005_ai_summaries")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO mail_connections (id, client_id, client_secret_enc, refresh_token_enc, email, status, enabled, "
            "import_since, watermark) VALUES (1, 'cid.apps.googleusercontent.com', 'enc-secret', 'enc-rt', "
            "'HR@Company.example.com', 'connected', TRUE, now() - interval '10 days', now() - interval '1 hour')"))
        conn.execute(text("INSERT INTO mail_messages (gmail_id, status, from_address) VALUES "
                          "('msg001', 'processed', 'a@example.com'), ('msg002', 'ignored', 'b@example.com')"))

    assert migrate.run_migrations()[0] == "006_multiple_mailboxes"
    with engine.begin() as conn:
        app = conn.execute(text("SELECT client_id, client_secret_enc FROM mail_oauth_client WHERE id = 1")).one()
        assert app.client_id == "cid.apps.googleusercontent.com" and app.client_secret_enc == "enc-secret"
        box = conn.execute(text("SELECT id, email, refresh_token_enc, watermark IS NOT NULL AS has_wm FROM mail_connections")).one()
        assert box.id == 1 and box.email == "hr@company.example.com" and box.refresh_token_enc == "enc-rt" and box.has_wm
        msgs = conn.execute(text("SELECT mailbox, connection_id FROM mail_messages ORDER BY gmail_id")).all()
        assert msgs == [("hr@company.example.com", 1), ("hr@company.example.com", 1)]
        # New mailboxes get new ids; e-mail ids are unique per mailbox, not globally.
        in_company(conn)
        new_id = conn.execute(text("INSERT INTO mail_connections (email) VALUES ('careers@company.example.com') RETURNING id")).scalar()
        assert new_id == 2
        conn.execute(text("INSERT INTO mail_messages (gmail_id, mailbox, connection_id, status) "
                          "VALUES ('msg001', 'careers@company.example.com', 2, 'processed')"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        in_company(conn)
        conn.execute(text("INSERT INTO mail_messages (gmail_id, mailbox, status) VALUES ('msg001', 'hr@company.example.com', 'processed')"))
    with pytest.raises(IntegrityError), engine.begin() as conn:
        in_company(conn)
        conn.execute(text("INSERT INTO mail_connections (email) VALUES ('hr@company.example.com')"))  # one row per address


def test_credentials_only_and_empty_databases(fresh, monkeypatch):
    run_until(monkeypatch, "005_ai_summaries")
    with engine.begin() as conn:  # credentials saved, Gmail never connected
        conn.execute(text("INSERT INTO mail_connections (id, client_id, client_secret_enc, status) "
                          "VALUES (1, 'cid.apps.googleusercontent.com', 'enc', 'not_connected')"))
    migrate.run_migrations()
    with engine.begin() as conn:
        assert conn.execute(text("SELECT client_id FROM mail_oauth_client")).scalar() == "cid.apps.googleusercontent.com"
        assert conn.execute(text("SELECT COUNT(*) FROM mail_connections")).scalar() == 0
        # Adding the first mailbox works (ids only identify rows; the removed empty row had used id 1).
        in_company(conn)
        assert conn.execute(text("INSERT INTO mail_connections (email) VALUES ('x@example.com') RETURNING id")).scalar() >= 1

    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    migrate.run_migrations()  # a new installation runs every migration from scratch
    with engine.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM mail_oauth_client")).scalar() == 0
        in_company(conn)
        assert conn.execute(text("INSERT INTO mail_connections (email) VALUES ('x@example.com') RETURNING id")).scalar() == 1
