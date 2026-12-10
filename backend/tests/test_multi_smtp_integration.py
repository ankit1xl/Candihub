# featureos:multi-smtp@1.0.0
"""Outgoing email through several servers, end to end against PostgreSQL: the routes and who may use them, the
sending order, checks and tests, the simulator, the activity history, real failover with its history, the scheduled
jobs and the migration of the single server saved before.

The SMTP connection is replaced by a stand-in (mailer.set_transport) that answers per host, and DNS by a fixed
resolver (mailer.set_resolver), so nothing leaves this computer.
"""

import os
import re
import smtplib
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import crypto, mail_servers, mailer  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from tests.dbkit import engine, member  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
SUPER = "super@example.com"
DEV = "dev@example.com"
REC = "rec@example.com"
EMP = "emp@example.com"
BASE = "/api/settings/email"


def server(n, **kw):
    return {"name": f"Relay {n}", "provider": "CUSTOM", "host": f"smtp{n}.example.com", "port": 587,
            "encryption": "STARTTLS", "username": f"mailer{n}@example.com", "password": f"secret-pass-{n}",
            "fromName": "Candihub", "fromEmail": f"no-reply{n}@example.com", **kw}


class Relay:
    """Stands in for every SMTP server: per host it delivers, or raises what it was told to."""

    def __init__(self):
        self.lock = threading.Lock()
        self.fail: dict[str, Exception] = {}
        self.sent: list[tuple[str, object]] = []
        self.checks: list[str] = []
        self.calls = 0

    def __call__(self, cfg, msg):
        with self.lock:
            self.calls += 1
        if cfg.host in self.fail:
            raise self.fail[cfg.host]
        with self.lock:
            (self.checks.append(cfg.host) if msg is None else self.sent.append((cfg.host, msg)))

    def wait_sent(self, n, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if len(self.sent) >= n:
                    return list(self.sent)
            time.sleep(0.02)
        raise AssertionError(f"expected {n} emails, got {len(self.sent)}")


def _add(email, role):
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
    _add(SUPER, "super_admin")
    _add(DEV, "developer")
    _add(REC, "recruiter")
    _add(EMP, "employee")
    return fastapi_app


@pytest.fixture
def relay(app, monkeypatch):
    r = Relay()
    mailer.set_transport(r)
    mailer.set_resolver(lambda host: ["127.0.0.1"] if host == "localhost" else ["93.184.215.14"])
    monkeypatch.setattr(get_settings(), "environment", "production")
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM smtp_events"))
        conn.execute(text("DELETE FROM smtp_servers"))
        conn.execute(text("DELETE FROM rate_limit_hits"))
        conn.execute(text("DELETE FROM app_meta WHERE key LIKE 'smtp_%'"))
    mailer.invalidate()
    yield r
    mailer.set_transport(None)
    mailer.set_resolver(None)
    mailer.invalidate()


def login(app, email=SUPER):
    c = TestClient(app, client=("10.9.0.1", 50000))
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def su(app, relay):
    return login(app)


def add(c, n, **kw):
    r = c.post(f"{BASE}/servers", json=server(n, **kw), headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def events(c, filter_="all"):
    return c.get(f"{BASE}/events", params={"filter": filter_}).json()


# ---------------------------------------------------------------- schema and the migrated server
def test_the_tables_exist(app):
    with engine.connect() as conn:
        cols = {r[0] for r in conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name = 'smtp_servers'"))}
    assert {"name", "priority", "enabled", "provider", "host", "port", "security", "username", "password_enc",
            "from_email", "from_name", "last_success_at", "last_failure_at", "last_error", "consecutive_failures"} <= cols


def test_the_single_server_saved_before_becomes_the_primary(app, relay):
    sql = Path(mailer.__file__).resolve().parents[1].joinpath("migrations", "018_smtp_servers.sql").read_text(encoding="utf-8")
    copy = sql[sql.index("INSERT INTO smtp_servers"):]
    enc = crypto.encrypt("old-app-password")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO app_settings (key, value) VALUES ('smtp_settings', CAST(:v AS jsonb)) "
                          "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"),
                     {"v": '{"host": "SMTP.Gmail.com", "port": 465, "security": "ssl", "username": "me@example.com", '
                           f'"password_enc": "{enc}", "from_email": "me@example.com", "from_name": "Hiring", '
                           '"checked_at": "2026-12-01T10:00:00+00:00", "updated_at": "2026-12-01T10:00:00+00:00"}'})
        conn.exec_driver_sql(copy)
        conn.exec_driver_sql(copy)  # idempotent: only into an empty table
        rows = conn.execute(text("SELECT name, priority, enabled, provider, host, port, security, from_name, "
                                 "last_success_at IS NOT NULL FROM smtp_servers")).all()
        conn.execute(text("DELETE FROM app_settings WHERE key = 'smtp_settings'"))
    assert rows == [("Main server", 10, True, "GMAIL", "smtp.gmail.com", 465, "ssl", "Hiring", True)]
    mailer.invalidate()
    with engine.connect() as conn:
        from sqlalchemy.orm import Session

        with Session(conn) as db:
            assert mailer.load(db).password == "old-app-password"


# ---------------------------------------------------------------- who may use it
@pytest.mark.parametrize("who", [DEV, REC, EMP])
def test_only_the_super_admin(app, relay, who):
    c = login(app, who)
    for method, path in [("get", "/servers"), ("get", "/providers"), ("get", "/capabilities"), ("get", "/events"),
                         ("post", "/servers"), ("patch", "/servers/1"), ("delete", "/servers/1"),
                         ("post", "/servers/1/check"), ("post", "/servers/1/test"), ("post", "/servers/test"),
                         ("put", "/servers/order"), ("post", "/simulate")]:
        r = getattr(c, method)(BASE + path, **({"json": {}} if method in ("post", "patch", "put") else {}), headers=H)
        assert r.status_code == 403, (method, path, r.status_code)
    assert TestClient(app).get(f"{BASE}/servers").status_code == 401


def test_the_presets_are_served(su):
    p = {x["id"]: x for x in su.get(f"{BASE}/providers").json()}
    assert len(p) == 10 and p["MAILTRAP"]["port"] == 2525 and p["SES"]["regions"][0]["host"] == "email-smtp.us-east-1.amazonaws.com"
    assert p["CUSTOM"]["host"] is None and su.get(f"{BASE}/capabilities").json()["encryptionAvailable"] is True


# ---------------------------------------------------------------- create, edit, delete
def test_adding_checks_first_and_never_returns_the_password(su, relay):
    s = add(su, 1)
    assert s["status"] == "WORKING" and s["position"] == 1 and s["priority"] == 10 and s["hasPassword"] is True
    assert relay.checks == ["smtp1.example.com"] and relay.sent == []  # a check sends nothing
    listed = su.get(f"{BASE}/servers")
    assert "secret-pass-1" not in listed.text and "password_enc" not in listed.text
    with engine.connect() as conn:
        assert "secret-pass-1" not in conn.execute(text("SELECT password_enc FROM smtp_servers")).scalar_one()
    second = add(su, 2)
    assert second["priority"] == 20 and second["position"] == 2
    ev = events(su)["items"]
    assert [e["type"] for e in ev] == ["SETTINGS", "SETTINGS"] and "secret-pass" not in str(ev)


def test_a_failed_check_saves_nothing(su, relay):
    relay.fail["smtp1.example.com"] = smtplib.SMTPAuthenticationError(535, b"5.7.8 Bad credentials secret-pass-1")
    r = su.post(f"{BASE}/servers", json=server(1), headers=H)
    body = r.json()
    assert r.status_code == 400 and body["code"] == "CHECK_FAILED" and body["failedStep"] == "sign_in"
    assert body["classification"] == "SERVER_FATAL" and "secret-pass-1" not in r.text and "[redacted]" in body["reason"]
    assert su.get(f"{BASE}/servers").json() == []


def test_validation_lands_on_fields(su):
    r = su.post(f"{BASE}/servers", json=server(1, host="smtp://x.example.com", port="99999", fromEmail="nope"), headers=H)
    b = r.json()
    assert r.status_code == 400 and b["code"] == "VALIDATION_FAILED" and set(b["fields"]) == {"host", "port", "fromEmail"}
    assert b["detail"] == "3 fields need attention before this server can be saved."
    assert su.post(f"{BASE}/servers", json={**server(1), "colour": "red"}, headers=H).status_code == 422  # strict body


def test_duplicates_are_refused_but_two_accounts_of_one_provider_are_fine(su):
    add(su, 1, host="smtp.gmail.com", provider="GMAIL")
    add(su, 2, host="smtp.gmail.com", provider="GMAIL")
    r = su.post(f"{BASE}/servers", json=server(3, host="SMTP.gmail.com", username="mailer1@example.com"), headers=H)
    assert r.status_code == 409 and r.json()["code"] == "SMTP_SERVER_DUPLICATE"
    assert r.json()["fields"]["username"].startswith("“Relay 1” already uses this host, port and username")


def test_no_encryption_and_private_hosts(su, monkeypatch):
    r = su.post(f"{BASE}/servers", json=server(1, encryption="NONE"), headers=H)
    assert r.status_code == 400 and "only allowed in development" in r.json()["fields"]["encryption"]
    mailer.set_resolver(lambda host: ["10.0.0.7"])
    r = su.post(f"{BASE}/servers", json=server(1), headers=H)
    assert r.status_code == 400 and r.json()["fields"]["host"] == mailer.PRIVATE_HOST
    monkeypatch.setattr(get_settings(), "environment", "development")
    mailer.set_resolver(lambda host: ["127.0.0.1"] if host == "localhost" else ["93.184.215.14"])
    r = su.post(f"{BASE}/servers", json=server(1, encryption="NONE"), headers=H)
    assert r.status_code == 400 and r.json()["fields"]["encryption"] == mailer.NONE_NOT_LOCAL
    assert su.post(f"{BASE}/servers", json=server(1, host="localhost", encryption="NONE", port=1025), headers=H).status_code == 201


def test_editing_keeps_the_password_unless_the_host_changes(su, relay):
    s = add(su, 1)
    r = su.patch(f"{BASE}/servers/{s['id']}", json={"name": "Main relay", "password": ""}, headers=H)
    assert r.status_code == 200 and r.json()["name"] == "Main relay" and len(relay.checks) == 1  # no check for a name
    r = su.patch(f"{BASE}/servers/{s['id']}", json={"port": 2525}, headers=H)
    assert r.status_code == 200 and len(relay.checks) == 2  # a connection change is checked with the stored password
    r = su.patch(f"{BASE}/servers/{s['id']}", json={"host": "smtp9.example.com"}, headers=H)
    assert r.status_code == 400 and "only ever sent to the host it was saved for" in r.json()["fields"]["password"]
    r = su.patch(f"{BASE}/servers/{s['id']}", json={"host": "smtp9.example.com", "password": "new-pass-9"}, headers=H)
    assert r.status_code == 200 and r.json()["host"] == "smtp9.example.com"
    with engine.connect() as conn:
        assert crypto.decrypt(conn.execute(text("SELECT password_enc FROM smtp_servers")).scalar_one()) == "new-pass-9"


def test_activating_joins_the_end_and_deleting_keeps_history(su):
    a, b = add(su, 1), add(su, 2, enabled=False)
    assert b["position"] is None and b["status"] == "INACTIVE"
    c = add(su, 3)
    r = su.patch(f"{BASE}/servers/{b['id']}", json={"enabled": True}, headers=H)
    assert r.json()["position"] == 3 and r.json()["priority"] == 30
    assert su.delete(f"{BASE}/servers/{a['id']}", headers=H).status_code == 204
    names = [s["name"] for s in su.get(f"{BASE}/servers").json()]
    assert names == ["Relay 3", "Relay 2"]
    ev = events(su)["items"]
    assert ev[0]["detail"].startswith("Relay 1 (smtp1.example.com) was deleted; it was the Primary")
    assert su.delete(f"{BASE}/servers/{a['id']}", headers=H).status_code == 404
    assert c["id"]


# ---------------------------------------------------------------- the sending order
def test_order_renumbers_and_refuses_a_stale_list(su):
    a, b, c = add(su, 1), add(su, 2), add(su, 3)
    r = su.put(f"{BASE}/servers/order", json={"ids": [c["id"], a["id"], b["id"]]}, headers=H)
    assert r.status_code == 200 and [(s["name"], s["priority"], s["position"]) for s in r.json()] == \
        [("Relay 3", 10, 1), ("Relay 1", 20, 2), ("Relay 2", 30, 3)]
    assert "Relay 3 is now Primary" in events(su)["items"][0]["detail"]
    r = su.put(f"{BASE}/servers/order", json={"ids": [a["id"], b["id"]]}, headers=H)
    assert r.status_code == 409 and r.json()["code"] == "ORDER_STALE"
    r = su.put(f"{BASE}/servers/order", json={"ids": [a["id"], a["id"], b["id"]]}, headers=H)
    assert r.status_code == 400


def test_deactivating_the_primary_and_saving_the_order_is_one_step(su):
    a, b, c = add(su, 1), add(su, 2), add(su, 3)
    r = su.put(f"{BASE}/servers/order", json={"ids": [c["id"], b["id"]], "disableId": a["id"]}, headers=H)
    assert r.status_code == 200
    got = {s["name"]: (s["enabled"], s["position"]) for s in r.json()}
    assert got == {"Relay 3": (True, 1), "Relay 2": (True, 2), "Relay 1": (False, None)}
    # Relay 1 is already inactive: deactivating it again is a stale request and changes nothing
    r = su.put(f"{BASE}/servers/order", json={"ids": [b["id"]], "disableId": c["id"]}, headers=H)
    assert r.status_code == 200
    r = su.put(f"{BASE}/servers/order", json={"ids": [b["id"]], "disableId": a["id"]}, headers=H)
    assert r.status_code == 409 and [s["enabled"] for s in su.get(f"{BASE}/servers").json()].count(True) == 1


# ---------------------------------------------------------------- checks and tests
def test_a_check_writes_health_and_names_the_failed_step(su, relay):
    s = add(su, 1)
    relay.fail["smtp1.example.com"] = smtplib.SMTPAuthenticationError(535, b"Authentication failed")
    r = su.post(f"{BASE}/servers/{s['id']}/check", headers=H)
    b = r.json()
    assert r.status_code == 200 and b["ok"] is False and b["failedStep"] == "sign_in" and b["server"]["status"] == "FAILING"
    assert b["server"]["consecutiveFailures"] == 1
    relay.fail.clear()
    b = su.post(f"{BASE}/servers/{s['id']}/check", headers=H).json()
    assert b["ok"] is True and b["server"]["status"] == "WORKING" and b["server"]["consecutiveFailures"] == 0
    assert [e["ok"] for e in events(su, "tests_ok")["items"]] == [True]
    assert [e["ok"] for e in events(su, "tests_failed")["items"]] == [False]


def test_a_test_email_goes_through_that_server_only(su, relay):
    a = add(su, 1)
    b = add(su, 2, enabled=False)  # testing before switching it on is normal
    r = su.post(f"{BASE}/servers/{b['id']}/test", json={"to": "Pat@Example.com", "subject": "Hello"}, headers=H)
    assert r.status_code == 200 and r.json()["subject"] == "Hello" and r.json()["to"] == "pat@example.com"
    ((host, msg),) = relay.sent
    assert host == "smtp2.example.com" and msg["To"] == "pat@example.com" and a["id"]
    relay.fail["smtp2.example.com"] = smtplib.SMTPRecipientsRefused({"pat@example.com": (550, b"No such user")})
    r = su.post(f"{BASE}/servers/{b['id']}/test", json={"to": "pat@example.com"}, headers=H)
    assert r.status_code == 502 and r.json()["code"] == "EMAIL_SEND_FAILED" and r.json()["classification"] == "MESSAGE_FATAL"
    srv = {s["id"]: s for s in su.get(f"{BASE}/servers").json()}[b["id"]]
    assert srv["consecutiveFailures"] == 0  # a refused address is not the server's fault
    tests = [e for e in events(su)["items"] if e["type"] == "TEST_EMAIL"]
    assert [e["recipient"] for e in tests] == ["pat@example.com", "pat@example.com"]
    r = su.post(f"{BASE}/servers/{b['id']}/test", json={"to": "nope"}, headers=H)
    assert r.status_code == 400 and r.json()["fields"]["to"] == "That does not look like an email address."


def test_testing_unsaved_settings(su, relay):
    r = su.post(f"{BASE}/servers/test", json={**server(5, password=""), "to": "pat@example.com"}, headers=H)
    assert r.status_code == 400 and "a test cannot use the stored one" in r.json()["fields"]["password"]
    r = su.post(f"{BASE}/servers/test", json={**server(5), "to": "pat@example.com"}, headers=H)
    assert r.status_code == 200 and relay.sent[0][0] == "smtp5.example.com"
    (e,) = events(su)["items"]
    assert e["serverId"] is None and e["serverName"] == "Unsaved settings (smtp5.example.com:587)"
    assert su.get(f"{BASE}/servers").json() == []  # nothing saved


def test_tests_are_rate_limited(su):
    s = add(su, 1)
    for _ in range(10):
        assert su.post(f"{BASE}/servers/{s['id']}/test", json={"to": "pat@example.com"}, headers=H).status_code == 200
    r = su.post(f"{BASE}/servers/{s['id']}/test", json={"to": "pat@example.com"}, headers=H)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED" and "Too many test emails" in r.json()["detail"]


# ---------------------------------------------------------------- the simulator
def test_the_simulator_uses_the_saved_order_and_opens_no_connection(su, relay):
    a, b, c = add(su, 1), add(su, 2), add(su, 3)
    d = add(su, 4, enabled=False)
    calls = relay.calls
    r = su.post(f"{BASE}/simulate", json={"to": "pat@example.com", "outcomes": {str(a["id"]): "UNAVAILABLE_421",
                                                                               str(b["id"]): "AUTH_535"}}, headers=H)
    out = r.json()
    assert r.status_code == 200 and relay.calls == calls  # no socket
    assert out["result"] == "DELIVERED" and out["deliveredBy"] == c["id"]
    assert [(x["name"], x["classification"], x["next"]) for x in out["attempts"]] == \
        [("Relay 1", "TRANSIENT", "NEXT"), ("Relay 2", "SERVER_FATAL", "NEXT"), ("Relay 3", None, "DELIVERED")]
    assert out["verdict"]["title"] == "Delivered by Relay 3 (3rd in line)"
    assert out["verdict"]["body"].endswith("1 inactive server was skipped.") and out["skipped"] == [{"serverId": d["id"], "name": "Relay 4"}]
    health = {s["id"]: s["consecutiveFailures"] for s in su.get(f"{BASE}/servers").json()}
    assert set(health.values()) == {0}  # no health written
    r = su.post(f"{BASE}/simulate", json={"to": "pat@example.com", "outcomes": {str(a["id"]): "RECIPIENT_550"}}, headers=H)
    assert r.json()["result"] == "REJECTED" and len(r.json()["attempts"]) == 1
    r = su.post(f"{BASE}/simulate", json={"to": "pat@example.com", "outcomes": {str(d["id"]): "OK"}}, headers=H)
    assert r.status_code == 400  # not an active server
    sims = events(su, "simulations")
    assert sims["counts"]["simulations"] == 2 and sims["items"][0]["recipient"] == "pat@example.com"


def test_the_simulator_with_no_active_server(su):
    out = su.post(f"{BASE}/simulate", json={"to": "pat@example.com"}, headers=H).json()
    assert out["result"] == "NO_SERVERS" and out["verdict"]["title"] == "Not sent — there are no active servers"


# ---------------------------------------------------------------- real mail through the pool
def test_real_mail_fails_over_and_the_history_shows_it(su, relay):
    from app.services import login_code

    add(su, 1), add(su, 2)
    relay.fail["smtp1.example.com"] = ConnectionRefusedError(10061, "refused")
    login_code.send_receipt("alex@example.com", "10.0.0.1")
    ((host, msg),) = relay.wait_sent(1)
    assert host == "smtp2.example.com" and msg["From"] == "Candihub <no-reply2@example.com>"
    time.sleep(0.3)  # the history is written right after the send
    got = events(su, "failover")
    assert [e["type"] for e in got["items"]] == ["DELIVERED", "FAILOVER"]
    assert all(e["recipient"] is None for e in got["items"]) and "alex@example.com" not in str(got)
    srv = {s["name"]: s for s in su.get(f"{BASE}/servers").json()}
    assert srv["Relay 1"]["status"] == "FAILING" and srv["Relay 2"]["status"] == "WORKING"


def test_a_refused_recipient_is_not_retried_and_not_held_against_the_server(su, relay):
    add(su, 1), add(su, 2)
    relay.fail["smtp1.example.com"] = smtplib.SMTPRecipientsRefused({"x@example.com": (550, b"5.1.1 No such user")})
    with pytest.raises(mailer.SendFailure):
        mailer.send_now("x@example.com", "Hello", "t", "<p>h</p>")
    assert relay.sent == []
    srv = {s["name"]: s for s in su.get(f"{BASE}/servers").json()}
    assert srv["Relay 1"]["status"] == "WORKING" and srv["Relay 1"]["consecutiveFailures"] == 0
    (e,) = events(su, "failover")["items"]
    assert e["type"] == "DELIVERY_FAILED" and e["classification"] == "MESSAGE_FATAL"


def test_the_single_server_routes_still_work_on_the_primary(su, relay):
    add(su, 1), add(su, 2)
    st = su.get("/api/settings/email").json()
    assert st["configured"] is True and st["host"] == "smtp1.example.com"
    r = su.post("/api/settings/email/test", headers=H)
    assert r.status_code == 200 and relay.sent[-1][0] == "smtp1.example.com"
    assert su.delete("/api/settings/email", headers=H).json()["host"] == "smtp2.example.com"


# ---------------------------------------------------------------- activity paging
def test_events_page_with_a_cursor(su):
    s = add(su, 1)
    for i in range(5):
        su.patch(f"{BASE}/servers/{s['id']}", json={"name": f"Name {i}"}, headers=H)
    first = su.get(f"{BASE}/events", params={"limit": 4}).json()
    assert len(first["items"]) == 4 and first["counts"]["all"] == 6 and first["nextCursor"]
    rest = su.get(f"{BASE}/events", params={"limit": 4, "cursor": first["nextCursor"]}).json()
    assert len(rest["items"]) == 2 and rest["nextCursor"] is None and "counts" not in rest
    assert su.get(f"{BASE}/events", params={"filter": "bogus"}).status_code == 400


# ---------------------------------------------------------------- jobs
def _age(name, minutes):
    with engine.begin() as conn:
        conn.execute(text("UPDATE smtp_servers SET last_success_at = now() - make_interval(mins => :m) WHERE name = :n"),
                     {"m": minutes, "n": name})


def test_the_health_check_skips_busy_servers_and_records_only_changes(su, relay):
    add(su, 1), add(su, 2), add(su, 3, enabled=False)
    _age("Relay 1", 30)  # idle; Relay 2 was just checked on save; Relay 3 is inactive
    relay.fail["smtp1.example.com"] = TimeoutError("timed out")
    relay.checks.clear()
    out = mail_servers.run_due()
    assert out["health"] == 1 and relay.checks == []  # Relay 1 failed (raised), so no check recorded as passed
    srv = {s["name"]: s for s in su.get(f"{BASE}/servers").json()}
    assert srv["Relay 1"]["status"] == "FAILING"
    checks = [e for e in events(su)["items"] if e["type"] == "CONNECTION_CHECK"]
    assert len(checks) == 1 and checks[0]["detail"].startswith("Scheduled check:")
    assert mail_servers.run_due()["health"] is None  # not due again for 15 minutes
    with engine.begin() as conn:  # due again, still failing: health is written, no new event
        conn.execute(text("UPDATE app_meta SET value = :v WHERE key = 'smtp_health_last'"),
                     {"v": (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()})
        conn.execute(text("UPDATE smtp_servers SET last_failure_at = now() - interval '20 minutes'"))
    assert mail_servers.run_due()["health"] == 1
    assert len([e for e in events(su)["items"] if e["type"] == "CONNECTION_CHECK"]) == 1


def test_the_health_check_can_be_switched_off(su, relay, monkeypatch):
    add(su, 1)
    _age("Relay 1", 30)
    monkeypatch.setattr(get_settings(), "smtp_health_check_enabled", False)
    assert mail_servers.run_due()["health"] is None


def test_cleanup_removes_only_old_history(su):
    add(su, 1)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO smtp_events (type, server_name, detail, created_at) "
                          "SELECT 'SETTINGS', 'Old', 'x', now() - interval '91 days' FROM generate_series(1, 2500)"))
    assert mail_servers.cleanup() == 2500
    assert events(su)["counts"]["all"] == 1


def test_cleanup_runs_once_a_day_after_quarter_past_three(su):
    local_tz = datetime.now().astimezone().tzinfo
    early = datetime.now(local_tz).replace(hour=2, minute=0)
    late = early.replace(hour=4)
    assert mail_servers.run_due(early)["cleanup"] is None
    assert mail_servers.run_due(late)["cleanup"] == 0
    assert mail_servers.run_due(late + timedelta(minutes=1))["cleanup"] is None


def test_no_plain_password_anywhere(su, relay):
    s = add(su, 1)
    relay.fail["smtp1.example.com"] = smtplib.SMTPAuthenticationError(535, b"user mailer1@example.com pass secret-pass-1")
    assert su.post(f"{BASE}/servers/{s['id']}/check", headers=H).json()["ok"] is False
    with engine.connect() as conn:
        dump = " ".join(str(r) for r in conn.execute(text("SELECT row_to_json(s)::text FROM smtp_servers s")).scalars())
        dump += " ".join(str(r) for r in conn.execute(text("SELECT row_to_json(e)::text FROM smtp_events e")).scalars())
        dump += " ".join(str(r) for r in conn.execute(text("SELECT details::text FROM audit_logs")).scalars())
    assert "secret-pass-1" not in dump
    assert not re.search(r"secret-pass", su.get(f"{BASE}/servers").text + su.get(f"{BASE}/events").text)
