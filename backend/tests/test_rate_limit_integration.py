"""Rate limiting end to end, against PostgreSQL: sign-in, password changes and the requests that start AI work.

Each test starts with no recorded hits. Client addresses are set per request so the per-address limits can be
exercised; time is moved by shifting recorded hits back instead of waiting.
"""

import os
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from tests.dbkit import engine, member  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import rate_limit  # noqa: E402
from app.services.rate_limit import Policy  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
RECRUITER = "recruiter@example.com"
OTHER_RECRUITER = "second.recruiter@example.com"
VIEWER = "viewer@example.com"
ADMIN = "admin@example.com"
JD_TEXT = "We are hiring a backend engineer to design and run REST APIs in Python and PostgreSQL for payments."


def _add_user(email, role):
    with session_scope() as db:
        db.add(member(email=email, full_name=email.split("@")[0].title(), role=role, is_active=True,
                    password_hash=hash_password(PW)))


@pytest.fixture(scope="module")
def app():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from app.main import app as fastapi_app

    with TestClient(fastapi_app):  # start-up runs the migrations
        pass
    _add_user(ADMIN, "super_admin")
    for email in (RECRUITER, OTHER_RECRUITER, "pw.change@example.com"):
        _add_user(email, "recruiter")
    _add_user(VIEWER, "employee")
    return fastapi_app


@pytest.fixture(autouse=True)
def no_hits(app):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rate_limit_hits"))
    yield


def client(app, ip="10.0.0.1"):
    return TestClient(app, client=(ip, 50000))


def attempt(app, email, password, ip="10.0.0.1"):
    return client(app, ip).post("/api/auth/login", json={"email": email, "password": password}, headers=H)


def signed_in(app, email, ip="10.0.0.9"):
    c = client(app, ip)
    assert c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H).status_code == 200
    return c


def move_hits_back(seconds):
    with engine.begin() as conn:
        conn.execute(text("UPDATE rate_limit_hits SET at = at - make_interval(secs => :s)"), {"s": seconds})


def hits(bucket=None):
    with engine.connect() as conn:
        if bucket:
            return conn.execute(text("SELECT COALESCE(SUM(cost), 0) FROM rate_limit_hits WHERE bucket = :b"), {"b": bucket}).scalar_one()
        return conn.execute(text("SELECT COALESCE(SUM(cost), 0) FROM rate_limit_hits")).scalar_one()


# ---------------------------------------------------------------- schema

def test_migration_creates_the_table_and_indexes(app):
    with engine.connect() as conn:
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'rate_limit_hits'"))}
        idx = {r[0] for r in conn.execute(text("SELECT indexname FROM pg_indexes WHERE tablename = 'rate_limit_hits'"))}
        done = {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}
    assert cols == {"id", "bucket", "key", "cost", "at"}
    assert {"rate_limit_hits_lookup", "rate_limit_hits_at"} <= idx
    assert "007_rate_limits" in done


# ---------------------------------------------------------------- sign-in

def test_five_wrong_passwords_lock_the_account_from_that_address(app):
    for _ in range(5):
        r = attempt(app, RECRUITER, "wrong-password")
        assert r.status_code == 401 and r.json()["detail"] == "Invalid email or password"
    r = attempt(app, RECRUITER, "wrong-password")
    assert r.status_code == 429
    assert r.json()["detail"] == "Too many sign-in attempts for this account. Try again in 15 minutes"
    assert 1 <= int(r.headers["Retry-After"]) <= 900
    # Blocked before the password is checked: even the right password waits
    assert attempt(app, RECRUITER, PW).status_code == 429
    # The same account from somewhere else is not locked out by these typos
    assert attempt(app, RECRUITER, PW, ip="10.0.0.2").status_code == 200


def test_a_correct_password_clears_the_users_own_typos(app):
    for _ in range(4):
        assert attempt(app, RECRUITER, "typo").status_code == 401
    assert attempt(app, RECRUITER, PW).status_code == 200
    assert hits("login_account_ip") == 0
    for _ in range(5):  # a fresh allowance of five
        assert attempt(app, RECRUITER, "typo").status_code == 401
    assert attempt(app, RECRUITER, "typo").status_code == 429


def test_a_successful_sign_in_is_not_counted(app):
    for _ in range(8):
        assert attempt(app, RECRUITER, PW).status_code == 200
    assert hits() == 0


def test_unknown_emails_are_limited_exactly_like_real_ones(app):
    for _ in range(5):
        r = attempt(app, "nobody@example.com", "whatever")
        assert r.status_code == 401 and r.json()["detail"] == "Invalid email or password"
    r = attempt(app, "nobody@example.com", "whatever")
    assert r.status_code == 429
    assert r.json()["detail"] == "Too many sign-in attempts for this account. Try again in 15 minutes"


def test_email_case_and_spaces_do_not_dodge_the_limit(app):
    for email in ("Recruiter@Example.com", " recruiter@example.com ", "RECRUITER@EXAMPLE.COM", RECRUITER, RECRUITER):
        assert attempt(app, email, "wrong").status_code == 401
    assert attempt(app, "  ReCruiter@example.COM", "wrong").status_code == 429


def test_one_account_attacked_from_many_addresses(app):
    for i in range(20):
        assert attempt(app, RECRUITER, "guess", ip=f"172.16.0.{i + 1}").status_code == 401
    r = attempt(app, RECRUITER, "guess", ip="172.16.1.1")
    assert r.status_code == 429 and "for this account" in r.json()["detail"]
    assert attempt(app, OTHER_RECRUITER, PW, ip="172.16.1.1").status_code == 200  # other accounts are unaffected


def test_one_address_trying_many_accounts(app):
    for i in range(30):
        assert attempt(app, f"user{i}@example.com", "guess", ip="192.168.5.5").status_code == 401
    r = attempt(app, OTHER_RECRUITER, PW, ip="192.168.5.5")
    assert r.status_code == 429
    assert r.json()["detail"] == "Too many sign-in attempts from this network. Try again in 15 minutes"
    assert attempt(app, OTHER_RECRUITER, PW, ip="192.168.5.6").status_code == 200


def test_the_window_slides(app):
    for _ in range(5):
        attempt(app, RECRUITER, "wrong")
    assert attempt(app, RECRUITER, PW).status_code == 429
    move_hits_back(14 * 60)
    r = attempt(app, RECRUITER, PW)
    assert r.status_code == 429 and 1 <= int(r.headers["Retry-After"]) <= 60
    assert re.search(r"Try again in \d+ seconds?$", r.json()["detail"])  # under a minute left: counted in seconds
    move_hits_back(61)
    assert attempt(app, RECRUITER, PW).status_code == 200


def test_attempts_sent_at_the_same_moment_cannot_get_past_the_limit(app):
    def go(_):
        return attempt(app, RECRUITER, "parallel-guess", ip="10.9.9.9").status_code

    with ThreadPoolExecutor(max_workers=12) as pool:
        codes = list(pool.map(go, range(12)))
    assert codes.count(401) == 5 and codes.count(429) == 7
    assert hits("login_account_ip") == 5


def test_blocked_attempts_are_not_recorded(app):
    for _ in range(5):
        attempt(app, RECRUITER, "wrong")
    for _ in range(10):
        assert attempt(app, RECRUITER, "wrong").status_code == 429
    assert hits("login_account_ip") == 5 and hits("login_account") == 5 and hits("login_ip") == 5


def test_failed_sign_ins_are_still_audited(app):
    with engine.connect() as conn:
        before = conn.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'auth.login_failed'")).scalar_one()
    attempt(app, RECRUITER, "wrong")
    with engine.connect() as conn:
        after = conn.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'auth.login_failed'")).scalar_one()
    assert after == before + 1


# ---------------------------------------------------------------- password change

def test_wrong_current_passwords_are_limited(app):
    c = signed_in(app, "pw.change@example.com")
    for _ in range(5):
        r = c.post("/api/auth/change-password", json={"current_password": "nope", "new_password": "another-pass-77"}, headers=H)
        assert r.status_code == 400 and r.json()["detail"] == "Current password is incorrect"
    r = c.post("/api/auth/change-password", json={"current_password": PW, "new_password": "another-pass-77"}, headers=H)
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many wrong current passwords. Try again in")
    move_hits_back(16 * 60)
    r = c.post("/api/auth/change-password", json={"current_password": PW, "new_password": "another-pass-77"}, headers=H)
    assert r.status_code == 200
    assert hits("password_change") == 5  # the right one was not counted
    r = c.post("/api/auth/change-password", json={"current_password": "another-pass-77", "new_password": PW}, headers=H)
    assert r.status_code == 200


# ---------------------------------------------------------------- AI work, per user

def test_ai_summary_requests_are_limited_per_user(app):
    c = signed_in(app, RECRUITER)
    for _ in range(30):
        assert c.post("/api/candidates/999999/ai-summary", headers=H).status_code == 404
    r = c.post("/api/candidates/999999/ai-summary", headers=H)
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many AI summary requests. Try again in")
    assert int(r.headers["Retry-After"]) <= 600
    other = signed_in(app, OTHER_RECRUITER)
    assert other.post("/api/candidates/999999/ai-summary", headers=H).status_code == 404  # each user has their own


def test_reading_is_never_limited(app):
    c = signed_in(app, RECRUITER)
    for _ in range(35):
        c.post("/api/candidates/999999/ai-summary", headers=H)
    assert c.get("/api/candidates/999999/ai-summary", headers=H).status_code == 404
    assert c.get("/api/jobs", headers=H).status_code == 200


def test_requests_refused_for_their_role_are_not_counted(app):
    v = signed_in(app, VIEWER)
    assert v.post("/api/candidates/1/ai-summary", headers=H).status_code == 403
    assert v.post("/api/jobs", json={"text": JD_TEXT}, headers=H).status_code == 403
    assert hits("ai_summary") == 0 and hits("jd_ai") == 0


def _upload(c, n):
    files = [("files", (f"cv-{i}.txt", b"Jane Doe, backend engineer. Python, PostgreSQL, REST APIs.", "text/plain")) for i in range(n)]
    return c.post("/api/documents/upload", files=files, headers=H)


def test_uploads_count_every_file(app, monkeypatch):
    monkeypatch.setitem(rate_limit.POLICIES, "cv_upload", Policy("cv_upload", 5, 3600, "CV uploads", "CVs"))
    c = signed_in(app, RECRUITER)
    assert _upload(c, 3).status_code == 200
    r = _upload(c, 3)
    assert r.status_code == 429
    assert r.json()["detail"].startswith("Only 2 more CVs can be sent right now, and this has 3. Send fewer, or try again in")
    assert _upload(c, 2).status_code == 200
    r = _upload(c, 1)
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many CV uploads. Try again in")
    r = _upload(signed_in(app, OTHER_RECRUITER), 6)
    assert r.status_code == 429 and r.json()["detail"] == "At most 5 CVs are allowed per hour. Send fewer at once"
    assert hits("cv_upload") == 5


def test_job_description_ai_work_is_limited_but_manual_jobs_are_not(app, monkeypatch):
    monkeypatch.setitem(rate_limit.POLICIES, "jd_ai", Policy("jd_ai", 2, 600, "job description requests"))
    c = signed_in(app, RECRUITER)
    for _ in range(2):
        assert c.post("/api/jobs", json={"text": JD_TEXT}, headers=H).status_code == 201
    r = c.post("/api/jobs", json={"text": JD_TEXT}, headers=H)
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many job description requests")
    r = c.post("/api/jobs", json={"manual": True, "title": "Backend engineer"}, headers=H)
    assert r.status_code == 201  # no AI involved
    r = c.post("/api/jobs", json={"text": "too short"}, headers=H)
    assert r.status_code == 400  # invalid input is rejected before it counts
    assert hits("jd_ai") == 2


def test_mailbox_checks_are_limited(app, monkeypatch):
    monkeypatch.setitem(rate_limit.POLICIES, "mailbox_check", Policy("mailbox_check", 2, 600, "mailbox checks"))
    c = signed_in(app, RECRUITER)
    for _ in range(2):
        assert c.post("/api/pipeline/gmail/check", headers=H).status_code == 400  # no mailbox connected
    assert c.post("/api/pipeline/gmail/check", headers=H).status_code == 429


def test_reembedding_everything_is_limited(app):
    c = signed_in(app, ADMIN)
    for _ in range(3):
        assert c.post("/api/settings/reembed", headers=H).status_code == 200
    r = c.post("/api/settings/reembed", headers=H)
    assert r.status_code == 429 and r.json()["detail"].startswith("Too many re-embedding requests. Try again in")


def test_ai_key_checks_are_limited_only_when_they_reach_the_provider(app, monkeypatch):
    import httpx

    from app.services import ai_credentials

    calls = []

    def provider(r: httpx.Request) -> httpx.Response:
        calls.append(str(r.url))
        return httpx.Response(401, json={"error": {"message": "Incorrect API key"}})

    monkeypatch.setitem(rate_limit.POLICIES, "ai_key", Policy("ai_key", 2, 600, "API key checks"))
    ai_credentials.set_transport(httpx.MockTransport(provider))
    try:
        c = signed_in(app, ADMIN)
        url = "/api/settings/ai-credentials"
        # Mistakes caught before the provider is asked do not count
        for _ in range(5):
            assert c.put(url, json={"api_key": "short"}, headers=H).status_code == 400
            assert c.post(f"{url}/test", headers=H).status_code == 400  # no key saved yet
        assert hits("ai_key") == 0 and calls == []
        for _ in range(2):
            r = c.put(url, json={"api_key": "sk-wrong-" + "x" * 30}, headers=H)
            assert r.status_code == 400 and "rejected" in r.json()["detail"]
        r = c.put(url, json={"api_key": "sk-wrong-" + "x" * 30}, headers=H)
        assert r.status_code == 429 and r.json()["detail"].startswith("Too many API key checks. Try again in")
        assert len(calls) == 2  # the refused request never reached the provider
    finally:
        ai_credentials.set_transport(None)


def test_switching_limits_off(app, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limits_enabled", False)
    for _ in range(8):
        assert attempt(app, RECRUITER, "wrong").status_code == 401
    assert attempt(app, RECRUITER, PW).status_code == 200
    assert hits() == 0


def test_old_hits_are_cleaned_up(app, monkeypatch):
    attempt(app, RECRUITER, "wrong")
    move_hits_back(rate_limit.RETENTION_SECONDS + 60)
    monkeypatch.setattr(rate_limit, "_last_cleanup", 0.0)
    monkeypatch.setattr(rate_limit, "CLEANUP_EVERY_SECONDS", 0)
    attempt(app, OTHER_RECRUITER, "wrong")  # any recorded hit runs the clean-up
    assert hits() == 3  # only the new attempt's three buckets remain
