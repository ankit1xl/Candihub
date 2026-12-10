# featureos:mail-summary@1.0.0
"""Email settings API, end to end against PostgreSQL (app/api/email_settings.py, app/services/email_settings.py):
what each role sees, saving with §10 applied to the schedule rows, the §16 checks with their exact messages, the
top admin's Default for everyone, recommended values, sent emails and their details, Try again, Send me a test with
its limit, the preview, and the read-only company view.

Tests that need the summary engine itself (email_summary.preview / send_test, email_delivery.retry) are skipped with
"needs email engine" while those modules are still placeholders. Mail goes to a capturing stand-in for the SMTP
server (mailer.set_transport); nothing leaves this computer.
"""

import dataclasses
import json
import os
import smtplib
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.security import hash_password  # noqa: E402
from app.services import email_delivery, email_kinds, email_prefs, email_summary, mailer  # noqa: E402
from app.services.email_schedule import Schedule, next_run, next_runs  # noqa: E402
from tests.dbkit import company_id, engine, member  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402

ENGINE_READY = "PLACEHOLDER" not in (email_summary.__doc__ or "") and "PLACEHOLDER" not in (email_delivery.__doc__ or "")
needs_engine = pytest.mark.skipif(not ENGINE_READY, reason="needs email engine")

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
SUPER = "super@example.com"
DEV = "dev@example.com"
REC = "rec@example.com"
EMP = "emp@example.com"
EMP2 = "emp2@example.com"
BASE = "/api/email-settings"
SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer@example.com",
        "password": "app-password", "from_email": "no-reply@example.com", "from_name": "Candihub"}

SETTINGS_KEYS = {"product", "email", "isTopAdmin", "timeZone", "hasOwnSettings", "kinds", "important"}
KIND_KEYS = {"key", "delivery", "frequency", "everyHours", "timeOfDay", "weekdays", "sendWhenEmpty", "name",
             "description", "group", "allowed", "recommended", "offForEveryone", "source", "nextRuns"}
SENT_KEYS = {"id", "kindKey", "kindName", "type", "subject", "periodStart", "periodEnd", "timeZone", "eventCount",
             "uniqueCount", "uniqueLabel", "status", "attempts", "maxAttempts", "scheduledFor", "sentAt", "createdAt",
             "to", "person"}
DETAIL_KEYS = SENT_KEYS | {"lastError", "skipReason", "nextAttemptAt", "columns", "events"}


class Outbox:
    """Stands in for the SMTP server: records every message, can be told to fail."""

    def __init__(self):
        self.messages = []
        self.fail = None
        self.lock = threading.Lock()

    def __call__(self, cfg, msg):
        if self.fail is not None:
            raise self.fail
        if msg is not None:
            with self.lock:
                self.messages.append(msg)

    def wait_for(self, n, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if len(self.messages) >= n:
                    return list(self.messages)
            time.sleep(0.02)
        raise AssertionError(f"expected {n} emails, got {len(self.messages)}")


def _add(email, role):
    with session_scope() as db:
        db.add(member(email=email, full_name=email.split("@")[0].title(), role=role, is_active=True,
                      password_hash=hash_password(PW)))


def uid(email):
    with engine.connect() as conn:
        return conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": email}).scalar_one()


def login(app, email, ip):
    c = TestClient(app, client=(ip, 50000))
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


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
    _add(EMP2, "employee")
    return fastapi_app


@pytest.fixture(scope="module")
def clients(app):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rate_limit_hits"))
    return {e: login(app, e, f"10.7.0.{i + 1}") for i, e in enumerate((SUPER, DEV, REC, EMP, EMP2))}


@pytest.fixture(autouse=True)
def clean(app):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM email_pref_queue"))
        conn.execute(text("DELETE FROM email_pref_events"))
        conn.execute(text("DELETE FROM email_pref_deliveries"))
        conn.execute(text("DELETE FROM email_pref_settings"))
        conn.execute(text("DELETE FROM email_pref_people"))
        conn.execute(text("DELETE FROM app_settings WHERE key = :k"), {"k": email_prefs.DEFAULT_KEY})
        conn.execute(text("DELETE FROM rate_limit_hits WHERE bucket = 'email_summary_test'"))
    yield


@pytest.fixture
def outbox(app):
    box = Outbox()
    mailer.set_transport(box)
    with session_scope() as db:
        mailer.save(db, SMTP, None)
    mailer.invalidate()
    yield box
    mailer.set_transport(None)
    mailer.invalidate()


def choice(key, delivery="IMMEDIATE", **kw):
    return {"key": key, "delivery": delivery, "frequency": "DAILY", "everyHours": 4, "timeOfDay": "18:00",
            "weekdays": [1, 2, 3, 4, 5], "sendWhenEmpty": False, **kw}


def save(c, kinds, tz="Asia/Kolkata", path=BASE):
    return c.put(path, json={"timeZone": tz, "kinds": kinds}, headers=H)


def _utc(row):
    """A stored row with its times in UTC (the test database answers in its own session zone)."""
    return SimpleNamespace(**{k: v.astimezone(timezone.utc) if isinstance(v, datetime) else v
                              for k, v in row._mapping.items()})


def rows(user_id):
    with engine.connect() as conn:
        return {r.kind_key: _utc(r) for r in conn.execute(text(
            "SELECT * FROM email_pref_settings WHERE user_id = :u ORDER BY kind_key"), {"u": user_id})}


def default_rows():
    with engine.connect() as conn:
        return {r.kind_key: r for r in conn.execute(text("SELECT * FROM email_pref_settings WHERE user_id IS NULL"))}


def audit_rows(action, after=0):
    """Entries of ``action`` newer than id ``after`` (audit rows are never deleted, so tests look at their own)."""
    with engine.connect() as conn:
        return conn.execute(text("SELECT id, user_id, entity_type, entity_id, details FROM audit_logs WHERE action = :a "
                                 "AND id > :n ORDER BY id"), {"a": action, "n": after}).all()


def last_audit_id():
    with engine.connect() as conn:
        return conn.execute(text("SELECT coalesce(max(id), 0) FROM audit_logs")).scalar_one()


def add_row(user_id, kind, delivery, is_own=False, period_start=None, next_run_at=None, flush_at=None, **kw):
    """A schedule row as the gate (is_own false) or an earlier save made it."""
    vals = {"frequency": "DAILY", "every_hours": 4, "time_of_day": "18:00", "weekdays": [1, 2, 3, 4, 5],
            "send_when_empty": False, **kw}
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO email_pref_settings (user_id, kind_key, delivery, frequency, every_hours, time_of_day, weekdays,"
            " send_when_empty, is_own, period_start, next_run_at, flush_at) VALUES (:u, :k, :d, :f, :h, :t,"
            " CAST(:w AS SMALLINT[]), :s, :o, :p, :n, :fl)"),
            {"u": user_id, "k": kind, "d": delivery, "f": vals["frequency"], "h": vals["every_hours"],
             "t": vals["time_of_day"], "w": vals["weekdays"], "s": vals["send_when_empty"], "o": is_own,
             "p": period_start, "n": next_run_at, "fl": flush_at})


def add_delivery(user_id, to, kind="auth.code_sign_in", type_="IMMEDIATE", status="SENT", subject=None, age_min=0,
                 tz=None, body=False):
    with engine.begin() as conn:
        return conn.execute(text(
            "INSERT INTO email_pref_deliveries (user_id, to_email, kind_key, type, status, subject, dedupe_key,"
            " created_at, time_zone, attempts, body_text, body_html, period_start, period_end, event_count)"
            " VALUES (:u, :to, :k, :t, :s, :sub, :dk, now() - make_interval(mins => :age), :tz, :att, :bt, :bh,"
            " now() - interval '1 day', now(), 0) RETURNING id"),
            {"u": user_id, "to": to, "k": kind, "t": type_, "s": status, "sub": subject or f"{kind} {status}",
             "dk": f"test:{user_id}:{kind}:{status}:{age_min}:{time.monotonic_ns()}", "age": age_min, "tz": tz,
             "att": 4 if status == "FAILED" else 1,
             "bt": "Hello" if body else None, "bh": "<p>Hello</p>" if body else None}).scalar_one()


def add_event(delivery_id, user_id, kind, actor=None, minutes_ago=0, details=None, subject_type=None, subject_id=None,
              link=None):
    with engine.begin() as conn:
        eid = conn.execute(text(
            "INSERT INTO email_pref_events (kind_key, occurred_at, actor_user_id, subject_type, subject_id, details,"
            " link_path, dedupe_key) VALUES (:k, now() - make_interval(mins => :m), :a, :st, :si, CAST(:d AS JSONB),"
            " :l, :dk) RETURNING id"),
            {"k": kind, "m": minutes_ago, "a": actor, "st": subject_type, "si": subject_id,
             "d": json.dumps(details or {}), "l": link, "dk": f"ev:{time.monotonic_ns()}"}).scalar_one()
        conn.execute(text("INSERT INTO email_pref_queue (event_id, user_id, kind_key, delivery_id) VALUES (:e, :u, :k, :d)"),
                     {"e": eid, "u": user_id, "k": kind, "d": delivery_id})
        return eid


def near(a, b, seconds=120):
    return abs((a - b).total_seconds()) <= seconds


# ---------------------------------------------------------------- what each role sees
def test_an_employee_sees_only_the_code_sign_in_receipt_and_the_important_emails(clients):
    r = clients[EMP].get(BASE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == SETTINGS_KEYS
    assert body["product"] == "Candihub" and body["email"] == EMP
    assert body["isTopAdmin"] is False and body["timeZone"] is None and body["hasOwnSettings"] is False
    assert [k["key"] for k in body["kinds"]] == ["auth.code_sign_in"]
    assert [k["key"] for k in body["important"]] == ["auth.sign_in_code", "export.ready"]
    assert all(set(i) == {"key", "name", "description"} for i in body["important"])
    k = body["kinds"][0]
    assert set(k) == KIND_KEYS
    assert k == {**k, "delivery": "IMMEDIATE", "source": "mode", "nextRuns": [], "frequency": "DAILY", "everyHours": 4,
                 "timeOfDay": "18:00", "weekdays": [1, 2, 3, 4, 5], "sendWhenEmpty": False, "offForEveryone": False,
                 "allowed": ["IMMEDIATE", "CONSOLIDATED", "DISABLED"], "recommended": "IMMEDIATE",
                 "name": "Sign-ins with an email code"}
    assert clients[REC].get(BASE).json()["kinds"][0]["key"] == "auth.code_sign_in"
    assert len(clients[REC].get(BASE).json()["kinds"]) == 1


def test_developer_and_super_admin_also_see_page_speed_alerts_all_on_now(clients):
    for email, top in ((DEV, False), (SUPER, True)):
        body = clients[email].get(BASE).json()
        assert [k["key"] for k in body["kinds"]] == ["auth.code_sign_in", "perf.alert"], email
        assert body["isTopAdmin"] is top
        assert all(k["delivery"] == "IMMEDIATE" and k["source"] == "mode" for k in body["kinds"])
    # GET stores nothing
    assert rows(uid(DEV)) == {}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM email_pref_people")).scalar() == 0


def test_save_three_changes_then_read_them_back(clients):
    c = clients[DEV]
    mark = last_audit_id()
    r = save(c, [choice("auth.code_sign_in", "DISABLED"),
                 choice("perf.alert", "CONSOLIDATED", frequency="WEEKLY", weekdays=[5, 1], timeOfDay="09:30",
                        sendWhenEmpty=True)], tz="Europe/Berlin")
    assert r.status_code == 200, r.text
    assert set(r.json()) == SETTINGS_KEYS
    body = c.get(BASE).json()
    assert body == r.json() | {"kinds": body["kinds"]}  # the save answers with what GET answers
    assert body["timeZone"] == "Europe/Berlin" and body["hasOwnSettings"] is True
    sign_in, perf = body["kinds"]
    assert sign_in["delivery"] == "DISABLED" and sign_in["source"] == "own" and sign_in["nextRuns"] == []
    assert perf["delivery"] == "CONSOLIDATED" and perf["frequency"] == "WEEKLY" and perf["weekdays"] == [1, 5]
    assert perf["timeOfDay"] == "09:30" and perf["sendWhenEmpty"] is True and perf["source"] == "own"
    runs = [datetime.fromisoformat(x.replace("Z", "+00:00")) for x in perf["nextRuns"]]
    assert len(runs) == 3 and runs == next_runs(Schedule("WEEKLY", 4, "09:30", (1, 5)), "Europe/Berlin",
                                                runs[0] - timedelta(seconds=1))
    assert all(x.endswith("Z") for x in perf["nextRuns"])
    stored = rows(uid(DEV))
    assert set(stored) == {"auth.code_sign_in", "perf.alert"} and all(r.is_own for r in stored.values())
    # one audit entry naming the changed kinds only, no address or zone
    (entry,) = audit_rows("email_settings.saved", mark)
    assert entry.user_id == uid(DEV) and entry.entity_type == "email_settings" and entry.entity_id == str(uid(DEV))
    assert set(entry.details["kinds"]) == {"auth.code_sign_in", "perf.alert"}
    assert entry.details["kinds"]["auth.code_sign_in"]["to"].startswith("Off")
    assert DEV not in json.dumps(entry.details) and "Berlin" not in json.dumps(entry.details)
    # saving the same again: stored once, nothing new on record
    assert save(c, [choice("auth.code_sign_in", "DISABLED"),
                    choice("perf.alert", "CONSOLIDATED", frequency="WEEKLY", weekdays=[1, 5], timeOfDay="09:30",
                           sendWhenEmpty=True)], tz="Europe/Berlin").status_code == 200
    assert len(rows(uid(DEV))) == 2 and len(audit_rows("email_settings.saved", mark)) == 1


def test_a_first_save_stores_every_kind_the_person_sees_even_when_not_sent(clients):
    r = save(clients[SUPER], [choice("perf.alert", "DISABLED")], tz="UTC")
    assert r.status_code == 200, r.text
    stored = rows(uid(SUPER))
    assert set(stored) == {"auth.code_sign_in", "perf.alert"} and all(x.is_own for x in stored.values())
    assert stored["auth.code_sign_in"].delivery == "IMMEDIATE" and stored["perf.alert"].delivery == "DISABLED"


def test_old_zone_names_are_stored_under_the_current_name(clients):
    assert save(clients[EMP], [choice("auth.code_sign_in")], tz="Asia/Calcutta").status_code == 200
    assert clients[EMP].get(BASE).json()["timeZone"] == "Asia/Kolkata"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT time_zone FROM email_pref_people WHERE user_id = :u"),
                            {"u": uid(EMP)}).scalar() == "Asia/Kolkata"


def test_next_runs_for_kolkata_daily_at_six_pm(clients):
    assert save(clients[EMP], [choice("auth.code_sign_in", "CONSOLIDATED")], tz="Asia/Kolkata").status_code == 200
    before = datetime.now(timezone.utc)
    (k,) = clients[EMP].get(BASE).json()["kinds"]
    runs = [datetime.fromisoformat(x.replace("Z", "+00:00")) for x in k["nextRuns"]]
    assert len(runs) == 3
    assert all(r.hour == 12 and r.minute == 30 and r.second == 0 for r in runs)  # 6:00 PM IST = 12:30 UTC
    assert runs[1] - runs[0] == timedelta(days=1) and runs[2] - runs[1] == timedelta(days=1)
    assert before - timedelta(minutes=5) < runs[0] <= before + timedelta(days=1)
    row = rows(uid(EMP))["auth.code_sign_in"]
    assert row.next_run_at == runs[0]


# ---------------------------------------------------------------- §16 checks
@pytest.mark.parametrize("change, field, message", [
    ({"frequency": "MONTHLY"}, "kinds.0.frequency", "Choose how often."),
    ({"frequency": None}, "kinds.0.frequency", "Choose how often."),
    ({"everyHours": 5}, "kinds.0.everyHours", "Choose 2, 3, 4, 6, 8 or 12 hours."),
    ({"everyHours": True}, "kinds.0.everyHours", "Choose 2, 3, 4, 6, 8 or 12 hours."),
    ({"timeOfDay": "18:10"}, "kinds.0.timeOfDay", "Choose a time."),
    ({"timeOfDay": "24:00"}, "kinds.0.timeOfDay", "Choose a time."),
    ({"timeOfDay": "6:00"}, "kinds.0.timeOfDay", "Choose a time."),
    ({"frequency": "WEEKLY", "weekdays": []}, "kinds.0.weekdays", "Choose at least one day."),
    ({"weekdays": [1, 1]}, "kinds.0.weekdays", "Choose at least one day."),
    ({"weekdays": [0]}, "kinds.0.weekdays", "Choose at least one day."),
    ({"weekdays": [8]}, "kinds.0.weekdays", "Choose at least one day."),
    ({"weekdays": "1,2"}, "kinds.0.weekdays", "Choose at least one day."),
    ({"delivery": "SOMETIMES"}, "kinds.0.delivery", "This email cannot be changed."),
    ({"key": "nothing.such"}, "kinds.0.key", "Unknown email."),
    ({"key": "perf.alert"}, "kinds.0.key", "Unknown email."),  # an employee cannot receive page speed alerts
    ({"sendWhenEmpty": "yes"}, "kinds.0.sendWhenEmpty", "Choose on or off."),
])
def test_each_field_is_checked_with_its_message(clients, change, field, message):
    r = save(clients[EMP], [{**choice("auth.code_sign_in", "CONSOLIDATED"), **change}])
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["code"] == "INVALID" and body["fields"] == {field: message} and body["detail"] == message
    assert rows(uid(EMP)) == {}  # nothing stored


def test_weekly_without_days_is_fine_when_not_on_summary(clients):
    r = save(clients[EMP], [choice("auth.code_sign_in", "IMMEDIATE", frequency="WEEKLY", weekdays=[])])
    assert r.status_code == 200, r.text
    assert r.json()["kinds"][0]["weekdays"] == []


@pytest.mark.parametrize("tz", ["Mars/Base", "", None, "localtime", "x" * 80, 5])
def test_the_time_zone_is_checked(clients, tz):
    r = save(clients[EMP], [choice("auth.code_sign_in")], tz=tz)
    assert r.status_code == 422 and r.json()["fields"] == {"timeZone": "Choose a time zone."}


def test_a_repeated_kind_and_a_malformed_body_are_refused(clients):
    r = save(clients[EMP], [choice("auth.code_sign_in"), choice("auth.code_sign_in", "DISABLED")])
    assert r.status_code == 422 and r.json()["fields"] == {"kinds.1.key": "Unknown email."}
    for bad in ([], "x", {"timeZone": "UTC"}, {"timeZone": "UTC", "kinds": "all"}, {"timeZone": "UTC", "kinds": [5]}):
        r = clients[EMP].put(BASE, json=bad, headers=H)
        assert r.status_code == 422 and r.json()["code"] == "INVALID", bad
    assert rows(uid(EMP)) == {}


def test_an_important_kind_cannot_be_changed(clients):
    r = save(clients[EMP], [choice("auth.code_sign_in"), choice("auth.sign_in_code", "DISABLED")])
    assert r.status_code == 409
    assert r.json() == {"detail": "This email cannot be changed.", "code": "NOT_ALLOWED",
                        "fields": {"kinds.1.key": "This email cannot be changed."}}
    assert save(clients[EMP], [choice("export.ready", "CONSOLIDATED")]).status_code == 409
    assert rows(uid(EMP)) == {}


def test_a_choice_the_kind_does_not_allow_is_refused(clients, monkeypatch):
    kind = email_kinds.KINDS["auth.code_sign_in"]
    narrow = dataclasses.replace(kind, allowed=("IMMEDIATE", "DISABLED"))
    monkeypatch.setattr(email_kinds, "CATALOGUE", tuple(narrow if k.key == kind.key else k for k in email_kinds.CATALOGUE))
    monkeypatch.setitem(email_kinds.KINDS, kind.key, narrow)
    r = save(clients[EMP], [choice("auth.code_sign_in", "CONSOLIDATED")])
    assert r.status_code == 409 and r.json()["code"] == "NOT_ALLOWED"
    assert r.json()["fields"] == {"kinds.0.delivery": "This email cannot be changed."}
    assert clients[EMP].get(BASE).json()["kinds"][0]["allowed"] == ["IMMEDIATE", "DISABLED"]
    assert save(clients[EMP], [choice("auth.code_sign_in", "DISABLED")]).status_code == 200


# ---------------------------------------------------------------- §10 through the rows
def test_now_to_summary_starts_the_period_and_plans_the_next_run(clients):
    t0 = datetime.now(timezone.utc)
    assert save(clients[EMP], [choice("auth.code_sign_in", "CONSOLIDATED")], tz="Asia/Kolkata").status_code == 200
    row = rows(uid(EMP))["auth.code_sign_in"]
    assert row.delivery == "CONSOLIDATED" and row.is_own and row.flush_at is None
    assert near(row.period_start, t0)
    assert row.next_run_at == next_run(Schedule(), "Asia/Kolkata", row.period_start)


def test_a_schedule_change_keeps_the_period_and_moves_the_next_run(clients):
    start = datetime.now(timezone.utc) - timedelta(hours=5)
    add_row(uid(EMP), "auth.code_sign_in", "CONSOLIDATED", is_own=True, period_start=start,
            next_run_at=start + timedelta(hours=10))
    assert save(clients[EMP], [choice("auth.code_sign_in", "CONSOLIDATED", frequency="EVERY_N_HOURS", everyHours=6)],
                tz="UTC").status_code == 200
    row = rows(uid(EMP))["auth.code_sign_in"]
    assert row.period_start == start and row.flush_at is None
    assert row.next_run_at.hour % 6 == 0 and row.next_run_at.minute == 0
    assert row.next_run_at == next_run(Schedule("EVERY_N_HOURS", 6), "UTC", row.updated_at)


def test_a_zone_change_moves_every_summary_of_the_person(clients):
    me = uid(DEV)
    start = datetime.now(timezone.utc) - timedelta(hours=3)
    assert save(clients[DEV], [choice("auth.code_sign_in", "CONSOLIDATED"), choice("perf.alert", "CONSOLIDATED")],
                tz="UTC").status_code == 200
    with engine.begin() as conn:
        conn.execute(text("UPDATE email_pref_settings SET period_start = :p WHERE user_id = :u"), {"p": start, "u": me})
    before = rows(me)
    assert all(r.next_run_at.hour == 18 for r in before.values())
    assert save(clients[DEV], [choice("auth.code_sign_in", "CONSOLIDATED"), choice("perf.alert", "CONSOLIDATED")],
                tz="Asia/Kolkata").status_code == 200
    after = rows(me)
    for key in before:
        assert after[key].period_start == start
        assert (after[key].next_run_at.hour, after[key].next_run_at.minute) == (12, 30)
    body = clients[DEV].get(BASE).json()
    assert all(k["nextRuns"][0].endswith("T12:30:00Z") for k in body["kinds"])


def test_a_zone_change_also_moves_a_summary_the_person_cannot_see_today(clients):
    me = uid(EMP)
    start = datetime.now(timezone.utc) - timedelta(hours=1)
    add_row(me, "perf.alert", "CONSOLIDATED", is_own=True, period_start=start,
            next_run_at=next_run(Schedule(), "UTC", start))  # kept from when they had the role
    assert save(clients[EMP], [choice("auth.code_sign_in")], tz="Asia/Kolkata").status_code == 200
    row = rows(me)["perf.alert"]
    assert row.period_start == start and (row.next_run_at.hour, row.next_run_at.minute) == (12, 30)
    assert row.delivery == "CONSOLIDATED"  # the choice is kept in case the role returns


def test_summary_to_now_or_off_owes_one_last_summary(clients):
    me = uid(DEV)
    start = datetime.now(timezone.utc) - timedelta(hours=2)
    for key in ("auth.code_sign_in", "perf.alert"):
        add_row(me, key, "CONSOLIDATED", is_own=True, period_start=start, next_run_at=start + timedelta(hours=8))
    t0 = datetime.now(timezone.utc)
    assert save(clients[DEV], [choice("auth.code_sign_in", "IMMEDIATE"), choice("perf.alert", "DISABLED")],
                tz="UTC").status_code == 200
    for key, delivery in (("auth.code_sign_in", "IMMEDIATE"), ("perf.alert", "DISABLED")):
        row = rows(me)[key]
        assert row.delivery == delivery and row.next_run_at is None
        assert row.period_start == start and near(row.flush_at, t0)


def test_summary_to_now_with_nothing_queued_owes_nothing(clients):
    # On Summary by default, but no event was ever queued: no row, so no last summary.
    assert save(clients[SUPER], [choice("auth.code_sign_in", "CONSOLIDATED"), choice("perf.alert", "CONSOLIDATED")],
                tz="UTC", path=f"{BASE}/default").status_code == 200
    assert save(clients[EMP], [choice("auth.code_sign_in", "IMMEDIATE")], tz="UTC").status_code == 200
    row = rows(uid(EMP))["auth.code_sign_in"]
    assert row.delivery == "IMMEDIATE" and row.flush_at is None and row.period_start is None and row.is_own


def test_back_to_summary_before_the_last_summary_went_out(clients):
    me = uid(EMP)
    start = datetime.now(timezone.utc) - timedelta(hours=2)
    add_row(me, "auth.code_sign_in", "CONSOLIDATED", is_own=True, period_start=start, next_run_at=None)
    assert save(clients[EMP], [choice("auth.code_sign_in", "IMMEDIATE")], tz="UTC").status_code == 200
    assert rows(me)["auth.code_sign_in"].flush_at is not None
    assert save(clients[EMP], [choice("auth.code_sign_in", "CONSOLIDATED")], tz="UTC").status_code == 200
    row = rows(me)["auth.code_sign_in"]
    assert row.flush_at is None and row.period_start == start and row.next_run_at is not None


def test_the_first_save_turns_the_row_made_from_the_default_into_the_persons_own(clients):
    me = uid(EMP)
    start = datetime.now(timezone.utc) - timedelta(hours=4)
    nxt = next_run(Schedule(), "UTC", start)
    add_row(me, "auth.code_sign_in", "CONSOLIDATED", is_own=False, period_start=start, next_run_at=nxt)
    with engine.connect() as conn:
        (before_id,) = conn.execute(text("SELECT id FROM email_pref_settings WHERE user_id = :u"), {"u": me}).one()
    assert save(clients[EMP], [choice("auth.code_sign_in", "CONSOLIDATED")], tz="UTC").status_code == 200
    stored = rows(me)
    assert len(stored) == 1
    row = stored["auth.code_sign_in"]
    assert row.id == before_id and row.is_own and row.period_start == start and row.next_run_at == nxt


def test_two_saves_at_once_store_one_row_per_kind(app):
    a, b = login(app, EMP2, "10.7.1.1"), login(app, EMP2, "10.7.1.2")
    out = []

    def go(c, d):
        out.append(save(c, [choice("auth.code_sign_in", d)], tz="UTC").status_code)

    ts = [threading.Thread(target=go, args=(c, d)) for c, d in ((a, "CONSOLIDATED"), (b, "DISABLED"))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == [200, 200]
    stored = rows(uid(EMP2))
    assert len(stored) == 1 and stored["auth.code_sign_in"].delivery in ("CONSOLIDATED", "DISABLED")


# ---------------------------------------------------------------- default for everyone
def test_only_the_top_admin_reaches_the_default(clients):
    for email in (DEV, REC, EMP):
        c = clients[email]
        for r in (c.get(f"{BASE}/default"), save(c, [choice("auth.code_sign_in")], path=f"{BASE}/default"),
                  c.get(f"{BASE}/recommended", params={"scope": "default"})):
            assert r.status_code == 403 and r.json()["code"] == "FORBIDDEN", (email, r.text)
    assert default_rows() == {}


def test_the_default_applies_to_people_without_their_own_settings_only(clients):
    su = clients[SUPER]
    mark = last_audit_id()
    body = su.get(f"{BASE}/default").json()
    assert set(body) == {"product", "timeZone", "peopleOnDefault", "kinds"}
    assert body["timeZone"] is None and body["peopleOnDefault"] == 5
    assert [k["key"] for k in body["kinds"]] == ["auth.code_sign_in", "perf.alert"]
    assert all(set(k) == KIND_KEYS and k["source"] == "mode" for k in body["kinds"])

    assert save(clients[DEV], [choice("auth.code_sign_in"), choice("perf.alert")], tz="UTC").status_code == 200
    assert su.get(f"{BASE}/default").json()["peopleOnDefault"] == 4

    r = save(su, [choice("auth.code_sign_in", "CONSOLIDATED", timeOfDay="09:00"), choice("perf.alert", "DISABLED")],
             tz="Asia/Calcutta", path=f"{BASE}/default")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["timeZone"] == "Asia/Kolkata" and body["peopleOnDefault"] == 4
    sign_in = body["kinds"][0]
    assert sign_in["delivery"] == "CONSOLIDATED" and sign_in["source"] == "default"
    assert sign_in["nextRuns"][0].endswith("T03:30:00Z")  # 9:00 AM in Kolkata
    assert set(default_rows()) == {"auth.code_sign_in", "perf.alert"}

    emp = clients[EMP2].get(BASE).json()
    assert emp["kinds"][0]["delivery"] == "CONSOLIDATED" and emp["kinds"][0]["source"] == "default"
    assert emp["kinds"][0]["nextRuns"][0].endswith("T03:30:00Z")  # the default's zone: theirs is unknown
    dev = clients[DEV].get(BASE).json()
    assert [k["delivery"] for k in dev["kinds"]] == ["IMMEDIATE", "IMMEDIATE"]
    assert all(k["source"] == "own" for k in dev["kinds"])

    (entry,) = audit_rows("email_settings.default_changed", mark)
    assert entry.user_id == uid(SUPER) and entry.entity_type == "email_settings" and entry.entity_id == "default"
    d = entry.details
    assert d["kinds"]["auth.code_sign_in"]["from"].startswith("Now") and d["kinds"]["perf.alert"]["to"].startswith("Off")
    assert d["kinds"]["auth.code_sign_in"]["to"] == "Summary; Daily at 9:00 AM"
    assert sorted(d["changed"]) == ["auth.code_sign_in", "perf.alert"] and d["peopleOnDefault"] == 4
    assert d["timeZone"] == {"from": None, "to": "Asia/Kolkata"}


def test_a_default_change_is_applied_to_the_rows_made_from_it(clients):
    su = clients[SUPER]
    start = datetime.now(timezone.utc) - timedelta(hours=6)
    assert save(su, [choice("auth.code_sign_in", "CONSOLIDATED"), choice("perf.alert", "CONSOLIDATED")], tz="UTC",
                path=f"{BASE}/default").status_code == 200
    # Rows the gate made when the first events were queued (is_own false), and one person's own row.
    add_row(uid(EMP), "auth.code_sign_in", "CONSOLIDATED", period_start=start, next_run_at=next_run(Schedule(), "UTC", start))
    add_row(uid(EMP2), "auth.code_sign_in", "CONSOLIDATED", period_start=start, next_run_at=next_run(Schedule(), "UTC", start))
    add_row(uid(REC), "auth.code_sign_in", "CONSOLIDATED", is_own=True, period_start=start,
            next_run_at=next_run(Schedule(), "UTC", start))
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO email_pref_people (user_id, time_zone, has_own_settings) VALUES (:u, 'UTC', true)"),
                     {"u": uid(REC)})
        conn.execute(text("INSERT INTO email_pref_people (user_id, time_zone) VALUES (:u, 'America/New_York')"),
                     {"u": uid(EMP2)})
    rec_before = rows(uid(REC))["auth.code_sign_in"]

    # Only the zone changes: people without a zone of their own move; others keep their times.
    assert save(su, [choice("auth.code_sign_in", "CONSOLIDATED"), choice("perf.alert", "CONSOLIDATED")],
                tz="Asia/Kolkata", path=f"{BASE}/default").status_code == 200
    emp_row, emp2_row = rows(uid(EMP))["auth.code_sign_in"], rows(uid(EMP2))["auth.code_sign_in"]
    assert (emp_row.next_run_at.hour, emp_row.next_run_at.minute) == (12, 30) and emp_row.period_start == start
    assert emp2_row.next_run_at.hour == 18 and emp2_row.period_start == start
    assert rows(uid(REC))["auth.code_sign_in"].next_run_at == rec_before.next_run_at

    # Summary → Now in the default: a last summary is owed for everyone on it; the own row is untouched.
    t0 = datetime.now(timezone.utc)
    assert save(su, [choice("auth.code_sign_in", "IMMEDIATE"), choice("perf.alert", "CONSOLIDATED")],
                tz="Asia/Kolkata", path=f"{BASE}/default").status_code == 200
    for who in (EMP, EMP2):
        row = rows(uid(who))["auth.code_sign_in"]
        assert not row.is_own and row.delivery == "IMMEDIATE" and row.next_run_at is None
        assert row.period_start == start and near(row.flush_at, t0)
    rec = rows(uid(REC))["auth.code_sign_in"]
    assert rec.delivery == "CONSOLIDATED" and rec.flush_at is None and rec.next_run_at == rec_before.next_run_at

    # Now → Summary in the default: a new period starts for them.
    t1 = datetime.now(timezone.utc)
    assert save(su, [choice("auth.code_sign_in", "CONSOLIDATED", frequency="HOURLY"), choice("perf.alert", "CONSOLIDATED")],
                tz="Asia/Kolkata", path=f"{BASE}/default").status_code == 200
    row = rows(uid(EMP))["auth.code_sign_in"]
    assert row.delivery == "CONSOLIDATED" and row.frequency == "HOURLY" and row.flush_at is None
    assert row.next_run_at == next_run(Schedule("HOURLY"), "Asia/Kolkata", row.updated_at)
    assert row.next_run_at.minute == 30 and near(row.next_run_at, t1, 3600)  # on the hour in Kolkata (UTC+5:30)


def test_the_default_is_checked_like_own_settings(clients):
    su = clients[SUPER]
    mark = last_audit_id()
    r = save(su, [choice("auth.code_sign_in", "CONSOLIDATED", everyHours=7)], path=f"{BASE}/default")
    assert r.status_code == 422 and r.json()["fields"] == {"kinds.0.everyHours": "Choose 2, 3, 4, 6, 8 or 12 hours."}
    r = save(su, [choice("auth.sign_in_code")], path=f"{BASE}/default")
    assert r.status_code == 409 and r.json()["code"] == "NOT_ALLOWED"
    assert default_rows() == {} and audit_rows("email_settings.default_changed", mark) == []


# ---------------------------------------------------------------- recommended
def test_recommended_values(clients):
    r = clients[EMP].get(f"{BASE}/recommended")
    assert r.status_code == 200
    assert r.json() == {"kinds": [choice("auth.code_sign_in", "IMMEDIATE")]}
    r = clients[SUPER].get(f"{BASE}/recommended", params={"scope": "default"})
    assert [k["key"] for k in r.json()["kinds"]] == ["auth.code_sign_in", "perf.alert"]
    assert all(set(k) == {"key", "delivery", "frequency", "everyHours", "timeOfDay", "weekdays", "sendWhenEmpty"}
               for k in r.json()["kinds"])
    assert clients[EMP].get(f"{BASE}/recommended", params={"scope": "everyone"}).status_code == 422
    assert rows(uid(EMP)) == {}


# ---------------------------------------------------------------- sent emails
@pytest.fixture
def sent_rows():
    emp, dev = uid(EMP), uid(DEV)
    ids = {
        "emp_sent": add_delivery(emp, EMP, status="SENT", subject="Candihub | You signed in", age_min=30),
        "emp_failed": add_delivery(emp, EMP, type_="CONSOLIDATED", status="FAILED", age_min=20, tz="Asia/Kolkata",
                                   subject="Candihub | Code sign-ins Summary | 9 December 2026", body=True),
        "emp_sending": add_delivery(emp, EMP, status="SENDING", age_min=10, subject="Candihub | Another sign-in"),
        "emp_important": add_delivery(emp, EMP, kind="auth.sign_in_code", status="SENT", age_min=5),
        "dev_alert": add_delivery(dev, DEV, kind="perf.alert", type_="CONSOLIDATED", status="SENT", age_min=1,
                                  subject="Candihub | Page speed Summary | 9 December 2026", tz="UTC"),
    }
    return ids


def test_the_sent_list_shows_the_persons_own_ordinary_emails_newest_first(clients, sent_rows):
    r = clients[EMP].get(f"{BASE}/sent")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"items", "total", "page", "pageSize"} and body["pageSize"] == 25 and body["page"] == 1
    assert [i["id"] for i in body["items"]] == [sent_rows["emp_sending"], sent_rows["emp_failed"], sent_rows["emp_sent"]]
    assert body["total"] == 3
    first = body["items"][0]
    assert set(first) == SENT_KEYS
    assert first["status"] == "PENDING"  # SENDING is answered as PENDING
    assert first["person"] == {"id": uid(EMP), "name": "Emp"} and first["to"] == EMP and first["maxAttempts"] == 4
    assert first["kindName"] == "Sign-ins with an email code" and first["uniqueLabel"] == "people"
    assert first["createdAt"].endswith("Z")


def test_now_emails_show_their_times_in_the_persons_zone(clients, sent_rows):
    """A Now email stores no zone: its times follow the person's zone, so the whole page reads in one zone."""
    c = clients[EMP]
    by_id = lambda: {i["id"]: i["timeZone"] for i in c.get(f"{BASE}/sent").json()["items"]}  # noqa: E731
    assert by_id()[sent_rows["emp_sent"]] == "UTC"  # no zone anywhere yet
    assert save(clients[SUPER], [choice("auth.code_sign_in")], tz="America/New_York", path=f"{BASE}/default").status_code == 200
    assert by_id()[sent_rows["emp_sent"]] == "America/New_York"  # the default's zone
    assert save(c, [choice("auth.code_sign_in")], tz="Europe/Berlin").status_code == 200
    zones = by_id()
    assert zones[sent_rows["emp_sent"]] == "Europe/Berlin" and zones[sent_rows["emp_sending"]] == "Europe/Berlin"
    assert zones[sent_rows["emp_failed"]] == "Asia/Kolkata"  # a summary keeps the zone it was sent in
    assert c.get(f"{BASE}/sent/{sent_rows['emp_sent']}").json()["timeZone"] == "Europe/Berlin"
    everyone = {i["id"]: i["timeZone"] for i in clients[SUPER].get(f"{BASE}/sent", params={"person": "all"}).json()["items"]}
    assert everyone[sent_rows["emp_sent"]] == "Europe/Berlin" and everyone[sent_rows["dev_alert"]] == "UTC"


@pytest.mark.parametrize("params, expected", [
    ({"status": "PENDING"}, ["emp_sending"]),
    ({"status": "FAILED"}, ["emp_failed"]),
    ({"status": "SENT"}, ["emp_sent"]),
    ({"type": "CONSOLIDATED"}, ["emp_failed"]),
    ({"type": "IMMEDIATE"}, ["emp_sending", "emp_sent"]),
    ({"q": "summary"}, ["emp_failed"]),
    ({"q": "sign-ins with"}, ["emp_sending", "emp_failed", "emp_sent"]),  # the kind's name
    ({"q": "100%_"}, []),
    ({"q": EMP}, []),  # addresses are searched only in "Sent to everyone"
])
def test_the_sent_list_filters(clients, sent_rows, params, expected):
    r = clients[EMP].get(f"{BASE}/sent", params=params)
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()["items"]] == [sent_rows[k] for k in expected]
    assert r.json()["total"] == len(expected)


def test_everyones_sent_emails_are_for_the_top_admin_only(clients, sent_rows):
    for email in (EMP, DEV):
        r = clients[email].get(f"{BASE}/sent", params={"person": "all"})
        assert r.status_code == 403 and r.json()["code"] == "FORBIDDEN"
    r = clients[SUPER].get(f"{BASE}/sent", params={"person": "all"})
    ids = [i["id"] for i in r.json()["items"]]
    assert ids == [sent_rows[k] for k in ("dev_alert", "emp_sending", "emp_failed", "emp_sent")]
    assert sent_rows["emp_important"] not in ids
    assert r.json()["items"][0]["person"] == {"id": uid(DEV), "name": "Dev"}
    assert r.json()["items"][0]["uniqueLabel"] == "pages"
    r = clients[SUPER].get(f"{BASE}/sent", params={"person": "all", "q": DEV})
    assert [i["id"] for i in r.json()["items"]] == [sent_rows["dev_alert"]]
    assert clients[SUPER].get(f"{BASE}/sent").json()["total"] == 0  # "Sent to me"


def test_wrong_sent_filters_are_refused(clients):
    for params in ({"person": "them"}, {"type": "LATER"}, {"status": "SENDING"}):
        r = clients[EMP].get(f"{BASE}/sent", params=params)
        assert r.status_code == 422 and r.json()["code"] == "INVALID", params
    assert clients[EMP].get(f"{BASE}/sent", params={"page": 0}).status_code == 422


def test_the_sent_list_pages_by_25(clients):
    me = uid(EMP2)
    for n in range(30):
        add_delivery(me, EMP2, status="SENT", age_min=n, subject=f"Mail {n}")
    p1 = clients[EMP2].get(f"{BASE}/sent").json()
    p2 = clients[EMP2].get(f"{BASE}/sent", params={"page": 2}).json()
    assert p1["total"] == p2["total"] == 30 and len(p1["items"]) == 25 and len(p2["items"]) == 5
    assert [i["subject"] for i in p1["items"]][:2] == ["Mail 0", "Mail 1"] and p2["items"][-1]["subject"] == "Mail 29"
    assert clients[EMP2].get(f"{BASE}/sent", params={"page": 3}).json()["items"] == []


def test_details_of_another_persons_email_are_not_found(clients, sent_rows):
    gone = {"detail": "This email is no longer available.", "code": "NOT_FOUND"}
    for path in (f"{BASE}/sent/{sent_rows['dev_alert']}", f"{BASE}/sent/{sent_rows['emp_important']}",
                 f"{BASE}/sent/999999999"):
        r = clients[EMP].get(path)
        assert r.status_code == 404 and r.json() == gone, path
    r = clients[EMP].post(f"{BASE}/sent/{sent_rows['dev_alert']}/retry", headers=H)
    assert r.status_code == 404 and r.json() == gone
    r = clients[SUPER].get(f"{BASE}/sent/{sent_rows['dev_alert']}")
    assert r.status_code == 200 and set(r.json()) == DETAIL_KEYS


def test_details_show_the_events_the_reader_may_see(clients, sent_rows):
    emp, d = uid(EMP), sent_rows["emp_failed"]
    mine = [add_event(d, emp, "auth.code_sign_in", actor=emp, minutes_ago=m) for m in (50, 40)]
    add_event(d, emp, "auth.code_sign_in", actor=uid(DEV), minutes_ago=45)  # not theirs: never shown
    gone = add_event(d, emp, "auth.code_sign_in", actor=emp, minutes_ago=30, subject_type="user", subject_id="999999",
                     link="/settings/users/999999")
    kept = add_event(d, emp, "auth.code_sign_in", actor=emp, minutes_ago=35, subject_type="user", subject_id=str(emp),
                     link="/account")
    r = clients[EMP].get(f"{BASE}/sent/{d}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == DETAIL_KEYS and body["status"] == "FAILED" and body["timeZone"] == "Asia/Kolkata"
    assert body["columns"] == [{"label": "Signed in", "key": "occurred_at"}]
    ev = body["events"]
    assert ev["total"] == 4 and ev["page"] == 1 and ev["pageSize"] == 25
    assert [e["id"] for e in ev["items"]] == [gone, kept, mine[1], mine[0]]  # newest first
    assert set(ev["items"][0]) == {"id", "occurredAt", "values", "linkPath"}
    assert ev["items"][0]["linkPath"] is None and ev["items"][1]["linkPath"] == "/account"
    assert ev["items"][0]["values"]["occurred_at"].endswith(("AM", "PM"))
    # The top admin opens it too, but sees no one else's sign-ins.
    r = clients[SUPER].get(f"{BASE}/sent/{d}")
    assert r.status_code == 200 and r.json()["events"]["total"] == 0


def test_detail_events_page_by_25(clients, sent_rows):
    dev, d = uid(DEV), sent_rows["dev_alert"]
    for n in range(30):
        add_event(d, dev, "perf.alert", minutes_ago=n, details={"alert": "Slow", "page": f"/page/{n}",
                                                                 "company": "1XL Infra", "p95": "2.1 s"})
    p1 = clients[DEV].get(f"{BASE}/sent/{d}").json()["events"]
    p2 = clients[DEV].get(f"{BASE}/sent/{d}", params={"page": 2}).json()["events"]
    assert p1["total"] == 30 and len(p1["items"]) == 25 and len(p2["items"]) == 5
    assert p1["items"][0]["values"]["page"] == "/page/0" and p2["items"][-1]["values"]["page"] == "/page/29"
    assert set(p1["items"][0]["values"]) == {"alert", "page", "company", "p95", "occurred_at"}


def test_try_again_only_on_failed(clients, sent_rows):
    r = clients[EMP].post(f"{BASE}/sent/{sent_rows['emp_sent']}/retry", headers=H)
    assert r.status_code == 409
    assert r.json() == {"detail": "This email has already been sent.", "code": "ALREADY_SENT"}
    assert clients[EMP].post(f"{BASE}/sent/{sent_rows['emp_sending']}/retry", headers=H).status_code == 409


def test_try_again_reports_a_row_that_changed_meanwhile(clients, sent_rows, monkeypatch):
    def changed(_id):
        raise email_delivery.NotFailed()

    monkeypatch.setattr(email_delivery, "retry", changed)
    r = clients[EMP].post(f"{BASE}/sent/{sent_rows['emp_failed']}/retry", headers=H)
    assert r.status_code == 409 and r.json()["code"] == "ALREADY_SENT"


@needs_engine
def test_try_again_sends_the_stored_email(clients, sent_rows, outbox):
    r = clients[EMP].post(f"{BASE}/sent/{sent_rows['emp_failed']}/retry", headers=H)
    assert r.status_code == 200, r.text
    assert set(r.json()) == SENT_KEYS and r.json()["id"] == sent_rows["emp_failed"]
    assert r.json()["status"] != "FAILED"
    msgs = outbox.wait_for(1)
    assert msgs[0]["To"] == EMP


# ---------------------------------------------------------------- send me a test, preview
TEST_BODY = {"frequency": "DAILY", "everyHours": 4, "timeOfDay": "18:00", "weekdays": [1, 2, 3, 4, 5],
             "sendWhenEmpty": False, "timeZone": "Asia/Kolkata"}


def test_the_test_send_is_checked(clients, monkeypatch):
    calls = []
    monkeypatch.setattr(email_summary, "send_test", lambda *a: calls.append(a))
    c = clients[EMP]
    for key, status, code in (("nothing.such", 404, "NOT_FOUND"), ("perf.alert", 404, "NOT_FOUND"),
                              ("auth.sign_in_code", 409, "NOT_ALLOWED"), ("export.ready", 409, "NOT_ALLOWED")):
        r = c.post(f"{BASE}/kinds/{key}/test", json=TEST_BODY, headers=H)
        assert r.status_code == status and r.json()["code"] == code, (key, r.text)
    r = c.post(f"{BASE}/kinds/auth.code_sign_in/test", json={**TEST_BODY, "timeZone": "Nowhere/Land"}, headers=H)
    assert r.status_code == 422 and r.json()["fields"] == {"timeZone": "Choose a time zone."}
    r = c.post(f"{BASE}/kinds/auth.code_sign_in/test", json={**TEST_BODY, "frequency": "WEEKLY", "weekdays": []}, headers=H)
    assert r.status_code == 422 and r.json()["fields"] == {"weekdays": "Choose at least one day."}
    assert calls == []


def test_five_tests_an_hour(clients, monkeypatch):
    calls = []
    monkeypatch.setattr(email_summary, "send_test", lambda db, user, kind, schedule, tz: calls.append((user.id, kind.key, schedule, tz)))
    c = clients[EMP]
    for _ in range(5):
        r = c.post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H)
        assert r.status_code == 200 and r.json() == {"to": EMP}, r.text
    r = c.post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H)
    assert r.status_code == 429
    assert r.json() == {"detail": "You can send 5 tests an hour.", "code": "RATE_LIMITED"}
    assert int(r.headers["Retry-After"]) > 0
    assert len(calls) == 5 and calls[0][0] == uid(EMP) and calls[0][1] == "auth.code_sign_in"
    assert calls[0][2] == Schedule() and calls[0][3] == "Asia/Kolkata"
    # per person: someone else still can
    assert clients[EMP2].post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H).status_code == 200


def test_a_failed_test_is_a_502(clients, monkeypatch):
    def fail(*_a):
        raise mailer.MailError("Connection refused")

    monkeypatch.setattr(email_summary, "send_test", fail)
    r = clients[EMP].post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H)
    assert r.status_code == 502
    assert r.json() == {"detail": "The test could not be sent. Try again.", "code": "TEST_FAILED"}


def test_the_preview_query_is_checked(clients):
    c = clients[EMP]
    base = {"frequency": "DAILY", "everyHours": "4", "timeOfDay": "18:00", "weekdays": "1,2,3,4,5",
            "sendWhenEmpty": "false", "timeZone": "UTC"}
    for change, field in (({"everyHours": "five"}, "everyHours"), ({"weekdays": "1,x"}, "weekdays"),
                          ({"timeOfDay": "18:05"}, "timeOfDay"), ({"timeZone": "Mars"}, "timeZone"),
                          ({"frequency": "YEARLY"}, "frequency"), ({"sendWhenEmpty": "maybe"}, "sendWhenEmpty")):
        r = c.get(f"{BASE}/kinds/auth.code_sign_in/preview", params={**base, **change})
        assert r.status_code == 422 and set(r.json()["fields"]) == {field}, (change, r.text)
    assert c.get(f"{BASE}/kinds/perf.alert/preview", params=base).status_code == 404
    assert c.get(f"{BASE}/kinds/auth.sign_in_code/preview", params=base).status_code == 409


@needs_engine
def test_the_preview_shows_the_summary_email(clients):
    r = clients[EMP].get(f"{BASE}/kinds/auth.code_sign_in/preview",
                         params={"frequency": "DAILY", "everyHours": "4", "timeOfDay": "18:00", "weekdays": "1,2,3,4,5",
                                 "sendWhenEmpty": "false", "timeZone": "Asia/Kolkata"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"subject", "html", "to", "example"}
    assert body["to"] == EMP and body["example"] is True  # no events in the last 24 hours
    assert body["subject"].startswith("Candihub | ") and "Summary" in body["subject"]
    assert "<html" in body["html"].lower() or "<table" in body["html"].lower()


@needs_engine
def test_send_me_a_test_sends_to_the_person_only(clients, outbox):
    r = clients[EMP].post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H)
    assert r.status_code == 200, r.text
    assert r.json() == {"to": EMP}
    (msg,) = outbox.wait_for(1)
    assert msg["To"] == EMP and msg["Subject"].startswith("TEST · Candihub | ")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM email_pref_deliveries")).scalar() == 0  # tests leave no row


@needs_engine
def test_a_test_the_mail_server_refuses_is_a_502(clients, outbox):
    outbox.fail = smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
    r = clients[EMP].post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H)
    assert r.status_code == 502 and r.json()["code"] == "TEST_FAILED"


# ---------------------------------------------------------------- the read-only company view
def test_the_read_only_company_view_has_no_email_settings(app, clients):
    su = login(app, SUPER, "10.7.2.1")
    assert su.post(f"/api/companies/{company_id()}/view", headers=H).status_code == 200
    try:
        for path in (BASE, f"{BASE}/sent", f"{BASE}/recommended", f"{BASE}/default", f"{BASE}/sent/1",
                     f"{BASE}/kinds/auth.code_sign_in/preview"):
            r = su.get(path)
            assert r.status_code == 403 and r.json()["code"] == "VIEW_READ_ONLY", (path, r.text)
        r = save(su, [choice("auth.code_sign_in")])
        assert r.status_code == 403 and "read-only view" in r.json()["detail"]
        assert su.post(f"{BASE}/kinds/auth.code_sign_in/test", json=TEST_BODY, headers=H).status_code == 403
    finally:
        assert su.post("/api/auth/view/exit", headers=H).status_code == 200
    assert su.get(BASE).status_code == 200
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM email_pref_people")).scalar() == 0


def test_signed_out_requests_are_refused(app):
    c = TestClient(app)
    assert c.get(BASE).status_code == 401
    assert c.put(BASE, json={}, headers=H).status_code == 401
