"""Test configuration.

Unit tests need nothing. Integration tests (marked ``integration``) need a disposable
PostgreSQL database with pgvector, given as TEST_DATABASE_URL, e.g.

    TEST_DATABASE_URL=postgresql+psycopg://ats:ats@127.0.0.1:5433/ats_test

The schema of that database is DROPPED and recreated — never point it at real data.
"""

import os
import tempfile

# The app defaults to production with HTTPS-only cookies. The test client talks plain http://testserver, which
# cannot carry Secure cookies, so the suite runs as a development installation.
os.environ["ENVIRONMENT"] = "development"
os.environ["COOKIE_SECURE"] = "false"

TEST_DB = os.environ.get("TEST_DATABASE_URL")
if TEST_DB:
    os.environ["DATABASE_URL"] = TEST_DB
    os.environ["RUN_WORKER_IN_API"] = "false"
    os.environ["STORAGE_DIR"] = tempfile.mkdtemp(prefix="ats-test-storage-")
    os.environ["JWT_SECRET"] = "test-secret-for-the-integration-suite-only-0123456789"
    os.environ["OPENAI_API_KEY"] = ""
    # Never bootstrap the real administrator from backend/.env into the test database.
    os.environ["ADMIN_EMAIL"] = ""
    os.environ["ADMIN_PASSWORD"] = ""
    os.environ["SUPER_ADMIN_EMAIL"] = ""
    os.environ["SUPER_ADMIN_PASSWORD"] = ""
    os.environ["SUPER_ADMIN_NAME"] = ""
