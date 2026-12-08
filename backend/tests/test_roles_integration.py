# featureos:sign-in-code@1.0.0 featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1
"""Account types: one super admin, recruiters and read-only users ("viewer").

Covers the 004 migration (admin → super admin / recruiter), the one-super-admin rule in the
database and the API, what each role may do (checked across every route of the app), account
management by the super admin, the platform overview and the CLI hand-over of the super admin role.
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
from app.db import engine, session_scope  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
# Changing your own password and signing in or out are open to everyone.
OPEN_MUTATIONS = {"/api/auth/login", "/api/auth/logout", "/api/auth/change-password",
                  # Sign in with an email code ("Try another way"): public, like the password sign-in
                  "/api/auth/login/code", "/api/auth/login/code/verify",
                  # Everyone marks their own notifications read (the bell in the global header)
                  "/api/notifications/read-all", "/api/notifications/{notification_id}/read",
                  # Exporting is reading: anyone may export what they can see (the server re-checks every column)
                  "/api/exports/rows", "/api/exports/log", "/api/exports/artefacts"}
# Platform settings, accounts and the audit trail belong to the super admin alone.
SUPER_ADMIN_PREFIXES = ("/api/settings", "/api/users", "/api/audit-logs", "/api/platform")
SUPER_ADMIN_EXACT = {
    ("PUT", "/api/pipeline/gmail/credentials"), ("POST", "/api/pipeline/gmail/connect"),
    ("PUT", "/api/pipeline/gmail/mailboxes/{mailbox_id}"), ("DELETE", "/api/pipeline/gmail/mailboxes/{mailbox_id}"),
}


def reset_schema():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")


def add_user(email, role, name=None, active=True):
    with session_scope() as db:
        u = User(email=email, full_name=name or email.split("@")[0].title(), role=role, is_active=active,
                 password_hash=hash_password(PW))
        db.add(u)
        db.flush()
        return u.id


def login(app, email):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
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


def is_super_admin_route(method: str, path: str) -> bool:
    return path.startswith(SUPER_ADMIN_PREFIXES) or (method, path) in SUPER_ADMIN_EXACT


# ---------------------------------------------------------------- migration 004

def test_migration_makes_the_oldest_admin_super_admin(monkeypatch):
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
        assert applied[0] == "004_super_admin" and applied == sorted(applied)  # 004, then any later migrations
        with engine.connect() as conn:
            roles = dict(conn.execute(text("SELECT email, role FROM users")).all())
        assert roles == {
            "first-admin@example.com": "super_admin",      # oldest *active* admin
            "second-admin@example.com": "recruiter",
            "disabled-admin@example.com": "recruiter",
            "rec@example.com": "recruiter",
            "view@example.com": "viewer",
        }
        with pytest.raises(IntegrityError), engine.begin() as conn:
            conn.execute(text("UPDATE users SET role = 'admin' WHERE email = 'rec@example.com'"))
    finally:
        shutil.rmtree(old, ignore_errors=True)


# ---------------------------------------------------------------- the running app

@pytest.fixture(scope="module")
def ctx():
    reset_schema()
    from app.main import app

    with TestClient(app) as boot:  # runs start-up: migrations
        add_user("super@example.com", "super_admin", "Sam Super")
        add_user("recruiter@example.com", "recruiter", "Rita Recruiter")
        add_user("user@example.com", "viewer", "Uma User")
        yield {
            "app": app,
            "super": login(app, "super@example.com"),
            "recruiter": login(app, "recruiter@example.com"),
            "user": login(app, "user@example.com"),
            "boot": boot,
        }


def call(client, method, path, **kw):
    return client.request(method, concrete(path), headers=H, **kw)


def test_database_allows_only_one_super_admin(ctx):
    with pytest.raises(IntegrityError):
        add_user("second-super@example.com", "super_admin")
    with pytest.raises(IntegrityError):
        add_user("legacy@example.com", "admin")


def test_read_only_user_cannot_change_anything_anywhere(ctx):
    user = ctx["user"]
    checked = 0
    for method, path in app_routes(ctx["app"]):
        if method == "GET" or path in OPEN_MUTATIONS:
            continue
        r = call(user, method, path, json={})
        assert r.status_code == 403, f"{method} {path} returned {r.status_code} for a read-only user"
        checked += 1
    assert checked > 20  # the walk really covered the app


def test_read_only_user_can_see_the_work(ctx):
    user = ctx["user"]
    for path in ("/api/dashboard", "/api/dashboard/overview", "/api/candidates", "/api/jobs", "/api/pipeline/summary",
                 "/api/pipeline/cvs", "/api/processing", "/api/scoring-model", "/api/pipeline/gmail", "/api/auth/me"):
        assert user.get(path).status_code == 200, path
    assert user.get("/api/auth/me").json()["role"] == "viewer"


def test_settings_accounts_and_audit_are_super_admin_only(ctx):
    checked = 0
    for method, path in app_routes(ctx["app"]):
        if not is_super_admin_route(method, path):
            continue
        for who in ("recruiter", "user"):
            r = call(ctx[who], method, path, json={})
            assert r.status_code == 403, f"{who}: {method} {path} returned {r.status_code}"
        r = call(ctx["super"], method, path, json={})
        assert r.status_code != 403, f"super admin was refused {method} {path}"
        checked += 1
    assert checked >= 12


def test_recruiter_keeps_day_to_day_work(ctx):
    rec = ctx["recruiter"]
    # Not refused (404 / 422 because the ids or bodies are dummies, but never 403)
    for method, path in [("POST", "/api/jobs"), ("POST", "/api/documents/upload"), ("DELETE", "/api/candidates/{cid}"),
                         ("DELETE", "/api/documents/{doc_id}"), ("POST", "/api/pipeline/gmail/check"),
                         ("PATCH", "/api/candidates/{cid}"), ("POST", "/api/pipeline/gmail/mailboxes/{mailbox_id}/fetch-older"),
                         ("POST", "/api/pipeline/gmail/fetches/{fetch_id}/cancel"),
                         ("GET", "/api/rejections/settings"), ("PUT", "/api/rejections/settings"),
                         ("POST", "/api/rejections/test"), ("GET", "/api/rejections/upcoming"),
                         ("GET", "/api/rejections/history"), ("POST", "/api/rejections/messages/{message_id}/hold"),
                         ("POST", "/api/rejections/messages/{message_id}/release"),
                         ("PUT", "/api/rejections/messages/{message_id}/role"),
                         ("POST", "/api/rejections/messages/{message_id}/retry")]:
        r = call(rec, method, path, json={})
        assert r.status_code != 403, f"recruiter was refused {method} {path}"
    # Rejection e-mails are the recruiters' (and the super admin's); a read-only user only sees one e-mail's state.
    for path in ("/api/rejections/settings", "/api/rejections/upcoming", "/api/rejections/history"):
        assert ctx["user"].get(path).status_code == 403, path
    assert ctx["user"].get("/api/rejections/messages/1").status_code == 404
    assert call(rec, "DELETE", "/api/candidates/{cid}").status_code == 404
    assert rec.get("/api/pipeline/gmail").json()["client_id"] is None


def test_super_admin_manages_accounts(ctx):
    sup, app = ctx["super"], ctx["app"]
    users = sup.get("/api/users").json()["items"]
    assert {u["role"] for u in users} == {"super_admin", "recruiter", "viewer"}

    # Only recruiters and users can be created; never a second super admin
    assert sup.post("/api/users", json={"email": "x@example.com", "full_name": "X", "role": "super_admin", "password": PW}, headers=H).status_code == 422
    assert sup.post("/api/users", json={"email": "x@example.com", "full_name": "X", "role": "admin", "password": PW}, headers=H).status_code == 422
    assert sup.post("/api/users", json={"email": "x@example.com", "full_name": "  ", "role": "viewer", "password": PW}, headers=H).status_code == 400
    assert sup.post("/api/users", json={"email": "x@example.com", "full_name": "X", "role": "viewer", "password": "short"}, headers=H).status_code == 400
    r = sup.post("/api/users", json={"email": "New.Person@Example.com", "full_name": " New Person ", "role": "recruiter", "password": PW}, headers=H)
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["email"] == "new.person@example.com" and new["full_name"] == "New Person" and new["role"] == "recruiter"
    assert sup.post("/api/users", json={"email": "new.person@example.com", "full_name": "Dup", "role": "viewer", "password": PW}, headers=H).status_code == 409

    # The super admin can't be demoted or deactivated
    me = next(u for u in users if u["role"] == "super_admin")
    assert sup.patch(f"/api/users/{me['id']}", json={"role": "recruiter"}, headers=H).status_code == 400
    assert sup.patch(f"/api/users/{me['id']}", json={"is_active": False}, headers=H).status_code == 400
    assert sup.patch(f"/api/users/{me['id']}", json={"role": "super_admin"}, headers=H).status_code == 422
    assert sup.patch(f"/api/users/{me['id']}", json={"full_name": "Sam S."}, headers=H).json()["full_name"] == "Sam S."

    # Role changes and deactivation take effect on the very next request
    person = login(app, "new.person@example.com")
    assert person.post("/api/jobs", json={}, headers=H).status_code != 403
    assert sup.patch(f"/api/users/{new['id']}", json={"role": "viewer"}, headers=H).json()["role"] == "viewer"
    assert person.post("/api/jobs", json={}, headers=H).status_code == 403
    assert sup.patch(f"/api/users/{new['id']}", json={"is_active": False}, headers=H).json()["is_active"] is False
    assert person.get("/api/auth/me").status_code == 401
    assert TestClient(app).post("/api/auth/login", json={"email": "new.person@example.com", "password": PW}, headers=H).status_code in (401, 403)

    # Password reset by the super admin
    assert sup.patch(f"/api/users/{new['id']}", json={"is_active": True, "password": "another-pass-77"}, headers=H).status_code == 200
    assert TestClient(app).post("/api/auth/login", json={"email": "new.person@example.com", "password": "another-pass-77"}, headers=H).status_code == 200

    actions = [a["action"] for a in sup.get("/api/audit-logs?limit=500").json()["items"]]
    assert "user.created" in actions and "user.updated" in actions


def test_accounts_and_audit_log_filter_and_page(ctx):
    sup = ctx["super"]
    for i in range(3):
        add_user(f"temp{i}@example.com", "viewer", f"Temp Person {i}", active=i != 2)
    everyone = sup.get("/api/users?limit=200").json()
    assert everyone["total"] == len(everyone["items"]) and everyone["items"][0]["role"] == "super_admin"
    assert {u["email"] for u in sup.get("/api/users?q=temp person").json()["items"]} == {f"temp{i}@example.com" for i in range(3)}
    assert {u["email"] for u in sup.get("/api/users?q=TEMP1@").json()["items"]} == {"temp1@example.com"}
    assert sup.get("/api/users?q=%25").json()["total"] == 0  # wildcards are literal
    assert all(u["role"] == "viewer" for u in sup.get("/api/users?role=viewer").json()["items"])
    assert {u["email"] for u in sup.get("/api/users?q=temp&active=false").json()["items"]} == {"temp2@example.com"}
    assert sup.get("/api/users?role=admin").status_code == 400
    first, second = (sup.get(f"/api/users?limit=2&offset={o}").json()["items"] for o in (0, 2))
    assert len(first) == 2 and not {u["id"] for u in first} & {u["id"] for u in second}

    sup.patch(f"/api/users/{everyone['items'][-1]['id']}", json={"full_name": "Renamed For Audit"}, headers=H)
    facets = sup.get("/api/audit-logs/facets").json()
    assert "auth" in facets["categories"] and "user" in facets["categories"]
    sam_id = sup.get("/api/auth/me").json()["id"]
    assert sam_id in {u["id"] for u in facets["users"]}
    logs = sup.get("/api/audit-logs?limit=500").json()
    assert logs["total"] == len(logs["items"]) > 0
    auth = sup.get("/api/audit-logs?action=auth").json()
    assert auth["total"] > 0 and all(a["action"].startswith("auth.") for a in auth["items"])
    updated = sup.get("/api/audit-logs?action=user.updated").json()
    assert updated["total"] > 0 and all(a["action"] == "user.updated" for a in updated["items"])
    mine = sup.get(f"/api/audit-logs?user_id={sam_id}&limit=500").json()
    assert mine["total"] > 0 and all(a["user_id"] == sam_id for a in mine["items"])
    assert sup.get("/api/audit-logs?q=Renamed For Audit").json()["total"] >= 1  # searches the details too
    assert sup.get("/api/audit-logs?period=24h").json()["total"] == logs["total"]
    assert sup.get("/api/audit-logs?period=forever").status_code == 400
    assert ctx["recruiter"].get("/api/audit-logs/facets").status_code == 403

    # Possible duplicates page too
    dup = ctx["user"].get("/api/identity-matches?limit=5").json()
    assert dup == {"total": 0, "items": []}
    assert ctx["user"].get("/api/identity-matches?status=whatever").status_code == 422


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
    sup, rec, user = ctx["super"], ctx["recruiter"], ctx["user"]
    url = "/api/settings/ai-credentials"
    try:
        # The environment had no key (tests), so nothing was moved in and AI is off.
        s = sup.get(url).json()
        assert s["configured"] is False and s["key_hint"] is None and s["base_url"] == "https://api.openai.com/v1"
        assert sup.get("/api/dashboard").json()["ai_configured"] is False
        ai_credentials.invalidate()
        with pytest.raises(AIError) as e:
            OpenAIProvider("gpt-4.1-mini")
        assert "Settings → AI & processing" in str(e.value) and e.value.retryable is False

        # Only the super admin.
        for c in (rec, user):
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
        assert sup.get("/api/dashboard").json()["ai_configured"] is True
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
    user = ctx["user"]
    r = user.post("/api/auth/change-password", json={"current_password": PW, "new_password": "user-new-pass-9"}, headers=H)
    assert r.status_code == 200, r.text
    assert user.post("/api/auth/change-password", json={"current_password": "user-new-pass-9", "new_password": PW}, headers=H).status_code == 200


def test_platform_overview(ctx):
    p = ctx["super"].get("/api/platform").json()
    assert p["cvs_evaluated"] == 0 and set(p["cvs_evaluated_by_source"]) == {"upload", "email"}
    assert p["accounts"]["super_admin"] == {"active": 1, "inactive": 0}
    assert p["accounts"]["recruiter"]["active"] >= 1 and p["accounts"]["viewer"]["active"] >= 1
    for k in ("documents", "candidates", "jobs", "scores", "gmail", "ai_configured", "cvs_evaluated_last_30_days"):
        assert k in p


def test_cli_transfers_the_super_admin_role(ctx):
    from app import cli

    with pytest.raises(SystemExit):
        cli.transfer_super_admin("nobody@example.com")
    with pytest.raises(SystemExit):
        cli.transfer_super_admin("super@example.com")  # already the super admin
    cli.transfer_super_admin("Recruiter@Example.com")
    with engine.connect() as conn:
        roles = dict(conn.execute(text("SELECT email, role FROM users WHERE email IN ('super@example.com', 'recruiter@example.com')")).all())
    assert roles == {"super@example.com": "recruiter", "recruiter@example.com": "super_admin"}
    # ...and back, so the rest of the module keeps its roles
    cli.transfer_super_admin("super@example.com")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT email FROM users WHERE role = 'super_admin'")).scalar() == "super@example.com"
        assert conn.execute(text("SELECT COUNT(*) FROM audit_logs WHERE action = 'user.super_admin_transferred'")).scalar() == 2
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

    # A different, existing (even deactivated) account in .env: it becomes the super admin, the old one a recruiter
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active = false WHERE email = 'user@example.com'"))
    changes = sync(env("user@example.com", "env-pass-2026y", name="Uma Owner"))
    assert "super@example.com is now a recruiter" in changes
    assert roles()["user@example.com"] == "super_admin" and roles()["super@example.com"] == "recruiter"
    assert super_admins() == ["user@example.com"] and can_login(app, "user@example.com", "env-pass-2026y")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT full_name, is_active FROM users WHERE email = 'user@example.com'")).one() == ("Uma Owner", True)

    # A brand-new email in .env: the account is created
    changes = sync(env("owner@example.com", "env-pass-2026z"))
    assert "created super admin owner@example.com" in changes and super_admins() == ["owner@example.com"]
    assert roles()["user@example.com"] == "recruiter"

    # Weak password: refused in production, allowed (with a warning) in development
    with pytest.raises(SuperAdminConfigError):
        sync(env("owner@example.com", "weak"))
    assert sync(env("owner@example.com", "weakpw", environment="development")) == ["super admin owner@example.com: password"]

    # Back to the module's accounts, and every change was audited
    sync(env("super@example.com", PW, name="Sam Super"))
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'viewer', full_name = 'Uma User' WHERE email = 'user@example.com'"))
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
