# featureos:global-header@1.0.0
"""Global header, end to end against PostgreSQL: the search index stays in step with writes, ranking, permission
filtering of rows and facet counts, the results page's filters, limits and errors, and notifications (endpoints and
the events that create them)."""

import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.db import session_scope as session_scope_raw  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from app import tenancy  # noqa: E402
from tests.dbkit import company_id, engine, in_company, member  # noqa: E402
from app.models import (  # noqa: E402
    AppSetting, Candidate, CandidateDocument, JobDescription, MailConnection, Notification, SearchDocument, User,
)
from app.security import hash_password  # noqa: E402
from app.services import notifications, search  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
ADMIN, REC, VIEWER = "head.admin@example.com", "rita.recruiter@example.com", "victor.viewer@example.com"
DEV = "dana.developer@example.com"


@pytest.fixture(scope="module")
def app():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from app.main import app as fastapi_app

    with TestClient(fastapi_app):  # start-up: migrations, backfill, index hooks
        pass
    with session_scope() as db:
        for email, role, name in ((ADMIN, "super_admin", "Head Admin"), (REC, "recruiter", "Rita Recruiter"),
                                  (VIEWER, "employee", "Victor Viewer"), (DEV, "developer", "Dana Developer")):
            db.add(member(email=email, full_name=name, role=role, is_active=True, password_hash=hash_password(PW)))
    return fastapi_app


@pytest.fixture(autouse=True)
def clean(app):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rate_limit_hits"))
        conn.execute(text("DELETE FROM notifications"))
        conn.execute(text("DELETE FROM candidates"))
        conn.execute(text("DELETE FROM job_descriptions"))
        conn.execute(text("DELETE FROM search_documents WHERE module <> 'people'"))
    yield


def signed_in(app, email):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


def uid(email):
    with session_scope() as db:
        return db.execute(select(User.id).where(User.email == email)).scalar_one()


def add_candidate(name, title=None, location=None, email=None, status="active"):
    with session_scope() as db:
        c = Candidate(full_name=name, current_title=title, location=location, email=email, status=status)
        db.add(c)
        db.flush()
        return c.id


def add_job(title, status="ready", department=None):
    with session_scope() as db:
        j = JobDescription(title=title, status=status, source_type="text", department=department)
        db.add(j)
        db.flush()
        return j.id


def doc(module, ref):
    with tenancy.use(tenancy.SYSTEM), session_scope_raw() as db:  # every company's index rows
        return db.execute(select(SearchDocument).where(SearchDocument.module == module, SearchDocument.ref_id == ref)).scalar_one_or_none()


# ---------------------------------------------------------------- the index

def test_migration_creates_both_tables(app):
    with engine.connect() as conn:
        tables = {r[0] for r in conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"))}
        uniq = conn.execute(text("SELECT count(*) FROM pg_indexes WHERE tablename = 'search_documents' "
                                 "AND indexdef ILIKE '%UNIQUE%(module, ref_id)%'")).scalar_one()
    assert {"notifications", "search_documents"} <= tables and uniq == 1


def test_the_index_follows_every_write(app):
    cid = add_candidate("José Fernández", "Data engineer", "Lisbon", "jose@example.com")
    d = doc("candidates", f"#{cid}")
    assert d.title == "José Fernández" and d.title_norm == "jose fernandez" and d.ref_norm == str(cid)
    assert d.sub == "Data engineer · Lisbon · jose@example.com" and d.status == "Active" and d.href == f"/candidates/{cid}"
    with session_scope() as db:
        c = db.get(Candidate, cid)
        c.full_name, c.status = "José F. Fernández", "archived"
    d = doc("candidates", f"#{cid}")
    assert d.title == "José F. Fernández" and d.status == "Archived"
    # A rolled-back write never reaches the index
    with tenancy.use(tenancy.company(company_id())), SessionLocal() as db:
        db.get(Candidate, cid).full_name = "Never saved"
        db.flush()
        db.rollback()
    assert doc("candidates", f"#{cid}").title == "José F. Fernández"
    with session_scope() as db:
        db.delete(db.get(Candidate, cid))
    assert doc("candidates", f"#{cid}") is None


def test_jobs_link_to_scores_when_ready(app):
    jid = add_job("Platform engineer", status="review", department="Engineering")
    assert doc("jobs", f"#{jid}").href == f"/jobs/{jid}" and doc("jobs", f"#{jid}").status == "Needs review"
    with session_scope() as db:
        db.get(JobDescription, jid).status = "ready"
    assert doc("jobs", f"#{jid}").href == f"/jobs/{jid}/match"


def test_accounts_are_indexed_for_the_super_admin_only(app):
    d = doc("people", f"#{uid(REC)}")
    assert d is not None and d.roles == ["developer", "super_admin"] and d.sub == f"{REC} · Recruiter"
    assert d.company_id == company_id() and d.platform_visible
    sup = doc("people", f"#{uid(ADMIN)}")
    assert sup.company_id is None and sup.platform_visible


def test_backfill_and_reconcile(app):
    # Records written around the ORM (as an old installation would have them) are found after the backfill
    with engine.begin() as conn:
        in_company(conn)
        cid = conn.execute(text("INSERT INTO candidates (full_name) VALUES ('Backfilled Person') RETURNING id")).scalar_one()
        conn.execute(text("DELETE FROM app_settings WHERE key = :k"), {"k": search.VERSIONS_KEY})
    assert doc("candidates", f"#{cid}") is None
    with session_scope() as db:
        filled = search.backfill_if_needed(db)
    assert filled.get("candidates", 0) >= 1 and doc("candidates", f"#{cid}") is not None
    with session_scope() as db:
        assert search.backfill_if_needed(db) == {}  # nothing to do the second time
    # A record deleted around the ORM is dropped by the nightly reconcile
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM candidates WHERE id = :i"), {"i": cid})
    with session_scope() as db:
        search.reconcile(db)
    assert doc("candidates", f"#{cid}") is None


def test_nightly_reconcile_runs_once_a_night(app):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM app_settings WHERE key = :k"), {"k": search.RECONCILE_KEY})
    night = datetime(2026, 11, 30, 2, 5)
    assert search.reconcile_nightly(datetime(2026, 11, 30, 1, 59)) is False  # before 02:00
    assert search.reconcile_nightly(night) is True
    assert search.reconcile_nightly(night + timedelta(hours=3)) is False      # already done tonight
    with session_scope() as db:
        assert db.get(AppSetting, search.RECONCILE_KEY).value == "2026-11-30"


# ---------------------------------------------------------------- the palette

def test_palette_groups_and_ranking(app):
    a = add_candidate("Asha Rao", "Data engineer")
    add_candidate("Natasha Ash", "Designer")
    add_candidate("Ashok Kumar", "Analyst")
    add_candidate("Priya Ashworth", "Tester")
    add_candidate("Leo Brand", "Works with asha data")
    add_job("Asha's team lead")
    c = signed_in(app, REC)
    r = c.get("/api/search/palette", params={"q": "asha"})
    assert r.status_code == 200, r.text
    body = r.json()
    cands = next(g for g in body["groups"] if g["module"] == "candidates")
    assert cands["total"] == 3 and len(cands["items"]) == 3 and cands["label"] == "Candidates"  # Asha, Natasha, Leo (sub)
    assert cands["items"][0]["title"] == "Asha Rao" and cands["items"][0]["id"] == f"#{a}"
    assert [i["title"] for i in cands["items"]][-1] == "Leo Brand"  # context-line matches rank last
    assert body["total"] == sum(g["total"] for g in body["groups"])
    # Scoped to one module; at most perGroup rows
    r = c.get("/api/search/palette", params={"q": "ash", "module": "jobs"}).json()
    assert [g["module"] for g in r["groups"]] == ["jobs"]
    r = c.get("/api/search/palette", params={"q": "ash", "perGroup": 1}).json()
    assert all(len(g["items"]) == 1 for g in r["groups"])
    assert r["groups"][0]["items"][0]["title"] in ("Ashok Kumar", "Asha's team lead")  # starts-with rows lead


def test_palette_validation(app):
    c = signed_in(app, REC)
    for params in ({"q": ""}, {"q": "   "}, {"q": "x" * 201}, {"q": "a", "perGroup": 11}, {"q": "a", "perGroup": 0}):
        assert c.get("/api/search/palette", params=params).status_code == 422, params
    # A hidden or unknown scope is ignored rather than revealing anything
    add_candidate("Head Hunter")
    r = c.get("/api/search/palette", params={"q": "head", "module": "people"}).json()
    assert {g["module"] for g in r["groups"]} == {"candidates"}


# ---------------------------------------------------------------- the results page and permissions

def test_hidden_records_are_never_rows_or_facet_counts(app):
    add_candidate("Admin Assistant", "Office admin")
    as_rec = signed_in(app, REC).get("/api/search", params={"q": "admin"}).json()
    assert [i["title"] for i in as_rec["items"]] == ["Admin Assistant"]
    assert as_rec["total"] == 1 and as_rec["withheld"] == 0  # the super admin's account is not even counted
    assert [f["value"] for f in as_rec["facets"]["module"]] == ["candidates"]
    assert all(f["value"] != "Account" for f in as_rec["facets"]["type"])
    # Asking for the hidden module by name changes nothing
    forced = signed_in(app, REC).get("/api/search", params={"q": "admin", "module": "people"}).json()
    assert forced["total"] == 1 and forced["applied"]["module"] == [] and forced["withheld"] == 0
    # A colleague's account (developers only) is withheld from the recruiter, and counted as such
    dana = signed_in(app, REC).get("/api/search", params={"q": "dana"}).json()
    assert dana["total"] == 0 and dana["withheld"] == 1
    as_dev = signed_in(app, DEV).get("/api/search", params={"q": "admin"}).json()
    assert [i["title"] for i in as_dev["items"]] == ["Admin Assistant"]  # the super admin's account is not theirs
    # The super admin finds accounts, never a company's candidates
    as_admin = signed_in(app, ADMIN).get("/api/search", params={"q": "admin"}).json()
    assert [i["title"] for i in as_admin["items"]] == ["Head Admin"]
    assert {f["value"] for f in as_admin["facets"]["module"]} == {"people"}
    forced = signed_in(app, ADMIN).get("/api/search", params={"q": "admin", "module": "candidates"}).json()
    assert forced["items"] == [] or all(i["module"] == "people" for i in forced["items"])
    # The palette and the modules list hide the module too
    pal = signed_in(app, VIEWER).get("/api/search/palette", params={"q": "admin"}).json()
    assert {g["module"] for g in pal["groups"]} == {"candidates"} and pal["total"] == 1
    assert [m["module"] for m in signed_in(app, VIEWER).get("/api/search/modules").json()] == ["candidates", "jobs"]
    assert [m["module"] for m in signed_in(app, DEV).get("/api/search/modules").json()] == ["candidates", "jobs", "people"]
    assert [m["module"] for m in signed_in(app, ADMIN).get("/api/search/modules").json()] == ["people"]


def test_a_facet_ignores_its_own_selection(app):
    for i in range(3):
        add_candidate(f"Nova Person {i}", status="archived" if i == 0 else "active")
    add_job("Nova launch", status="ready")
    add_job("Nova hiring", status="draft")
    c = signed_in(app, REC)
    body = c.get("/api/search", params={"q": "nova", "module": "candidates"}).json()
    assert body["total"] == 3
    assert {f["value"]: f["count"] for f in body["facets"]["module"]} == {"candidates": 3, "jobs": 2}  # jobs still 2
    assert {f["value"]: f["count"] for f in body["facets"]["status"]} == {"Active": 2, "Archived": 1}  # module applied
    body = c.get("/api/search", params=[("q", "nova"), ("module", "candidates"), ("status", "Archived")]).json()
    assert body["total"] == 1 and {f["value"]: f["count"] for f in body["facets"]["module"]} == {"candidates": 1}
    # Every facet count equals the rows that facet produces
    for f in body["facets"]["status"]:
        n = c.get("/api/search", params=[("q", "nova"), ("module", "candidates"), ("status", f["value"])]).json()["total"]
        assert n == f["count"]
    # A ticked value stays listed even when other filters leave it nothing
    body = c.get("/api/search", params=[("q", "nova"), ("module", "jobs"), ("status", "Archived")]).json()
    assert body["total"] == 0 and any(f["value"] == "Archived" for f in body["facets"]["status"])
    # Values the query cannot reach are ignored, not errors
    assert c.get("/api/search", params=[("q", "nova"), ("status", "Old status")]).json()["total"] == 5


def test_dates_sorting_and_pages(app):
    ids = [add_candidate(f"Zed Person {i:02d}") for i in range(11)]
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        for n, cid in enumerate(ids):  # Zed Person 00 is the oldest, 100 days ago
            conn.execute(text("UPDATE search_documents SET date = :d WHERE module = 'candidates' AND ref_id = :r"),
                         {"d": now - timedelta(days=100 - n * 10), "r": f"#{cid}"})
    c = signed_in(app, REC)
    page1 = c.get("/api/search", params={"q": "zed", "sort": "newest"}).json()
    assert page1["total"] == 11 and page1["pageSize"] == 8 and len(page1["items"]) == 8
    assert page1["items"][0]["title"] == "Zed Person 10"
    page2 = c.get("/api/search", params={"q": "zed", "sort": "newest", "page": 2}).json()
    assert [i["title"] for i in page2["items"]] == ["Zed Person 02", "Zed Person 01", "Zed Person 00"]
    assert c.get("/api/search", params={"q": "zed", "sort": "oldest"}).json()["items"][0]["title"] == "Zed Person 00"
    assert c.get("/api/search", params={"q": "zed", "date": "30"}).json()["total"] == 3  # 10, 20 and 0 days old
    day = (now - timedelta(days=40)).date().isoformat()
    custom = c.get("/api/search", params={"q": "zed", "date": "custom", "from": day, "to": day}).json()
    assert [i["title"] for i in custom["items"]] == ["Zed Person 06"]
    assert c.get("/api/search", params={"q": "zed", "date": "forever"}).json()["total"] == 11  # unknown range: any time


def test_results_page_errors(app):
    c = signed_in(app, REC)
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
    for params in ({"q": ""}, {"q": "a", "sort": "random"}, {"q": "a", "page": 0}, {"q": "a", "page": "x"},
                   {"q": "a", "date": "custom"}, {"q": "a", "date": "custom", "from": "2026-01-02", "to": "2026-01-01"},
                   {"q": "a", "date": "custom", "from": "2026-01-01", "to": tomorrow}):
        assert c.get("/api/search", params=params).status_code == 422, params


def test_search_is_rate_limited(app):
    c = signed_in(app, VIEWER)
    for _ in range(30):
        assert c.get("/api/search/palette", params={"q": "a"}).status_code == 200
    r = c.get("/api/search", params={"q": "a"})
    assert r.status_code == 429 and 1 <= int(r.headers["Retry-After"]) <= 10
    assert r.json()["detail"].startswith("Too many searches")
    # Another person is not affected
    assert signed_in(app, REC).get("/api/search/palette", params={"q": "a"}).status_code == 200


def test_signed_out_callers_get_401(app):
    anon = TestClient(app)
    for path in ("/api/search/modules", "/api/search/palette?q=a", "/api/search?q=a", "/api/notifications",
                 "/api/notifications/unread-count"):
        assert anon.get(path).status_code == 401, path
    assert anon.post("/api/notifications/read-all", headers=H).status_code == 401
    assert anon.post("/api/notifications/1/read", headers=H).status_code == 401


# ---------------------------------------------------------------- notifications

def _notify(email, n=1, kind="cvs_received"):
    with session_scope() as db:
        for i in range(n):
            notifications.notify(db, [uid(email)], kind, [notifications.part(f"Note {i}", bold=True)], "/pipeline")


def test_notification_endpoints(app):
    _notify(REC, 25)
    _notify(VIEWER, 1)
    c = signed_in(app, REC)
    assert c.get("/api/notifications/unread-count").json() == {"count": 25}
    first = c.get("/api/notifications").json()
    assert len(first["items"]) == 20 and first["unread"] == 25 and first["nextCursor"]
    assert first["items"][0]["parts"] == [{"text": "Note 24", "bold": True}] and first["items"][0]["readAt"] is None
    rest = c.get("/api/notifications", params={"cursor": first["nextCursor"]}).json()
    assert len(rest["items"]) == 5 and rest["nextCursor"] is None
    assert {i["id"] for i in first["items"]}.isdisjoint({i["id"] for i in rest["items"]})
    nid = first["items"][0]["id"]
    assert c.post(f"/api/notifications/{nid}/read", headers=H).status_code == 204
    assert c.post(f"/api/notifications/{nid}/read", headers=H).status_code == 204  # already read: still fine
    assert c.get("/api/notifications/unread-count").json() == {"count": 24}
    assert len(c.get("/api/notifications", params={"filter": "unread", "limit": 50}).json()["items"]) == 24
    # Someone else's notification, or a made-up id, is "not found"
    with session_scope() as db:
        other = db.execute(select(Notification.id).where(Notification.user_id == uid(VIEWER))).scalar_one()
    for bad in (other, 999999999, "abc"):
        assert c.post(f"/api/notifications/{bad}/read", headers=H).status_code == 404
    assert c.post("/api/notifications/read-all", headers=H).json() == {"updated": 24}
    assert c.post("/api/notifications/read-all", headers=H).json() == {"updated": 0}
    assert c.get("/api/notifications/unread-count").json() == {"count": 0}
    assert signed_in(app, VIEWER).get("/api/notifications/unread-count").json() == {"count": 1}  # untouched
    assert c.get("/api/notifications", params={"filter": "nope"}).status_code == 422
    assert c.get("/api/notifications", params={"limit": 51}).status_code == 422
    assert c.post("/api/notifications/read-all").status_code == 403  # the CSRF header is still required


def test_a_failed_cv_notifies_its_uploader_or_the_developers(app):
    from app.worker.runner import _on_final_failure

    with session_scope() as db:
        mine = CandidateDocument(original_filename="asha-rao.pdf", mime_type="application/pdf", file_size=10,
                                 sha256="a" * 64, uploaded_by=uid(REC), source="upload")
        mailed = CandidateDocument(original_filename="from-inbox.pdf", mime_type="application/pdf", file_size=10,
                                   sha256="b" * 64, uploaded_by=None, source="email")
        db.add_all([mine, mailed])
        db.flush()
        ids = mine.id, mailed.id
    with tenancy.use(tenancy.company(company_id())):  # as the worker runs it: inside the job's company
        for d in ids:
            _on_final_failure({"job_type": "cv_process", "document_id": d, "job_description_id": None}, "Could not read it")
    with session_scope() as db:
        rows = db.execute(select(Notification.user_id, Notification.kind, Notification.parts, Notification.href)).all()
    assert sorted((r.user_id, r.parts[0]["text"]) for r in rows) == sorted([(uid(REC), "asha-rao.pdf"), (uid(DEV), "from-inbox.pdf")])
    assert all(r.kind == "cv_failed" and r.href == "/processing" for r in rows)


def test_a_failed_job_updates_the_index(app):
    from app.worker.runner import _on_final_failure

    jid = add_job("Broken job", status="processing")
    with tenancy.use(tenancy.company(company_id())):
        _on_final_failure({"job_type": "jd_extract", "document_id": None, "job_description_id": jid}, "boom")
    assert doc("jobs", f"#{jid}").status == "Failed"


def test_a_disconnected_inbox_notifies_the_developers_and_the_super_admin_once(app):
    from app.mail.poller import _set_status

    with session_scope() as db:
        conn = MailConnection(email="hr@example.com", status="connected")
        db.add(conn)
        db.flush()
        cid = conn.id
    try:
        with tenancy.use(tenancy.company(company_id())):  # as the poller runs it: inside the mailbox's company
            _set_status(cid, "reauth_required", "Google sign-in expired")
            _set_status(cid, "reauth_required", "Still expired")  # every later check: no second notification
            _set_status(cid, "error", "Gmail timed out")             # transient errors do not notify
        with session_scope() as db:
            rows = db.execute(select(Notification.user_id, Notification.kind, Notification.parts)).all()
        assert sorted((r.user_id, r.kind) for r in rows) == sorted([(uid(ADMIN), "inbox_attention"),
                                                                     (uid(DEV), "inbox_attention")])
        assert all({"text": "hr@example.com", "bold": True} in r.parts for r in rows)
    finally:
        with engine.begin() as c:
            c.execute(text("DELETE FROM mail_connections WHERE id = :i"), {"i": cid})


def test_new_cvs_and_duplicates_notify_recruiters_and_developers(app):
    with session_scope() as db:
        staff = notifications.staff_ids(db)
    assert sorted(staff) == sorted([uid(DEV), uid(REC)])  # never the read-only user, never the super admin
    with session_scope() as db:
        assert sorted(notifications.admin_ids(db)) == [uid(DEV)]
        assert sorted(notifications.admin_ids(db, include_super_admin=True)) == sorted([uid(DEV), uid(ADMIN)])
