# featureos:export-anywhere@1.0.1
"""Export anywhere, end to end against PostgreSQL: what each role can export, the rows a file is built from (same
filter as the screen, full values, typed), the checks the server makes whatever the request says, the audit trail,
and large exports kept for 24 hours."""

import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from tests.dbkit import company_session as session_scope  # noqa: E402
from tests.dbkit import engine, member  # noqa: E402
from app.models import AuditLog, Candidate, CandidateSkill, ExportArtefact, Notification, Skill, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import exports, storage  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
ADMIN, REC, VIEWER = "ada.admin@example.com", "rex.recruiter@example.com", "val.viewer@example.com"
DEV = "dev.developer@example.com"
ALL_COLS = ["id", "name", "email", "phone", "location", "current_title", "experience_years", "skills", "status", "cv_status",
            "uploaded_at", "updated_at"]


@pytest.fixture(scope="module")
def app():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from app.main import app as fastapi_app

    with TestClient(fastapi_app):
        pass
    with session_scope() as db:
        for email, role, name in ((ADMIN, "super_admin", "Ada Admin"), (REC, "recruiter", "Rex Recruiter"),
                                  (VIEWER, "employee", "Val Viewer"), (DEV, "developer", "Dee Developer")):
            db.add(member(email=email, full_name=name, role=role, is_active=True, password_hash=hash_password(PW)))
        skills = [Skill(name=f"Skill {i:02d}", normalized_key=f"skill-{i:02d}", slug=f"skill-{i:02d}") for i in range(15)]
        db.add_all(skills)
        db.flush()
        many = Candidate(full_name="José Fernández", email="jose@example.com", phone="00971 50 123", location="Lisbon",
                         current_title="=SUM(A1)", total_experience_months=30, experience_known=True, status="active")
        db.add(many)
        db.flush()
        for s in skills:  # more than the 12 the list screen shows
            db.add(CandidateSkill(candidate_id=many.id, skill_id=s.id, raw_name=s.name, evidence_status="documented"))
        db.add_all([Candidate(full_name="Asha Rao", status="active"), Candidate(full_name="Old Archive", status="archived")])
    return fastapi_app


@pytest.fixture(autouse=True)
def clean(app):
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM rate_limit_hits"))
        conn.execute(text("DELETE FROM notifications"))
        conn.execute(text("DELETE FROM export_artefacts"))
    yield


def signed_in(app, email):
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H).status_code == 200
    return c


def rows(c, **kw):
    body = {"source": "candidates", "scope": "filtered", "params": {}, "columns": ALL_COLS, "format": "xlsx", "purpose": "export"} | kw
    return c.post("/api/exports/rows", json=body, headers=H)


# ---------------------------------------------------------------- what can be exported

def test_sources_follow_the_role(app):
    v = signed_in(app, VIEWER)
    meta = v.get("/api/exports/sources/candidates").json()
    assert meta["name"] == "Candidates" and meta["scopes"] == ["filtered", "all"] and meta["itemLabel"] == "Columns"
    assert meta["filtered"] == 2 and meta["all"] == 3  # the screen's default filter is "active"
    assert [c["key"] for c in meta["columns"]] == ALL_COLS and not any(c["locked"] for c in meta["columns"])
    for key in ("users", "audit-log", "nope"):
        assert v.get(f"/api/exports/sources/{key}").status_code == 404  # not "forbidden": nothing to see here
    d = signed_in(app, DEV)
    for key in ("candidates", "jobs", "pipeline", "documents", "processing", "users", "audit-log"):
        assert d.get(f"/api/exports/sources/{key}").status_code == 200, key
    assert d.get("/api/exports/sources/candidates", params={"status": "sideways"}).status_code == 422
    # The super admin exports accounts and the platform's audit log, never a company's records.
    a = signed_in(app, ADMIN)
    for key in ("users", "audit-log"):
        assert a.get(f"/api/exports/sources/{key}").status_code == 200, key
    for key in ("candidates", "job-scores", "jobs", "pipeline", "documents", "processing"):
        assert a.get(f"/api/exports/sources/{key}").status_code == 404, key
        assert rows(a, source=key, columns=["id"]).status_code == 404, key
    assert TestClient(app).get("/api/exports/sources/candidates").status_code == 401


def test_rows_are_the_screens_filter_with_full_typed_values(app):
    c = signed_in(app, REC)
    data = rows(c, params={"q": "jose", "status": "active", "sort": "name"}, filters=[{"label": "Search", "value": "jose"}],
                tz="Asia/Dubai").json()
    assert [col["key"] for col in data["columns"]] == ALL_COLS
    assert len(data["rows"]) == 1
    r = dict(zip(ALL_COLS, data["rows"][0]))
    assert r["name"] == "José Fernández"                     # diacritics kept
    assert len(r["skills"]) == 15                            # the screen trims to 12; the file never does
    assert r["experience_years"] == 2.5 and isinstance(r["id"], int)
    assert r["phone"] == "00971 50 123"                       # leading zeros kept
    assert r["current_title"] == "=SUM(A1)"                   # raw here; each format neutralises formulas itself
    assert r["location"] == "Lisbon" and r["uploaded_at"] is None  # empty is empty
    assert datetime.fromisoformat(r["updated_at"]).tzinfo is not None
    s = data["summary"]
    assert s["filters"] == [{"label": "Search", "value": "jose"}] and s["sort"] == "Name A to Z" and s["rows"] == 1
    assert s["timezone"] == "Asia/Dubai" and s["exportedBy"].startswith("Rex Recruiter") and data["source"]["slug"] == "candidates"
    everything = rows(c, scope="all", params={"q": "jose"}).json()
    assert len(everything["rows"]) == 3 and everything["summary"]["filters"] == []
    # Columns in the order asked for, and the same answer twice
    two = rows(c, columns=["name", "id"]).json()
    assert [col["key"] for col in two["columns"]] == ["name", "id"] and two["rows"] == rows(c, columns=["name", "id"]).json()["rows"]


def test_the_server_refuses_what_the_dialog_would_not_offer(app, monkeypatch):
    c = signed_in(app, VIEWER)
    assert rows(c, columns=[]).status_code == 422
    assert rows(c, columns=["name", "password_hash"]).status_code == 422
    assert rows(c, format="docx").status_code == 422
    assert rows(c, scope="selected", ids=[1]).status_code == 422  # candidates have no selection
    assert rows(c, source="audit-log", columns=["id"]).status_code == 404
    assert rows(c, params={"sort": "random"}).status_code == 422
    assert rows(c, purpose="steal").status_code == 422
    # A column the role cannot see is never written, whatever the request asks for
    src = exports.sources()["candidates"]
    locked = tuple(exports.Col(col.key, col.label, col.type, "recruiter") if col.key == "email" else col for col in src.columns)
    monkeypatch.setattr(src, "columns", locked)
    meta = c.get("/api/exports/sources/candidates").json()
    assert next(col for col in meta["columns"] if col["key"] == "email")["locked"] is True
    r = rows(c, columns=["name", "email"])
    assert r.status_code == 422 and "email" in r.json()["detail"]
    assert rows(signed_in(app, REC), columns=["name", "email"]).status_code == 200
    # Too many rows is refused, never silently cut
    monkeypatch.setattr(exports, "MAX_ROWS", 1)
    r = rows(c, columns=["name"])
    assert r.status_code == 422 and "limit is 1" in r.json()["detail"]


def test_a_preview_may_read_the_first_rows_only(app):
    c = signed_in(app, REC)
    part = rows(c, scope="all", columns=["name"], purpose="preview", limit=2).json()
    assert len(part["rows"]) == 2 and part["total"] == 3 and part["summary"]["rows"] == 3
    whole = rows(c, scope="all", columns=["name"]).json()
    assert len(whole["rows"]) == 3 and whole["total"] == 3
    assert rows(c, scope="all", columns=["name"], purpose="export", limit=2).status_code == 422
    assert rows(c, scope="all", columns=["name"], purpose="preview", limit=500).status_code == 422


def test_every_export_is_logged(app):
    c = signed_in(app, REC)
    rows(c, columns=["id", "name"], purpose="preview")
    assert c.post("/api/exports/log", json={"source": "candidates", "scope": "filtered", "format": "csv",
                                            "filename": "candidates-2026-11-30.csv", "rows": 2, "size": 120,
                                            "columns": ["id", "name"], "previewed": True}, headers=H).status_code == 204
    with session_scope() as db:
        entries = db.execute(select(AuditLog.action, AuditLog.details).where(AuditLog.action.like("export.%"))
                             .order_by(AuditLog.id.desc()).limit(2)).all()
    assert entries[0].action == "export.downloaded" and entries[0].details["filename"] == "candidates-2026-11-30.csv"
    assert entries[1].action == "export.prepared" and entries[1].details["purpose"] == "preview"
    assert entries[1].details["columns"] == ["id", "name"] and entries[1].details["rows"] == 2
    bad = c.post("/api/exports/log", json={"source": "users", "scope": "all", "format": "csv", "filename": "x.csv", "rows": 1,
                                           "size": 1, "columns": []}, headers=H)
    assert bad.status_code == 404


def test_exports_are_rate_limited(app):
    c = signed_in(app, VIEWER)
    for _ in range(60):
        assert rows(c, columns=["id"]).status_code == 200
    r = rows(c, columns=["id"])
    assert r.status_code == 429 and r.headers.get("Retry-After")


def test_admin_sources(app):
    d = signed_in(app, DEV)
    users = rows(d, source="users", columns=["name", "role", "company", "active"], params={"role": "employee"}).json()
    assert users["rows"] == [["Val Viewer", "Employee", "1XL Infra", True]]
    assert rows(d, source="users", columns=["name"], params={"role": "super_admin"}).json()["rows"] == []
    log = rows(d, source="audit-log", scope="all", columns=["action", "details"]).json()
    assert log["rows"] and all(isinstance(r[0], str) for r in log["rows"])
    a = signed_in(app, ADMIN)
    every = rows(a, source="users", scope="all", columns=["name", "role"]).json()["rows"]
    assert ["Ada Admin", "Super admin"] in every and ["Rex Recruiter", "Recruiter"] in every
    assert rows(a, source="users", columns=["name"], params={"company_id": "999"}).status_code == 404


# ---------------------------------------------------------------- large exports, kept for 24 hours

def upload(c, filename="candidates-2026-11-30.csv", data=b"id,name\r\n1,Asha\r\n", source="candidates"):
    return c.post("/api/exports/artefacts", data={"source": source, "filename": filename, "rows": "1"},
                  files={"file": (filename, data, "application/octet-stream")}, headers=H)


def test_a_large_export_is_kept_for_its_owner_for_24_hours(app):
    rec = signed_in(app, REC)
    r = upload(rec)
    assert r.status_code == 201, r.text
    art = r.json()
    with session_scope() as db:
        n = db.execute(select(Notification).where(Notification.kind == "export_ready")).scalar_one()
        owner = db.execute(select(User.id).where(User.email == REC)).scalar_one()
    assert n.user_id == owner and n.href == f"/exports/{art['id']}" and n.parts[1]["text"] == "candidates-2026-11-30.csv"
    got = rec.get(f"/api/exports/artefacts/{art['id']}/file")
    assert got.status_code == 200 and got.content == b"id,name\r\n1,Asha\r\n"
    assert 'filename="candidates-2026-11-30.csv"' in got.headers["content-disposition"]
    assert rec.get(f"/api/exports/artefacts/{art['id']}").json()["size"] == 17
    # Somebody else's export is "not found"
    assert signed_in(app, ADMIN).get(f"/api/exports/artefacts/{art['id']}/file").status_code == 404
    assert rec.get("/api/exports/artefacts/not-a-uuid").status_code == 404
    # After 24 hours it is gone, file and all
    with engine.begin() as conn:
        conn.execute(text("UPDATE export_artefacts SET expires_at = now() - interval '1 minute'"))
    assert rec.get(f"/api/exports/artefacts/{art['id']}/file").status_code == 410
    with session_scope() as db:
        path = db.execute(select(ExportArtefact.storage_path)).scalar_one()
        assert exports.remove_expired(db) == 1
    assert not storage._resolve(path).exists()  # noqa: SLF001


def test_large_export_uploads_are_checked(app):
    v = signed_in(app, VIEWER)
    for name in ("../../etc/passwd.csv", "Candidates.CSV", "candidates.exe", "a.csv.zip.exe", ""):
        assert upload(v, filename=name).status_code == 422, name
    assert upload(v, data=b"").status_code == 422
    assert upload(v, source="audit-log").status_code == 404
    assert upload(v).status_code == 201
    assert TestClient(app).post("/api/exports/artefacts", headers=H).status_code == 401


# ---------------------------------------------------------------- helpers

def test_helpers():
    assert exports.slugify("Candidate scores · Social Media & Content Manager") == "candidate-scores-social-media-content-manager"
    assert exports.slugify("") == "export"
    assert exports._details({"method": "email_code", "who": {"ip": "1.2.3.4"}, "ids": [1, 2]}) == \
        "method: email_code; who.ip: 1.2.3.4; ids: 1; 2"
    assert exports._value(datetime(2026, 11, 30, 9, 0), "datetime") == "2026-11-30T09:00:00+00:00"
    assert exports._value("", "text") is None and exports._value(3, "number") == 3.0 and exports._value("x", "list") == ["x"]
    assert exports._value(datetime.now(timezone.utc) - timedelta(days=1), "datetime").endswith("+00:00")


def test_exported_by_falls_back_to_the_email_when_the_name_has_no_letters():
    from types import SimpleNamespace
    assert exports.exported_by(SimpleNamespace(full_name="Priya  Sharma", email="p@x.com")) == "Priya Sharma <p@x.com>"
    for blank in ("...", "", None, "  - "):
        assert exports.exported_by(SimpleNamespace(full_name=blank, email="super@admin.com")) == "super@admin.com"
