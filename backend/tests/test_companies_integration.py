"""Companies: each one's hiring data sealed off from every other company, and from the super admin.

Covers the database safety net (row-level security as the application's own role), every kind of company record
asked for by a member of another company (always "not found"), search, exports and skill suggestions, the same CV
sent to two companies, and the super admin's company management: counts only, switch off and on, delete.
"""

import os

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402

from app import tenancy  # noqa: E402
from app.ai.provider import set_provider_override  # noqa: E402
from app.db import engine as app_engine  # noqa: E402
from app.db import session_scope, verify_row_level_security  # noqa: E402
from app.models import (  # noqa: E402
    Candidate,
    CandidateDocument,
    CandidateSkill,
    JobDescription,
    MailConnection,
    MailMessage,
    Notification,
    Skill,
    User,
)
from app.security import hash_password  # noqa: E402
from app.services import storage  # noqa: E402
from app.worker.runner import work_once  # noqa: E402
from tests.dbkit import add_company, company_id, company_session, engine, reset_schema  # noqa: E402
from tests.fakes import SyntheticProvider, cv_text  # noqa: E402
from tests.test_integration import ALEX, FIXTURES, make_docx  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
SECRET_NAME = "Zebediah Quartermaine"  # a candidate of company A: must never show outside A


def add_user(email, role, company=None, name=None):
    with session_scope() as db:
        u = User(email=email, full_name=name or email.split("@")[0].title(), role=role, is_active=True,
                 company_id=company, password_hash=hash_password(PW))
        db.add(u)
        db.flush()
        return u.id


def login(app, email, expect=200):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == expect, r.text
    return c


def drain_queue():
    for _ in range(200):
        if not work_once("test-worker"):
            return
    raise AssertionError("queue did not drain")


@pytest.fixture(scope="module")
def ctx():
    reset_schema()
    provider = SyntheticProvider(FIXTURES)
    set_provider_override(provider)
    from app.main import app

    with TestClient(app):  # start-up: migrations, the row-level security check
        a, b = company_id(), add_company("Beta Works")
        add_user("super@example.com", "super_admin")
        for co, tag in ((a, "a"), (b, "b")):
            for role in ("developer", "recruiter", "employee"):
                add_user(f"{role}.{tag}@example.com", role, co)
        # Company A's records, written directly
        with company_session(a) as db:
            skill = Skill(name="Zebrafish Genomics", normalized_key="zebrafish-genomics", slug="zebrafish-genomics")
            db.add(skill)
            db.flush()
            cand = Candidate(full_name=SECRET_NAME, email="zeb@example.com", status="active")
            db.add(cand)
            db.flush()
            db.add(CandidateSkill(candidate_id=cand.id, skill_id=skill.id, raw_name=skill.name, evidence_status="documented"))
            path = storage.save_bytes(b"secret cv bytes", "f" * 64, ".pdf", "cv", company_id=a)
            doc = CandidateDocument(original_filename="zeb.pdf", mime_type="application/pdf", file_size=15,
                                    sha256="f" * 64, storage_path=path, candidate_id=cand.id, status="completed",
                                    source="upload")
            job = JobDescription(title="Secret Role", status="ready", source_type="text")
            box = MailConnection(email="hr@alpha.example.com", status="not_connected", enabled=True)
            db.add_all([doc, job, box])
            db.flush()
            msg = MailMessage(gmail_id="g1", mailbox=box.email, connection_id=box.id, status="processed",
                              from_address="zeb@example.com")
            db.add(msg)
            db.flush()
            dev_a = db.execute(select(User.id).where(User.email == "developer.a@example.com")).scalar_one()
            note = Notification(user_id=dev_a, kind="cvs_received", parts=[{"text": "x"}], href="/pipeline")
            db.add(note)
            db.flush()
            ids = {"candidate": cand.id, "document": doc.id, "job": job.id, "mailbox": box.id, "message": msg.id,
                   "notification": note.id, "path": path}
        clients = {f"{role}.{tag}": login(app, f"{role}.{tag}@example.com")
                   for tag in ("a", "b") for role in ("developer", "recruiter", "employee")}
        yield {"app": app, "a": a, "b": b, "ids": ids, "super": login(app, "super@example.com"), **clients,
               "provider": provider}
    set_provider_override(None)


# ---------------------------------------------------------------- the database safety net

def test_the_app_role_is_held_by_row_level_security(ctx):
    verify_row_level_security()  # what start-up checks: passes
    a, b = ctx["a"], ctx["b"]
    with app_engine.connect() as conn:
        user, bypass = conn.execute(text(
            "SELECT current_user, rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
        assert user == "candihub_app" and bypass is False  # even though the test database user is a superuser
        assert conn.execute(text("SELECT count(*) FROM candidates")).scalar() == 0  # no company: nothing
        conn.rollback()
    with app_engine.begin() as conn:
        tenancy.apply(conn, tenancy.company(b))
        assert conn.execute(text("SELECT count(*) FROM candidates")).scalar() == 0  # B sees none of A's
        assert conn.execute(text("SELECT count(*) FROM candidates WHERE id = :i"), {"i": ctx["ids"]["candidate"]}).scalar() == 0
        # B cannot change or delete A's rows: they are not there for it
        assert conn.execute(text("UPDATE candidates SET full_name = 'x' WHERE id = :i"), {"i": ctx["ids"]["candidate"]}).rowcount == 0
        assert conn.execute(text("DELETE FROM candidates WHERE id = :i"), {"i": ctx["ids"]["candidate"]}).rowcount == 0
    # Writing a row into another company is refused
    with pytest.raises(DBAPIError), app_engine.begin() as conn:
        tenancy.apply(conn, tenancy.company(b))
        conn.execute(text("INSERT INTO candidates (full_name, company_id) VALUES ('Planted', :a)"), {"a": a})
    # ...and so is moving one of your own rows there
    with app_engine.begin() as conn:
        tenancy.apply(conn, tenancy.company(b))
        mine = conn.execute(text("INSERT INTO candidates (full_name) VALUES ('Mine') RETURNING id, company_id")).one()
        assert mine.company_id == b  # the company comes from the transaction
    with pytest.raises(DBAPIError), app_engine.begin() as conn:
        tenancy.apply(conn, tenancy.company(b))
        conn.execute(text("UPDATE candidates SET company_id = :a WHERE id = :i"), {"a": a, "i": mine.id})
    # No company: no insert at all
    with pytest.raises(DBAPIError), app_engine.begin() as conn:
        conn.execute(text("INSERT INTO candidates (full_name) VALUES ('Nowhere')"))
    # Even across companies (system scope), a record cannot point at another company's record
    with pytest.raises(DBAPIError), app_engine.begin() as conn:
        tenancy.apply(conn, tenancy.SYSTEM)
        conn.execute(text("INSERT INTO candidate_skills (candidate_id, skill_id, raw_name, evidence_status, company_id) "
                          "SELECT :c, id, 'x', 'documented', :b FROM skills LIMIT 1"), {"c": ctx["ids"]["candidate"], "b": b})
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM candidates WHERE id = :i"), {"i": mine.id})


def test_the_platform_scope_sees_no_company_rows(ctx):
    with app_engine.begin() as conn:
        tenancy.apply(conn, tenancy.PLATFORM)
        for table in ("candidates", "candidate_documents", "job_descriptions", "mail_connections", "mail_messages",
                      "company_settings"):
            assert conn.execute(text(f"SELECT count(*) FROM {table}")).scalar() == 0, table
        # Account entries of the search index are the one thing the super admin finds
        assert conn.execute(text("SELECT count(*) FROM search_documents WHERE module <> 'people'")).scalar() == 0


# ---------------------------------------------------------------- the API: another company's records are "not found"

def test_another_companys_records_are_not_found(ctx):
    i = ctx["ids"]
    reads = [f"/api/candidates/{i['candidate']}", f"/api/candidates/{i['candidate']}/ai-summary",
             f"/api/candidates/{i['candidate']}/scores", f"/api/documents/{i['document']}",
             f"/api/documents/{i['document']}/text", f"/api/documents/{i['document']}/pages/1",
             f"/api/jobs/{i['job']}", f"/api/jobs/{i['job']}/scores", f"/api/jobs/{i['job']}/shortlist",
             f"/api/jobs/{i['job']}/runs", f"/api/pipeline/gmail/mailboxes/{i['mailbox']}/fetch-older",
             f"/api/rejections/messages/{i['message']}"]
    for who in ("developer.b", "recruiter.b", "employee.b"):
        c = ctx[who]
        for path in reads:
            r = c.get(path)
            assert r.status_code in (404, 400) and SECRET_NAME not in r.text, f"{who} GET {path}: {r.status_code} {r.text}"
    for who in ("developer.b", "recruiter.b"):
        c = ctx[who]
        for method, path, body in [
            ("PATCH", f"/api/candidates/{i['candidate']}", {"full_name": "Taken"}),
            ("DELETE", f"/api/candidates/{i['candidate']}", None),
            ("POST", f"/api/candidates/{i['candidate']}/ai-summary", None),
            ("GET", f"/api/documents/{i['document']}/file", None),
            ("POST", f"/api/documents/{i['document']}/retry", None),
            ("DELETE", f"/api/documents/{i['document']}", None),
            ("PATCH", f"/api/jobs/{i['job']}", {"title": "Taken"}),
            ("POST", f"/api/jobs/{i['job']}/archive", None),
            ("POST", f"/api/jobs/{i['job']}/match", {}),
            ("POST", f"/api/jobs/{i['job']}/shortlist", {"candidate_id": i["candidate"]}),
            ("POST", f"/api/pipeline/gmail/mailboxes/{i['mailbox']}/check", None),
            ("POST", f"/api/pipeline/gmail/mailboxes/{i['mailbox']}/fetch-older", {"count": 5}),
            ("POST", f"/api/rejections/messages/{i['message']}/hold", None),
            ("POST", f"/api/notifications/{i['notification']}/read", None),
        ]:
            r = c.request(method, path, json=body, headers=H)
            assert r.status_code in (404, 400), f"{who} {method} {path}: {r.status_code} {r.text}"
    dev_b = ctx["developer.b"]
    for method, path, body in [("PUT", f"/api/pipeline/gmail/mailboxes/{i['mailbox']}", {"enabled": False}),
                               ("DELETE", f"/api/pipeline/gmail/mailboxes/{i['mailbox']}", None),
                               ("POST", "/api/pipeline/gmail/connect", {"mailbox_id": i["mailbox"]})]:
        r = dev_b.request(method, path, json=body, headers=H)
        assert r.status_code in (404, 400), f"{method} {path}: {r.status_code} {r.text}"
    # Nothing changed in A
    with company_session(ctx["a"]) as db:
        assert db.get(Candidate, i["candidate"]).full_name == SECRET_NAME
        assert db.get(MailConnection, i["mailbox"]).enabled is True
        assert db.get(Notification, i["notification"]).read_at is None
    assert storage._resolve(i["path"]).is_file()  # noqa: SLF001
    # A itself still works with them
    assert ctx["recruiter.a"].get(f"/api/candidates/{i['candidate']}").json()["full_name"] == SECRET_NAME


def test_lists_search_exports_and_suggestions_stay_inside_the_company(ctx):
    b, a = ctx["recruiter.b"], ctx["recruiter.a"]
    assert b.get("/api/candidates").json()["total"] == 0 and a.get("/api/candidates").json()["total"] >= 1
    assert b.get("/api/jobs").json()["total"] == 0
    assert b.get("/api/documents").json()["total"] == 0
    assert b.get("/api/pipeline/gmail").json()["mailboxes"] == []
    assert [m["email"] for m in a.get("/api/pipeline/gmail").json()["mailboxes"]] == ["hr@alpha.example.com"]
    assert b.get("/api/pipeline/cvs").json()["total"] == 0 and b.get("/api/pipeline/cvs?view=ignored").json()["total"] == 0
    assert b.get("/api/dashboard").json() != a.get("/api/dashboard").json()
    for who in ("recruiter.b", "developer.b", "super"):
        found = ctx[who].get("/api/search", params={"q": "zebediah"}).json()
        assert found["total"] == 0 and found["withheld"] == 0, who
        pal = ctx[who].get("/api/search/palette", params={"q": "secret role"}).json()
        assert pal["total"] == 0, who
    assert a.get("/api/search", params={"q": "zebediah"}).json()["total"] == 1
    # Skill names are shared by the platform, but suggested only from the company's own records
    assert b.get("/api/skills/suggest", params={"q": "zebra"}).json() == []
    assert a.get("/api/skills/suggest", params={"q": "zebra"}).json() == ["Zebrafish Genomics"]
    assert b.get("/api/skills/suggest", params={"q": "%"}).json() == []  # wildcards are literal
    rows = b.post("/api/exports/rows", json={"source": "candidates", "scope": "all", "params": {}, "columns": ["name"],
                                             "format": "csv", "purpose": "export"}, headers=H).json()
    assert rows["rows"] == []
    dev_b = ctx["developer.b"]
    users = dev_b.post("/api/exports/rows", json={"source": "users", "scope": "all", "params": {}, "columns": ["email"],
                                                   "format": "csv", "purpose": "export"}, headers=H).json()["rows"]
    assert all(r[0].endswith(".b@example.com") for r in users) and len(users) == 3
    assert dev_b.get("/api/notifications").json()["items"] == []


def test_a_large_export_belongs_to_its_owner_and_company(ctx):
    c = ctx["recruiter.a"]
    r = c.post("/api/exports/artefacts", data={"source": "candidates", "filename": "candidates.csv", "rows": "1"},
               files={"file": ("candidates.csv", b"id\r\n1\r\n", "application/octet-stream")}, headers=H)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    for who in ("recruiter.b", "developer.b", "developer.a", "super"):
        assert ctx[who].get(f"/api/exports/artefacts/{aid}/file").status_code == 404, who
    assert c.get(f"/api/exports/artefacts/{aid}/file").content == b"id\r\n1\r\n"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT company_id FROM export_artefacts WHERE id = :i"), {"i": aid}).scalar() == ctx["a"]


# ---------------------------------------------------------------- the same CV in two companies

def test_the_same_cv_in_two_companies_is_two_candidates(ctx):
    cv = make_docx(cv_text("alex", ALEX))
    out = {}
    for tag in ("a", "b"):
        r = ctx[f"recruiter.{tag}"].post("/api/documents/upload", files=[("files", ("alex.docx", cv, "application/octet-stream"))],
                                         headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["counts"] == {"queued": 1, "duplicate": 0, "rejected": 0}, tag  # not another company's duplicate
    drain_queue()
    for tag in ("a", "b"):
        items = ctx[f"recruiter.{tag}"].get("/api/candidates", params={"q": "Alex Morgan"}).json()["items"]
        assert len(items) == 1, tag
        assert items[0]["skill_count"] >= len(items[0]["skills"]) and len(items[0]["skills"]) <= 12, tag
        out[tag] = items[0]["id"]
    assert out["a"] != out["b"]
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT company_id, storage_path FROM candidate_documents WHERE original_filename = 'alex.docx' "
                                 "ORDER BY company_id")).all()
    assert [r.company_id for r in rows] == [ctx["a"], ctx["b"]] and rows[0].storage_path != rows[1].storage_path
    assert all(f"/c{r.company_id}/" in r.storage_path.replace("\\", "/") for r in rows)  # each company's own file
    # Deleting it in A leaves B's candidate and file alone
    assert ctx["recruiter.a"].delete(f"/api/candidates/{out['a']}", headers=H).status_code == 200
    assert ctx["recruiter.b"].get(f"/api/candidates/{out['b']}").status_code == 200
    assert storage._resolve(rows[1].storage_path).is_file()  # noqa: SLF001


# ---------------------------------------------------------------- the super admin: companies, counts only

def owner(tag):
    return {"full_name": f"Owner {tag.title()}", "email": f"owner.{tag}@example.com", "password": PW}


def test_companies_are_created_and_named_carefully(ctx):
    sup = ctx["super"]
    for bad, status in (({"name": " ", "owner": owner("x1")}, 400), ({"name": "x", "owner": owner("x2")}, 400),
                        ({"name": "A\u0000B", "owner": owner("x3")}, 400), ({"name": "beta works", "owner": owner("x4")}, 409),
                        ({"name": "Ok Co", "owner": owner("x5"), "is_active": True}, 422),
                        ({"name": "No Owner Co"}, 422)):
        assert sup.post("/api/companies", json=bad, headers=H).status_code == status, bad
    r = sup.post("/api/companies", json={"name": "  Gamma   Labs ", "owner": owner("gamma")}, headers=H)
    assert r.status_code == 201 and r.json()["name"] == "Gamma Labs" and r.json()["slug"] == "gamma-labs"
    assert r.json()["region"] == "AE" and r.json()["currency"] == "AED" and r.json()["logo_url"] is None
    gid = r.json()["id"]
    assert sup.patch(f"/api/companies/{gid}", json={"name": "1xl infra"}, headers=H).status_code == 409
    assert sup.patch(f"/api/companies/{gid}", json={"name": "Gamma Group"}, headers=H).json()["name"] == "Gamma Group"
    assert sup.get("/api/companies/999999").status_code == 404
    for who in ("developer.a", "recruiter.a", "employee.a"):
        assert ctx[who].get("/api/companies").status_code == 403
        assert ctx[who].get("/api/companies/regions").status_code == 403
        assert ctx[who].post("/api/companies", json={"name": "Mine", "owner": owner("mine")}, headers=H).status_code == 403
        assert ctx[who].patch(f"/api/companies/{ctx['a']}", json={"tagline": "Mine now"}, headers=H).status_code == 403


PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 64


def png_url(extra=b""):
    import base64
    return "data:image/png;base64," + base64.b64encode(PNG + extra).decode()


def test_a_company_starts_with_its_profile_and_its_developer(ctx):
    sup, app = ctx["super"], ctx["app"]
    regions = sup.get("/api/companies/regions").json()
    assert regions["default"] == "AE" and {"code": "GB", "country": "United Kingdom", "currency": "GBP"} in regions["items"]
    body = {
        "name": "Acme Realty", "region": "gb", "owner": {"full_name": "  Ada   Owner ", "email": " Ada@Acme.example.com ", "password": PW},
        "legal_name": "Acme Realty LLC", "website": "acmerealty.example.com", "support_email": "Support@Acme.example.com",
        "support_phone": "+44 20 7946 0000", "office_address": "1 High Street, London", "vat_number": "gb123456789",
        "brand_color": "#1A3330", "tagline": "Homes, sorted", "logo": png_url(),
    }
    r = sup.post("/api/companies", json=body, headers=H)
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["region"], c["country"], c["currency"]) == ("GB", "United Kingdom", "GBP")
    assert c["website"] == "https://acmerealty.example.com" and c["support_email"] == "support@acme.example.com"
    assert c["vat_number"] == "GB123456789" and c["brand_color"] == "#1a3330" and c["tagline"] == "Homes, sorted"
    assert c["logo_url"].startswith(f"/api/companies/{c['id']}/logo?v=")
    assert c["counts"]["users"]["developer"]["active"] == 1

    # The owner is the company's developer and can sign in straight away
    dev = login(app, "ada@acme.example.com")
    me = dev.get("/api/auth/me").json()
    assert me["role"] == "developer" and me["full_name"] == "Ada Owner" and me["company"]["id"] == c["id"]
    assert me["company"]["logo_url"] == c["logo_url"]

    # The logo: for the super admin and the company's own people, as an image that can't run anything
    for client in (sup, dev):
        lg = client.get(c["logo_url"])
        assert lg.status_code == 200 and lg.content == PNG and lg.headers["content-type"] == "image/png"
        assert "sandbox" in lg.headers["content-security-policy"] and lg.headers["x-content-type-options"] == "nosniff"
        assert "private" in lg.headers["cache-control"]
    assert ctx["developer.a"].get(c["logo_url"]).status_code == 404       # another company's people: not found
    assert TestClient(app).get(c["logo_url"]).status_code == 401           # signed out

    # Audited on the platform log (the company), and in the company's own log (its first account)
    platform = sup.get("/api/audit-logs?action=company&limit=50").json()["items"]
    created = next(x for x in platform if x["action"] == "company.created" and x["entity_id"] == str(c["id"]))
    assert created["details"]["owner"] == "ada@acme.example.com" and "logo" in created["details"]["profile"]
    assert any(x["action"] == "user.created" for x in dev.get("/api/audit-logs?limit=50").json()["items"])


def test_a_refused_owner_or_profile_saves_nothing(ctx):
    sup = ctx["super"]
    before = len(sup.get("/api/companies").json()["items"])
    base = {"name": "Halfway House", "owner": owner("half")}
    for extra, status in (
        ({"owner": {**owner("half"), "email": "developer.a@example.com"}}, 409),   # the e-mail is taken
        ({"owner": {**owner("half"), "password": "short"}}, 400),
        ({"owner": {**owner("half"), "email": "not-an-email"}}, 400),
        ({"owner": {**owner("half"), "full_name": "   "}}, 400),
        ({"owner": {**owner("half"), "role": "super_admin"}}, 422),                 # no say over the role
        ({"region": "XX"}, 400), ({"website": "javascript:alert(1)"}, 400), ({"support_email": "nope"}, 400),
        ({"brand_color": "red"}, 400), ({"support_phone": "call us"}, 400), ({"tagline": "x" * 161}, 400),
        ({"logo": "data:image/png;base64,AAAA"}, 400), ({"logo": png_url(b"\x00" * (2 * 1024 * 1024))}, 400),
        ({"logo": "data:image/svg+xml;base64,PHN2ZyBvbmxvYWQ9ImFsZXJ0KDEpIi8+"}, 400),   # <svg onload="alert(1)"/>
        ({"rera_number": "123"}, 422),
    ):
        r = sup.post("/api/companies", json={**base, **extra}, headers=H)
        assert r.status_code == status, (extra if "logo" not in extra else "logo", r.text[:200])
    assert len(sup.get("/api/companies").json()["items"]) == before
    assert not sup.get("/api/users?q=owner.half").json()["items"]
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM companies WHERE name = 'Halfway House'")).scalar() == 0


def test_the_profile_is_edited_field_by_field(ctx):
    sup = ctx["super"]
    cid = sup.post("/api/companies", json={"name": "Edit Me Ltd", "owner": owner("editme"), "tagline": "Old line",
                                           "website": "editme.example.com"}, headers=H).json()["id"]
    r = sup.patch(f"/api/companies/{cid}", json={"region": "IN", "support_phone": "+91 22 5555 0100", "logo": png_url()},
                  headers=H)
    c = r.json()
    assert r.status_code == 200 and c["currency"] == "INR" and c["support_phone"] == "+91 22 5555 0100"
    assert c["tagline"] == "Old line" and c["website"] == "https://editme.example.com"   # untouched fields stay
    first_logo = c["logo_url"]
    assert first_logo and sup.get(first_logo).status_code == 200
    # Clearing: empty text and a null logo
    c = sup.patch(f"/api/companies/{cid}", json={"tagline": "", "logo": None}, headers=H).json()
    assert c["tagline"] is None and c["logo_url"] is None and sup.get(first_logo).status_code == 404
    # A refused value changes nothing at all
    assert sup.patch(f"/api/companies/{cid}", json={"tagline": "New", "website": "ftp://x.example.com"},
                     headers=H).status_code == 400
    assert sup.get(f"/api/companies/{cid}").json()["tagline"] is None
    assert sup.patch(f"/api/companies/{cid}", json={"region": None}, headers=H).status_code == 400
    details = [x["details"] for x in sup.get("/api/audit-logs?action=company&limit=100").json()["items"]
               if x["entity_id"] == str(cid) and x["action"] == "company.updated"]
    assert any(d.get("logo") == "added" for d in details) and any(d.get("logo") == "removed" for d in details)
    assert any(d.get("region") == {"from": "AE", "to": "IN"} for d in details)
    assert not any("data:image" in str(d) for d in details)   # the logo itself never lands in the log


def test_the_super_admin_sees_counts_never_records(ctx):
    sup = ctx["super"]
    listing = sup.get("/api/companies")
    assert listing.status_code == 200
    by_name = {c["name"]: c for c in listing.json()["items"]}
    a = by_name["1XL Infra"]["counts"]
    with engine.connect() as conn:
        want = conn.execute(text("SELECT count(*) FROM candidates WHERE company_id = :a AND status = 'active'"),
                            {"a": ctx["a"]}).scalar()
    assert a["candidates"]["active"] == want and a["jobs"]["open"] == 1 and a["mailboxes"]["total"] == 1
    assert a["users"]["developer"]["active"] >= 1 and a["mailboxes"]["emails_checked"] == 1
    for text_ in (listing.text, sup.get("/api/platform").text, sup.get(f"/api/companies/{ctx['a']}").text):
        for secret in (SECRET_NAME, "Secret Role", "zeb@example.com", "Zebrafish", "zeb.pdf"):
            assert secret not in text_
    # Inboxes of a company: managed by the super admin, by company
    g = sup.get("/api/pipeline/gmail", params={"company_id": ctx["a"]})
    assert g.status_code == 200 and [m["email"] for m in g.json()["mailboxes"]] == ["hr@alpha.example.com"]
    assert sup.get("/api/pipeline/gmail", params={"company_id": 999999}).status_code == 404


def test_a_switched_off_company_cannot_sign_in_or_work(ctx):
    sup, app, b = ctx["super"], ctx["app"], ctx["b"]
    dev_b = ctx["developer.b"]
    assert dev_b.get("/api/auth/me").status_code == 200
    r = sup.patch(f"/api/companies/{b}", json={"is_active": False}, headers=H)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert dev_b.get("/api/auth/me").status_code == 401                      # the next request ends the session
    login(app, "developer.b@example.com", expect=403)                       # and nobody signs in
    assert ctx["developer.a"].get("/api/auth/me").status_code == 200          # other companies carry on
    # Queued work of a switched-off company waits
    with company_session(b) as db:
        db.execute(text("INSERT INTO processing_jobs (job_type, status) VALUES ('job_score', 'queued')"))
    assert work_once("test-worker") is False
    r = sup.patch(f"/api/companies/{b}", json={"is_active": True}, headers=H)
    assert r.json()["is_active"] is True
    ctx["developer.b"] = login(app, "developer.b@example.com")
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM processing_jobs WHERE job_type = 'job_score'"))
    actions = [x["action"] for x in sup.get("/api/audit-logs?action=company&limit=50").json()["items"]]
    assert "company.deactivated" in actions and "company.activated" in actions


def test_deleting_a_company_erases_it_and_only_it(ctx):
    sup, app = ctx["super"], ctx["app"]
    cid = add_company("Delta Doomed")
    add_user("dev.d@example.com", "developer", cid)
    d = login(app, "dev.d@example.com")
    cv = make_docx(cv_text("alex", ALEX))
    assert d.post("/api/documents/upload", files=[("files", ("alex.docx", cv, "application/octet-stream"))],
                  headers=H).status_code == 200
    drain_queue()
    with engine.connect() as conn:
        path = conn.execute(text("SELECT storage_path FROM candidate_documents WHERE company_id = :c"), {"c": cid}).scalar()
        before_a = conn.execute(text("SELECT count(*) FROM candidates WHERE company_id = :a"), {"a": ctx["a"]}).scalar()
    assert path and storage._resolve(path).is_file()  # noqa: SLF001

    assert sup.request("DELETE", f"/api/companies/{cid}", json={"confirm_name": "Delta"}, headers=H).status_code == 400
    assert ctx["developer.a"].request("DELETE", f"/api/companies/{cid}", json={"confirm_name": "Delta Doomed"},
                                      headers=H).status_code == 403
    r = sup.request("DELETE", f"/api/companies/{cid}", json={"confirm_name": "  delta   DOOMED "}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["removed"]["documents"]["received"] == 1
    assert sup.get(f"/api/companies/{cid}").status_code == 404
    assert d.get("/api/auth/me").status_code == 401
    login(app, "dev.d@example.com", expect=401)
    with engine.connect() as conn:
        for table in ("candidates", "candidate_documents", "candidate_skills", "candidate_embeddings", "processing_jobs",
                      "search_documents"):
            assert conn.execute(text(f"SELECT count(*) FROM {table} WHERE company_id = :c"), {"c": cid}).scalar() == 0, table
        assert conn.execute(text("SELECT count(*) FROM users WHERE email = 'dev.d@example.com'")).scalar() == 0
        assert conn.execute(text("SELECT count(*) FROM candidates WHERE company_id = :a"), {"a": ctx["a"]}).scalar() == before_a
    assert not storage._resolve(path).is_file()  # noqa: SLF001
    assert any(x["action"] == "company.deleted" for x in sup.get("/api/audit-logs?action=company").json()["items"])
