# featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:mail-summary@1.0.0
"""Account types: one super admin (runs the platform, in no company) and, inside each company, developers,
recruiters and employees (read-only).

Covers the 004 and 015 migrations (admin → super admin / recruiter; viewer → employee, everyone into 1XL Infra), the
database rules on roles and companies, what each role may do (checked across every route of the app, in two
companies), account management by developers and the super admin, the platform overview and the hand-over of the
super admin role (CLI and .env).
"""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

import app.migrate as migrate  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402
from tests.dbkit import add_company, company_id, engine, reset_schema  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
ROLES = ("super", "developer", "recruiter", "employee")
COMPANY_ROLES = ("developer", "recruiter", "employee")

# Open to every signed-in account (or to nobody signed in): your own password, signing in and out, your own
# notifications, exporting what you can see (re-checked per source), search (filtered per role and company).
OPEN = {"/api/auth/login", "/api/auth/logout", "/api/auth/change-password", "/api/auth/me", "/api/auth/login/code",
        "/api/auth/view/exit",  # leaving the super admin's company view: a no-op for everyone else
        "/api/auth/login/code/verify", "/api/notifications/read-all", "/api/notifications/{notification_id}/read",
        "/api/notifications", "/api/notifications/unread-count", "/api/exports/rows", "/api/exports/log",
        "/api/exports/artefacts", "/api/exports/artefacts/{artefact_id}", "/api/exports/artefacts/{artefact_id}/file",
        "/api/exports/sources/{key}", "/api/search", "/api/search/modules", "/api/search/palette",
        "/api/scoring-model", "/api/health",
        "/api/companies/{company_id}/logo",  # a company's logo: its own people and the super admin (others: 404)
        # Email settings: everyone's own choices and sent emails (Default for everyone: SUPER_EXACT below)
        "/api/email-settings", "/api/email-settings/recommended", "/api/email-settings/kinds/{key}/test",
        "/api/email-settings/kinds/{key}/preview", "/api/email-settings/sent", "/api/email-settings/sent/{delivery_id}",
        "/api/email-settings/sent/{delivery_id}/retry",
        # Scheduled reports: a report e-mail's file link, opened by any recipient with or without an account; the
        # signed token decides (a made-up token is 404, never 403).
        "/api/r/f/{token}"}
OPEN_EXACT = {("GET", "/api/pipeline/gmail")}  # the inbox list: a platform view for the super admin
# The platform: the super admin alone.
SUPER_PREFIXES = ("/api/settings", "/api/platform", "/api/companies", "/api/page-performance")
# Page performance: every company member's browser reports its own page opens; the super admin is not measured.
MEMBER_EXACT = {("POST", "/api/page-performance/track")}
SUPER_EXACT = {("PUT", "/api/pipeline/gmail/credentials"),
               ("GET", "/api/email-settings/default"), ("PUT", "/api/email-settings/default")}
# Accounts, the audit log and the inboxes: a company's developer, or the super admin for any company.
# Scheduled reports: the super admin (every company) and a company's developer (its own company, filtered on the
# server). Recruiters and employees are refused.
MANAGER_PREFIXES = ("/api/users", "/api/audit-logs", "/api/reports")
MANAGER_EXACT = {("POST", "/api/pipeline/gmail/connect"), ("PUT", "/api/pipeline/gmail/mailboxes/{mailbox_id}"),
                 ("PUT", "/api/pipeline/gmail/mailboxes/{mailbox_id}/google-app"),
                 ("DELETE", "/api/pipeline/gmail/mailboxes/{mailbox_id}")}
# A company's AI status and re-processing its CVs: its developers.
DEVELOPER_PREFIXES = ("/api/ai/",)
# Company records that only recruiters and developers may read.
RECRUITER_READS = {"/api/rejections/settings", "/api/rejections/upcoming", "/api/rejections/history",
                   "/api/documents/{doc_id}/file"}


def allowed(role: str, method: str, path: str) -> bool:
    """Who may call a route (the expected answer; the app is checked against it)."""
    if path in OPEN or (method, path) in OPEN_EXACT:
        return True
    if (method, path) in MEMBER_EXACT:
        return role in COMPANY_ROLES
    if path.startswith(SUPER_PREFIXES) or (method, path) in SUPER_EXACT:
        return role == "super"
    if path.startswith(MANAGER_PREFIXES) or (method, path) in MANAGER_EXACT:
        return role in ("super", "developer")
    if path.startswith(DEVELOPER_PREFIXES):
        return role == "developer"
    # Everything else is a company's own records: never the super admin.
    if method == "GET" and path not in RECRUITER_READS:
        return role in COMPANY_ROLES
    return role in ("developer", "recruiter")


def add_user(email, role, name=None, active=True, company=None):
    with session_scope() as db:
        cid = None if role == "super_admin" else (company or company_id())
        u = User(email=email, full_name=name or email.split("@")[0].title(), role=role, is_active=active,
                 company_id=cid, password_hash=hash_password(PW))
        db.add(u)
        db.flush()
        return u.id


def login(app, email, password=PW):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": email, "password": password}, headers=H)
    assert r.status_code == 200, r.text
    return c


def concrete(path: str) -> str:
    """Fill path parameters with a plausible id so the route is reachable."""
    out = []
    for part in path.split("/"):
        out.append("1" if part.startswith("{") and part.endswith("}") else part)
    return "/".join(out)


def app_routes(app):
    """Every API endpoint, taken from the OpenAPI schema (covers routers however they are included)."""
    app.openapi_schema = None
    for path, ops in app.openapi()["paths"].items():
        if path.startswith("/api/"):
            for m in ops:
                if m.upper() in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                    yield m.upper(), path


# ---------------------------------------------------------------- migrations 004 and 015

def test_migrations_make_a_super_admin_and_put_everyone_in_1xl_infra(monkeypatch):
    reset_schema()
    old = Path(tempfile.mkdtemp(prefix="ats-mig-"))
    try:
        for f in sorted(migrate.MIGRATIONS_DIR.glob("*.sql")):
            if f.stem < "004":
                shutil.copy(f, old / f.name)
        monkeypatch.setattr(migrate, "MIGRATIONS_DIR", old)
        migrate.run_migrations()
        with engine.begin() as conn:
            for email, role, active, created in [
                ("first-admin@example.com", "admin", True, "2024-01-01"),
                ("second-admin@example.com", "admin", True, "2024-06-01"),
                ("disabled-admin@example.com", "admin", False, "2023-01-01"),
                ("rec@example.com", "recruiter", True, "2024-02-01"),
                ("view@example.com", "viewer", True, "2024-03-01"),
            ]:
                conn.execute(text("INSERT INTO users (email, full_name, password_hash, role, is_active, created_at) "
                                  "VALUES (:e, 'X', 'x', :r, :a, :c)"), {"e": email, "r": role, "a": active, "c": created})
        monkeypatch.undo()
        applied = migrate.run_migrations()
        assert applied[0] == "004_super_admin" and applied == sorted(applied) and "015_companies" in applied
        with engine.connect() as conn:
            rows = {e: (r, c) for e, r, c in conn.execute(text(
                "SELECT u.email, u.role, c.name FROM users u LEFT JOIN companies c ON c.id = u.company_id")).all()}
        assert rows == {
            "first-admin@example.com": ("super_admin", None),      # oldest *active* admin; in no company
            "second-admin@example.com": ("recruiter", "1XL Infra"),
            "disabled-admin@example.com": ("recruiter", "1XL Infra"),
            "rec@example.com": ("recruiter", "1XL Infra"),
            "view@example.com": ("employee", "1XL Infra"),        # "viewer" is now "employee"
        }
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text("UPDATE users SET role = 'admin' WHERE email = 'rec@example.com'"))
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text("UPDATE users SET role = 'viewer' WHERE email = 'rec@example.com'"))
    finally:
        shutil.rmtree(old, ignore_errors=True)


# ---------------------------------------------------------------- the running app

@pytest.fixture(scope="module")
def ctx():
    reset_schema()
    from app.main import app

    with TestClient(app) as boot:  # runs start-up: migrations
        a = company_id()
        b = add_company("Beta Works")
        add_user("super@example.com", "super_admin", "Sam Super")
        add_user("developer@example.com", "developer", "Dev Devi", company=a)
        add_user("recruiter@example.com", "recruiter", "Rita Recruiter", company=a)
        add_user("user@example.com", "employee", "Uma User", company=a)
        add_user("dev.b@example.com", "developer", "Bob Beta", company=b)
        yield {
            "app": app, "a": a, "b": b,
            "super": login(app, "super@example.com"),
            "developer": login(app, "developer@example.com"),
            "recruiter": login(app, "recruiter@example.com"),
            "employee": login(app, "user@example.com"),
            "dev_b": login(app, "dev.b@example.com"),
            "boot": boot,
        }


def call(client, method, path, **kw):
    return client.request(method, concrete(path), headers=H, **kw)


def test_database_rules_for_roles_and_companies(ctx):
    with pytest.raises(IntegrityError):
        add_user("second-super@example.com", "super_admin")          # one super admin
    with pytest.raises(IntegrityError):
        add_user("legacy@example.com", "admin")
    with pytest.raises(IntegrityError):
        add_user("old@example.com", "viewer")
    with pytest.raises(IntegrityError), session_scope() as db:      # a working account belongs to a company
        db.add(User(email="nowhere@example.com", full_name="N", role="recruiter", is_active=True, password_hash="x"))
    with pytest.raises(IntegrityError), session_scope() as db:      # the super admin belongs to none
        db.add(User(email="super2@example.com", full_name="S", role="super_admin", company_id=ctx["a"], password_hash="x"))


def test_every_route_answers_each_role_as_expected(ctx):
    """Walk every route as each of the four roles: refused (403) exactly when the role may not use it."""
    checked = 0
    for method, path in app_routes(ctx["app"]):
        if path in ("/api/auth/logout", "/api/auth/change-password", "/api/companies/{company_id}/view"):
            continue  # would end or change the walker's own session; covered on their own (and in the view tests)
        for role in ROLES:
            r = call(ctx[role], method, path, json={})
            if allowed(role, method, path):
                assert r.status_code != 403, f"{role} was refused {method} {path}: {r.text}"
            else:
                assert r.status_code == 403, f"{role}: {method} {path} returned {r.status_code}"
            checked += 1
    assert checked > 400  # the walk really covered the app


def test_read_only_employee_sees_the_work(ctx):
    user = ctx["employee"]
    for path in ("/api/dashboard", "/api/dashboard/overview", "/api/candidates", "/api/jobs", "/api/pipeline/summary",
                 "/api/pipeline/cvs", "/api/processing", "/api/scoring-model", "/api/pipeline/gmail", "/api/auth/me"):
        assert user.get(path).status_code == 200, path
    me = user.get("/api/auth/me").json()
    assert me["role"] == "employee" and me["company"] == {"id": ctx["a"], "name": "1XL Infra", "logo_url": None}
    assert user.get("/api/rejections/messages/1").status_code == 404
    assert ctx["recruiter"].get("/api/pipeline/gmail").json()["client_id"] is None


def test_the_super_admin_sees_no_company_records(ctx):
    sup = ctx["super"]
    me = sup.get("/api/auth/me").json()
    assert me["role"] == "super_admin" and me["company"] is None
    for path in ("/api/dashboard", "/api/candidates", "/api/jobs", "/api/documents", "/api/pipeline/cvs",
                 "/api/processing", "/api/identity-matches", "/api/candidates/1", "/api/rejections/messages/1"):
        assert sup.get(path).status_code == 403, path
    assert sup.get("/api/pipeline/gmail").json()["mailboxes"] == []  # no company chosen: no inboxes


def test_developers_manage_their_own_company_only(ctx):
    dev, app, a, b = ctx["developer"], ctx["app"], ctx["a"], ctx["b"]
    users = dev.get("/api/users?limit=200").json()["items"]
    assert {u["email"] for u in users} == {"developer@example.com", "recruiter@example.com", "user@example.com"}
    assert all(u["company"]["id"] == a for u in users)
    # Another company, or the super admin, does not exist for a developer
    assert dev.get(f"/api/users?company_id={b}").status_code == 404
    bob = ctx["dev_b"].get("/api/auth/me").json()["id"]
    sam = ctx["super"].get("/api/auth/me").json()["id"]
    for target in (bob, sam):
        assert dev.patch(f"/api/users/{target}", json={"full_name": "Hacked"}, headers=H).status_code == 404
    # Creating: in the developer's company (any other is refused), never a super admin
    body = {"email": "Nia.New@Example.com", "full_name": " Nia New ", "role": "recruiter", "password": PW}
    assert dev.post("/api/users", json={**body, "company_id": b}, headers=H).status_code == 404
    for bad_role in ("super_admin", "admin", "viewer"):
        assert dev.post("/api/users", json={**body, "role": bad_role}, headers=H).status_code == 422
    assert dev.post("/api/users", json={**body, "full_name": "  "}, headers=H).status_code == 400
    assert dev.post("/api/users", json={**body, "password": "short"}, headers=H).status_code == 400
    r = dev.post("/api/users", json=body, headers=H)
    assert r.status_code == 201, r.text
    new = r.json()
    assert (new["email"], new["full_name"], new["role"], new["company"]["id"]) == ("nia.new@example.com", "Nia New", "recruiter", a)
    assert dev.post("/api/users", json={**body, "email": "nia.new@example.com"}, headers=H).status_code == 409
    assert ctx["dev_b"].post("/api/users", json={**body, "email": "NIA.NEW@example.com"}, headers=H).status_code == 409
    # Never their own role or account
    me = dev.get("/api/auth/me").json()["id"]
    assert dev.patch(f"/api/users/{me}", json={"role": "recruiter"}, headers=H).status_code == 400
    assert dev.patch(f"/api/users/{me}", json={"is_active": False}, headers=H).status_code == 400
    # A change of role or a switch-off takes effect on the very next request
    person = login(app, "nia.new@example.com")
    assert person.post("/api/jobs", json={}, headers=H).status_code != 403
    assert dev.patch(f"/api/users/{new['id']}", json={"role": "employee"}, headers=H).json()["role"] == "employee"
    assert person.get("/api/auth/me").status_code == 401  # the session was for a recruiter: sign in again
    person = login(app, "nia.new@example.com")
    assert person.post("/api/jobs", json={}, headers=H).status_code == 403
    assert dev.patch(f"/api/users/{new['id']}", json={"is_active": False}, headers=H).json()["is_active"] is False
    assert person.get("/api/auth/me").status_code == 401
    assert TestClient(app).post("/api/auth/login", json={"email": "nia.new@example.com", "password": PW}, headers=H).status_code in (401, 403)
    # Password reset by the developer
    assert dev.patch(f"/api/users/{new['id']}", json={"is_active": True, "password": "another-pass-77"}, headers=H).status_code == 200
    assert TestClient(app).post("/api/auth/login", json={"email": "nia.new@example.com", "password": "another-pass-77"}, headers=H).status_code == 200
    # A developer can make another developer (who then manages the company too)
    assert dev.patch(f"/api/users/{new['id']}", json={"role": "developer"}, headers=H).json()["role"] == "developer"
    actions = [x["action"] for x in dev.get("/api/audit-logs?limit=500").json()["items"]]
    assert "user.created" in actions and "user.updated" in actions


def test_the_super_admin_manages_accounts_of_every_company(ctx):
    sup, a, b = ctx["super"], ctx["a"], ctx["b"]
    everyone = sup.get("/api/users?limit=200").json()
    assert everyone["items"][0]["role"] == "super_admin" and everyone["total"] == len(everyone["items"])
    assert {u["email"] for u in sup.get(f"/api/users?company_id={b}").json()["items"]} == {"dev.b@example.com"}
    assert sup.get("/api/users?company_id=999999").status_code == 404
    body = {"email": "carl.b@example.com", "full_name": "Carl Beta", "role": "employee", "password": PW}
    assert sup.post("/api/users", json=body, headers=H).status_code == 400  # which company?
    assert sup.post("/api/users", json={**body, "company_id": 999999}, headers=H).status_code == 404
    r = sup.post("/api/users", json={**body, "company_id": b}, headers=H)
    assert r.status_code == 201 and r.json()["company"]["id"] == b
    assert sup.post("/api/users", json={**body, "email": "x@example.com", "role": "super_admin", "company_id": b},
                    headers=H).status_code == 422
    # The super admin can't be demoted or switched off
    me = sup.get("/api/auth/me").json()["id"]
    assert sup.patch(f"/api/users/{me}", json={"role": "recruiter"}, headers=H).status_code == 400
    assert sup.patch(f"/api/users/{me}", json={"is_active": False}, headers=H).status_code == 400
    assert sup.patch(f"/api/users/{me}", json={"full_name": "Sam S."}, headers=H).json()["full_name"] == "Sam S."
    # Filters and pages
    for i in range(3):
        add_user(f"temp{i}@example.com", "employee", f"Temp Person {i}", active=i != 2, company=a)
    assert {u["email"] for u in sup.get("/api/users?q=temp person").json()["items"]} == {f"temp{i}@example.com" for i in range(3)}
    assert {u["email"] for u in sup.get("/api/users?q=TEMP1@").json()["items"]} == {"temp1@example.com"}
    assert sup.get("/api/users?q=%25").json()["total"] == 0  # wildcards are literal
    assert all(u["role"] == "employee" for u in sup.get("/api/users?role=employee").json()["items"])
    assert {u["email"] for u in sup.get("/api/users?q=temp&active=false").json()["items"]} == {"temp2@example.com"}
    assert sup.get("/api/users?role=admin").status_code == 400
    first, second = (sup.get(f"/api/users?limit=2&offset={o}").json()["items"] for o in (0, 2))
    assert len(first) == 2 and not {u["id"] for u in first} & {u["id"] for u in second}


def test_each_audit_log_is_its_owners(ctx):
    sup, dev = ctx["super"], ctx["developer"]
    sup.post("/api/companies", json={"name": "Audit Probe Ltd", "owner": {"full_name": "Probe Owner", "email": "probe.owner@example.com", "password": "correct-horse-42"}}, headers=H)
    dev.patch(f"/api/users/{dev.get('/api/auth/me').json()['id']}", json={"full_name": "Dev Devi"}, headers=H)
    platform = sup.get("/api/audit-logs?limit=500").json()["items"]
    company = dev.get("/api/audit-logs?limit=500").json()["items"]
    assert any(x["action"] == "company.created" for x in platform)
    assert not any(x["action"] == "company.created" for x in company)        # the platform's, not the company's
    assert not any(x["user"] == "Bob Beta" for x in company)                 # nothing from another company
    me = dev.get("/api/auth/me").json()["id"]
    assert any(x["user_id"] == me for x in company) and not any(x["user_id"] == me for x in platform)
    assert not any(x["user_id"] == me for x in ctx["dev_b"].get("/api/audit-logs?limit=500").json()["items"])
    facets = sup.get("/api/audit-logs/facets").json()
    assert "company" in facets["categories"] and sup.get("/api/auth/me").json()["id"] in {u["id"] for u in facets["users"]}
    logs = sup.get("/api/audit-logs?limit=500").json()
    assert logs["total"] == len(logs["items"]) > 0
    auth = sup.get("/api/audit-logs?action=auth").json()
    assert auth["total"] > 0 and all(x["action"].startswith("auth.") for x in auth["items"])
    assert sup.get("/api/audit-logs?q=Audit Probe").json()["total"] >= 1  # searches the details too
    assert sup.get("/api/audit-logs?period=24h").json()["total"] == logs["total"]
    assert sup.get("/api/audit-logs?period=forever").status_code == 400
    assert ctx["employee"].get("/api/identity-matches?limit=5").json() == {"total": 0, "items": []}
    assert ctx["employee"].get("/api/identity-matches?status=whatever").status_code == 422


def test_openai_key_is_managed_in_settings(ctx):
    """The API key is entered by the super admin, checked, stored encrypted and never shown again."""
    import httpx

    from app.ai.provider import AIError, OpenAIProvider
    from app.services import ai_credentials

    good = "sk-proj-" + "k" * 40 + "wxyz"
    calls = []

    def handler(r: httpx.Request) -> httpx.Response:
        calls.append(str(r.url))
        if r.headers.get("Authorization") != f"Bearer {good}":
            return httpx.Response(401, json={"error": {"message": "Incorrect API key"}})
        return httpx.Response(200, json={"data": [{"id": "gpt-4.1-mini"}]})

    ai_credentials.set_transport(httpx.MockTransport(handler))
    sup, rec, user, dev = ctx["super"], ctx["recruiter"], ctx["employee"], ctx["developer"]
    url = "/api/settings/ai-credentials"
    try:
        # The environment had no key (tests), so nothing was moved in and AI is off.
        s = sup.get(url).json()
        assert s["configured"] is False and s["key_hint"] is None and s["base_url"] == "https://api.openai.com/v1"
        assert dev.get("/api/dashboard").json()["ai_configured"] is False
        assert dev.get("/api/ai/status").json()["ai_configured"] is False
        ai_credentials.invalidate()
        with pytest.raises(AIError) as e:
            OpenAIProvider("gpt-4.1-mini")
        assert "Settings → AI & processing" in str(e.value) and e.value.retryable is False

        # Only the super admin: one key for the platform, which developers never see.
        for c in (rec, user, dev):
            assert c.get(url).status_code == 403
            assert c.put(url, json={"api_key": good}, headers=H).status_code == 403

        # Wrong formats and keys the provider rejects are not saved.
        assert sup.put(url, json={}, headers=H).status_code == 400  # nothing saved yet, no key given
        assert sup.put(url, json={"api_key": "short"}, headers=H).status_code == 400
        bad = sup.put(url, json={"api_key": "sk-wrong-" + "x" * 30}, headers=H)
        assert bad.status_code == 400 and "rejected" in bad.json()["detail"]
        assert sup.put(url, json={"api_key": good, "base_url": "http://gateway.example.com/v1"}, headers=H).status_code == 400
        assert sup.get(url).json()["configured"] is False

        # A good key: checked, stored encrypted, only a hint comes back.
        r = sup.put(url, json={"api_key": f"  {good}  "}, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["configured"] and r.json()["key_hint"] == "sk-…wxyz" and good not in r.text
        assert calls[-1] == "https://api.openai.com/v1/models"
        with engine.connect() as conn:
            raw = conn.execute(text("SELECT value::text FROM app_settings WHERE key = 'openai_credentials'")).scalar()
            logged = conn.execute(text("SELECT string_agg(details::text, ' ') FROM audit_logs WHERE action LIKE 'settings.ai_key%'")).scalar()
        assert good not in raw and good not in logged
        everything = sup.get("/api/settings").text
        assert good not in everything and sup.get("/api/settings").json()["environment"]["ai_configured"] is True
        assert dev.get("/api/dashboard").json()["ai_configured"] is True
        assert good not in dev.get("/api/ai/status").text and dev.get("/api/ai/status").json()["ai_configured"] is True
        assert sup.get("/api/platform").json()["ai_configured"] is True
        ai_credentials.invalidate()
        assert ai_credentials.current().api_key == good
        OpenAIProvider("gpt-4.1-mini")  # workers can now call the AI

        # Changing only the endpoint keeps the saved key and checks it again there.
        r = sup.put(url, json={"base_url": "https://gateway.example.com/v1/"}, headers=H).json()
        assert r["base_url"] == "https://gateway.example.com/v1" and r["custom_endpoint"] and r["key_hint"] == "sk-…wxyz"
        assert calls[-1] == "https://gateway.example.com/v1/models"
        assert sup.put(url, json={"base_url": ""}, headers=H).json()["custom_endpoint"] is False

        t = sup.post(f"{url}/test", headers=H)
        assert t.status_code == 200 and t.json()["ok"] and t.json()["status"]["checked_at"]

        # Removing the key turns AI off; the environment is never read again for it.
        assert sup.delete(url, headers=H).json()["configured"] is False
        assert sup.post(f"{url}/test", headers=H).status_code == 400
        with session_scope() as db:
            assert ai_credentials.adopt_from_environment(db, "sk-from-env-" + "e" * 30, None) is False
            assert ai_credentials.is_configured(db) is False

        # One-time move of a key that is still in .env (first start after the update).
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM app_settings WHERE key = 'openai_credentials'"))
        with session_scope() as db:
            assert ai_credentials.adopt_from_environment(db, "sk-from-env-" + "e" * 30, "https://gateway.example.com/v1") is True
        with session_scope() as db:
            st = ai_credentials.status(db)
            assert st["configured"] and st["key_hint"] == "sk-…eeee" and st["base_url"] == "https://gateway.example.com/v1"
            assert ai_credentials.adopt_from_environment(db, "sk-other-" + "o" * 30, None) is False  # once only
        assert sup.delete(url, headers=H).status_code == 200
    finally:
        ai_credentials.set_transport(None)
        ai_credentials.invalidate()


def test_everyone_can_change_their_own_password(ctx):
    user = ctx["employee"]
    r = user.post("/api/auth/change-password", json={"current_password": PW, "new_password": "user-new-pass-9"}, headers=H)
    assert r.status_code == 200, r.text
    assert user.post("/api/auth/change-password", json={"current_password": "user-new-pass-9", "new_password": PW}, headers=H).status_code == 200


def test_platform_overview(ctx):
    p = ctx["super"].get("/api/platform").json()
    assert p["cvs_evaluated"] == 0 and set(p["cvs_evaluated_by_source"]) == {"upload", "email"}
    assert p["accounts"]["super_admin"] == {"active": 1, "inactive": 0}
    for role in ("developer", "recruiter", "employee"):
        assert p["accounts"][role]["active"] >= 1, role
    assert p["companies"]["total"] >= 2 and {c["name"] for c in p["per_company"]} >= {"1XL Infra", "Beta Works"}
    for k in ("documents", "candidates", "jobs", "scores", "gmail", "ai_configured", "cvs_evaluated_last_30_days"):
        assert k in p
    # A former super admin (no company, switched off) is not counted among a company role's accounts
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (email, full_name, role, company_id, is_active, password_hash) "
                          "VALUES ('retired@example.com', 'Retired', 'employee', NULL, false, 'x')"))
    try:
        assert ctx["super"].get("/api/platform").json()["accounts"] == p["accounts"]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE email = 'retired@example.com'"))


def test_cli_transfers_the_super_admin_role(ctx):
    from app import cli

    with pytest.raises(SystemExit):
        cli.transfer_super_admin("nobody@example.com")
    with pytest.raises(SystemExit):
        cli.transfer_super_admin("super@example.com")  # already the super admin
    with pytest.raises(SystemExit):
        cli.transfer_super_admin("temp2@example.com")  # switched off by its company: switched on there first
    cli.transfer_super_admin("Recruiter@Example.com")
    with engine.connect() as conn:
        rows = {e: (r, c, a) for e, r, c, a in conn.execute(text(
            "SELECT email, role, company_id, is_active FROM users "
            "WHERE email IN ('super@example.com', 'recruiter@example.com')")).all()}
    # The new super admin leaves its company; the old one is switched off (it can't keep platform access).
    assert rows == {"recruiter@example.com": ("super_admin", None, True), "super@example.com": ("employee", None, False)}
    assert ctx["super"].get("/api/auth/me").status_code == 401
    # ...and back to the former super admin, so the rest of the module keeps its accounts
    cli.transfer_super_admin("super@example.com")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT email FROM users WHERE role = 'super_admin'")).scalar() == "super@example.com"
        assert conn.execute(text("SELECT COUNT(*) FROM audit_logs WHERE action = 'user.super_admin_transferred'")).scalar() == 2
        conn.execute(text("UPDATE users SET role = 'recruiter', company_id = :a, is_active = true "
                          "WHERE email = 'recruiter@example.com'"), {"a": ctx["a"]})
    assert ctx["super"].get("/api/auth/me").status_code == 200
    assert ctx["recruiter"].get("/api/auth/me").status_code == 200
    with pytest.raises(SystemExit):
        cli.create_super_admin()  # one already exists


# ---------------------------------------------------------------- super admin from the environment (.env)

def env(email="", password="", name="", environment="production"):
    from types import SimpleNamespace
    s = SimpleNamespace(super_admin_email=email, super_admin_password=password, super_admin_name=name, environment=environment)
    s.super_admin_from_env = bool(email.strip() and password)
    return s


def sync(settings):
    from app.services.super_admin import sync_super_admin
    with session_scope() as db:
        return sync_super_admin(db, settings)


def roles():
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT email, role FROM users")).all())


def super_admins():
    return [e for e, r in roles().items() if r == "super_admin"]


def can_login(app, email, password):
    return TestClient(app).post("/api/auth/login", json={"email": email, "password": password}, headers=H).status_code == 200


def test_env_super_admin_sync(ctx):
    from app.services.super_admin import SuperAdminConfigError
    app = ctx["app"]

    # Not configured: nothing happens
    assert sync(env()) == []
    # Half configured or invalid: refuses to start
    for bad in (env(email="super@example.com"), env(password="env-pass-2026x"), env("not-an-email", "env-pass-2026x"),
                env("super@example.com", "short"), env("super@example.com", "onlyletterspassword")):
        with pytest.raises(SuperAdminConfigError):
            sync(bad)
    assert super_admins() == ["super@example.com"]

    # Same account, new password in .env: password follows the environment, and running again changes nothing
    changes = sync(env("SUPER@example.com", "env-pass-2026x"))
    assert changes == ["super admin super@example.com: password"]
    assert can_login(app, "super@example.com", "env-pass-2026x") and not can_login(app, "super@example.com", PW)
    assert sync(env("super@example.com", "env-pass-2026x")) == []

    # A different, existing (even deactivated) account in .env: it becomes the super admin (leaving its company), and
    # the old one is switched off
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false WHERE email = 'user@example.com'"))
    changes = sync(env("user@example.com", "env-pass-2026y", name="Uma Owner"))
    assert "super@example.com is no longer the super admin (account switched off)" in changes
    assert roles()["user@example.com"] == "super_admin" and roles()["super@example.com"] == "employee"
    assert not can_login(app, "super@example.com", "env-pass-2026x")
    assert super_admins() == ["user@example.com"] and can_login(app, "user@example.com", "env-pass-2026y")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT full_name, is_active FROM users WHERE email = 'user@example.com'")).one() == ("Uma Owner", True)

    # A brand-new email in .env: the account is created
    changes = sync(env("owner@example.com", "env-pass-2026z"))
    assert "created super admin owner@example.com" in changes and super_admins() == ["owner@example.com"]
    assert roles()["user@example.com"] == "employee"

    # Weak password: refused in production, allowed (with a warning) in development
    with pytest.raises(SuperAdminConfigError):
        sync(env("owner@example.com", "weak"))
    assert sync(env("owner@example.com", "weakpw", environment="development")) == ["super admin owner@example.com: password"]

    # Back to the module's accounts, and every change was audited
    sync(env("super@example.com", PW, name="Sam Super"))
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'employee', company_id = :a, is_active = true, full_name = 'Uma User' "
                          "WHERE email = 'user@example.com'"), {"a": ctx["a"]})
    assert super_admins() == ["super@example.com"] and can_login(app, "super@example.com", PW)
    with engine.connect() as conn:
        sources = conn.execute(text("SELECT COUNT(*) FROM audit_logs WHERE details->>'source' = 'environment'")).scalar()
    assert sources >= 6


def test_env_managed_super_admin_is_changed_only_in_env(ctx, monkeypatch):
    import app.api.auth as auth_api
    import app.cli as cli

    managed = env("super@example.com", PW, name="Sam Super")
    monkeypatch.setattr(auth_api, "get_settings", lambda: managed)
    monkeypatch.setattr(cli, "get_settings", lambda: managed)
    sup, rec = ctx["super"], ctx["recruiter"]

    me = sup.get("/api/auth/me").json()
    assert me["managed_by_env"] is True
    assert rec.get("/api/auth/me").json()["managed_by_env"] is False
    r = sup.post("/api/auth/change-password", json={"current_password": PW, "new_password": "another-pass-88"}, headers=H)
    assert r.status_code == 400 and "SUPER_ADMIN_PASSWORD" in r.json()["detail"]
    assert sup.patch(f"/api/users/{me['id']}", json={"password": "another-pass-88"}, headers=H).status_code == 400
    assert sup.patch(f"/api/users/{me['id']}", json={"full_name": "Renamed"}, headers=H).status_code == 400
    # Other accounts are unaffected
    assert rec.post("/api/auth/change-password", json={"current_password": PW, "new_password": "rec-new-pass-9"}, headers=H).status_code == 200
    assert rec.post("/api/auth/change-password", json={"current_password": "rec-new-pass-9", "new_password": PW}, headers=H).status_code == 200
    with pytest.raises(SystemExit):
        cli.transfer_super_admin("recruiter@example.com")
    with pytest.raises(SystemExit):
        cli.create_super_admin()
    assert super_admins() == ["super@example.com"]


# ---------------------------------------------------------------- processing limits in Super admin settings

def test_processing_limits_are_super_admin_settings(ctx):
    from app.services import runtime_limits, settings_service

    sup = ctx["super"]
    cfg = sup.get("/api/settings").json()
    assert {"worker_threads", "ai_max_concurrency", "max_attempts"} <= set(cfg["processing"])
    assert "worker_threads" not in cfg["environment"] and cfg["environment"]["embedding_dimensions"] == 1536

    # Validation: whole numbers within range only
    for bad in ({"worker_threads": 0}, {"worker_threads": 17}, {"worker_threads": 2.5}, {"worker_threads": "many"},
                {"ai_max_concurrency": 0}, {"ai_max_concurrency": 33}, {"max_attempts": 11}):
        assert sup.put("/api/settings/processing", json=bad, headers=H).status_code == 400, bad

    # A save applies immediately in this process, and a partial save keeps the other values
    r = sup.put("/api/settings/processing", json={"worker_threads": 6, "ai_max_concurrency": 9, "max_attempts": 4}, headers=H)
    assert r.status_code == 200 and r.json() == {"worker_threads": 6, "ai_max_concurrency": 9, "max_attempts": 4}
    assert runtime_limits.processing_limits() == (6, 9)
    assert sup.put("/api/settings/processing", json={"max_attempts": 5}, headers=H).json() == {"worker_threads": 6, "ai_max_concurrency": 9, "max_attempts": 5}
    assert runtime_limits.processing_limits() == (6, 9)
    assert any(a["action"] == "settings.updated" for a in sup.get("/api/audit-logs?limit=500").json()["items"])

    # Seeding from the environment only fills keys the database does not have (and clamps them)
    with session_scope() as db:
        assert settings_service.seed_processing_from_environment(db, 2, 3) == {}  # already set: untouched
    with engine.begin() as conn:
        conn.execute(text("UPDATE app_settings SET value = '{\"max_attempts\": 5}'::jsonb WHERE key = 'processing'"))
    with session_scope() as db:
        assert settings_service.seed_processing_from_environment(db, 40, 3) == {"worker_threads": 16, "ai_max_concurrency": 3}
    runtime_limits.invalidate()
    assert runtime_limits.processing_limits() == (16, 3)
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM app_settings WHERE key = 'processing'"))
    with session_scope() as db:
        assert settings_service.seed_processing_from_environment(db, None, None) == {}
    runtime_limits.invalidate()
    assert runtime_limits.processing_limits() == (3, 4)  # defaults
