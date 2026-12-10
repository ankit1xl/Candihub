# featureos:mail-summary@1.0.0
"""Email settings end to end against PostgreSQL (spec §22, server): the gate in front of every send, Now / Summary /
Off, the summary job (claiming, empty periods, catch-up, late events, visibility, closed accounts, flush), sending
(lease, crash, retry ladder, Try again), the default for everyone, the page speed monitor, request rollbacks,
retention and the "nothing missed" scan of every send in the code.

The SMTP connection is replaced by a capturing stand-in (mailer.set_transport) and DNS by a fixed answer, so
nothing leaves this computer. Choices are written straight into the tables, as the settings API would.
"""

import ast
import os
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

from app.db import session_scope  # noqa: E402
from app.perf import monitor  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import email_delivery, email_gate, email_kinds, email_summary, mailer  # noqa: E402
from app.services.email_schedule import Schedule, next_run  # noqa: E402
from tests.dbkit import company_id, engine, member, reset_schema  # noqa: E402

UTC = timezone.utc
H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer@example.com",
        "password": "app-password", "from_email": "no-reply@example.com", "from_name": "Candihub"}
SUPER, DEV, DEV2, EMP = "super@example.com", "dev@example.com", "dev2@example.com", "emp@example.com"
TABLES = ("email_pref_queue", "email_pref_deliveries", "email_pref_events", "email_pref_settings", "email_pref_people")
APP_DIR = Path(__file__).resolve().parents[1] / "app"


class Outbox:
    """Stands in for the SMTP server: records every message; ``fail`` makes every send fail."""

    def __init__(self):
        self.messages = []
        self.fail: Exception | None = None
        self.lock = threading.Lock()

    def __call__(self, cfg, msg):
        if msg is None:
            return  # the connection check when the server is saved
        if self.fail is not None:
            raise self.fail
        with self.lock:
            self.messages.append(msg)

    def wait(self, n, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if len(self.messages) >= n:
                    return list(self.messages)
            time.sleep(0.02)
        raise AssertionError(f"expected {n} emails, got {len(self.messages)}")

    def subjects(self):
        with self.lock:
            return [str(m["Subject"]) for m in self.messages]

    def to(self):
        with self.lock:
            return [str(m["To"]) for m in self.messages]


def _add(email, role, active=True):
    with session_scope() as db:
        u = member(email=email, full_name=email.split("@")[0].title() + " Lee", role=role, is_active=active,
                   password_hash=hash_password(PW))
        db.add(u)
        db.flush()
        return u.id


@pytest.fixture(scope="module")
def ctx():
    reset_schema()
    from app.main import app

    with TestClient(app):  # start-up runs the migrations
        pass
    ids = {"super": _add(SUPER, "super_admin"), "dev": _add(DEV, "developer"), "dev2": _add(DEV2, "developer"),
           "emp": _add(EMP, "employee")}
    return {"app": app, **ids, "company": company_id()}


@pytest.fixture
def outbox(ctx):
    box = Outbox()
    mailer.set_transport(box)
    mailer.set_resolver(lambda host: ["93.184.215.14"])
    with engine.begin() as conn:
        for t in TABLES:
            conn.execute(text(f"DELETE FROM {t}"))
        conn.execute(text("DELETE FROM smtp_servers"))
        conn.execute(text("DELETE FROM rate_limit_hits"))
        conn.execute(text("DELETE FROM login_codes"))
        conn.execute(text("DELETE FROM app_meta WHERE key = :k"), {"k": email_summary.RETENTION_KEY})
        conn.execute(text("UPDATE users SET is_active = true"))
        conn.execute(text("UPDATE users SET role = 'developer' WHERE email IN (:a, :b)"), {"a": DEV, "b": DEV2})
    with session_scope() as db:
        mailer.save(db, SMTP, None)
    mailer.invalidate()
    email_gate.invalidate()
    yield box
    time.sleep(0.05)  # let a background send started by the test finish against this outbox
    mailer.set_transport(None)
    mailer.set_resolver(None)
    mailer.invalidate()
    email_gate.invalidate()


# ---------------------------------------------------------------- helpers
def choose(user_id, kind, delivery, *, frequency="DAILY", time_of_day="18:00", weekdays=(1, 2, 3, 4, 5),
           send_when_empty=False, period_start=None, next_run_at=None, flush_at=None, own=True):
    """Store a choice as the settings page would (user_id None: Default for everyone)."""
    now = datetime.now(UTC)
    if delivery == "CONSOLIDATED" and user_id is not None:
        period_start = period_start or now
        next_run_at = next_run_at or next_run(Schedule(frequency, 4, time_of_day, tuple(weekdays)), "UTC", now)
    with engine.begin() as conn:
        sid = conn.execute(text(
            "INSERT INTO email_pref_settings (user_id, kind_key, delivery, frequency, time_of_day, weekdays, "
            "send_when_empty, is_own, period_start, next_run_at, flush_at) VALUES (:u, :k, :d, :f, :t, "
            "CAST(:w AS smallint[]), :e, :o, :ps, :n, :fl) RETURNING id"),
            {"u": user_id, "k": kind, "d": delivery, "f": frequency, "t": time_of_day, "w": list(weekdays),
             "e": send_when_empty, "o": own, "ps": period_start, "n": next_run_at, "fl": flush_at}).scalar_one()
    email_gate.invalidate()
    return sid


def setting(sid):
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM email_pref_settings WHERE id = :i"), {"i": sid}).mappings().one()


def rows(sql, **params):
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def deliveries(user_id=None):
    if user_id is None:
        return rows("SELECT * FROM email_pref_deliveries ORDER BY id")
    return rows("SELECT * FROM email_pref_deliveries WHERE user_id = :u ORDER BY id", u=user_id)


def count(table):
    return rows(f"SELECT count(*) AS n FROM {table}")[0]["n"]


def sign_in(ctx, who, key, at=None, actor=None):
    """A "signed in with a code" email to ``who`` (the event key stands in for the login code id)."""
    uid = ctx[who]
    at = at or datetime.now(UTC)
    event = email_gate.EventIn(f"auth.code_sign_in:{key}", at, {}, actor_user_id=actor or uid, subject_type="user",
                               subject_id=str(uid), unique_key=f"user:{uid}")
    mailer.send_now(f"{who}@example.com", f"You signed in to Candihub with an email code ({key})", "text body",
                    "<p>html body</p>", kind="auth.code_sign_in", user_id=uid, event=event)


def alert_event(ctx, key, at=None, page="Candidates"):
    return monitor.AlertEvent(dedupe_key=f"perf.alert:{key}", occurred_at=at or datetime.now(UTC),
                              company_id=ctx["company"], route="/candidates",
                              details={"alert": "Critical", "page": page, "company": "1XL Infra", "p95": "4.6 s"})


def alert(ctx, to, key, at=None, page="Candidates"):
    return monitor.deliver(to, f"[Candihub] Critical: {page} is slow ({key})", "alert text", "<p>alert</p>",
                           alert=alert_event(ctx, key, at, page))


def body(msg, kind):
    return msg.get_body((kind,)).get_content()


def due_time(sid):
    return setting(sid)["next_run_at"]


# ---------------------------------------------------------------- important first
def test_important_kinds_go_at_once_whatever_is_chosen_or_broken(ctx, outbox):
    def send_important(n):
        mailer.send_now(DEV, f"123456 is your Candihub sign-in code ({n})", "code", "<p>code</p>",
                        kind="auth.sign_in_code", user_id=ctx["dev"])
        mailer.send_now(DEV, f"Your Candihub export is ready ({n})", "link", "<p>link</p>", kind="export.ready",
                        user_id=ctx["dev"])

    sids = [choose(ctx["dev"], k.key, "DISABLED") for k in email_kinds.every_ordinary()]
    send_important(1)
    assert len(outbox.messages) == 2
    with engine.begin() as conn:
        conn.execute(text("UPDATE email_pref_settings SET delivery = 'CONSOLIDATED', period_start = now(), "
                          "next_run_at = now() + interval '1 day' WHERE id = ANY(:i)"), {"i": sids})
    email_gate.invalidate()
    send_important(2)
    assert len(outbox.messages) == 4
    assert count("email_pref_events") == 0 and count("email_pref_deliveries") == 0
    # The settings and events tables are gone: important emails still go, and so does an ordinary one (sent at once)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE email_pref_settings RENAME TO email_pref_settings_gone"))
        conn.execute(text("ALTER TABLE email_pref_events RENAME TO email_pref_events_gone"))
    try:
        email_gate.invalidate()
        send_important(3)
        assert len(outbox.messages) == 6
        sign_in(ctx, "dev", "broken")
        assert len(outbox.messages) == 7 and outbox.subjects()[-1].endswith("(broken)")
    finally:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE email_pref_settings_gone RENAME TO email_pref_settings"))
            conn.execute(text("ALTER TABLE email_pref_events_gone RENAME TO email_pref_events"))
        email_gate.invalidate()
    assert count("email_pref_deliveries") == 0


# ---------------------------------------------------------------- Now
def test_now_sends_the_same_email_as_before_and_lists_it(ctx, outbox):
    mailer.send_now(DEV, "You signed in to Candihub with an email code (k1)", "text body", "<p>html body</p>")
    sign_in(ctx, "dev", "k1")
    before, after = outbox.wait(2)
    for h in ("Subject", "To", "From", "Auto-Submitted"):
        assert str(before[h]) == str(after[h])
    assert body(before, "plain") == body(after, "plain") and body(before, "html") == body(after, "html")
    [d] = deliveries(ctx["dev"])
    assert d["type"] == "IMMEDIATE" and d["status"] == "SENT" and d["kind_key"] == "auth.code_sign_in"
    assert d["attempts"] == 1 and d["sent_at"] is not None and d["body_text"] is None and d["body_html"] is None
    assert d["subject"] == "You signed in to Candihub with an email code (k1)" and d["dedupe_key"].startswith("now:")
    [q] = rows("SELECT * FROM email_pref_queue")
    assert q["delivery_id"] == d["id"] and q["user_id"] == ctx["dev"]
    # The same event sent again (a retry of the caller) sends nothing a second time
    sign_in(ctx, "dev", "k1")
    assert len(outbox.messages) == 2 and len(deliveries(ctx["dev"])) == 1 and count("email_pref_events") == 1


def test_off_sends_nothing_and_stores_nothing(ctx, outbox):
    choose(ctx["dev"], "auth.code_sign_in", "DISABLED")
    sign_in(ctx, "dev", "off")
    assert outbox.messages == [] and count("email_pref_events") == 0 and count("email_pref_queue") == 0


# ---------------------------------------------------------------- Summary
def test_summary_queues_and_the_job_sends_one_email_per_person_and_kind(ctx, outbox):
    due = next_run(Schedule(), "UTC", datetime.now(UTC))
    a = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED", next_run_at=due)
    b = choose(ctx["dev"], "perf.alert", "CONSOLIDATED", next_run_at=due)
    for i in range(3):
        sign_in(ctx, "dev", f"s{i}")
    for i in range(2):
        assert alert(ctx, [DEV], f"inc{i}:critical", page=f"Page <{i}>") == ("sent", None)
    assert outbox.messages == [] and count("email_pref_queue") == 5 and count("email_pref_deliveries") == 0
    assert email_summary.run_due(now=due - timedelta(seconds=1))["summaries"] == 0  # not due yet
    out = email_summary.run_due(now=due + timedelta(seconds=20))
    assert out["summaries"] == 2
    msgs = outbox.wait(2)
    day = email_summary.date_label(due - timedelta(days=1), due, "UTC")
    assert sorted(outbox.subjects()) == [f"Candihub | Code sign-ins Summary | {day}", f"Candihub | Page speed Summary | {day}"]
    assert set(outbox.to()) == {DEV}
    by_kind = {d["kind_key"]: d for d in deliveries(ctx["dev"])}
    assert by_kind["auth.code_sign_in"]["event_count"] == 3 and by_kind["perf.alert"]["event_count"] == 2
    assert by_kind["auth.code_sign_in"]["unique_count"] == 1 and by_kind["perf.alert"]["unique_count"] == 1
    assert all(d["status"] == "SENT" and d["type"] == "CONSOLIDATED" and d["body_html"] is None for d in by_kind.values())
    assert all(d["period_end"] == due for d in by_kind.values())
    page = next(m for m in msgs if "Page speed" in str(m["Subject"]))
    html = body(page, "html")
    assert "Page &lt;1&gt;" in html and "Page <1>" not in html and f"/email-settings/sent/{by_kind['perf.alert']['id']}" in html
    assert "Total: 2" in body(page, "plain")
    assert rows("SELECT count(*) AS n FROM email_pref_queue WHERE delivery_id IS NULL")[0]["n"] == 0
    for sid in (a, b):  # moved on: the next period starts where this one ended
        s = setting(sid)
        assert s["period_start"] == due and s["next_run_at"] == due + timedelta(days=1)
    assert email_summary.run_due(now=due + timedelta(minutes=1))["summaries"] == 0 and len(outbox.messages) == 2


def test_an_empty_period_sends_nothing_unless_asked(ctx, outbox):
    due = next_run(Schedule(), "UTC", datetime.now(UTC))
    quiet = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED", next_run_at=due)
    asked = choose(ctx["dev2"], "auth.code_sign_in", "CONSOLIDATED", next_run_at=due, send_when_empty=True)
    email_summary.run_due(now=due + timedelta(seconds=5))
    [msg] = outbox.wait(1)
    assert str(msg["To"]) == DEV2 and "Total: 0" in body(msg, "plain") and email_summary.EMPTY in body(msg, "plain")
    assert deliveries(ctx["dev"]) == [] and deliveries(ctx["dev2"])[0]["event_count"] == 0
    assert setting(quiet)["next_run_at"] == due + timedelta(days=1) and setting(asked)["period_start"] == due


def test_one_catch_up_summary_after_downtime(ctx, outbox):
    first = next_run(Schedule("HOURLY"), "UTC", datetime.now(UTC) - timedelta(hours=6))
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED", frequency="HOURLY", next_run_at=first,
                 period_start=first - timedelta(hours=1))
    sign_in(ctx, "dev", "late-night", at=first - timedelta(minutes=30))
    now = datetime.now(UTC)
    email_summary.run_due(now=now)
    outbox.wait(1)
    [d] = deliveries(ctx["dev"])
    latest = now.replace(minute=0, second=0, microsecond=0)
    assert d["period_end"] == latest and d["event_count"] == 1
    assert setting(sid)["next_run_at"] == latest + timedelta(hours=1)
    email_summary.run_due(now=now + timedelta(seconds=30))
    assert len(outbox.messages) == 1


def test_the_same_event_twice_counts_once(ctx, outbox):
    due = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "twice")
    sign_in(ctx, "dev", "twice")
    assert count("email_pref_events") == 1 and count("email_pref_queue") == 1
    email_summary.run_due(now=due_time(due) + timedelta(seconds=1))
    outbox.wait(1)
    assert deliveries(ctx["dev"])[0]["event_count"] == 1


def test_two_job_runs_at_once_send_one_email(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "race")
    at = due_time(sid) + timedelta(seconds=1)
    gate = threading.Barrier(2)

    def job():
        gate.wait()
        email_summary.run_due(now=at)

    threads = [threading.Thread(target=job) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    time.sleep(0.2)
    assert len(outbox.messages) == 1 and len(deliveries(ctx["dev"])) == 1


def test_two_builds_of_one_row_at_once_without_the_lock_send_one_email(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "race2")
    at = due_time(sid) + timedelta(seconds=1)
    gate = threading.Barrier(2)
    results = []

    def build():
        gate.wait()
        results.append(email_summary.summarise(sid, at))

    threads = [threading.Thread(target=build) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    time.sleep(0.2)
    assert len(outbox.messages) == 1 and len([r for r in results if r]) == 1 and len(deliveries(ctx["dev"])) == 1


# ---------------------------------------------------------------- sending
def test_a_crash_while_sending_becomes_failed_and_is_not_sent_again(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "crash")
    at = due_time(sid) + timedelta(seconds=1)
    real = email_delivery.send
    email_delivery.send = lambda *a, **k: email_delivery.Result("BUSY")  # the server stops before it sends
    try:
        email_summary.summarise(sid, at)
    finally:
        email_delivery.send = real
    [d] = deliveries(ctx["dev"])
    with engine.begin() as conn:  # it had taken the lease, then stopped mid-send
        conn.execute(text("UPDATE email_pref_deliveries SET status = 'SENDING', lease_until = :l, attempts = 1 "
                          "WHERE id = :i"), {"i": d["id"], "l": at + timedelta(minutes=10)})
    email_summary.run_due(now=at + timedelta(minutes=5))  # lease still running: left alone
    assert deliveries(ctx["dev"])[0]["status"] == "SENDING"
    email_summary.run_due(now=at + timedelta(minutes=11))
    [d] = deliveries(ctx["dev"])
    assert d["status"] == "FAILED" and d["last_error"] == email_delivery.UNCONFIRMED and d["body_text"]
    email_summary.run_due(now=at + timedelta(minutes=40))
    assert outbox.messages == [] and deliveries(ctx["dev"])[0]["status"] == "FAILED"


def test_the_retry_ladder_then_try_again_sends_exactly_once(ctx, outbox):
    outbox.fail = mailer.SendFailure("421 try later, mailbox alex@example.com", "TRANSIENT", "send")
    mailer.send_detached(DEV, "You signed in (ladder)", "t", "<p>h</p>", kind="auth.code_sign_in", user_id=ctx["dev"],
                         event=email_gate.EventIn("auth.code_sign_in:ladder", datetime.now(UTC), {},
                                                  actor_user_id=ctx["dev"]))
    end = time.monotonic() + 5
    while time.monotonic() < end and (not deliveries(ctx["dev"]) or deliveries(ctx["dev"])[0]["status"] != "RETRYING"):
        time.sleep(0.02)
    [d] = deliveries(ctx["dev"])
    assert d["status"] == "RETRYING" and d["attempts"] == 1 and "alex@example.com" not in d["last_error"]
    assert abs((d["next_attempt_at"] - d["updated_at"]) - timedelta(minutes=1)) < timedelta(seconds=1)
    for attempts, gap, status in ((2, 5, "RETRYING"), (3, 15, "RETRYING"), (4, None, "FAILED")):
        email_summary.run_due(now=d["next_attempt_at"] - timedelta(seconds=1))  # not yet due
        assert deliveries(ctx["dev"])[0]["attempts"] == attempts - 1
        at = d["next_attempt_at"] + timedelta(seconds=1)
        email_summary.run_due(now=at)
        [d] = deliveries(ctx["dev"])
        assert d["status"] == status and d["attempts"] == attempts
        if gap:
            assert d["next_attempt_at"] == at + timedelta(minutes=gap)
        else:
            assert d["next_attempt_at"] is None and d["body_text"] == "t"
    email_summary.run_due(now=at + timedelta(hours=1))
    assert deliveries(ctx["dev"])[0]["attempts"] == 4 and outbox.messages == []
    outbox.fail = None
    out = email_delivery.retry(d["id"])
    assert out["status"] == "PENDING" and out["attempts"] == 0 and out["id"] == d["id"] and out["to"] == DEV
    assert out["person"] == {"id": ctx["dev"], "name": "Dev Lee"} and out["maxAttempts"] == 4
    outbox.wait(1)
    time.sleep(0.2)
    [d] = deliveries(ctx["dev"])
    assert d["status"] == "SENT" and len(outbox.messages) == 1 and d["body_text"] is None
    with pytest.raises(email_delivery.NotFailed):
        email_delivery.retry(d["id"])
    with pytest.raises(email_delivery.NotFailed):
        email_delivery.retry(987654321)
    email_summary.run_due(now=at + timedelta(hours=2))
    assert len(outbox.messages) == 1


def test_send_now_keeps_one_inline_try_and_raises(ctx, outbox):
    outbox.fail = mailer.SendFailure("550 refused", "MESSAGE_FATAL", "send")
    with pytest.raises(mailer.MailError):
        sign_in(ctx, "dev", "inline")
    [d] = deliveries(ctx["dev"])
    assert d["status"] == "FAILED" and d["attempts"] == 1 and d["next_attempt_at"] is None


# ---------------------------------------------------------------- people and events
def test_two_people_one_event_different_choices(ctx, outbox):
    sid = choose(ctx["dev"], "perf.alert", "CONSOLIDATED")
    choose(ctx["dev2"], "perf.alert", "DISABLED")
    assert alert(ctx, [SUPER, DEV, DEV2], "inc9:critical") == ("sent", None)
    assert outbox.to() == [SUPER]  # Now (the shipped mode)
    assert count("email_pref_events") == 1
    assert {r["user_id"] for r in rows("SELECT user_id FROM email_pref_queue")} == {ctx["super"], ctx["dev"]}
    email_summary.run_due(now=due_time(sid) + timedelta(seconds=1))
    outbox.wait(2)
    assert outbox.to() == [SUPER, DEV] and deliveries(ctx["dev2"]) == []


def test_a_late_event_goes_into_the_next_summary(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    first = due_time(sid)
    email_summary.run_due(now=first + timedelta(seconds=1))  # nothing yet: no email
    sign_in(ctx, "dev", "late", at=first - timedelta(minutes=10))  # written after its period ended
    second = first + timedelta(days=1)
    email_summary.run_due(now=second + timedelta(seconds=1))
    outbox.wait(1)
    [d] = deliveries(ctx["dev"])
    assert d["period_start"] == first and d["period_end"] == second and d["event_count"] == 1


def test_events_the_person_may_no_longer_see_are_dropped(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "own")
    sign_in(ctx, "dev", "someone-else", actor=ctx["dev2"])  # not their own sign-in: never shown to them
    email_summary.run_due(now=due_time(sid) + timedelta(seconds=1))
    outbox.wait(1)
    [d] = deliveries(ctx["dev"])
    assert d["event_count"] == 1 and rows("SELECT count(*) AS n FROM email_pref_queue WHERE user_id = :u",
                                          u=ctx["dev"])[0]["n"] == 1


def test_access_lost_before_the_summary_drops_everything(ctx, outbox):
    sid = choose(ctx["dev"], "perf.alert", "CONSOLIDATED", send_when_empty=True)
    alert(ctx, [DEV], "inc7:critical")
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'recruiter' WHERE id = :u"), {"u": ctx["dev"]})
    email_summary.run_due(now=due_time(sid) + timedelta(seconds=1))
    time.sleep(0.1)
    assert outbox.messages == [] and deliveries(ctx["dev"]) == [] and count("email_pref_queue") == 0
    assert setting(sid)["delivery"] == "CONSOLIDATED"  # the choice is kept in case the role comes back


def test_a_closed_account_is_skipped(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "closed")
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false WHERE id = :u"), {"u": ctx["dev"]})
    email_summary.run_due(now=due_time(sid) + timedelta(seconds=1))
    time.sleep(0.1)
    [d] = deliveries(ctx["dev"])
    assert d["status"] == "SKIPPED" and d["skip_reason"] == "Account closed" and outbox.messages == []
    # A Now email whose account closes before it is sent is skipped too
    with engine.begin() as conn:
        conn.execute(text("UPDATE email_pref_deliveries SET status = 'PENDING', skip_reason = NULL, body_text = 't' "
                          "WHERE id = :i"), {"i": d["id"]})
    assert email_delivery.send(d["id"]).status == "SKIPPED" and outbox.messages == []


# ---------------------------------------------------------------- changes and defaults
def test_summary_to_now_sends_one_last_summary_and_then_emails_at_once(ctx, outbox):
    sid = choose(ctx["dev"], "auth.code_sign_in", "CONSOLIDATED")
    sign_in(ctx, "dev", "before-1")
    sign_in(ctx, "dev", "before-2")
    switched = datetime.now(UTC)
    with engine.begin() as conn:  # what the settings page saves (§10)
        conn.execute(text("UPDATE email_pref_settings SET delivery = 'IMMEDIATE', flush_at = :f, next_run_at = NULL "
                          "WHERE id = :i"), {"i": sid, "f": switched})
    email_gate.invalidate(ctx["dev"])
    sign_in(ctx, "dev", "after")
    assert outbox.subjects() == ["You signed in to Candihub with an email code (after)"]
    email_summary.run_due(now=switched + timedelta(seconds=30))  # the other processes' caches may still be old
    assert len(outbox.messages) == 1
    email_summary.run_due(now=switched + timedelta(seconds=61))
    msgs = outbox.wait(2)
    assert "Code sign-ins Summary" in str(msgs[1]["Subject"])
    summary = next(d for d in deliveries(ctx["dev"]) if d["type"] == "CONSOLIDATED")
    assert summary["event_count"] == 2 and summary["period_end"] == switched
    s = setting(sid)
    assert s["flush_at"] is None and s["period_start"] is None
    email_summary.run_due(now=switched + timedelta(minutes=5))
    assert len(outbox.messages) == 2


def test_summary_by_default_starts_the_persons_schedule_with_their_first_event(ctx, outbox):
    choose(None, "auth.code_sign_in", "CONSOLIDATED", time_of_day="09:30")
    before = datetime.now(UTC)
    sign_in(ctx, "emp", "default-1")
    assert outbox.messages == []
    [row] = rows("SELECT * FROM email_pref_settings WHERE user_id = :u", u=ctx["emp"])
    assert row["is_own"] is False and row["delivery"] == "CONSOLIDATED" and row["time_of_day"] == "09:30"
    assert row["next_run_at"] == next_run(Schedule(time_of_day="09:30"), "UTC", row["next_run_at"] - timedelta(days=1)
                                          + timedelta(seconds=1)) and row["next_run_at"] > before
    assert row["period_start"] <= datetime.now(UTC)
    sign_in(ctx, "emp", "default-2")
    assert len(rows("SELECT * FROM email_pref_settings WHERE user_id = :u", u=ctx["emp"])) == 1
    email_summary.run_due(now=row["next_run_at"] + timedelta(seconds=1))
    [msg] = outbox.wait(1)
    assert str(msg["To"]) == EMP and "Total: 2" in body(msg, "plain")


# ---------------------------------------------------------------- the page speed monitor
def test_a_page_speed_alert_is_queued_for_a_user_on_summary_and_sent_to_typed_in_addresses(ctx, outbox):
    choose(ctx["dev"], "perf.alert", "CONSOLIDATED")
    assert alert(ctx, ["ops@example.com", DEV, SUPER], "inc3:critical") == ("sent", None)
    assert sorted(outbox.to()) == ["ops@example.com", SUPER]
    [ev] = rows("SELECT * FROM email_pref_events")
    assert ev["dedupe_key"] == "perf.alert:inc3:critical" and ev["link_path"] == "/performance?tab=incidents"
    assert ev["details"] == {"alert": "Critical", "page": "Candidates", "company": "1XL Infra", "p95": "4.6 s"}
    assert [d["to_email"] for d in deliveries()] == [SUPER]  # typed-in addresses are not listed anywhere
    # The same alert again (a retry) is one event and sends nothing new to the people on Now
    alert(ctx, ["ops@example.com", DEV, SUPER], "inc3:critical")
    assert count("email_pref_events") == 1 and sorted(outbox.to()).count(SUPER) == 1
    # A test alert goes to everyone at once and stores nothing
    monitor.deliver([DEV], "[Candihub] Test: Critical", "t", "<p>h</p>", test=True)
    assert outbox.to()[-1] == DEV and count("email_pref_events") == 1


# ---------------------------------------------------------------- a request that rolls back
def test_a_request_that_rolls_back_queues_and_sends_nothing(ctx, outbox, monkeypatch):
    from app.api import auth as auth_api

    app = ctx["app"]

    def code_for(email):
        c = TestClient(app, client=("10.7.0.1", 50000), raise_server_exceptions=False)
        before = len(outbox.messages)
        assert c.post("/api/auth/login/code", json={"email": email}, headers=H).status_code == 202
        msg = next(m for m in outbox.wait(before + 1) if str(m["To"]) == email)
        return c, str(msg["Subject"]).split(" ", 1)[0]

    c, code = code_for(DEV)
    n = len(outbox.messages)

    def broken_audit(*a, **k):
        raise RuntimeError("the sign-in could not be stored")

    monkeypatch.setattr(auth_api, "audit", broken_audit)
    r = c.post("/api/auth/login/code/verify", json={"email": DEV, "code": code}, headers=H)
    assert r.status_code == 500
    time.sleep(0.3)
    assert len(outbox.messages) == n and count("email_pref_events") == 0 and count("email_pref_deliveries") == 0
    monkeypatch.undo()
    # The same flow that commits: the receipt is an ordinary Now email, listed in Sent emails, without the address
    c, code = code_for(DEV2)
    r = c.post("/api/auth/login/code/verify", json={"email": DEV2, "code": code}, headers=H)
    assert r.status_code == 200, r.text
    msgs = outbox.wait(n + 2)
    assert str(msgs[-1]["Subject"]) == "You signed in to Candihub with an email code"
    end = time.monotonic() + 3
    while time.monotonic() < end and not (deliveries(ctx["dev2"]) and deliveries(ctx["dev2"])[0]["status"] == "SENT"):
        time.sleep(0.02)
    [d] = deliveries(ctx["dev2"])
    assert d["status"] == "SENT" and d["kind_key"] == "auth.code_sign_in"
    [ev] = rows("SELECT * FROM email_pref_events")
    assert ev["dedupe_key"].startswith("auth.code_sign_in:") and ev["details"] == {} and ev["actor_user_id"] == ctx["dev2"]
    assert "10.7.0.1" not in str(ev)


# ---------------------------------------------------------------- retention
def test_retention_keeps_90_days_of_events_and_a_year_of_deliveries(ctx, outbox):
    now = datetime.now(UTC)
    with engine.begin() as conn:
        def event(key, created):
            return conn.execute(text("INSERT INTO email_pref_events (kind_key, occurred_at, dedupe_key, created_at) "
                                     "VALUES ('auth.code_sign_in', :c, :k, :c) RETURNING id"),
                                {"k": key, "c": created}).scalar_one()

        def delivery(key, created, sent):
            return conn.execute(text(
                "INSERT INTO email_pref_deliveries (user_id, to_email, kind_key, type, status, dedupe_key, created_at, "
                "updated_at, sent_at) VALUES (:u, :to, 'auth.code_sign_in', 'CONSOLIDATED', 'SENT', :k, :c, :s, :s) "
                "RETURNING id"), {"u": ctx["dev"], "to": DEV, "k": key, "c": created, "s": sent}).scalar_one()

        old_sent = delivery("old", now - timedelta(days=100), now - timedelta(days=100))
        recent = delivery("recent", now - timedelta(days=100), now - timedelta(days=10))
        ancient = delivery("ancient", now - timedelta(days=400), now - timedelta(days=400))
        e1, e2, e3, e4 = (event("e1", now - timedelta(days=120)), event("e2", now - timedelta(days=120)),
                          event("e3", now - timedelta(days=95)), event("e4", now - timedelta(days=10)))
        for e, d in ((e1, old_sent), (e2, recent), (e3, None), (e4, None)):
            conn.execute(text("INSERT INTO email_pref_queue (event_id, user_id, kind_key, delivery_id) "
                              "VALUES (:e, :u, 'auth.code_sign_in', :d)"), {"e": e, "u": ctx["dev"], "d": d})
    assert email_summary.run_due(now=now)["removed"] == 3  # e1, e3 (never claimed) and the 400-day delivery
    assert {r["dedupe_key"] for r in rows("SELECT dedupe_key FROM email_pref_events")} == {"e2", "e4"}
    assert {r["id"] for r in deliveries()} == {old_sent, recent} and ancient not in {r["id"] for r in deliveries()}
    assert email_summary.run_due(now=now + timedelta(minutes=1))["removed"] == 0  # once a day


# ---------------------------------------------------------------- nothing missed
# Sends that are allowed to bypass the gate, each with its reason (email_kinds.LEFT_OUT has the user-facing list).
RAW_SENDS = {
    ("services/mailer.py", "attempt"): "smtp.test: the single-server test email and the server checks",
    ("services/mailer.py", "_connect_and_send"): "the transport itself",
    ("services/mailer.py", "deliver"): "send_now and send_detached call it after the gate",
    ("services/mail_servers.py", "attempt"): "smtp.test: Settings → Outgoing email tests and connection checks",
    ("services/mail_servers.py", "_connect_and_send"): "smtp.test: checks and tests of a server form before saving",
    ("services/email_delivery.py", "deliver"): "the gate's own path: a stored delivery that already passed the gate",
}


def _calls():
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(APP_DIR).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
                owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
                yield rel, name, owner, node


def test_nothing_missed_every_send_states_its_kind():
    sends = 0
    for rel, name, _owner, node in _calls():
        if name not in ("send_now", "send_detached"):
            continue
        sends += 1
        kw = {k.arg: k.value for k in node.keywords}
        assert "kind" in kw, f"{rel}:{node.lineno} sends an email without kind= (add it, or list it as left out)"
        value = kw["kind"]
        if isinstance(value, ast.Constant):
            assert value.value in email_kinds.KINDS, f"{rel}:{node.lineno} kind {value.value!r} is not in the catalogue"
            if not email_kinds.KINDS[value.value].important and "test" not in kw:
                assert "user_id" in kw and "event" in kw, f"{rel}:{node.lineno} an ordinary kind needs user_id and event"
        else:
            assert "test" in kw, f"{rel}:{node.lineno} a computed kind is only allowed for tests"
    assert sends >= 5  # sign-in code, receipt, export, page speed alert, summary test
    for rel, name, owner, node in _calls():
        if name in ("deliver", "attempt", "_connect_and_send") and (owner == "mailer" or rel == "services/mailer.py"):
            if rel == "services/mailer.py" and owner not in (None, "mailer"):
                continue
            assert (rel, name) in RAW_SENDS, f"{rel}:{node.lineno} calls mailer.{name} directly, past the gate"
    for key in ("smtp.test", "perf.test", "perf.alert.address", "rejection.candidate"):
        assert key in email_kinds.LEFT_OUT
