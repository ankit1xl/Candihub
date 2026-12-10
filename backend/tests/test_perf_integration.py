# featureos:page-performance@1.2.0
"""Page performance against PostgreSQL: the collector, row-level security, the console's reads and writes, the test
e-mail, the Fix prompt, the exports and the minute check (incidents, worsening, escalation, recovery, cooldown)."""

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
from app.models import User  # noqa: E402
from app.perf import config as cfg  # noqa: E402
from app.perf import monitor  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import mailer  # noqa: E402
from tests.dbkit import add_company, company_id, engine, reset_schema  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer@example.com",
        "password": "app-password", "from_email": "no-reply@example.com", "from_name": "Candihub"}
HASH = "0123456789abcdef"


class Outbox:
    def __init__(self):
        self.messages = []
        self.fail = None
        self.lock = threading.Lock()

    def __call__(self, cfg_, msg):
        if self.fail is not None:
            raise self.fail
        if msg is not None:
            with self.lock:
                self.messages.append(msg)

    def to(self):
        return [m["To"] for m in self.messages]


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


@pytest.fixture(scope="module")
def ctx():
    reset_schema()
    from app.main import app

    with TestClient(app):
        a = company_id()
        b = add_company("Beta Works")
        add_user("super@example.com", "super_admin")
        add_user("dev@example.com", "developer", a)
        add_user("user@example.com", "employee", a)
        add_user("dev.b@example.com", "developer", b)
        yield {"app": app, "a": a, "b": b, "super": login(app, "super@example.com"), "dev": login(app, "dev@example.com"),
               "user": login(app, "user@example.com"), "dev_b": login(app, "dev.b@example.com")}


@pytest.fixture(autouse=True)
def clean():
    with engine.begin() as conn:
        for t in ("perf_alerts", "perf_incidents", "perf_monitor_state", "perf_loads", "perf_pages", "perf_company_settings",
                  "rate_limit_hits"):
            conn.execute(text(f"DELETE FROM {t}"))
        conn.execute(text("DELETE FROM app_settings WHERE key = 'page_performance'"))
        conn.execute(text("DELETE FROM app_meta WHERE key LIKE 'perf_%'"))
    yield


@pytest.fixture
def outbox(ctx):
    box = Outbox()
    mailer.set_transport(box)
    with session_scope() as db:
        mailer.save(db, SMTP, None)
    mailer.invalidate()
    yield box
    mailer.set_transport(None)
    mailer.invalidate()


def put_loads(company, route, start, minutes, ms, per_minute=6, calls=None):
    """Page opens straight into the table (as the owner), spread over ``minutes`` minutes from ``start``."""
    import json

    rows = []
    for m in range(minutes):
        for i in range(per_minute):
            rows.append({"c": company, "at": start + timedelta(minutes=m, seconds=5 + i), "r": route, "ms": ms,
                         "calls": json.dumps(calls or [])})
    if rows:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO perf_loads (company_id, at, route, kind, duration_ms, user_hash, device, browser, "
                              "calls, api_calls) VALUES (:c, :at, :r, 'spa', :ms, '" + HASH + "', 'desktop', 'Chrome', "
                              "CAST(:calls AS jsonb), jsonb_array_length(CAST(:calls AS jsonb)))"), rows)


def save_settings(**sections):
    with session_scope() as db:
        current = cfg.load(db)
        for k, v in sections.items():
            current[k] = {**current[k], **v}
        cfg.save(db, {k: current[k] for k in ("thresholds", "rules", "recipients")}, None)


def minute_pass(t):
    with tenancy.use(tenancy.SYSTEM), session_scope() as db:
        monitor.evaluate(db, t)


def incidents():
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("SELECT * FROM perf_incidents ORDER BY id")).mappings()]


def alerts():
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("SELECT * FROM perf_alerts ORDER BY id")).mappings()]


def t0():
    return datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- the collector
def test_page_opens_are_stored_for_the_members_own_company_as_patterns(ctx):
    body = {"loads": [
        {"route": "/candidates", "kind": "spa", "ms": 406, "ttfb": 90, "device": "desktop", "browser": "Chrome",
         "calls": [{"m": "GET", "p": "/api/candidates/42", "s": 200, "ms": 120, "sv": 80, "db": 30, "kb": 4.2,
                    "q": [["candidates.select", 2, 25.0, 15.0]]}]},
        {"route": "/jobs/:id", "kind": "full", "ms": 900, "ttfb": 120, "lcp": 700, "device": "mobile", "browser": "Safari"},
        {"route": "/not-a-page", "kind": "spa", "ms": 10, "device": "desktop", "browser": "Chrome"},
    ]}
    assert ctx["user"].post("/api/page-performance/track", json=body, headers=H).status_code == 204
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT company_id, route, ttfb_ms, lcp_ms, user_hash, calls, db_ms FROM perf_loads "
                                 "ORDER BY id")).mappings().all()
    assert [r["route"] for r in rows] == ["/candidates", "/jobs/:id"]  # an unknown page is not stored
    assert all(r["company_id"] == ctx["a"] for r in rows)
    assert rows[0]["ttfb_ms"] is None and rows[1]["lcp_ms"] == 700  # browser timings belong to full loads only
    assert len(rows[0]["user_hash"]) == 16 and "@" not in rows[0]["user_hash"]
    assert rows[0]["calls"][0]["p"] == "/api/candidates/:id" and rows[0]["db_ms"] == 30
    # Nobody else's company can be written, and the super admin is not measured
    assert ctx["super"].post("/api/page-performance/track", json=body, headers=H).status_code == 403
    assert ctx["user"].post("/api/page-performance/track", json=body).status_code == 403  # CSRF header
    assert TestClient(ctx["app"]).post("/api/page-performance/track", json=body, headers=H).status_code == 401
    bad = {"loads": [{**body["loads"][0], "ms": -5}]}
    assert ctx["user"].post("/api/page-performance/track", json=bad, headers=H).status_code == 422


def test_companies_see_only_their_own_page_opens_and_the_platform_sees_all(ctx):
    put_loads(ctx["a"], "/dashboard", datetime.now(timezone.utc) - timedelta(minutes=5), 1, 300, per_minute=3)
    put_loads(ctx["b"], "/dashboard", datetime.now(timezone.utc) - timedelta(minutes=5), 1, 300, per_minute=2)
    count = "SELECT count(*) FROM perf_loads"
    with tenancy.use(tenancy.company(ctx["b"])), session_scope() as db:
        assert db.execute(text(count)).scalar_one() == 2
    with tenancy.use(tenancy.company(ctx["a"])), session_scope() as db:
        assert db.execute(text(count)).scalar_one() == 3
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        assert db.execute(text(count)).scalar_one() == 5
    with pytest.raises(Exception), tenancy.use(tenancy.company(ctx["b"])), session_scope() as db:
        db.execute(text("INSERT INTO perf_loads (company_id, route, kind, duration_ms, user_hash, device, browser) "
                        f"VALUES ({ctx['a']}, '/dashboard', 'spa', 1, '{HASH}', 'desktop', 'Chrome')"))
    with session_scope() as db:  # no tenant at all: nothing
        assert db.execute(text(count)).scalar_one() == 0


# ---------------------------------------------------------------- the console
def test_the_console_is_the_super_admins_alone(ctx):
    for c in (ctx["dev"], ctx["user"], ctx["dev_b"]):
        for path in ("overview", "pages", "organizations", "incidents", "alerts", "settings"):
            assert c.get(f"/api/page-performance/{path}").status_code == 403, path


def test_a_healthy_page_reads_healthy_end_to_end(ctx):
    calls = [{"m": "GET", "p": "/api/candidates", "s": 200, "ms": 150, "sv": 100, "db": 60, "kb": 12,
              "q": [["candidates.select", 1, 60.0, 60.0]]}]
    put_loads(ctx["a"], "/candidates", datetime.now(timezone.utc) - timedelta(minutes=30), 5, 406, per_minute=5, calls=calls)
    s = ctx["super"]
    q = {"organization": "all", "period": "24h"}
    pages = s.get("/api/page-performance/pages", params=q).json()
    row = next(r for r in pages["items"] if r["route"] == "/candidates")
    assert row["loads"] == 25 and row["p95"] == 406 and row["status"] == "healthy"
    assert row["resolve"]["kind"] == "ok" and pages["attention"] == 0
    every = s.get("/api/page-performance/pages", params={**q, "measured": "false", "limit": 100}).json()
    assert every["all"] == every["total"] and every["notOpened"] == every["all"] - 1
    ov = s.get("/api/page-performance/overview", params=q).json()
    assert ov["health"]["measured"] == 1 and ov["tiles"]["loads"]["value"] == 25 and ov["tiles"]["p95"]["status"] == "healthy"
    d = s.get("/api/page-performance/pages/detail", params={**q, "route": "/candidates"}).json()
    assert d["status"] == "healthy" and d["figures"]["loads"] == 25 and d["others"][0]["loads"] == 25
    api = s.get("/api/page-performance/pages/detail/api-calls", params={**q, "route": "/candidates"}).json()
    assert api["items"][0]["endpoint"] == "GET /api/candidates" and api["items"][0]["calls"] == 25
    cmds = s.get("/api/page-performance/pages/detail/commands", params={**q, "route": "/candidates"}).json()
    assert cmds["items"][0]["label"] == "candidates.select" and cmds["items"][0]["runs"] == 25
    orgs = s.get("/api/page-performance/organizations", params=q).json()
    assert [o["name"] for o in orgs["items"]] == ["1XL Infra"] and orgs["items"][0]["status"] == "healthy"
    one = s.get("/api/page-performance/pages", params={**q, "organization": str(ctx["b"])}).json()
    assert one["total"] == 0  # nothing opened in Beta Works
    assert s.get("/api/page-performance/pages/detail", params={**q, "route": "/nope"}).status_code == 404
    assert s.get("/api/page-performance/pages", params={**q, "period": "1y"}).status_code == 422
    assert s.get("/api/page-performance/pages", params={**q, "organization": "999999"}).status_code == 404
    assert s.get("/api/page-performance/pages", params={**q, "sort": "secret"}).status_code == 422


def test_settings_are_validated_and_their_changes_logged(ctx):
    s = ctx["super"]
    got = s.get("/api/page-performance/settings").json()
    assert got["thresholds"]["pageLoad"] == {"warning": 2, "slow": 3, "critical": 4} and got["pdfAvailable"] is False
    bad = {"thresholds": {**got["thresholds"], "pageLoad": {"warning": 5, "slow": 3, "critical": 4}}}
    r = s.put("/api/page-performance/settings", json=bad, headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "Page load time: Warning ≤ Slow ≤ Critical."
    r = s.put("/api/page-performance/settings", json={"recipients": {"adminRecipients": ["ok@example.com", "nope"]}}, headers=H)
    assert r.status_code == 400 and "Invalid Email ID: nope" in r.json()["detail"]
    r = s.put("/api/page-performance/settings", json={"rules": {**got["rules"], "windowMinutes": 0}}, headers=H)
    assert r.status_code == 400 and r.json()["detail"] == "Evaluation window must be a whole number of at least 1."
    assert s.put("/api/page-performance/settings", json={"other": 1}, headers=H).status_code == 422
    ok = {"thresholds": {**got["thresholds"], "pageLoad": {"warning": 1.5, "slow": 3, "critical": 4}},
          "recipients": {"adminRecipients": ["Ops@Example.com"], "copyAdmins": "all", "copySuperAdmins": False}}
    r = s.put("/api/page-performance/settings", json=ok, headers=H)
    assert r.status_code == 200 and r.json()["recipients"]["adminRecipients"] == ["ops@example.com"]
    log = s.get("/api/audit-logs", params={"action": "page_performance"}).json()["items"]
    changes = log[0]["details"]["changes"]
    assert log[0]["action"] == "page_performance.settings_updated"
    assert {"field": "thresholds.pageLoad.warning", "from": 2, "to": 1.5} in changes


def test_page_and_organization_settings(ctx):
    s = ctx["super"]
    r = s.put("/api/page-performance/pages/settings", headers=H, json={
        "route": "/candidates", "name": "Candidate list", "kind": "list", "monitored": False,
        "overrides": {"pageLoad": {"warning": 1}}})
    assert r.status_code == 200 and r.json()["name"] == "Candidate list" and r.json()["monitored"] is False
    r = s.put("/api/page-performance/pages/settings", headers=H, json={
        "route": "/candidates", "name": "X", "kind": "list", "overrides": {"pageLoad": {"warning": 9}}})
    assert r.status_code == 422  # 9 > Slow 3: the order must hold once the override applies
    assert s.put("/api/page-performance/pages/settings", headers=H, json={"route": "/zzz", "name": "X", "kind": "list"}).status_code == 404
    r = s.put(f"/api/page-performance/organizations/{ctx['b']}/settings", headers=H,
              json={"monitored": False, "ownerEmailed": True, "overrides": {}})
    assert r.status_code == 200
    orgs = s.get("/api/page-performance/organizations/settings").json()
    beta = next(i for i in orgs["items"] if i["id"] == ctx["b"])
    assert beta["monitored"] is False and beta["ownerEmailed"] is True and beta["owners"][0]["email"] == "dev.b@example.com"
    assert orgs["pills"]["paused"] == 1


def test_the_test_email_goes_to_the_saved_list_only(ctx, outbox):
    s = ctx["super"]
    assert s.post("/api/page-performance/settings/test-email", json={"to": "x@example.com"}, headers=H).status_code == 422
    r = s.post("/api/page-performance/settings/test-email", json={}, headers=H)
    assert r.status_code == 400 and "No saved recipients" in r.json()["detail"]
    save_settings(recipients={"adminRecipients": ["ops@example.com"], "copySuperAdmins": True})
    r = s.post("/api/page-performance/settings/test-email", json={}, headers=H)
    assert r.status_code == 200, r.text
    assert sorted(outbox.to()) == ["ops@example.com", "super@example.com"]
    assert outbox.messages[0]["Subject"].startswith("[Candihub] Test: Critical")
    items = s.get("/api/page-performance/alerts", params={"type": "test"}).json()["items"]
    assert items[0]["kind"] == "test" and items[0]["delivery"] == "sent"
    outbox.fail = mailer.MailError("The mail server refused the recipient address")
    r = s.post("/api/page-performance/settings/test-email", json={}, headers=H)
    assert r.status_code == 502 and "refused" in r.json()["detail"]


def test_the_fix_prompt(ctx):
    s = ctx["super"]
    url = "/api/page-performance/pages/ai-prompt"
    r = s.post(url, json={"routes": []}, headers=H)
    assert r.status_code == 422 and r.json()["detail"] == "No pages selected."
    assert s.post(url, json={"routes": ["/dashboard"] * 21}, headers=H).status_code == 422
    assert s.post(url, json={"routes": ["/x"]}, headers=H).status_code == 404
    put_loads(ctx["a"], "/jobs", datetime.now(timezone.utc) - timedelta(minutes=20), 5, 5200, per_minute=5)
    body = {"routes": ["/jobs", "/dashboard"], "organization": "all", "period": "24h"}
    one = s.post(url, json=body, headers=H).json()
    two = s.post(url, json=body, headers=H).json()
    assert one["markdown"] == two["markdown"] and one["refined"] is False
    assert one["markdown"].startswith("# Fix page speed — Jobs & matching (/jobs)")
    assert one["skipped"] == [{"route": "/dashboard", "name": "Dashboard", "reason": "not opened in this period"}]
    assert one["filename"] == "fix-page-speed-jobs-24h.md"
    assert ctx["dev"].post(url, json=body, headers=H).status_code == 403


def test_exports_are_super_admin_only(ctx):
    put_loads(ctx["a"], "/candidates", datetime.now(timezone.utc) - timedelta(minutes=20), 1, 406, per_minute=5)
    for key in ("perf-pages", "perf-organizations", "perf-incidents", "perf-alerts"):
        assert ctx["super"].get(f"/api/exports/sources/{key}", params={"period": "24h"}).status_code == 200, key
        assert ctx["dev"].get(f"/api/exports/sources/{key}").status_code == 404, key
    body = {"source": "perf-pages", "scope": "filtered", "params": {"period": "24h"},
            "columns": ["page", "route", "loads", "p95", "resolve", "status"], "format": "csv", "purpose": "export"}
    r = ctx["super"].post("/api/exports/rows", json=body, headers=H)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert rows[0][:4] == ["Candidates", "/candidates", 5, 406.0] and rows[0][4] == "Nothing to do — within every limit"


# ---------------------------------------------------------------- the minute check
def test_an_incident_opens_escalates_recovers_and_a_repeat_is_held_back(ctx, outbox):
    save_settings(rules={"escalationMinutes": 10}, recipients={"adminRecipients": ["ops@example.com"]})
    a, start = ctx["a"], t0()
    put_loads(a, "/candidates", start - timedelta(minutes=5), 11, 5000)  # critical from 08:55 to 09:05
    for m in range(4):
        minute_pass(start + timedelta(minutes=m))
    assert incidents() == []  # 4 minutes over: not yet "in a row" long enough
    minute_pass(start + timedelta(minutes=4))
    [inc] = incidents()
    assert inc["severity"] == "critical" and inc["status"] == "open" and inc["threshold_ms"] == 4000
    assert inc["started_at"] == start + timedelta(minutes=4) and inc["peak_p95_ms"] == 5000
    [first] = alerts()
    assert first["kind"] == "critical" and first["delivery"] == "sent" and first["recipients"] == ["ops@example.com"]
    assert outbox.to() == ["ops@example.com"] and "Critical: Candidates is slow for 1XL Infra" in outbox.messages[0]["Subject"]
    # The page goes quiet after 09:05. Escalation 10 minutes after it started, recovery after 15 calm minutes.
    for m in range(5, 40):
        minute_pass(start + timedelta(minutes=m))
    kinds = [x["kind"] for x in alerts()]
    assert kinds == ["critical", "escalation", "recovery"]
    [inc] = incidents()
    assert inc["status"] == "resolved" and inc["escalated_at"] == start + timedelta(minutes=14)
    # Slow again shortly after: a new incident, but its e-mail is inside the 30 minute cooldown
    put_loads(a, "/candidates", start + timedelta(minutes=40), 6, 5000)
    for m in range(40, 46):
        minute_pass(start + timedelta(minutes=m))
    assert len(incidents()) == 2
    assert alerts()[-1]["kind"] == "critical" and alerts()[-1]["delivery"] == "suppressed"
    assert len(outbox.messages) == 3


def test_a_worse_level_is_always_told_once(ctx, outbox):
    save_settings(recipients={"adminRecipients": ["ops@example.com"]})
    a, start = ctx["a"], t0()
    put_loads(a, "/jobs", start - timedelta(minutes=5), 10, 3500)   # slow
    put_loads(a, "/jobs", start + timedelta(minutes=5), 12, 9000)   # then critical
    for m in range(16):
        minute_pass(start + timedelta(minutes=m))
    [inc] = incidents()
    assert inc["severity"] == "critical" and inc["threshold_ms"] == 4000
    assert [x["kind"] for x in alerts()] == ["slow", "critical"]
    assert all(x["delivery"] == "sent" for x in alerts())


def test_too_few_opens_or_paused_monitoring_open_nothing(ctx, outbox):
    a, b, start = ctx["a"], ctx["b"], t0()
    for m in range(0, 20, 3):  # one slow open every 3 minutes: under 5 opens in any window
        put_loads(a, "/dashboard", start + timedelta(minutes=m), 1, 9000, per_minute=1)
    put_loads(b, "/dashboard", start - timedelta(minutes=5), 25, 9000)
    with session_scope() as db:
        from app.models import PerfCompanySetting

        db.add(PerfCompanySetting(company_id=b, monitored=False, owner_emailed=True, overrides={}))
    for m in range(20):
        minute_pass(start + timedelta(minutes=m))
    assert incidents() == [] and alerts() == [] and outbox.messages == []


def test_recipients_follow_the_choices(ctx):
    from app.models import PerfIncident

    save_settings(recipients={"adminRecipients": ["ops@example.com"], "copyAdmins": "critical", "copySuperAdmins": True})
    with session_scope() as db:
        from app.models import PerfCompanySetting

        db.add(PerfCompanySetting(company_id=ctx["a"], monitored=True, owner_emailed=True, overrides={}))
    with tenancy.use(tenancy.SYSTEM), session_scope() as db:
        settings = cfg.load(db)
        inc = PerfIncident(company_id=ctx["a"], route="/jobs", severity="warning", assignees=["lead@example.com"])
        warn = monitor.recipients(db, settings, "warning", ctx["a"], inc)
        crit = monitor.recipients(db, settings, "critical", ctx["a"], inc)
    assert warn == ["super@example.com", "dev@example.com", "lead@example.com"]  # admins only for critical
    assert crit == ["ops@example.com", "super@example.com", "dev@example.com", "lead@example.com"]


def test_the_minute_check_runs_once_a_minute(ctx):
    now = datetime(2026, 12, 9, 11, 30, 20, tzinfo=timezone.utc)
    assert monitor.run_due(now) is True
    assert monitor.run_due(now + timedelta(seconds=30)) is False  # the same minute: done already
    assert monitor.run_due(now + timedelta(minutes=1)) is True


def test_incidents_can_be_followed_up(ctx, outbox):
    save_settings(recipients={"adminRecipients": ["ops@example.com"]})
    start = t0()
    put_loads(ctx["a"], "/candidates", start - timedelta(minutes=5), 10, 5000)
    for m in range(5):
        minute_pass(start + timedelta(minutes=m))
    [inc] = incidents()
    s = ctx["super"]
    listed = s.get("/api/page-performance/incidents").json()
    assert listed["open"] == 1 and listed["items"][0]["severity"] == "critical"
    url = f"/api/page-performance/incidents/{inc['id']}"
    assert s.patch(url, json={"assignees": ["bad"]}, headers=H).status_code == 422
    r = s.patch(url, json={"status": "investigating", "assignees": ["Lead@Example.com"], "notes": "Looking"}, headers=H)
    assert r.status_code == 200 and r.json()["assignees"] == ["lead@example.com"]
    r = s.patch(url, json={"status": "false_positive"}, headers=H)
    assert r.status_code == 200 and r.json()["resolvedAt"] is not None
    assert s.patch("/api/page-performance/incidents/999999", json={}, headers=H).status_code == 404
    assert ctx["dev"].patch(url, json={"notes": "x"}, headers=H).status_code == 403
