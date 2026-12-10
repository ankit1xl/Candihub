# featureos:sign-in-code@1.0.0 featureos:multi-smtp@1.0.0 featureos:mail-summary@1.0.0
"""Sign in with an email code ("Try another way"), end to end against PostgreSQL, and the outgoing-email settings.

Email goes to a capturing stand-in for the SMTP server (mailer.set_transport); the background sends are awaited by
polling the outbox. Time is moved by shifting stored rows back instead of waiting.
"""

import logging
import os
import threading
import time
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
from app.services import login_code, mailer  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
ADMIN = "admin@example.com"
ALEX = "alex.morgan@example.com"
SAM = "sam.lee@example.com"
OFF = "switched.off@example.com"
VIEWER = "viewer@example.com"
SEND = "/api/auth/login/code"
VERIFY = "/api/auth/login/code/verify"
SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer@example.com",
        "password": "app-password", "from_email": "no-reply@example.com", "from_name": "Candihub"}


class Outbox:
    """Stands in for the SMTP server: records every message, can be told to fail."""

    def __init__(self):
        self.messages = []
        self.checks = 0
        self.fail: Exception | None = None
        self.lock = threading.Lock()

    def __call__(self, cfg, msg):
        if self.fail is not None:
            raise self.fail
        with self.lock:
            if msg is None:
                self.checks += 1
            else:
                self.messages.append(msg)

    def wait_for(self, n, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if len(self.messages) >= n:
                    return list(self.messages)
            time.sleep(0.02)
        raise AssertionError(f"expected {n} emails, got {len(self.messages)}")

    def settle(self, seconds=0.4):
        time.sleep(seconds)
        with self.lock:
            return list(self.messages)


def _add_user(email, role, active=True):
    with session_scope() as db:
        db.add(member(email=email, full_name=email.split("@")[0].replace(".", " ").title(), role=role, is_active=active,
                    password_hash=hash_password(PW)))


@pytest.fixture(scope="module")
def app():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from app.main import app as fastapi_app

    with TestClient(fastapi_app):  # start-up runs the migrations
        pass
    _add_user(ADMIN, "super_admin")
    _add_user(ALEX, "recruiter")
    _add_user(SAM, "recruiter")
    _add_user(VIEWER, "employee")
    _add_user(OFF, "recruiter", active=False)
    return fastapi_app


@pytest.fixture
def outbox(app):
    box = Outbox()
    mailer.set_transport(box)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rate_limit_hits"))
        conn.execute(text("DELETE FROM login_codes"))
        conn.execute(text("UPDATE users SET is_active = (email <> :off)"), {"off": OFF})
    with session_scope() as db:
        mailer.save(db, SMTP, None)
    box.checks = 0
    yield box
    drain_background_mail()
    mailer.set_transport(None)
    mailer.invalidate()


def drain_background_mail(timeout=10.0):
    """Wait until every email a test started in the background has been handed over (a sign-in sends its receipt
    after the answer; through the email-settings gate that takes a moment longer), so none lands in the next test's
    outbox. The mail pool takes tasks in order: once all of its threads wait here, everything queued before is done."""
    n = mailer._pool._max_workers
    barrier = threading.Barrier(n + 1, timeout=timeout)
    for _ in range(n):
        mailer._pool.submit(barrier.wait)
    barrier.wait()


def client(app, ip="10.1.0.1"):
    return TestClient(app, client=(ip, 50000))


def send(app, email, ip="10.1.0.1"):
    return client(app, ip).post(SEND, json={"email": email}, headers=H)


def code_from(msg):
    subject = msg["Subject"]
    assert subject.endswith(" is your Candihub sign-in code"), subject
    return subject.split(" ", 1)[0]


def cooldown_over():
    with engine.begin() as conn:
        conn.execute(text("UPDATE rate_limit_hits SET at = at - interval '61 seconds' WHERE bucket = 'login_code_cooldown'"))


def stored(email):
    with engine.connect() as conn:
        return conn.execute(text("SELECT code_hash, attempts, expires_at > now() AS live FROM login_codes WHERE email = :e"),
                            {"e": email}).first()


# ---------------------------------------------------------------- schema and availability

def test_migration_creates_the_codes_table(app):
    with engine.connect() as conn:
        cols = {r[0] for r in conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'login_codes'"))}
        uniq = conn.execute(text("SELECT count(*) FROM pg_indexes WHERE tablename = 'login_codes' AND indexdef ILIKE '%UNIQUE%(email)%'")).scalar_one()
    assert cols == {"id", "email", "code_hash", "expires_at", "attempts", "created_at"} and uniq == 1


def test_the_option_is_offered_when_mail_is_set_up(app, outbox):
    assert client(app).get(SEND).json() == {"available": True}


def test_without_a_mail_server_it_is_hidden_in_production(app, outbox, monkeypatch):
    monkeypatch.setattr(get_settings(), "environment", "production")
    with session_scope() as db:
        mailer.remove(db, None)
    assert client(app).get(SEND).json() == {"available": False}
    r = send(app, ALEX)
    assert r.status_code == 503 and r.json()["code"] == "LOGIN_CODE_UNAVAILABLE"
    assert outbox.settle() == []


def test_the_off_switch_refuses_both_routes(app, outbox, monkeypatch):
    monkeypatch.setattr(get_settings(), "sign_in_code_enabled", False)
    assert client(app).get(SEND).json() == {"available": False}
    assert send(app, ALEX).status_code == 503
    r = client(app).post(VERIFY, json={"email": ALEX, "code": "123456"}, headers=H)
    assert r.status_code == 503 and r.json()["code"] == "LOGIN_CODE_UNAVAILABLE"


# ---------------------------------------------------------------- send

def test_the_same_answer_for_every_address(app, outbox):
    bodies = {}
    for email in (ALEX, "nobody@example.com", OFF):
        r = send(app, email)
        assert r.status_code == 202
        bodies[email] = r.json()
    assert bodies[ALEX] == {"email": ALEX, "resendIn": 60, "expiresIn": 600}
    assert bodies["nobody@example.com"] == {"email": "nobody@example.com", "resendIn": 60, "expiresIn": 600}
    assert bodies[OFF] == {"email": OFF, "resendIn": 60, "expiresIn": 600}
    msgs = outbox.settle()
    assert [m["To"] for m in msgs] == [ALEX]  # only the active account gets an email
    assert stored("nobody@example.com") is None and stored(OFF) is None  # and no account is ever created
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM users WHERE email = 'nobody@example.com'")).scalar_one() == 0


def test_the_code_email(app, outbox):
    send(app, "  Alex.Morgan@EXAMPLE.com ")
    (msg,) = outbox.wait_for(1)
    code = code_from(msg)
    assert msg["To"] == ALEX and msg["From"] == "Candihub <no-reply@example.com>"
    body = msg.get_body(("plain",)).get_content()
    assert code in body and "Nobody will ever ask you for this code" in body and "expires in 10 minutes" in body
    assert "Sent because somebody asked for a sign-in code for this address" in body
    html = msg.get_body(("html",)).get_content()
    assert " ".join(code) in html and "Enter this code to sign in. It expires in 10 minutes." in html
    row = stored(ALEX)
    assert row.code_hash == login_code.hash_code(code) and code not in row.code_hash and row.attempts == 0 and row.live


def test_a_new_code_replaces_the_old_one(app, outbox):
    send(app, ALEX)
    first = code_from(outbox.wait_for(1)[0])
    cooldown_over()
    send(app, ALEX)
    second = code_from(outbox.wait_for(2)[1])
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM login_codes WHERE email = :e"), {"e": ALEX}).scalar_one() == 1
    if first != second:
        r = client(app).post(VERIFY, json={"email": ALEX, "code": first}, headers=H)
        assert r.status_code == 401
    assert client(app).post(VERIFY, json={"email": ALEX, "code": second}, headers=H).status_code == 200


def test_one_code_a_minute_for_every_address(app, outbox):
    for email in (ALEX, "made.up@example.com"):
        assert send(app, email).status_code == 202
        r = send(app, email)
        assert r.status_code == 429 and r.json()["code"] == "LOGIN_CODE_COOLDOWN"
        assert r.json()["detail"].startswith("Wait ") and r.json()["detail"].endswith(" seconds before asking for another code.")
        assert 1 <= int(r.headers["Retry-After"]) <= 60


def test_five_codes_an_hour_per_address(app, outbox):
    for _ in range(5):
        assert send(app, "made.up@example.com").status_code == 202
        cooldown_over()
    r = send(app, "made.up@example.com")
    assert r.status_code == 429 and r.json()["code"] == "LOGIN_CODE_LIMIT"
    assert r.json()["detail"] == login_code.HOURLY
    assert send(app, "another@example.com").status_code == 202  # other addresses are unaffected


def test_invalid_input_is_refused(app, outbox):
    r = send(app, "not-an-email")
    assert r.status_code == 400 and r.json() == {"detail": "Enter a valid email address.", "code": "VALIDATION_ERROR"}
    assert client(app).post(SEND, json={"email": ALEX, "extra": 1}, headers=H).status_code == 422
    assert client(app).post(SEND, json={}, headers=H).status_code == 422


# ---------------------------------------------------------------- verify

def _code_for(app, outbox, email=ALEX, n=1):
    send(app, email)
    return code_from(outbox.wait_for(n)[n - 1])


def test_a_correct_code_signs_in_exactly_like_a_password(app, outbox):
    code = _code_for(app, outbox)
    c = client(app)
    r = c.post(VERIFY, json={"email": ALEX.upper(), "code": code, "rememberMe": False}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == ALEX and r.json()["role"] == "recruiter"
    assert c.get("/api/auth/me").json()["email"] == ALEX  # a real session
    # The same cookie the password sign-in sets
    pw = client(app, "10.1.0.2").post("/api/auth/login", json={"email": SAM, "password": PW}, headers=H)
    flags = lambda h: sorted(p.strip().split("=")[0].lower() for p in h.split(";")[1:])  # noqa: E731
    assert flags(r.headers["set-cookie"]) == flags(pw.headers["set-cookie"])
    with engine.connect() as conn:
        stamp = conn.execute(text("SELECT last_login_at FROM users WHERE email = :e"), {"e": ALEX}).scalar_one()
        method = conn.execute(text("SELECT details->>'method' FROM audit_logs WHERE action = 'auth.login' ORDER BY id DESC LIMIT 1 OFFSET 1")).scalar_one()
    assert stamp is not None and method == "email_code"
    assert stored(ALEX) is None  # used up


def test_the_receipt_email(app, outbox):
    code = _code_for(app, outbox)
    client(app, "203.0.113.7").post(VERIFY, json={"email": ALEX, "code": code}, headers=H)
    receipt = outbox.wait_for(2)[1]
    assert receipt["Subject"] == "You signed in to Candihub with an email code" and receipt["To"] == ALEX
    body = receipt.get_body(("plain",)).get_content()
    assert "instead of the password" in body and "From: 203.0.113.7" in body and "When: " in body
    assert "If this was you, there is nothing to do." in body


def test_a_wrong_code_is_refused_and_counted(app, outbox):
    code = _code_for(app, outbox)
    wrong = "000000" if code != "000000" else "111111"
    r = client(app).post(VERIFY, json={"email": ALEX, "code": wrong}, headers=H)
    assert r.status_code == 401 and r.json() == {"detail": login_code.INVALID, "code": "INVALID_LOGIN_CODE"}
    assert stored(ALEX).attempts == 1
    assert client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H).status_code == 200


def test_five_wrong_codes_burn_it(app, outbox):
    code = _code_for(app, outbox)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert client(app).post(VERIFY, json={"email": ALEX, "code": wrong}, headers=H).status_code == 401
    r = client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H)
    assert r.status_code == 429 and r.json() == {"detail": login_code.EXHAUSTED, "code": "LOGIN_CODE_ATTEMPTS_EXHAUSTED"}
    assert client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H).status_code == 401  # gone
    cooldown_over()
    new = _code_for(app, outbox, n=2)
    assert client(app).post(VERIFY, json={"email": ALEX, "code": new}, headers=H).status_code == 200


def test_an_expired_code_is_refused(app, outbox):
    code = _code_for(app, outbox)
    with engine.begin() as conn:
        conn.execute(text("UPDATE login_codes SET expires_at = now() - interval '1 second'"))
    r = client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H)
    assert r.status_code == 401 and r.json()["detail"] == login_code.INVALID
    assert stored(ALEX) is None  # deleted when read


def test_a_code_works_once(app, outbox):
    code = _code_for(app, outbox)
    assert client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H).status_code == 200
    r = client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H)
    assert r.status_code == 401 and r.json()["code"] == "INVALID_LOGIN_CODE"


def test_two_tabs_cannot_both_use_a_code(app, outbox):
    code = _code_for(app, outbox)

    def go(i):
        return client(app, f"10.2.0.{i}").post(VERIFY, json={"email": ALEX, "code": code}, headers=H).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(go, range(6)))
    assert codes.count(200) == 1 and codes.count(401) == 5


def test_never_sent_gets_the_same_answer(app, outbox):
    r = client(app).post(VERIFY, json={"email": "nobody@example.com", "code": "123456"}, headers=H)
    assert r.status_code == 401 and r.json() == {"detail": login_code.INVALID, "code": "INVALID_LOGIN_CODE"}


def test_a_switched_off_account_is_not_signed_in(app, outbox):
    code = _code_for(app, outbox)
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false WHERE email = :e"), {"e": ALEX})
    c = client(app)
    r = c.post(VERIFY, json={"email": ALEX, "code": code}, headers=H)
    assert r.status_code == 401 and "set-cookie" not in r.headers
    assert c.get("/api/auth/me").status_code == 401


def test_code_shape_and_extra_keys_are_refused(app, outbox):
    for bad in ("12345", "1234567", "12a456", ""):
        r = client(app).post(VERIFY, json={"email": ALEX, "code": bad}, headers=H)
        assert r.status_code == 400 and r.json()["detail"] == "Enter the 6-digit code from your email.", bad
    assert client(app).post(VERIFY, json={"email": ALEX, "code": "123456", "admin": True}, headers=H).status_code == 422


def test_leading_zeros_work(app, outbox, monkeypatch):
    monkeypatch.setattr(login_code, "mint", lambda: "000123")
    send(app, ALEX)
    assert code_from(outbox.wait_for(1)[0]) == "000123"
    assert client(app).post(VERIFY, json={"email": ALEX, "code": "000123"}, headers=H).status_code == 200


def test_guessing_from_one_network_hits_the_route_limit(app, outbox):
    for i in range(30):
        client(app, "10.3.0.1").post(VERIFY, json={"email": ALEX, "code": f"{i:06d}"}, headers=H)
    r = client(app, "10.3.0.1").post(VERIFY, json={"email": ALEX, "code": "123456"}, headers=H)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"


def test_the_password_still_works_after_a_code_sign_in(app, outbox):
    code = _code_for(app, outbox)
    c = client(app)
    assert c.post(VERIFY, json={"email": ALEX, "code": code}, headers=H).status_code == 200
    c.post("/api/auth/logout", headers=H)
    assert client(app, "10.1.0.9").post("/api/auth/login", json={"email": ALEX, "password": PW}, headers=H).status_code == 200


# ---------------------------------------------------------------- mail failures and development

def test_a_failing_mail_server_does_not_change_the_answer(app, outbox, monkeypatch, caplog):
    monkeypatch.setattr(get_settings(), "environment", "production")
    outbox.fail = OSError("connection refused")
    with caplog.at_level(logging.ERROR, logger="ats"):
        r = send(app, ALEX)
        time.sleep(0.5)
    assert r.status_code == 202 and r.json()["resendIn"] == 60
    logged = " ".join(rec.getMessage() for rec in caplog.records)
    assert "could not be sent" in logged
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM login_codes")).scalar_one() == 1
    # The code itself is never logged in production
    assert not any(rec.getMessage().rstrip().split()[-1].isdigit() and len(rec.getMessage().split()[-1]) == 6 for rec in caplog.records)


def test_development_without_a_mail_server_logs_the_code(app, outbox, caplog):
    with session_scope() as db:
        mailer.remove(db, None)
    with caplog.at_level(logging.WARNING, logger="ats"):
        assert send(app, ALEX).status_code == 202
    line = next(rec.getMessage() for rec in caplog.records if login_code.DEV_TAG in rec.getMessage())
    code = line.split(" is ")[1].split()[0]
    assert len(code) == 6 and code.isdigit()
    assert client(app).post(VERIFY, json={"email": ALEX, "code": code}, headers=H).status_code == 200


# ---------------------------------------------------------------- Settings → Outgoing email

def _admin(app):
    c = client(app, "10.4.0.1")
    assert c.post("/api/auth/login", json={"email": ADMIN, "password": PW}, headers=H).status_code == 200
    return c


def test_mail_settings_are_super_admin_only(app, outbox):
    rec = client(app, "10.4.0.2")
    rec.post("/api/auth/login", json={"email": SAM, "password": PW}, headers=H)
    assert rec.get("/api/settings/email").status_code == 403
    assert rec.put("/api/settings/email", json=SMTP, headers=H).status_code == 403
    assert client(app).get("/api/settings/email").status_code == 401


def test_the_password_is_never_returned_and_is_stored_encrypted(app, outbox):
    c = _admin(app)
    r = c.get("/api/settings/email")
    assert r.status_code == 200 and r.json()["configured"] is True and r.json()["has_password"] is True
    assert "app-password" not in r.text
    with engine.connect() as conn:
        raw = conn.execute(text("SELECT row_to_json(s)::text FROM smtp_servers s")).scalars().all()
    assert raw and not any("app-password" in r for r in raw)  # featureos:multi-smtp@1.0.0: one row per server


def test_saving_checks_the_server_first(app, outbox):
    c = _admin(app)
    outbox.fail = mailer.MailError("The mail server rejected the username or password")
    r = c.put("/api/settings/email", json={**SMTP, "password": "wrong"}, headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "The mail server rejected the username or password"
    outbox.fail = None
    r = c.put("/api/settings/email", json={**SMTP, "host": "mail.example.org", "password": ""}, headers=H)
    assert r.status_code == 200 and r.json()["host"] == "mail.example.org" and outbox.checks == 1
    assert outbox.settle(0.1) == []  # a check sends nothing
    with session_scope() as db:
        assert mailer.load(db).password == "app-password"  # empty field kept the saved password


def test_the_test_email_goes_to_the_super_admin(app, outbox):
    r = _admin(app).post("/api/settings/email/test", headers=H)
    assert r.status_code == 200 and r.json()["sent_to"] == ADMIN
    (msg,) = outbox.settle(0.1)
    assert msg["To"] == ADMIN and msg["Subject"] == "Candihub test email"


def test_removing_the_mail_server(app, outbox, monkeypatch):
    c = _admin(app)
    r = c.delete("/api/settings/email", headers=H)
    assert r.status_code == 200 and r.json()["configured"] is False
    monkeypatch.setattr(get_settings(), "environment", "production")
    assert client(app).get(SEND).json() == {"available": False}


def test_unencrypted_smtp_is_refused_in_production(app, outbox, monkeypatch):
    monkeypatch.setattr(get_settings(), "environment", "production")
    r = _admin(app).put("/api/settings/email", json={**SMTP, "security": "none", "port": 25}, headers=H)
    assert r.status_code == 400 and "only allowed in development" in r.json()["detail"]
