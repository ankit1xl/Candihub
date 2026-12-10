# featureos:scheduled-reports-module@1.0.10
"""The every-minute sweep of scheduled reports, against PostgreSQL (app/reports/job.py, app/reports/send.py; parts
14-21, 121, 122, 157): a due report gets one run per period however many sweeps or workers see it, the tick lock
724007, retries at +1, +5 and +15 minutes and then "failed" with the mail server's own words while the report stays
on, a gone owner stops the report with the fixed sentence, a report whose companies are all gone is skipped, skip
empty, a part that no longer exists is left out and said, and old files are dropped after the link window.

The clock is passed in (``run_due(now=...)``); mail goes to a capturing stand-in (mailer.set_transport).
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import tenancy  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models import ScheduledReport  # noqa: E402
from app.reports import job, send  # noqa: E402
from app.reports.model import ReportDefinition, to_json  # noqa: E402
from app.reports.schedule import next_run  # noqa: E402
from app.reports.service import OWNER_GONE, normalise  # noqa: E402
from app.services import mailer  # noqa: E402
from tests.dbkit import add_company, engine, member  # noqa: E402
from tests.test_reports_api_integration import SMTP, Outbox, attachments_of, install_stubs  # noqa: E402

UTC = timezone.utc
T0 = datetime(2026, 11, 16, 3, 30, tzinfo=UTC)  # Monday 16 Nov 2026, 9:00 in Kolkata
SERVER_WORDS = "451 4.3.0 Mail server temporarily rejected message"


def q1(sql, **p):
    with engine.connect() as conn:
        return conn.execute(text(sql), p).scalar()


def rows(sql, **p):
    with engine.connect() as conn:
        return conn.execute(text(sql), p).mappings().all()


def run_sql(sql, **p):
    with engine.begin() as conn:
        conn.execute(text(sql), p)


@pytest.fixture(scope="module")
def world():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from app.main import app

    with TestClient(app):  # start-up runs the migrations
        pass
    install_stubs()
    acme = add_company("B3 Job Acme")
    beta = add_company("B3 Job Beta")
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        dev = member(acme, email="b3-job-dev@acme.example.com", full_name="Jo Dev", role="developer",
                     is_active=True, password_hash="x")
        sup = member(None, email="b3-job-super@example.com", full_name="Sue Super", role="super_admin",
                     is_active=True, password_hash="x")
        db.add_all([dev, sup])
        db.flush()
        out = {"acme": acme, "beta": beta, "dev": dev.id, "super": sup.id}
    box = Outbox()
    mailer.set_transport(box)
    with session_scope() as db:
        mailer.save(db, SMTP, None)
    mailer.invalidate()
    out["box"] = box
    yield out
    mailer.set_transport(None)
    mailer.invalidate()


@pytest.fixture(autouse=True)
def fresh(world):
    run_sql("DELETE FROM scheduled_report_deliveries")
    run_sql("DELETE FROM scheduled_report_runs")
    run_sql("DELETE FROM scheduled_reports")
    run_sql("UPDATE users SET is_active = true WHERE email LIKE 'b3-job-%'")
    run_sql("UPDATE companies SET is_active = true WHERE name LIKE 'B3 Job %'")
    world["box"].clear()
    yield
    world["box"].clear()


def make(world, *, name="Weekly", owner="dev", due=T0, skip_empty=False, parts=("cvs_received", "jobs"),
         mode="business", companies=(), recipients=("ada@outside.example.com", "bob@outside.example.com"),
         extra_parts=()):
    """A report that is on and due at ``due``; returns its id."""
    owner_id = world[owner]
    company = world["acme"] if owner == "dev" else None
    d = ReportDefinition.from_json({
        "version": 1, "name": name, "mode": mode, "parts": list(parts),
        "companies": [{"id": c, "people": "all"} for c in companies],
        "recipients": [{"address": a} for a in recipients],
        "schedule": {"cadence": "weekly", "weekdays": [1], "month_day": 1, "time": "09:00", "zone": "Asia/Kolkata"},
        "formats": {"pdf": True, "xlsx": True, "attach": True}, "skip_empty": skip_empty})
    saved = to_json(normalise(d))
    saved["parts"] = list(parts) + list(extra_parts)  # as saved by an older build
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        r = ScheduledReport(company_id=company, owner_id=owner_id, owner_name="Jo Dev" if owner == "dev" else "Sue Super",
                            name=name, definition=saved, enabled=True, cadence="weekly", time_zone="Asia/Kolkata",
                            next_run_at=due)
        db.add(r)
        db.flush()
        return r.id


def runs(report_id):
    return rows("SELECT * FROM scheduled_report_runs WHERE report_id = :r ORDER BY id", r=report_id)


# ---------------------------------------------------------------- one run per period
def test_a_due_report_is_sent_once_per_period(world):
    rid = make(world)
    out = job.run_due(now=T0 + timedelta(seconds=20))
    assert out["due"] == 1 and out["sent"] == 1
    assert len(world["box"].messages) == 2
    assert all(len(attachments_of(m)) == 2 for m in world["box"].messages)
    r = runs(rid)
    assert len(r) == 1 and r[0]["status"] == "sent" and r[0]["kind"] == "scheduled"
    assert r[0]["due_at"].astimezone(UTC) == T0
    report = rows("SELECT * FROM scheduled_reports WHERE id = :r", r=rid)[0]
    assert report["next_run_at"].astimezone(UTC) == T0 + timedelta(days=7)
    assert report["last_status"] == "sent" and report["enabled"]
    assert r[0]["snapshot"] is not None  # the frozen model behind the page
    # a second sweep in the same minute, and one a little later: nothing more
    assert job.run_due(now=T0 + timedelta(seconds=40))["due"] == 0
    assert job.run_due(now=T0 + timedelta(minutes=5))["due"] == 0
    assert len(world["box"].messages) == 2 and len(runs(rid)) == 1


def test_one_slot_has_one_run_even_if_next_run_at_is_put_back(world):
    rid = make(world)
    job.run_due(now=T0 + timedelta(seconds=5))
    run_sql("UPDATE scheduled_reports SET next_run_at = :t WHERE id = :r", t=T0, r=rid)  # a second worker's stale view
    assert job.run_due(now=T0 + timedelta(seconds=50))["due"] == 0
    assert len(runs(rid)) == 1 and len(world["box"].messages) == 2


def test_two_workers_at_once_send_once(world):
    rid = make(world)
    results = []
    barrier = threading.Barrier(2)

    def tick():
        barrier.wait()
        results.append(job.run_due(now=T0 + timedelta(seconds=10)))

    threads = [threading.Thread(target=tick) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(runs(rid)) == 1 and len(world["box"].messages) == 2
    assert sum((r or {}).get("due", 0) for r in results) == 1


def test_the_tick_lock_is_724007(world):
    rid = make(world)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT pg_try_advisory_lock(724007, 0)")).scalar()
        try:
            assert job.run_due(now=T0 + timedelta(seconds=10)) is None
            assert runs(rid) == []
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(724007, 0)"))
            conn.commit()
    assert job.run_due(now=T0 + timedelta(seconds=20))["due"] == 1


def test_after_a_pause_only_the_latest_missed_slot_is_sent(world):
    rid = make(world, due=T0 - timedelta(days=14))
    job.run_due(now=T0 + timedelta(minutes=2))
    r = runs(rid)
    assert len(r) == 1 and r[0]["due_at"].astimezone(UTC) == T0
    assert len(world["box"].messages) == 2


def test_a_report_that_is_off_is_not_sent(world):
    rid = make(world)
    run_sql("UPDATE scheduled_reports SET enabled = false WHERE id = :r", r=rid)
    assert job.run_due(now=T0 + timedelta(minutes=1))["due"] == 0
    assert runs(rid) == []


# ---------------------------------------------------------------- failures and retries
def test_retries_then_fails_with_the_servers_words_and_stays_on(world):
    box = world["box"]
    box.fail = mailer.SendFailure(SERVER_WORDS, "TRANSIENT", "send")
    rid = make(world, recipients=("ada@outside.example.com",))
    job.run_due(now=T0)
    run = runs(rid)[0]
    assert run["status"] == "sending" and run["attempts"] == 1
    assert run["next_attempt_at"].astimezone(UTC) == T0 + timedelta(minutes=1)
    assert SERVER_WORDS in run["reason"]
    t = T0 + timedelta(minutes=1)
    job.run_due(now=t - timedelta(seconds=1))  # not yet
    assert runs(rid)[0]["attempts"] == 1
    job.run_due(now=t)
    assert runs(rid)[0]["next_attempt_at"].astimezone(UTC) == t + timedelta(minutes=5)
    t += timedelta(minutes=5)
    job.run_due(now=t)
    assert runs(rid)[0]["next_attempt_at"].astimezone(UTC) == t + timedelta(minutes=15)
    t += timedelta(minutes=15)
    job.run_due(now=t)
    run = runs(rid)[0]
    assert run["status"] == "failed" and run["next_attempt_at"] is None
    assert SERVER_WORDS in run["reason"]
    d = rows("SELECT * FROM scheduled_report_deliveries WHERE run_id = :r", r=run["id"])[0]
    assert d["status"] == "failed" and d["attempts"] == 4 and SERVER_WORDS in d["error"]
    report = rows("SELECT * FROM scheduled_reports WHERE id = :r", r=rid)[0]
    assert report["enabled"] and report["last_status"] == "failed" and report["consecutive_failures"] == 1
    assert report["next_run_at"] is not None  # stays on: the next period is still sent
    assert box.messages == []
    assert len(runs(rid)) == 1  # retries never start a new run


def test_a_retry_after_recovery_sends_only_to_who_is_still_waiting(world):
    box = world["box"]
    box.fail = lambda msg: (mailer.SendFailure(SERVER_WORDS, "TRANSIENT", "send")
                            if msg["To"] == "bob@outside.example.com" else None)
    rid = make(world)
    job.run_due(now=T0)
    assert [m["To"] for m in box.messages] == ["ada@outside.example.com"]
    box.fail = None
    job.run_due(now=T0 + timedelta(minutes=1))
    assert sorted(m["To"] for m in box.messages) == ["ada@outside.example.com", "bob@outside.example.com"]
    assert runs(rid)[0]["status"] == "sent"


def test_a_refused_address_is_not_tried_again(world):
    box = world["box"]
    box.fail = lambda msg: (mailer.SendFailure("550 5.1.1 no such user", "MESSAGE_FATAL", "send")
                            if msg["To"] == "bob@outside.example.com" else None)
    rid = make(world)
    job.run_due(now=T0)
    run = runs(rid)[0]
    assert run["status"] == "partly_sent" and "550 5.1.1 no such user" in run["reason"]


def test_the_sweep_does_not_resend_finished_runs(world):
    rid = make(world)
    job.run_due(now=T0)
    assert job.run_due(now=T0 + timedelta(hours=1))["retried"] == 0
    assert len(world["box"].messages) == 2 and len(runs(rid)) == 1


# ---------------------------------------------------------------- owner gone, companies gone, empty
def test_an_owner_who_is_switched_off_stops_the_report(world):
    rid = make(world)
    run_sql("UPDATE users SET is_active = false WHERE id = :u", u=world["dev"])
    out = job.run_due(now=T0 + timedelta(seconds=10))
    assert out["stopped"] == 1 and out["due"] == 0
    report = rows("SELECT * FROM scheduled_reports WHERE id = :r", r=rid)[0]
    assert not report["enabled"] and report["next_run_at"] is None
    assert report["stopped_reason"] == OWNER_GONE
    assert OWNER_GONE == "The person who set this report up no longer has an account, so it stopped."
    assert world["box"].messages == [] and runs(rid) == []
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.stopped_owner_gone' AND entity_id = :i",
              i=str(rid)) == 1
    job.run_due(now=T0 + timedelta(minutes=1))  # said once
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.stopped_owner_gone' AND entity_id = :i",
              i=str(rid)) == 1


def test_an_owner_deleted_while_a_run_waits_skips_it(world):
    box = world["box"]
    box.fail = mailer.SendFailure(SERVER_WORDS, "TRANSIENT", "send")
    rid = make(world, recipients=("ada@outside.example.com",))
    run_sql("UPDATE scheduled_report_runs SET status = 'building' WHERE report_id = :r", r=rid)
    with session_scope() as db:
        tenancy.bind(db, tenancy.SYSTEM)
        r = db.get(ScheduledReport, rid)
        viewer = send.owner_viewer(db, r)
        run = send.start_run(db, r, send.definition_of(r), "scheduled", viewer, T0, now=T0)
        run_id = run.id
    run_sql("UPDATE scheduled_reports SET next_run_at = :t WHERE id = :r", t=T0 + timedelta(days=7), r=rid)
    run_sql("UPDATE users SET is_active = false WHERE id = :u", u=world["dev"])
    run_sql("UPDATE scheduled_reports SET enabled = false WHERE id = :r", r=rid)  # the owner check passes it by
    box.fail = None
    job.run_due(now=T0 + timedelta(seconds=30))
    run = rows("SELECT * FROM scheduled_report_runs WHERE id = :i", i=run_id)[0]
    assert run["status"] == "skipped" and run["reason"] == OWNER_GONE
    assert box.messages == []


def test_a_report_whose_companies_are_all_gone_is_skipped(world):
    rid = make(world, owner="super", mode="companies", companies=(world["beta"],), parts=("cvs_received",))
    with engine.begin() as conn:  # the company row itself is kept for other tests; the report names one that is gone
        conn.execute(text("UPDATE scheduled_reports SET definition = jsonb_set(definition, '{companies}', "
                          "'[{\"id\": 987654321, \"people\": \"all\"}]') WHERE id = :r"), {"r": rid})
    job.run_due(now=T0 + timedelta(seconds=10))
    run = runs(rid)[0]
    assert run["status"] == "skipped" and run["reason"] == send.ALL_COMPANIES_GONE
    assert world["box"].messages == []
    assert rows("SELECT enabled FROM scheduled_reports WHERE id = :r", r=rid)[0]["enabled"]


def test_skip_empty(world, monkeypatch):
    real = send.build_model

    def empty(*a, **kw):
        model = real(*a, **kw)
        model.empty = True
        return model

    monkeypatch.setattr(send, "build_model", empty)
    rid = make(world, skip_empty=True)
    job.run_due(now=T0)
    run = runs(rid)[0]
    assert run["status"] == "skipped" and run["reason"] == "Nothing happened in this period."
    assert world["box"].messages == []
    other = make(world, name="Send anyway", skip_empty=False)
    job.run_due(now=T0 + timedelta(seconds=5))
    assert runs(other)[0]["status"] == "sent"


def test_a_part_that_no_longer_exists_is_left_out_and_said(world):
    seen = {}
    real = send.build_model

    def spy(db, d, viewer, run, now, parts=None):
        seen["parts"] = parts
        return real(db, d, viewer, run, now, parts=parts)

    send.build_model, saved = spy, send.build_model
    try:
        rid = make(world, extra_parts=("retired_part",))
        job.run_due(now=T0)
    finally:
        send.build_model = saved
    assert seen["parts"] == ["cvs_received", "jobs", "retired_part"]  # the builder sees it, to say it was left out
    run = runs(rid)[0]
    assert run["status"] == "sent"  # never a failed send
    notes = " ".join(run["snapshot"].get("notes") or [])
    from app.reports import builder

    if getattr(builder, "__file__", None):  # the real builder says it in the report's notes
        assert "no longer exist" in notes


def test_a_build_failure_is_retried_then_failed(world, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("the numbers could not be read")

    monkeypatch.setattr(send, "build_model", broken)
    rid = make(world)
    t = T0
    for _ in range(4):
        job.run_due(now=t)
        t += timedelta(minutes=20)
    run = runs(rid)[0]
    assert run["status"] == "failed" and "the numbers could not be read" in run["reason"]
    assert rows("SELECT enabled FROM scheduled_reports WHERE id = :r", r=rid)[0]["enabled"]


# ---------------------------------------------------------------- files kept for the link window
def test_files_are_dropped_after_the_window_and_the_row_stays(world):
    rid = make(world)
    job.run_due(now=T0)
    run_id = runs(rid)[0]["id"]
    run_sql("UPDATE scheduled_report_runs SET created_at = :t WHERE id = :i", t=T0 - timedelta(days=32), i=run_id)
    out = job.run_due(now=T0 + timedelta(minutes=1))
    assert out["purged"] == 1
    run = rows("SELECT pdf_data, xlsx_data, snapshot, files_purged_at, status FROM scheduled_report_runs "
               "WHERE id = :i", i=run_id)[0]
    assert run["pdf_data"] is None and run["xlsx_data"] is None and run["snapshot"] is None
    assert run["files_purged_at"] is not None and run["status"] == "sent"


def test_the_job_never_bumps_the_edit_stamp(world):
    rid = make(world)
    before = q1("SELECT updated_at FROM scheduled_reports WHERE id = :r", r=rid)
    job.run_due(now=T0)
    assert q1("SELECT updated_at FROM scheduled_reports WHERE id = :r", r=rid) == before
    assert q1("SELECT next_run_at FROM scheduled_reports WHERE id = :r", r=rid).astimezone(UTC) == next_run(
        normalise(ReportDefinition.from_json({"schedule": {"cadence": "weekly", "weekdays": [1], "time": "09:00",
                                                           "zone": "Asia/Kolkata"}})).schedule, T0)


def test_stopping_ends_the_tick_between_reports(world):
    make(world, name="One")
    make(world, name="Two")
    out = job.run_due(stopping=lambda: True, now=T0)
    assert out["due"] == 0 and world["box"].messages == []
