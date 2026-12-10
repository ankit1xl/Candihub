# featureos:page-performance@1.2.0
"""The super admin's read-only company view.

The super admin can open one company and see its records as its employees do (the read-only role), and change
nothing: every request that would write is refused, and so is any write that reaches the database (the transaction
is read-only). Starting, leaving and what is looked at are on record in the platform's log and the company's own.
"""

import os
import re
from datetime import datetime, timedelta, timezone

import jwt
import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from psycopg.errors import ReadOnlySqlTransaction  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402

from app import tenancy  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models import Candidate, JobDescription, User  # noqa: E402
from app.security import COOKIE_NAME, hash_password  # noqa: E402
from tests.dbkit import add_company, company_id, company_session, engine, reset_schema  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"


def add_user(email, role, company=None):
    with session_scope() as db:
        u = User(email=email, full_name=email.split("@")[0].title(), role=role, is_active=True,
                 company_id=None if role == "super_admin" else company, password_hash=hash_password(PW))
        db.add(u)
        db.flush()
        return u.id


def login(app, email):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


def add_records(cid, job_title, candidate_name):
    with company_session(cid) as db:
        db.add(JobDescription(title=job_title, status="ready", source_type="text"))
        c = Candidate(full_name=candidate_name, email=f"{candidate_name.split()[0].lower()}@example.com", status="active")
        db.add(c)
        db.flush()
        return c.id


def counts(cid):
    with engine.connect() as conn:
        return conn.execute(text("SELECT (SELECT count(*) FROM job_descriptions WHERE company_id = :c), "
                                 "(SELECT count(*) FROM candidates WHERE company_id = :c), "
                                 "(SELECT count(*) FROM users)"), {"c": cid}).one()


def audit_rows(action, company):
    with engine.connect() as conn:
        q = "SELECT user_id, entity_id, details FROM audit_logs WHERE action = :a AND " + (
            "company_id IS NULL" if company is None else "company_id = :c") + " ORDER BY id"
        return conn.execute(text(q), {"a": action, "c": company}).all()


def claims(client):
    return jwt.decode(client.cookies.get(COOKIE_NAME), get_settings().jwt_secret, algorithms=["HS256"])


@pytest.fixture(scope="module")
def ctx():
    reset_schema()
    from app.main import app

    with TestClient(app) as boot:  # runs start-up: migrations
        a = company_id()
        b = add_company("Beta Works")
        off = add_company("Gamma Off", active=False)
        sup = add_user("super@example.com", "super_admin")
        add_user("dev@example.com", "developer", a)
        add_user("rec@example.com", "recruiter", a)
        add_user("emp@example.com", "employee", a)
        add_user("dev.b@example.com", "developer", b)
        ca = add_records(a, "Site Engineer", "Asha Rao")
        add_records(b, "Beta Secret Role", "Bruno Beta")
        add_records(off, "Gamma Role", "Gina Gamma")
        yield {"app": app, "a": a, "b": b, "off": off, "super_id": sup, "cand_a": ca, "boot": boot}


def view(client, cid):
    return client.post(f"/api/companies/{cid}/view", headers=H)


def exit_view(client):
    return client.post("/api/auth/view/exit", headers=H)


# ---------------------------------------------------------------- who can start one

def test_only_the_super_admin_starts_a_view(ctx):
    app, a = ctx["app"], ctx["a"]
    for email in ("dev@example.com", "rec@example.com", "emp@example.com"):
        c = login(app, email)
        assert view(c, a).status_code == 403, email
        assert c.get("/api/auth/me").json()["viewing"] is None
    sup = login(app, "super@example.com")
    assert view(sup, 999999).status_code == 404
    assert sup.post(f"/api/companies/{a}/view").status_code == 403  # no X-Requested-With: refused (CSRF)
    assert TestClient(app).post(f"/api/companies/{a}/view", headers=H).status_code == 401
    assert sup.get("/api/auth/me").json()["viewing"] is None


# ---------------------------------------------------------------- what a view shows

def test_a_view_shows_that_company_as_its_employees_see_it(ctx):
    app, a = ctx["app"], ctx["a"]
    sup = login(app, "super@example.com")
    before = claims(sup)
    r = view(sup, a)
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["role"] == "employee" and me["real_role"] == "super_admin" and me["id"] == ctx["super_id"]
    assert me["company"]["id"] == a and me["viewing"]["company"]["id"] == a and me["viewing"]["company"]["is_active"]
    assert me["viewing"]["since"]
    assert sup.get("/api/auth/me").json() == me
    after = claims(sup)
    assert after["view"] == a and after["exp"] == before["exp"]  # a view never extends the session

    assert [j["title"] for j in sup.get("/api/jobs").json()["items"]] == ["Site Engineer"]
    names = [c["full_name"] for c in sup.get("/api/candidates").json()["items"]]
    assert names == ["Asha Rao"]
    for path in ("/api/dashboard", "/api/dashboard/overview", "/api/pipeline/summary", "/api/pipeline/cvs",
                 "/api/processing", "/api/scoring-model", f"/api/candidates/{ctx['cand_a']}", "/api/search?q=asha"):
        assert sup.get(path).status_code == 200, path
    # Only what an employee may see: no platform, no company settings or accounts, no original CV files.
    for path in ("/api/companies", "/api/platform", "/api/settings", "/api/users", "/api/audit-logs",
                 "/api/rejections/settings", "/api/documents/1/file", "/api/ai/status"):
        assert sup.get(path).status_code == 403, path
    assert exit_view(sup).status_code == 200


def test_nothing_can_be_changed_in_a_view(ctx):
    app, a = ctx["app"], ctx["a"]
    sup = login(app, "super@example.com")
    assert view(sup, a).status_code == 200
    start = counts(a)
    app.openapi_schema = None
    walked = 0
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            m = method.upper()
            if m not in ("POST", "PUT", "PATCH", "DELETE") or not path.startswith("/api/"):
                continue
            if path in ("/api/auth/logout", "/api/auth/view/exit", "/api/companies/{company_id}/view",
                        "/api/auth/login", "/api/auth/login/code", "/api/auth/login/code/verify"):
                continue  # leaving the view, starting one, or signing in: not changes to a company
            filled = re.sub(r"\{(\w+)\}", lambda p: {"company_id": str(a), "cid": str(ctx["cand_a"])}.get(p.group(1), "1"), path)
            r = sup.request(m, filled, json={}, headers=H)
            assert r.status_code == 403, f"{m} {path}: {r.status_code} {r.text}"
            assert "read-only view of 1XL Infra" in r.json()["detail"], f"{m} {path}: {r.text}"
            walked += 1
    assert walked > 50
    assert counts(a) == start
    assert sup.get("/api/auth/me").json()["viewing"]["company"]["id"] == a  # still viewing
    assert exit_view(sup).status_code == 200


def test_the_database_refuses_writes_in_a_view(ctx):
    a = ctx["a"]
    with pytest.raises(DBAPIError) as err, tenancy.use(tenancy.company(a, read_only=True)), session_scope() as db:
        db.add(JobDescription(title="Sneaky", status="ready", source_type="text"))
        db.flush()
    assert isinstance(err.value.orig, ReadOnlySqlTransaction)
    # Switching to the system scope inside the same transaction does not make it writable again.
    with tenancy.use(tenancy.company(a, read_only=True)), session_scope() as db:
        db.execute(select(func.count()).select_from(JobDescription)).scalar_one()
        tenancy.bind(db, tenancy.SYSTEM)
        with pytest.raises(DBAPIError) as err:
            db.execute(text("UPDATE job_descriptions SET title = 'x'"))
        assert isinstance(err.value.orig, ReadOnlySqlTransaction)
        db.rollback()
    with company_session(a) as db:  # an ordinary company session still writes
        assert db.execute(select(func.count()).select_from(JobDescription)).scalar_one() == 1
    with pytest.raises(ValueError):
        tenancy.Tenant("platform", None, True)


# ---------------------------------------------------------------- on record

def test_a_view_is_on_record_in_both_logs(ctx):
    app, a = ctx["app"], ctx["a"]
    sup, dev = login(app, "super@example.com"), login(app, "dev@example.com")
    n_started = len(audit_rows("company.view_started", a))
    n_viewed = len(audit_rows("candidate.viewed", a))
    assert view(sup, a).status_code == 200
    assert view(sup, a).status_code == 200  # opening the same company again is not a second start
    assert len(audit_rows("company.view_started", a)) == n_started + 1
    assert audit_rows("company.view_started", None)[-1].entity_id == str(a)
    assert sup.get(f"/api/candidates/{ctx['cand_a']}").status_code == 200
    viewed = audit_rows("candidate.viewed", a)
    assert len(viewed) == n_viewed + 1
    assert viewed[-1].user_id == ctx["super_id"] and viewed[-1].details.get("read_only_view") is True
    assert exit_view(sup).json()["viewing"] is None
    ended = audit_rows("company.view_ended", a)[-1]
    assert ended.details["reason"] == "exit" and ended.details["seconds"] >= 0
    assert audit_rows("company.view_ended", None)[-1].entity_id == str(a)
    # The company's developer sees it in their own audit log, under the super admin's name.
    log = dev.get("/api/audit-logs?action=company").json()["items"]
    assert {e["action"] for e in log} >= {"company.view_started", "company.view_ended"}
    assert all(e["user"] == "Super" for e in log)
    assert any(e["action"] == "candidate.viewed" and e["user"] == "Super"
               for e in dev.get("/api/audit-logs?action=candidate").json()["items"])


# ---------------------------------------------------------------- how a view ends

def test_exit_and_sign_out_end_a_view(ctx):
    app, a, b = ctx["app"], ctx["a"], ctx["b"]
    sup = login(app, "super@example.com")
    before = claims(sup)
    assert view(sup, a).status_code == 200
    me = exit_view(sup).json()
    assert me["role"] == "super_admin" and me["viewing"] is None and me["company"] is None
    assert "view" not in claims(sup) and claims(sup)["exp"] == before["exp"]
    assert sup.get("/api/candidates").status_code == 403  # back to totals only
    assert sup.get("/api/companies").status_code == 200
    assert exit_view(sup).status_code == 200  # leaving twice is harmless

    # Switching straight to another company ends the first view.
    assert view(sup, a).status_code == 200
    assert view(sup, b).json()["viewing"]["company"]["name"] == "Beta Works"
    assert audit_rows("company.view_ended", a)[-1].details["reason"] == "switched"
    assert [j["title"] for j in sup.get("/api/jobs").json()["items"]] == ["Beta Secret Role"]

    assert sup.post("/api/auth/logout", headers=H).status_code == 200
    assert audit_rows("company.view_ended", b)[-1].details["reason"] == "sign_out"
    assert sup.get("/api/auth/me").status_code == 401


def test_a_switched_off_company_can_be_viewed(ctx):
    app, off = ctx["app"], ctx["off"]
    sup = login(app, "super@example.com")
    me = view(sup, off).json()
    assert me["viewing"]["company"]["is_active"] is False
    assert [j["title"] for j in sup.get("/api/jobs").json()["items"]] == ["Gamma Role"]
    assert exit_view(sup).status_code == 200


def test_a_deleted_company_ends_its_view(ctx):
    app = ctx["app"]
    gone = add_company("Delta Gone")
    sup = login(app, "super@example.com")
    assert view(sup, gone).status_code == 200
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM companies WHERE id = :c"), {"c": gone})
    me = sup.get("/api/auth/me").json()
    assert me["role"] == "super_admin" and me["viewing"] is None
    assert sup.get("/api/candidates").status_code == 403
    assert exit_view(sup).status_code == 200


def test_view_claims_in_other_sessions_are_ignored(ctx):
    app, a, b = ctx["app"], ctx["a"], ctx["b"]
    dev = login(app, "dev@example.com")
    forged = {**claims(dev), "view": b}
    dev.cookies.clear()
    dev.cookies.set(COOKIE_NAME, jwt.encode(forged, get_settings().jwt_secret, algorithm="HS256"))
    assert claims(dev)["view"] == b  # the forged session is the one sent
    me = dev.get("/api/auth/me").json()
    assert me["role"] == "developer" and me["viewing"] is None and me["company"]["id"] == a
    assert [j["title"] for j in dev.get("/api/jobs").json()["items"]] == ["Site Engineer"]
    # A view claim the server did not sign is no session at all.
    sup = login(app, "super@example.com")
    bad = {**claims(sup), "view": b, "exp": datetime.now(timezone.utc) + timedelta(hours=1)}
    sup.cookies.clear()
    sup.cookies.set(COOKIE_NAME, jwt.encode(bad, "not-the-secret-not-the-secret-not-the-secret", algorithm="HS256"))
    assert sup.get("/api/auth/me").status_code == 401
