# featureos:scheduled-reports-module@1.0.10
"""The report builder against PostgreSQL (app/reports/builder.py, data.py, board.py, login_history.py, people.py):
both roles' scope, company mode with picked people, deleted and switched-off people, the login history (exact totals,
the cap, grouping, speed on a realistic audit log with EXPLAIN), the Summary board from a fixed small list, an empty
workspace, and the privacy rule — no candidate data and no staff e-mail address anywhere in the model.

The world: 15 companies, about 400 team members, about half a million audit rows (about 140,000 of them sign-ins).
Run with TEST_DATABASE_URL pointing at a throwaway database (through the serialised runner: scratchpad/itest.sh).
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import tenancy  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.reports import builder, catalogue  # noqa: E402
from app.reports import login_history as lh  # noqa: E402
from app.reports import model as m  # noqa: E402
from app.reports import people as pp  # noqa: E402
from tests.dbkit import add_company, engine, reset_schema  # noqa: E402

UTC = timezone.utc
NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)                      # Monday morning
P_START, P_END = datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 7, tzinfo=UTC)
PERIOD = m.Period(P_START.isoformat(), P_END.isoformat(), "30 Nov – 6 Dec 2026", "UTC", "UTC (GMT+0)")
PREVIOUS = m.Period((P_START - timedelta(days=7)).isoformat(), P_START.isoformat(), "23–29 Nov 2026", "UTC",
                    "UTC (GMT+0)")
DEV_PARTS = [p.key for p in catalogue.parts_for("developer")]
ALL_PARTS = [p.key for p in catalogue.parts_for("super_admin")]
SECRET = "b1secret"            # every candidate field, file name, subject and address seeded carries it
TIMINGS: dict[str, float] = {}


def x(sql: str, **p):
    with engine.begin() as conn:
        return conn.execute(text(sql), p)


def one(sql: str, **p):
    with engine.connect() as conn:
        return conn.execute(text(sql), p).scalar()


def user(cid, email, name, role="recruiter", active=True, created=NOW - timedelta(days=200)) -> int:
    return x("INSERT INTO users (email, full_name, password_hash, role, is_active, company_id, created_at) "
             "VALUES (:e, :n, 'x', :r, :a, :c, :t) RETURNING id", e=email, n=name, r=role, a=active, c=cid,
             t=created).scalar_one()


def logins(uid, cid, times, action="auth.login", method=None):
    for t in times:
        x("INSERT INTO audit_logs (user_id, company_id, action, details, created_at) VALUES (:u, :c, :a, "
          "CAST(:d AS jsonb), :t)", u=uid, c=cid, a=action, d=json.dumps({"method": method} if method else {}), t=t)


def switched_off(uid, cid, at):
    x("INSERT INTO audit_logs (user_id, company_id, action, entity_type, entity_id, details, created_at) "
      "VALUES (NULL, :c, 'user.updated', 'user', :e, '{\"is_active\": false}', :t)", c=cid, e=str(uid), t=at)


def ctx(viewer, d, kind="send_now", now=NOW):
    return builder.BuildContext(definition=d, viewer=viewer, kind=kind, period=PERIOD,
                                previous=PREVIOUS if d.compare else None, now=now, zone="UTC")


def build(viewer, d, **kw) -> m.ReportModel:
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        return builder.build_report(db, ctx(viewer, d, **kw))


# ---------------------------------------------------------------- the world
@pytest.fixture(scope="module")
def b1_world():
    reset_schema()
    from app.main import app

    with TestClient(app):     # start-up runs the migrations
        pass
    w: dict = {}
    w["acme"] = acme = add_company("B1 Acme")
    w["beta"] = beta = add_company("B1 Beta")
    w["small"] = small = add_company("B1 Small")
    w["empty"] = add_company("B1 Empty")
    w["off_co"] = add_company("B1 Gone Quiet Co", active=False)
    fillers = [add_company(f"B1 Filler {i:02d}") for i in range(1, 11)]
    w["root"] = user(None, "b1-root@example.com", "Rhea Root", "super_admin")
    w["ada"] = user(acme, "b1-ada@acme.example.com", "Ada Dev", "developer")
    w["lena"] = user(acme, "b1-lena@acme.example.com", "Lena Logins", "recruiter")
    w["leo"] = user(acme, "b1-leo@acme.example.com", "Leo Left", "recruiter", active=False)
    switched_off(w["leo"], acme, datetime(2026, 12, 2, 15, 0, tzinfo=UTC))
    w["bea"] = user(beta, "b1-bea@beta.example.com", "Bea Dev", "developer")
    w["ben"] = user(beta, "b1-ben@beta.example.com", "Ben Left", "employee", active=False)
    switched_off(w["ben"], beta, datetime(2026, 12, 2, 10, 0, tzinfo=UTC))
    logins(w["ben"], beta, [datetime(2026, 12, 1, 9, tzinfo=UTC)])
    w["olga"] = user(beta, "b1-olga@beta.example.com", "Olga Old", "employee", active=False)   # date not kept
    logins(w["olga"], beta, [datetime(2026, 11, 30, 9, tzinfo=UTC)])
    w["sam"] = user(small, "b1-sam@small.example.com", "Sam Small", "developer")
    w["emma"] = user(w["empty"], "b1-emma@empty.example.com", "Emma Empty", "developer",
                     created=NOW - timedelta(days=400))
    w["rex"] = user(acme, "b1-rex@acme.example.com", "Rex Recruiter", "recruiter")
    w["gone_dev"] = user(beta, "b1-gone@beta.example.com", "Gus Gone", "developer", active=False)
    # Lena: 9 logins on 4 days in the period (two by e-mail code) and 1 refused password.
    lena_t = [datetime(2026, 11, 30, 8, tzinfo=UTC), datetime(2026, 11, 30, 13, tzinfo=UTC),
              datetime(2026, 12, 1, 9, tzinfo=UTC), datetime(2026, 12, 1, 12, tzinfo=UTC),
              datetime(2026, 12, 1, 17, tzinfo=UTC), datetime(2026, 12, 3, 9, tzinfo=UTC),
              datetime(2026, 12, 3, 10, tzinfo=UTC)]
    logins(w["lena"], acme, lena_t)
    logins(w["lena"], acme, [datetime(2026, 12, 6, 9, tzinfo=UTC), datetime(2026, 12, 6, 21, tzinfo=UTC)],
           method="email_code")
    logins(w["lena"], acme, [datetime(2026, 12, 5, 7, tzinfo=UTC)], action="auth.login_failed")
    logins(w["ada"], acme, [datetime(2026, 12, 4, 9, tzinfo=UTC)])
    logins(w["sam"], small, [datetime(2026, 12, 2, 9, tzinfo=UTC)])
    # The crowd: 30 people at Acme, 20 at Beta, 30 at each filler; a year and more of sign-ins each.
    cids = [acme] * 30 + [beta] * 20 + [c for c in fillers for _ in range(30)]
    x("INSERT INTO users (email, full_name, password_hash, role, is_active, company_id, created_at) "
      "SELECT 'b1-p-' || g || '@staff.example.com', 'Person ' || lpad(g::text, 3, '0'), 'x', "
      "CASE WHEN g % 5 = 0 THEN 'employee' ELSE 'recruiter' END, true, (CAST(:cids AS bigint[]))[g], "
      ":t - (g || ' days')::interval FROM generate_series(1, :n) g", cids=cids, n=len(cids), t=NOW - timedelta(days=30))
    with engine.begin() as conn:
        conn.execute(text("SELECT setseed(0.42)"))
        conn.execute(text(
            "INSERT INTO audit_logs (user_id, company_id, action, details, created_at) "
            "SELECT u.id, u.company_id, CASE WHEN random() < 0.05 THEN 'auth.login_failed' ELSE 'auth.login' END, "
            "CASE WHEN random() < 0.3 THEN '{\"method\": \"email_code\"}'::jsonb ELSE '{}'::jsonb END, "
            ":now - (g || ' days')::interval - random() * interval '10 hours' "
            "FROM users u CROSS JOIN generate_series(0, 420) g "
            "WHERE u.email LIKE 'b1-p-%' AND random() < 0.8"), {"now": NOW})
        # Everything else people do, so the sign-ins are a slice of a big table (as in production).
        conn.execute(text(
            "INSERT INTO audit_logs (user_id, company_id, action, entity_type, entity_id, details, created_at) "
            "SELECT u.id, u.company_id, (ARRAY['candidate.viewed', 'job.updated', 'shortlist.added', "
            "'search.run'])[1 + (g % 4)], 'candidate', g::text, '{}'::jsonb, "
            ":now - (g % 420 || ' days')::interval - random() * interval '20 hours' "
            "FROM users u CROSS JOIN generate_series(1, 900) g WHERE u.email LIKE 'b1-p-%'"), {"now": NOW})
    # Acme's records: candidates, CVs, jobs, scores, a shortlist, an inbox and its rejection e-mails.
    cand = [x("INSERT INTO candidates (company_id, full_name, email, phone, created_at) VALUES (:c, :n, :e, :p, :t) "
              "RETURNING id", c=acme, n=f"Cand {SECRET} {i}", e=f"{SECRET}{i}@applicants.example.org",
              p=f"+1 555 {SECRET} {i}", t=P_START + timedelta(hours=5 * i)).scalar_one() for i in range(12)]
    w["cand"] = cand
    for i in range(20):
        x("INSERT INTO candidate_documents (company_id, candidate_id, original_filename, mime_type, file_size, sha256, "
          "status, source, uploaded_by, created_at, processed_at) VALUES (:c, :cand, :f, 'application/pdf', 1000, :h, "
          ":s, :src, :u, :t, :pt)", c=acme, cand=cand[i % 12], f=f"{SECRET}_cv_{i}.pdf", h=f"{SECRET}{i:060d}",
          s=("completed", "completed", "completed", "failed", "queued")[i % 5], src="email" if i % 4 == 0 else "upload",
          u=None if i % 4 == 0 else (w["leo"] if i == 1 else w["ada"]),
          t=P_START + timedelta(hours=6 * i) if i < 16 else P_START - timedelta(days=3),
          pt=P_START + timedelta(hours=6 * i, minutes=4) if i % 5 < 3 else None)
    w["acme_docs_in_period"] = 16
    job = {}
    for key, title, status, by, created in (
            ("backend", "B1 Backend Engineer", "ready", w["ada"], P_START + timedelta(days=1)),
            ("analyst", "B1 Data Analyst", "review", None, P_START - timedelta(days=20)),
            ("designer", "B1 Designer", "draft", w["leo"], P_START + timedelta(days=2)),
            ("old", "B1 Archived Role", "archived", w["ada"], P_START - timedelta(days=90))):
        job[key] = x("INSERT INTO job_descriptions (company_id, title, status, source_type, created_by, created_at) "
                     "VALUES (:c, :t, :s, 'text', :b, :at) RETURNING id", c=acme, t=title, s=status, b=by,
                     at=created).scalar_one()
    w["job"] = job

    def score(cid, jid, cand_id, band, s, at):
        x("INSERT INTO candidate_job_scores (company_id, candidate_id, job_id, model_version, final_score, "
          "score_upper_bound, evidence_coverage, mandatory_status, band, criterion_scores, features, spec_hash, "
          "computed_at) VALUES (:c, :cand, :j, 'v1', :s, 100, 1, 'met', :b, '{}', '{}', 'h', :t)",
          c=cid, cand=cand_id, j=jid, s=s, b=band, t=at)

    for i, band in enumerate(("strong", "good", "partial", "partial", "weak")):
        score(acme, job["backend"], cand[i], band, (85, 70, 55, 52, 30)[i], P_START + timedelta(days=2))
    for i in (5, 6):
        score(acme, job["analyst"], cand[i], "weak", 20, P_START - timedelta(days=10))
    sl = x("INSERT INTO shortlists (company_id, job_id, name, created_by) VALUES (:c, :j, 'Shortlist', :u) "
           "RETURNING id", c=acme, j=job["backend"], u=w["ada"]).scalar_one()
    x("INSERT INTO shortlist_candidates (company_id, shortlist_id, candidate_id, note, added_by, added_at) VALUES "
      "(:c, :s, :a, :note, :u, :t1), (:c, :s, :b, NULL, NULL, :t2)", c=acme, s=sl, a=cand[0], b=cand[1], u=w["ada"],
      note=f"{SECRET} note", t1=P_START + timedelta(days=3), t2=P_START + timedelta(days=4))
    conn_id = x("INSERT INTO mail_connections (company_id, label, email, status, enabled) VALUES "
                "(:c, :l, :e, 'connected', true) RETURNING id", c=acme, l=f"hr-{SECRET}@acme.example.com",
                e=f"hr-{SECRET}@acme.example.com").scalar_one()

    def rejection(cid, jid, band, status, received, sent=None, updated=None, conn=None, i=0):
        mid = x("INSERT INTO mail_messages (company_id, connection_id, mailbox, gmail_id, status, subject, "
                "from_address, received_at, created_at) VALUES (:c, :cn, :mb, :g, 'processed', :sub, :fa, :r, :r) "
                "RETURNING id", c=cid, cn=conn, mb=f"hr-{SECRET}@x.example.com", g=f"g{cid}-{i}-{status}",
                sub=f"Application {SECRET}", fa=f"{SECRET}-{i}@applicants.example.org", r=received).scalar_one()
        x("INSERT INTO mail_rejections (company_id, message_id, status, job_id, band, to_address, subject, sent_at, "
          "updated_at, created_at) VALUES (:c, :m, :s, :j, :b, :to, :sub, :sent, :u, :r)", c=cid, m=mid, s=status,
          j=jid, b=band, to=f"{SECRET}-{i}@applicants.example.org", sub=f"Re {SECRET}", sent=sent,
          u=updated or received, r=received)

    d = NOW - timedelta(days=1)
    for i, (status, rec, sent) in enumerate((("sent", NOW - timedelta(days=20), d), ("sent", NOW - timedelta(days=40), NOW - timedelta(days=25)),
                                             ("failed", NOW - timedelta(days=18), None),
                                             ("scheduled", NOW - timedelta(days=30), None),
                                             ("scheduled", NOW - timedelta(days=3), None),
                                             ("skipped", NOW - timedelta(days=16), None))):
        rejection(acme, job["backend"] if i % 2 == 0 else job["analyst"], ("weak", "partial")[i % 2], status, rec,
                  sent=sent, updated=sent or rec + timedelta(days=14), conn=conn_id, i=i)
    # B1 Small: the fixed small list of the board (one job done and checked, one not started; one rejection e-mail
    # overdue, one sent, one failed).
    sc = [x("INSERT INTO candidates (company_id, full_name, created_at) VALUES (:c, :n, :t) RETURNING id",
            c=small, n=f"Small {SECRET} {i}", t=P_START).scalar_one() for i in range(3)]
    j1 = x("INSERT INTO job_descriptions (company_id, title, status, source_type, created_by, created_at) VALUES "
           "(:c, 'Small Job One', 'ready', 'text', :u, :t) RETURNING id", c=small, u=w["sam"],
           t=P_START - timedelta(days=30)).scalar_one()
    x("INSERT INTO job_descriptions (company_id, title, status, source_type, created_by, created_at) VALUES "
      "(:c, 'Small Job Two', 'draft', 'text', :u, :t)", c=small, u=w["sam"], t=P_START + timedelta(days=1))
    for i, band in enumerate(("good", "weak", "weak")):
        score(small, j1, sc[i], band, (70, 30, 25)[i], P_START - timedelta(days=20))
    sl2 = x("INSERT INTO shortlists (company_id, job_id, name) VALUES (:c, :j, 'S') RETURNING id", c=small,
            j=j1).scalar_one()
    x("INSERT INTO shortlist_candidates (company_id, shortlist_id, candidate_id, added_at) VALUES (:c, :s, :a, :t)",
      c=small, s=sl2, a=sc[0], t=P_START - timedelta(days=10))
    rejection(small, j1, "weak", "scheduled", NOW - timedelta(days=20), i=1)                       # 6 days late
    rejection(small, j1, "weak", "sent", NOW - timedelta(days=30), sent=NOW - timedelta(days=15), i=2)
    rejection(small, j1, "weak", "failed", NOW - timedelta(days=25), updated=NOW - timedelta(days=11), i=3)
    # Beta and the fillers get CVs too, so the platform totals add up across companies.
    x("INSERT INTO candidate_documents (company_id, original_filename, mime_type, file_size, sha256, status, source, "
      "created_at) SELECT (CAST(:cids AS bigint[]))[1 + g % :n], :f || g, 'application/pdf', 1, md5(g::text), "
      "'completed', 'upload', :s + (g % 160 || ' hours')::interval FROM generate_series(1, 400) g",
      cids=[beta, *fillers], n=len(fillers) + 1, f=f"{SECRET}_", s=P_START - timedelta(days=1))
    x("ANALYZE")
    w["fillers"] = fillers
    return w


def dev(w, key="ada", company="acme", name="Ada Dev"):
    return builder.Viewer(w[key], "developer", w[company], name)


def root(w):
    return builder.Viewer(w["root"], "super_admin", None, "Rhea Root")


def fig(section: m.Section, key: str) -> m.Figure:
    return next(f for f in section.figures if f.key == key)


def sect(model: m.ReportModel, key: str) -> m.Section:
    return next(s for s in model.sections if s.key == key)


# ---------------------------------------------------------------- both roles (part 49, 50)
def test_a_developer_sees_its_own_company_whatever_the_definition_says(b1_world):
    w = b1_world
    d = m.ReportDefinition(name="Mine", mode="companies", companies=[m.CompanyChoice(w["beta"])], parts=DEV_PARTS)
    v = dev(w)
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        assert builder.scope_company_ids(db, ctx(v, d)) == [w["acme"]]
    model = build(v, m.ReportDefinition(name="Mine", parts=DEV_PARTS + ["companies", "page_speed"]))
    assert model.workspace == "B1 Acme"
    assert [s.key for s in model.sections] == DEV_PARTS            # platform parts left out and said once
    assert sum("only the super admin" in n for n in model.notes) == 1
    cvs = sect(model, "cvs_received")
    assert cvs.figures[0].value == w["acme_docs_in_period"]
    assert "B1 Beta" not in json.dumps(m.to_json(model))


def test_the_super_admin_counts_every_company_with_a_breakdown(b1_world):
    w = b1_world
    model = build(root(w), m.ReportDefinition(name="Platform", parts=ALL_PARTS, row_limit=0))
    assert model.workspace == "Candihub platform"
    assert model.covers.line == f"Covers: every company ({one('SELECT count(*) FROM companies')}) · Products: all"
    want = one("SELECT count(*) FROM candidate_documents WHERE created_at >= :s AND created_at < :e", s=P_START,
               e=P_END)
    cvs = sect(model, "cvs_received")
    assert cvs.figures[0].value == want
    shown = json.dumps(cvs.table.display)
    assert "B1 Acme" in shown and "B1 Beta" in shown
    assert {s.key for s in model.sections} == set(ALL_PARTS)
    assert model.board.mode == "track" and model.board.charts[2].title == "By company"


def test_same_inputs_give_the_same_numbers(b1_world):
    w = b1_world
    d = m.ReportDefinition(name="Twice", parts=DEV_PARTS, sheets=["by_job"])
    a, b = build(dev(w), d), build(dev(w), d)
    assert json.dumps(m.to_json(a), sort_keys=True) == json.dumps(m.to_json(b), sort_keys=True)


# ---------------------------------------------------------------- company mode, picked people (parts 155-160)
def test_company_mode_with_picked_people_and_a_company_that_is_gone(b1_world):
    w = b1_world
    d = m.ReportDefinition(name="Chosen", mode="companies", parts=["team", "cvs_received"],
                           companies=[m.CompanyChoice(w["acme"], [w["ada"], w["lena"]]), m.CompanyChoice(w["beta"]),
                                      m.CompanyChoice(987654)],
                           sheets=["by_company", "by_person", "login_history"],
                           login=m.LoginFilter(kinds="both", columns=["method"]), formats=m.Formats(pdf=True, xlsx=True))
    model = build(root(w), d)
    assert model.covers.line == "Covers: B1 Acme (2 people), B1 Beta (all people) · Products: all"
    assert len(model.covers.left_out) == 1 and any("no longer" in n for n in model.notes)
    assert model.single_company is None and model.board.mode == "company" and model.board.badge is None
    assert [s.key for s in model.sheets] == ["by_company", "by_person", "login_history"]
    assert all(len(s.title) <= 31 for s in model.sheets)
    hist = next(s for s in model.sheets if s.key == "login_history").login
    people = [g.person for g in hist.groups]
    assert "Lena Logins" in people and "Ada Dev" in people and "Leo Left" not in people     # only the picked
    assert [g.company for g in hist.groups] == sorted([g.company for g in hist.groups], key=str.lower)
    lena = next(g for g in hist.groups if g.person == "Lena Logins")
    assert lena.total == 10 and len(lena.rows) == 10
    assert lena.per_product[-1][0] == "All products"
    assert "9 logged in on 4 days · 1 failed" in lena.per_product[-1][-1]
    assert [r[2] for r in lena.rows].count("E-mail code") == 2
    ben = next(g for g in hist.groups if g.person == "Ben Left")
    assert ben.status == "Left on Wed 2 Dec 2026"
    olga = next(g for g in hist.groups if g.person == "Olga Old")
    assert olga.status == "Switched off (date not kept)"
    by_person = next(s for s in model.sheets if s.key == "by_person").table
    assert "@" not in json.dumps(by_person.rows)
    lena_row = next(r for r in by_person.rows if r[0] == "Lena Logins")
    assert 9 in lena_row and 1 in lena_row                                                      # part 185


def test_company_sheets_need_company_mode(b1_world):
    model = build(dev(b1_world), m.ReportDefinition(name="X", parts=["jobs"], sheets=["by_person", "by_job"]))
    assert [s.key for s in model.sheets] == ["by_job"]
    assert any("only for a report about chosen companies" in n for n in model.notes)


def test_a_single_chosen_company_names_the_workspace(b1_world):
    w = b1_world
    model = build(root(w), m.ReportDefinition(name="One", mode="companies", parts=["team"],
                                              companies=[m.CompanyChoice(w["small"])]))
    assert model.single_company == "B1 Small" and model.workspace == "B1 Small"


# ---------------------------------------------------------------- deleted and switched-off people (part 118)
def test_deleted_members_and_the_hr_inbox_are_named_never_blank(b1_world):
    w = b1_world
    model = build(dev(w), m.ReportDefinition(name="Jobs", parts=["jobs", "shortlists", "cvs_received"],
                                             sheets=["by_job"]))
    by_job = model.sheets[0].table
    analyst = next(r for r in by_job.rows if r[0] == "B1 Data Analyst")
    assert analyst[2] == pp.DELETED
    designer = next(r for r in by_job.rows if r[0] == "B1 Designer")
    assert designer[2] == "Leo Left"
    shown = json.dumps(m.to_json(model))
    assert pp.DELETED in json.dumps(m.to_json(sect(model, "shortlists")))
    assert "None" not in json.dumps([t for s in model.sections if s.table for t in s.table.display])
    assert '""' not in json.dumps([r[2] for r in by_job.rows])
    assert "Leo Left" in shown


def test_owner_problems(b1_world):
    w = b1_world
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        assert builder.owner_problem(db, w["ada"], w["acme"]) is None
        assert builder.owner_problem(db, w["root"], None) is None
        assert builder.owner_problem(db, w["gone_dev"], w["beta"]) == pp.OWNER_GONE
        assert builder.owner_problem(db, None, w["acme"]) == pp.OWNER_GONE
        assert builder.owner_problem(db, w["rex"], w["acme"]) is not None        # a recruiter may not own one
        assert builder.owner_problem(db, w["ada"], w["beta"]) is not None        # another company's report
        assert builder.owner_problem(db, w["ada"], None) is not None             # the platform needs the super admin
        # A company report stops when its company is switched off, like a gone owner; the platform is unaffected.
        x("UPDATE companies SET is_active = false WHERE id = :c", c=w["small"])
        try:
            assert builder.owner_problem(db, w["sam"], w["small"]) == pp.COMPANY_OFF
            assert pp.COMPANY_OFF.endswith(", so it stopped.") and pp.OWNER_GONE.endswith(", so it stopped.")
            assert builder.owner_problem(db, w["root"], None) is None
        finally:
            x("UPDATE companies SET is_active = true WHERE id = :c", c=w["small"])
        assert builder.owner_problem(db, w["sam"], w["small"]) is None


# ---------------------------------------------------------------- no fake data and privacy (parts 2, 138, 139)
def test_no_candidate_data_and_no_staff_email_anywhere(b1_world):
    w = b1_world
    d = m.ReportDefinition(name="Everything", mode="companies", parts=ALL_PARTS,
                           companies=[m.CompanyChoice(w["acme"]), m.CompanyChoice(w["small"])],
                           sheets=list(m.EXTRA_SHEETS), login=m.LoginFilter(kinds="both", columns=["method"]),
                           formats=m.Formats(pdf=True, xlsx=True))
    for model in (build(root(w), d), build(dev(w), m.ReportDefinition(name="Dev", parts=DEV_PARTS,
                                                                       sheets=["by_job"]))):
        text_ = json.dumps(m.to_json(model), allow_nan=False)
        assert SECRET not in text_
        assert "@" not in text_
        assert model.excluded == list(catalogue.EXCLUDED)


def test_an_empty_workspace_reads_calmly(b1_world):
    w = b1_world
    model = build(dev(w, "emma", "empty", "Emma Empty"),
                  m.ReportDefinition(name="Empty", parts=DEV_PARTS, sheets=["by_job"]))
    assert model.empty
    text_ = json.dumps(m.to_json(model), allow_nan=False)
    assert "NaN" not in text_ and "Infinity" not in text_
    for s in model.sections:
        for f in s.figures:
            if f.value is None or f.value == 0:
                assert f.explain.why, (s.key, f.key)
            assert f.display not in ("None", "nan", "")
            if f.value is None:
                assert f.display == "—"
        assert s.empty_line
    for t in model.board.tiles:
        assert t.display not in ("None", "nan", "") and (t.explain.why or t.explain.formula)
    for c in model.board.charts:
        assert c.data.get("empty_text"), c.kind


# ---------------------------------------------------------------- the Summary board (parts 78-88)
def test_the_board_from_a_fixed_small_list(b1_world):
    w = b1_world
    model = build(dev(w, "sam", "small", "Sam Small"), m.ReportDefinition(name="Small", parts=DEV_PARTS))
    b = model.board
    t = {x.slot: x for x in b.tiles}
    assert (t[1].value, t[1].display) == (0.5, "50%")                       # 1 of 2 jobs shortlisted
    assert t[2].display == "—" and t[2].value is None and "not zero" in t[2].explain.why
    assert t[3].display == "33%" and t[3].explain.formula == \
        "Rejection rate = sent (1) ÷ sent, failed or past their due day (3) = 33%"
    assert t[4].value == 1 and t[4].line2 == "Oldest: 6 days late" and t[4].line2_warning
    assert t[6].display == "1 of 1"
    charts = {c.kind: c.data for c in b.charts}
    assert [s["count"] for s in charts["funnel"]["steps"]] == [2, 1, 1, 1, 1]
    assert charts["funnel"]["drop"]["index"] == 1
    assert charts["donut"]["total"] == 2 and charts["donut"]["overdue"] is None
    assert charts["how_late"]["track_b"] == [1, 0, 0, 0] and charts["how_late"]["track_a"] is None
    weak = next(x for x in charts["by_type"]["types"] if x["label"] == "Weak match")
    assert (weak["passed"], weak["failed"], weak["overdue"]) == (1, 1, 1)
    assert len(charts["weeks"]["weeks"]) == 8
    assert {g["label"] for g in charts["by_group"]["groups"]} == {"Small Job One", "Small Job Two"}
    assert b.chase_first[0][0] == "Sam Small" and b.chase_first[0][3] == 1
    assert b.badge == "Needs attention" == b.oversight_worst
    assert [o.result for o in b.oversight][:3] == ["Needs attention", "Not counted", "Needs attention"]
    assert len(b.key_points) == 5 and all(k.text for k in b.key_points)
    assert [r[0] for r in b.about][:3] == ["Workspace", "Covers", "Report"]
    assert all(len(r) == 3 for r in b.about if r[0] in ("Period from", "Period to", "Made"))
    assert json.dumps(m.to_json(b), allow_nan=False)


def _read_tile(w) -> tuple[int, int]:
    """(CVs read, CVs received) from tile 5 of Sam's Small board; (0, 0) when nothing was received."""
    t = {x.slot: x for x in build(dev(w, "sam", "small", "Sam Small"),
                                  m.ReportDefinition(name="Small", parts=DEV_PARTS)).board.tiles}[5]
    if t.line1 == "Nothing received yet":
        return 0, 0
    read, _of, n, *_ = t.line1.split()
    return int(read), int(n)


def test_an_upload_duplicate_is_received_but_never_read(b1_world):
    # Found in the browser check: a file stopped at upload as an exact copy is marked "duplicate" with no processed_at.
    # The AI never read it, so the board's "CVs read by the AI" must not count it (it once said 139 where the CV
    # reading part said 135).
    w = b1_world
    before = _read_tile(w)
    at = P_START + timedelta(days=2)
    try:
        x("INSERT INTO candidate_documents (company_id, original_filename, mime_type, file_size, sha256, status, source, "
          "created_at, processed_at) VALUES "
          "(:c, :f || '1', 'application/pdf', 1, md5('dupcheck1'), 'completed', 'upload', :at, :at + interval '2 minutes'), "
          "(:c, :f || '2', 'application/pdf', 1, md5('dupcheck2'), 'duplicate', 'upload', :at, NULL)",
          c=w["small"], f=f"{SECRET}_dupcheck_", at=at)
        assert _read_tile(w) == (before[0] + 1, before[1] + 2)
    finally:
        x("DELETE FROM candidate_documents WHERE original_filename LIKE :f", f=f"{SECRET}_dupcheck_%")
    assert _read_tile(w) == before


def test_the_company_board(b1_world):
    w = b1_world
    model = build(root(w), m.ReportDefinition(name="Cos", mode="companies", parts=["team"],
                                              companies=[m.CompanyChoice(w["acme"]), m.CompanyChoice(w["beta"]),
                                                         m.CompanyChoice(w["off_co"])]))
    b = model.board
    assert b.mode == "company" and b.oversight == [] and b.chase_first == []
    assert [c.kind for c in b.charts] == ["activity_by_company", "people_standing", "joined_left", "quiet_by_company",
                                          "cvs_by_source", "jobs_open"]
    t = {x.slot: x for x in b.tiles}
    assert t[1].value == 3 and "1 switched off" in t[1].line1
    assert t[4].value == 2                                       # Leo and Ben, switched off in the period
    assert [r[0] for r in b.breakdown.rows] == ["B1 Acme", "B1 Beta", "B1 Gone Quiet Co"]


# ---------------------------------------------------------------- the login history: data, cap, speed (parts 176-188)
def _crowd(db, cids):
    return [lh.Person(s, False) for s in pp.staff(db, cids)]


def test_login_totals_are_exact_and_the_list_stops_at_the_cap(b1_world):
    w = b1_world
    f = m.LoginFilter(dates="last_30", kinds="both")
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        people = _crowd(db, [w["acme"], w["beta"]])
        built = lh.build(db, people, f, PERIOD, NOW, "UTC", with_rows=True, cap=100)
    want = one("SELECT count(*) FROM audit_logs a JOIN users u ON u.id = a.user_id WHERE u.company_id = ANY(:c) "
               "AND a.action IN ('auth.login', 'auth.login_failed') AND a.created_at >= :s AND a.created_at < :e",
               c=[w["acme"], w["beta"]], s=NOW - timedelta(days=30), e=NOW)
    h = built.history
    assert h.total_rows == want and h.capped and sum(len(g.rows) for g in h.groups) == 100
    assert sum(g.total for g in h.groups) == want                  # the totals never come from the shortened list
    assert "100" in (h.note or "")


def test_login_size_matches_the_sheet(b1_world):
    w = b1_world
    d = m.ReportDefinition(name="Size", mode="companies", companies=[m.CompanyChoice(w["acme"])],
                           sheets=["login_history"], login=m.LoginFilter(dates="custom", date_from="2025-12-07",
                                                                         date_to="2026-12-06"))
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        t0 = time.perf_counter()
        size = builder.login_size(db, ctx(root(w), d))
        TIMINGS["login_size, one company, 366 days"] = time.perf_counter() - t0
    want = one("SELECT count(*) FROM audit_logs a JOIN users u ON u.id = a.user_id WHERE u.company_id = :c AND "
               "a.action = 'auth.login' AND a.created_at >= :s AND a.created_at < :e", c=w["acme"],
               s=datetime(2025, 12, 7, tzinfo=UTC), e=datetime(2026, 12, 7, tzinfo=UTC))
    assert size["rows"] == want and size["capped"] == (want > m.LOGIN_ROW_CAP)
    assert size["message"].startswith(f"≈ {want:,} logins of ")


def _plan(db, sql, params):
    with tenancy.scoped(db, tenancy.SYSTEM):
        return json.dumps(db.execute(text("EXPLAIN (ANALYZE, FORMAT JSON) " + sql), params).scalar())


def test_login_reads_use_the_partial_index_and_never_scan_the_table(b1_world):
    w = b1_world
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        ids = [s.id for s in pp.staff(db, None)]
        s, e = NOW - timedelta(days=366), NOW
        k = ["auth.login", "auth.login_failed"]
        plans = {
            "totals": _plan(db, lh.TOTALS_SQL, {"ids": ids, "k": k, "s": s, "e": e, "z": "UTC"}),
            "size": _plan(db, lh.SIZE_SQL, {"ids": ids, "k": k, "s": s, "e": e}),
            "rows": _plan(db, lh.ROWS_SQL, {"uids": ids, "lims": [60] * len(ids), "k": k, "s": s, "e": e}),
            "last": _plan(db, lh.LAST_SQL, {"ids": ids, "b": e}),
        }
    total_audit = one("SELECT count(*) FROM audit_logs")
    assert total_audit > 400_000
    for name, plan in plans.items():
        assert "audit_logs_login_user_idx" in plan, name
        assert not _seq_scan_on_audit(json.loads(plan)), name


def _seq_scan_on_audit(node) -> bool:
    if isinstance(node, list):
        return any(_seq_scan_on_audit(n) for n in node)
    if isinstance(node, dict):
        if node.get("Node Type") == "Seq Scan" and node.get("Relation Name") == "audit_logs":
            return True
        return any(_seq_scan_on_audit(v) for v in node.values())
    return False


def test_login_history_speed_on_the_whole_platform(b1_world):
    w = b1_world
    f = m.LoginFilter(dates="custom", date_from="2025-12-07", date_to="2026-12-06", kinds="both", columns=["method"])
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        people = _crowd(db, None)
        t0 = time.perf_counter()
        built = lh.build(db, people, f, PERIOD, NOW, "UTC", with_rows=True)
        TIMINGS[f"login history, {len(people)} people, 366 days, capped list"] = took = time.perf_counter() - t0
        t0 = time.perf_counter()
        lh.build(db, people, m.LoginFilter(), PERIOD, NOW, "UTC", with_rows=True)
        TIMINGS["login history, every person, the report's week"] = time.perf_counter() - t0
    h = built.history
    assert h.capped and sum(len(g.rows) for g in h.groups) == m.LOGIN_ROW_CAP and h.total_rows > 100_000
    assert took < 5.0


def test_whole_report_speed(b1_world):
    w = b1_world
    d = m.ReportDefinition(name="All", mode="companies", parts=ALL_PARTS,
                           companies=[m.CompanyChoice(c) for c in [w["acme"], w["beta"], *w["fillers"]]],
                           sheets=list(m.EXTRA_SHEETS), login=m.LoginFilter(kinds="both", columns=["method"]),
                           formats=m.Formats(pdf=True, xlsx=True))
    t0 = time.perf_counter()
    model = build(root(w), d)
    TIMINGS["whole report, 12 companies, every part and sheet"] = took = time.perf_counter() - t0
    t0 = time.perf_counter()
    build(root(w), m.ReportDefinition(name="Platform", parts=ALL_PARTS, sheets=["by_job"]))
    TIMINGS["whole report, platform, every part"] = time.perf_counter() - t0
    assert len(model.sections) == len(ALL_PARTS) and took < 10.0
    assert not any("could not be read" in n.lower() for n in model.notes), model.notes
    assert not any(n[0] == "Report notes" and "could not" in n[1] for n in model.board.notes)
    print("\nB1-TIMINGS " + json.dumps({k: round(v, 3) for k, v in TIMINGS.items()}))


def test_options_out_for_the_database(b1_world):
    w = b1_world
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        o = builder.options_out(db, dev(w))
    assert o["login_columns"][0]["key"] == "method" and o["starts"]
