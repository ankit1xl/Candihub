# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports API, end to end against PostgreSQL (app/api/reports.py, contract §4.2): who may use it (the
super admin and developers; recruiters, employees and the company view get 403; another company's report or run is
404), saving with the rules and their exact sentences, the list, duplicate, on/off, delete keeping history, the
preview before anything is saved, "Send a test to me", "Send now", Sent history with its files, and the public page,
its files and the stop link (signed links, the 30-day window, stopped readers, noindex, rate limits, no session).

Mail goes to a capturing stand-in for the SMTP server (mailer.set_transport); nothing leaves this computer. The
builder (B1) and the outputs (B2) are the real modules where they exist; a missing one is replaced by a small stand-in
(``install_stubs``) so these tests check the API and the links, not the figures.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import tenancy  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.reports import links  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import mailer  # noqa: E402
from tests.dbkit import add_company, engine, member  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer@example.com",
        "password": "app-password", "from_email": "no-reply@example.com", "from_name": "Candihub"}
SUPER = "b3-super@example.com"
DEV = "b3-dev@acme.example.com"
DEV2 = "b3-dev2@acme.example.com"
REC = "b3-rec@acme.example.com"
EMP = "b3-emp@acme.example.com"
BDEV = "b3-dev@beta.example.com"
PAGE_TOKEN = re.compile(r"/r/(page\.\d+\.[0-9a-f]{16}\.[A-Za-z0-9_-]{43})")
FILE_TOKEN = re.compile(r"/api/r/f/((?:pdf|xlsx)\.\d+\.[0-9a-f]{16}\.[A-Za-z0-9_-]{43})")
STOP_TOKEN = re.compile(r"/r/s/(stop\.\d+\.[0-9a-f]{16}\.[A-Za-z0-9_-]{43})")


# ---------------------------------------------------------------- stand-ins for modules not written yet
def _stub_builder() -> types.ModuleType:
    from dataclasses import dataclass

    from app.reports import model as m

    mod = types.ModuleType("app.reports.builder")

    @dataclass(frozen=True)
    class Viewer:
        user_id: int | None
        role: str
        company_id: int | None
        name: str

    @dataclass(frozen=True)
    class BuildContext:
        definition: m.ReportDefinition
        viewer: Viewer
        kind: str
        period: m.Period
        previous: m.Period | None
        now: datetime
        zone: str

    def build_report(db, ctx):
        from tests.reports_samples import sample_model

        d = ctx.definition
        model = sample_model("company_one" if d.mode == "companies" else "platform")
        model.kind, model.period, model.previous = ctx.kind, ctx.period, ctx.previous
        model.report_name, model.owner_name, model.formats = d.name, ctx.viewer.name, d.formats
        model.cadence, model.cadence_word = d.schedule.cadence, m.CADENCE_WORD[d.schedule.cadence]
        model.empty = False
        return model

    def login_size(db, ctx):
        return {"rows": 0, "people": 0, "capped": False, "message": "≈ 0 logins of 0 people."}

    mod.Viewer, mod.BuildContext, mod.build_report, mod.login_size = Viewer, BuildContext, build_report, login_size
    return mod


def _stub_pdf() -> types.ModuleType:
    mod = types.ModuleType("app.reports.pdf")
    mod.render_pdf = lambda model: b"%PDF-1.7\n% stand-in for tests\n" + model.report_name.encode() + b"\n%%EOF\n"
    return mod


def _stub_xlsx() -> types.ModuleType:
    mod = types.ModuleType("app.reports.xlsx")
    mod.render_xlsx = lambda model: b"PK\x03\x04 stand-in workbook " + model.report_name.encode()
    return mod


STUBS = {"builder": _stub_builder, "pdf": _stub_pdf, "xlsx": _stub_xlsx}


def install_stubs() -> list[str]:
    """Stand-ins for the modules that cannot be imported yet. Returns the names replaced."""
    import importlib

    replaced = []
    for name, make in STUBS.items():
        full = f"app.reports.{name}"
        try:
            importlib.import_module(full)
        except Exception:  # noqa: BLE001 - missing, or half-written by its owner
            sys.modules[full] = make()
            replaced.append(name)
    return replaced


# ---------------------------------------------------------------- mail
class Outbox:
    """Stands in for the SMTP server: records every message; ``fail`` (an exception, or a function of the message
    returning one) makes it refuse."""

    def __init__(self):
        self.messages = []
        self.fail = None
        self.lock = threading.Lock()

    def __call__(self, cfg, msg):
        if msg is None:
            return
        err = self.fail(msg) if callable(self.fail) else self.fail
        if err is not None:
            raise err
        with self.lock:
            self.messages.append(msg)

    def clear(self):
        with self.lock:
            self.messages.clear()
        self.fail = None

    def to(self, address):
        with self.lock:
            return [m for m in self.messages if m["To"] == address]

    def wait_for(self, n, timeout=15.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if len(self.messages) >= n:
                    return list(self.messages)
            time.sleep(0.05)
        raise AssertionError(f"expected {n} e-mails, got {len(self.messages)}")


def html_of(msg) -> str:
    return msg.get_body(("html",)).get_content()


def text_of(msg) -> str:
    return msg.get_body(("plain",)).get_content()


def attachments_of(msg) -> list[str]:
    return [p.get_filename() for p in msg.iter_attachments()]


# ---------------------------------------------------------------- people, companies, sessions
def add_user(email, role, company=None, name=None, active=True):
    with tenancy.use(tenancy.PLATFORM), session_scope() as db:
        u = member(company, email=email, full_name=name or email.split("@")[0].replace("b3-", "").title(), role=role,
                   is_active=active, password_hash=hash_password(PW))
        db.add(u)
        db.flush()
        return u.id


def q1(sql, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def rows(sql, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).mappings().all()


def run_sql(sql, **params):
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def login(app, email, ip):
    c = TestClient(app, client=(ip, 50000))
    r = c.post("/api/auth/login", json={"email": email, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    return c


def definition(name="Weekly hiring", recipients=("ada@outside.example.com",), **kw):
    d = {"version": 1, "name": name, "subject": "", "note": "", "mode": "business", "companies": [],
         "parts": ["cvs_received", "jobs"], "row_limit": 10, "sheets": [],
         "login": {"dates": "report", "date_from": None, "date_to": None, "kinds": "successful", "columns": []},
         "recipients": [{"address": a, "name": None, "user_id": None} for a in recipients],
         "schedule": {"cadence": "weekly", "weekdays": [1], "month_day": 1, "time": "09:00", "zone": "Asia/Kolkata"},
         "formats": {"pdf": True, "xlsx": True, "attach": True}, "compare": True, "skip_empty": False,
         "start": "custom"}
    d.update(kw)
    return d


def wait_run(run_id, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        status = q1("SELECT status FROM scheduled_report_runs WHERE id = :i", i=run_id)
        if status not in ("building", "sending"):
            return status
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish")


@pytest.fixture(scope="module")
def app():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    from app.main import app as fastapi_app

    with TestClient(fastapi_app):  # start-up runs the migrations
        pass
    install_stubs()
    acme, beta = add_company("B3 Acme"), add_company("B3 Beta")
    ids = {"acme": acme, "beta": beta}
    ids[SUPER] = add_user(SUPER, "super_admin")
    ids[DEV] = add_user(DEV, "developer", acme, "Dana Dev")
    ids[DEV2] = add_user(DEV2, "developer", acme, "Devi Two")
    ids[REC] = add_user(REC, "recruiter", acme)
    ids[EMP] = add_user(EMP, "employee", acme)
    ids[BDEV] = add_user(BDEV, "developer", beta, "Bo Beta")
    fastapi_app.state.b3 = ids
    return fastapi_app


@pytest.fixture(scope="module")
def ids(app):
    return app.state.b3


@pytest.fixture(scope="module")
def outbox(app):
    box = Outbox()
    mailer.set_transport(box)
    with session_scope() as db:
        mailer.save(db, SMTP, None)
    mailer.invalidate()
    yield box
    mailer.set_transport(None)
    mailer.invalidate()


@pytest.fixture(scope="module")
def clients(app, outbox):
    run_sql("DELETE FROM rate_limit_hits")
    return {e: login(app, e, f"10.33.0.{i + 1}") for i, e in enumerate((SUPER, DEV, DEV2, REC, EMP, BDEV))}


@pytest.fixture(autouse=True)
def clean(app):
    run_sql("DELETE FROM rate_limit_hits WHERE bucket LIKE 'report%'")
    yield


@pytest.fixture
def box(outbox):
    outbox.clear()
    yield outbox
    outbox.clear()


def create(c, d=None, enabled=True, status=201):
    r = c.post("/api/reports", json={"definition": d or definition(), "enabled": enabled}, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def wipe_reports():
    run_sql("DELETE FROM scheduled_report_deliveries")
    run_sql("DELETE FROM scheduled_report_runs")
    run_sql("DELETE FROM scheduled_reports")


# ---------------------------------------------------------------- who may use it
def test_only_the_super_admin_and_developers_get_the_api(clients):
    for who in (REC, EMP):
        for method, path in (("get", "/api/reports"), ("get", "/api/reports/options"), ("get", "/api/reports/runs"),
                             ("post", "/api/reports/preview")):
            r = getattr(clients[who], method)(path, headers=H, **({"json": {}} if method == "post" else {}))
            assert r.status_code == 403, (who, path, r.text)
            assert r.json()["code"] == "FORBIDDEN"
    for who in (SUPER, DEV):
        assert clients[who].get("/api/reports").status_code == 200


def test_the_super_admins_company_view_has_no_access(app, clients, ids):
    c = login(app, SUPER, "10.33.1.1")
    r = c.post(f"/api/companies/{ids['acme']}/view", headers=H)
    assert r.status_code in (200, 204), r.text
    r = c.get("/api/reports")
    assert r.status_code == 403 and r.json()["code"] == "VIEW_READ_ONLY"
    c.post("/api/auth/view/exit", headers=H)


def test_writes_need_the_csrf_header(clients):
    assert clients[DEV].post("/api/reports", json={"definition": definition()}).status_code == 403


def test_signed_out_is_401(app):
    assert TestClient(app).get("/api/reports").status_code == 401


# ---------------------------------------------------------------- options and pickers
def test_options_per_role(clients, ids):
    dev = clients[DEV].get("/api/reports/options").json()
    sup = clients[SUPER].get("/api/reports/options").json()
    assert dev["role"] == "developer" and sup["role"] == "super_admin"
    assert dev["own_company"] == {"id": ids["acme"], "name": "B3 Acme"} and sup["own_company"] is None
    assert dev["scope_word"] == "company" and dev["product"] == "Candihub"
    assert set(dev["mail"]) == {"configured", "tested", "note"}
    keys = {p["key"] for g in sup["groups"] for p in g["parts"]}
    assert {"cvs_received", "companies", "page_speed"} <= keys
    assert "password" not in str(dev["mail"]).lower()


def test_company_picker_is_scoped(clients, ids):
    dev = clients[DEV].get("/api/reports/companies").json()
    assert [c["id"] for c in dev["items"]] == [ids["acme"]] and dev["total"] == 1
    assert clients[SUPER].get("/api/reports/companies?limit=500").status_code == 200  # the picker loads all at once
    sup = clients[SUPER].get("/api/reports/companies?q=b3").json()
    assert {c["id"] for c in sup["items"]} == {ids["acme"], ids["beta"]}
    assert set(sup["items"][0]) == {"id", "name", "slug", "people", "active", "products"}


def test_people_picker_has_no_emails_and_stays_in_scope(clients, ids):
    out = clients[DEV].get(f"/api/reports/companies/{ids['acme']}/people").json()
    names = {p["name"] for p in out["items"]}
    assert "Dana Dev" in names
    assert "@" not in str(out)
    assert clients[DEV].get(f"/api/reports/companies/{ids['beta']}/people").status_code == 404
    assert clients[SUPER].get(f"/api/reports/companies/{ids['beta']}/people").status_code == 200
    assert clients[SUPER].get("/api/reports/companies/999999/people").status_code == 404


def test_recipient_picker_lists_accounts_of_the_scope(clients):
    dev = {i["address"] for i in clients[DEV].get("/api/reports/recipients").json()["items"]}
    assert DEV2 in dev and BDEV not in dev and SUPER not in dev
    # The super admin's picker spans every company (its scope is the whole platform).
    sup = {i["address"] for i in clients[SUPER].get("/api/reports/recipients").json()["items"]}
    assert {DEV, DEV2, BDEV} <= sup


# ---------------------------------------------------------------- saving and the rules
def test_create_and_read_back(clients, ids):
    wipe_reports()
    out = create(clients[DEV], definition(recipients=("ada@outside.example.com", DEV2.upper())))
    assert out["enabled"] and out["state"] == "on" and out["owner_name"] == "Dana Dev"
    assert len(out["next_runs"]) == 3 and out["next_runs"][0]["display"].endswith("9:00 AM")
    rec = out["definition"]["recipients"]
    assert rec[1] == {"address": DEV2, "name": "Devi Two", "user_id": ids[DEV2]}  # an account, found by the server
    assert rec[0]["user_id"] is None
    row = rows("SELECT company_id, owner_id, next_run_at, cadence, time_zone FROM scheduled_reports WHERE id = :i",
               i=out["id"])[0]
    assert row["company_id"] == ids["acme"] and row["owner_id"] == ids[DEV] and row["next_run_at"] is not None
    assert (row["cadence"], row["time_zone"]) == ("weekly", "Asia/Kolkata")
    assert clients[DEV].get(f"/api/reports/{out['id']}").json()["definition"] == out["definition"]
    sup = create(clients[SUPER], definition(name="Platform weekly", parts=["companies", "page_speed"]))
    assert q1("SELECT company_id FROM scheduled_reports WHERE id = :i", i=sup["id"]) is None
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.created'") == 2


def test_the_four_format_rules_each_on_its_field(clients):
    c = clients[DEV]
    cases = [
        (definition(parts=[], sheets=[]), {"parts": "Choose at least one part or one Excel breakdown."}),
        (definition(formats={"pdf": False, "xlsx": False, "attach": True}), {"formats": "Choose PDF, Excel, or both."}),
        (definition(sheets=["by_job"], formats={"pdf": True, "xlsx": False, "attach": True}),
         {"formats": "The breakdowns are Excel sheets — tick Excel."}),
        (definition(parts=[], sheets=["by_job"]),
         {"formats": "The PDF needs at least one part. Tick a part in step 1, or untick PDF in step 4 to send Excel only."}),
    ]
    for i, (d, fields) in enumerate(cases):
        d["name"] = f"Rules {i}"
        r = c.post("/api/reports", json={"definition": d, "enabled": True}, headers=H)
        assert r.status_code == 422 and r.json()["code"] == "VALIDATION", r.text
        assert r.json()["fields"] == fields
        assert r.json()["detail"] == "The report was not saved, because some answers need a change."


def test_field_errors_are_keyed_for_the_builder(clients):
    d = definition(name="", recipients=("ada@x.example.com", "ADA@x.example.com", "nope"))
    d["schedule"]["time"] = "09:10"
    r = clients[DEV].post("/api/reports", json={"definition": d}, headers=H)
    assert r.status_code == 422
    assert r.json()["fields"] == {"name": "Give the report a name.",
                                  "recipients.1": "ada@x.example.com is already on the list.",
                                  "recipients.2": "nope is not an e-mail address. Check it for a typo.",
                                  "schedule.time": "Choose a time, in steps of 15 minutes."}


def test_a_shape_error_is_a_plain_refusal(clients):
    r = clients[DEV].post("/api/reports", json={"definition": {"parts": "all"}}, headers=H)
    assert r.status_code == 422 and r.json()["code"] == "VALIDATION" and "could not be read" in r.json()["detail"]


def test_names_are_unique_per_scope(clients):
    wipe_reports()
    create(clients[DEV], definition(name="Weekly hiring"))
    r = clients[DEV].post("/api/reports", json={"definition": definition(name="  weekly HIRING ")}, headers=H)
    assert r.status_code == 409 and r.json()["code"] == "NAME_TAKEN"
    assert r.json()["detail"] == "A report called “weekly HIRING” already exists."
    create(clients[BDEV], definition(name="Weekly hiring"))  # another company: its own names
    create(clients[SUPER], definition(name="Weekly hiring"))  # the platform: its own names


def test_a_developer_cannot_save_the_super_admins_parts(clients):
    r = clients[DEV].post("/api/reports", json={"definition": definition(name="Speed", parts=["page_speed", "jobs"])},
                          headers=H)
    assert r.status_code == 422 and r.json()["code"] == "UNAVAILABLE_PARTS"
    assert r.json()["fields"]["parts"] == "Page speed is only for the super admin, so this report cannot carry it."


def test_a_developer_reports_on_its_own_company_only(clients, ids):
    d = definition(name="Other company", mode="companies", companies=[{"id": ids["beta"], "people": "all"}])
    r = clients[DEV].post("/api/reports", json={"definition": d}, headers=H)
    assert r.status_code == 422 and r.json()["fields"] == {"companies": "A developer's report can only be about its own company."}
    d["companies"] = [{"id": ids["acme"], "people": [ids[BDEV]]}]
    r = clients[DEV].post("/api/reports", json={"definition": d}, headers=H)
    assert r.status_code == 422 and r.json()["fields"] == {"people": "A picked person is not a team member of B3 Acme."}
    d["companies"] = [{"id": ids["acme"], "people": [ids[DEV2]]}]
    assert clients[DEV].post("/api/reports", json={"definition": d}, headers=H).status_code == 201


def test_login_history_only_in_a_company_report(clients):
    d = definition(name="Logins", sheets=["login_history"])
    r = clients[SUPER].post("/api/reports", json={"definition": d}, headers=H)
    assert r.json()["fields"]["sheets"] == "Login history is only for a report about chosen companies."


def test_a_part_that_no_longer_exists_is_dropped_on_save(clients):
    out = create(clients[DEV], definition(name="Old parts", parts=["cvs_received", "retired_part"]))
    assert out["definition"]["parts"] == ["cvs_received"]


def test_saving_off_needs_no_recipient_but_turning_on_does(clients):
    out = create(clients[DEV], definition(name="Later", recipients=()), enabled=False)
    assert out["state"] == "off"
    r = clients[DEV].post(f"/api/reports/{out['id']}/enabled", json={"enabled": True}, headers=H)
    assert r.status_code == 422
    assert r.json()["detail"].startswith("“Later” was not turned on, because it is not ready to send.")
    assert r.json()["fields"] == {"recipients": "Add at least one address. A report with no one to send it to cannot "
                                                "be turned on."}


# ---------------------------------------------------------------- list, edit, duplicate, on/off, delete
def test_list_filters_and_counts(clients):
    wipe_reports()
    a = create(clients[DEV], definition(name="Alpha"))
    create(clients[DEV], definition(name="Beta report"), enabled=False)
    out = clients[DEV].get("/api/reports").json()
    assert [i["name"] for i in out["items"]] == ["Alpha", "Beta report"]
    assert out["counts"] == {"all": 2, "on": 1, "off": 1, "stopped": 0}
    assert [i["name"] for i in clients[DEV].get("/api/reports?state=off").json()["items"]] == ["Beta report"]
    assert [i["name"] for i in clients[DEV].get("/api/reports?q=alp").json()["items"]] == ["Alpha"]
    row = out["items"][0]
    assert row["mine"] and row["recipients"] == 1 and row["company"]["name"] == "B3 Acme"
    assert "PDF + Excel" in row["summary_line"] and "by you" in row["summary_line"]
    assert clients[DEV2].get("/api/reports").json()["counts"]["all"] == 2  # developers of a company share the list
    assert not clients[DEV2].get("/api/reports").json()["items"][0]["mine"]
    assert clients[BDEV].get("/api/reports").json()["counts"]["all"] == 0
    assert clients[SUPER].get("/api/reports").json()["counts"]["all"] == 0  # platform reports only
    assert clients[BDEV].get(f"/api/reports/{a['id']}").status_code == 404
    assert clients[SUPER].get(f"/api/reports/{a['id']}").status_code == 404
    assert clients[DEV].get("/api/reports?state=nope").status_code == 422


def test_edit_with_the_stamp_and_stale(clients):
    wipe_reports()
    out = create(clients[DEV], definition(name="Edit me"))
    d = out["definition"]
    d["schedule"] = {**d["schedule"], "cadence": "daily", "weekdays": [1, 2, 3, 4, 5]}
    r = clients[DEV].put(f"/api/reports/{out['id']}", json={"definition": d, "updated_at": out["updated_at"]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["definition"]["schedule"]["cadence"] == "daily"
    r2 = clients[DEV].put(f"/api/reports/{out['id']}", json={"definition": d, "updated_at": out["updated_at"]}, headers=H)
    assert r2.status_code == 409 and r2.json()["code"] == "STALE"
    other = create(clients[DEV], definition(name="Taken"))
    d["name"] = "taken"
    r3 = clients[DEV].put(f"/api/reports/{out['id']}", json={"definition": d, "updated_at": r.json()["updated_at"]},
                          headers=H)
    assert r3.status_code == 409 and r3.json()["code"] == "NAME_TAKEN"
    assert clients[BDEV].put(f"/api/reports/{other['id']}", json={"definition": d, "updated_at": "x"},
                             headers=H).status_code == 404
    assert q1("SELECT details->'changed' FROM audit_logs WHERE action = 'report.updated' ORDER BY id DESC LIMIT 1") == [
        "schedule"]


def test_duplicate_copies_the_choice_and_is_off(clients, ids):
    wipe_reports()
    d = definition(name="Team", mode="companies", companies=[{"id": ids["acme"], "people": [ids[DEV2]]}])
    out = create(clients[DEV], d)
    one = clients[DEV2].post(f"/api/reports/{out['id']}/duplicate", headers=H)
    two = clients[DEV2].post(f"/api/reports/{out['id']}/duplicate", headers=H)
    assert one.status_code == 201 and two.status_code == 201
    assert one.json()["definition"]["name"] == "Copy of Team" and two.json()["definition"]["name"] == "Copy of Team (2)"
    assert one.json()["state"] == "off" and one.json()["owner_name"] == "Devi Two"
    assert one.json()["definition"]["companies"] == [{"id": ids["acme"], "people": [ids[DEV2]]}]
    assert clients[BDEV].post(f"/api/reports/{out['id']}/duplicate", headers=H).status_code == 404


def test_on_and_off(clients):
    wipe_reports()
    out = create(clients[DEV], definition(name="Toggle"))
    r = clients[DEV].post(f"/api/reports/{out['id']}/enabled", json={"enabled": False}, headers=H)
    assert r.status_code == 200 and r.json()["state"] == "off" and r.json()["next_run_at"] is None
    r = clients[DEV].post(f"/api/reports/{out['id']}/enabled", json={"enabled": True}, headers=H)
    assert r.json()["state"] == "on" and r.json()["next_run_at"]
    acts = [x["action"] for x in rows("SELECT action FROM audit_logs WHERE entity_id = :i ORDER BY id", i=str(out["id"]))]
    assert acts[-2:] == ["report.disabled", "report.enabled"]


def test_turning_a_stopped_report_on_takes_it_over(clients, ids):
    wipe_reports()
    out = create(clients[DEV], definition(name="Orphan"))
    run_sql("UPDATE scheduled_reports SET enabled = false, next_run_at = NULL, stopped_reason = :s, "
            "stopped_at = now() WHERE id = :i",
            s="The person who set this report up no longer has an account, so it stopped.", i=out["id"])
    row = clients[DEV2].get("/api/reports").json()["items"][0]
    assert row["state"] == "stopped" and row["stopped_reason"].startswith("The person who set this report up")
    r = clients[DEV2].post(f"/api/reports/{out['id']}/enabled", json={"enabled": True}, headers=H)
    assert r.status_code == 200 and r.json()["state"] == "on" and r.json()["owner_name"] == "Devi Two"
    assert q1("SELECT owner_id FROM scheduled_reports WHERE id = :i", i=out["id"]) == ids[DEV2]


def test_delete_keeps_the_history(clients, box):
    wipe_reports()
    out = create(clients[DEV], definition(name="Short lived"))
    run_id = clients[DEV].post(f"/api/reports/{out['id']}/send-now", headers=H).json()["run_id"]
    assert wait_run(run_id) == "sent"
    assert clients[DEV].delete(f"/api/reports/{out['id']}", headers=H).status_code == 204
    assert clients[DEV].get(f"/api/reports/{out['id']}").status_code == 404
    run = rows("SELECT report_id, report_name FROM scheduled_report_runs WHERE id = :i", i=run_id)[0]
    assert run["report_id"] is None and run["report_name"] == "Short lived"
    assert clients[DEV].get(f"/api/reports/runs/{run_id}").status_code == 200


# ---------------------------------------------------------------- preview, test, size check
def test_preview_renders_before_anything_is_saved_even_when_invalid(clients):
    d = definition(name="", recipients=())
    r = clients[DEV].post("/api/reports/preview", json={"definition": d}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["email_html"].lstrip().lower().startswith(("<!doctype", "<html"))
    assert out["workbook_html"] and out["model"]["kind"] == "preview"
    assert out["errors"]["name"] == "Give the report a name." and "recipients" in out["errors"]
    assert len(out["next_runs"]) == 3 and out["period_label"]
    assert out["subject"].endswith(out["people_will_see"][-8:]) or out["people_will_see"]


def test_preview_pdf(clients):
    r = clients[DEV].post("/api/reports/preview/pdf", json={"definition": definition()}, headers=H)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert 'filename="' in r.headers["content-disposition"] and ".pdf" in r.headers["content-disposition"]
    d = definition(formats={"pdf": False, "xlsx": True, "attach": True})
    r = clients[DEV].post("/api/reports/preview/pdf", json={"definition": d}, headers=H)
    assert r.status_code == 422 and "formats" in r.json()["fields"]


def test_login_size_answers(clients, ids):
    d = definition(mode="companies", companies=[{"id": ids["acme"], "people": "all"}], sheets=["login_history"])
    r = clients[DEV].post("/api/reports/login-size", json={"definition": d}, headers=H)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"rows", "people", "capped", "message"}


def test_send_a_test_goes_to_me_only_with_both_files_and_no_page_link(clients, box):
    wipe_reports()
    d = definition(name="", recipients=("someone@outside.example.com",))
    r = clients[DEV].post("/api/reports/test", json={"definition": d}, headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["to"] == DEV and out["status"] == "sent"
    msgs = box.messages
    assert len(msgs) == 1 and msgs[0]["To"] == DEV
    assert msgs[0]["Subject"].startswith("[Test] ")
    assert len(attachments_of(msgs[0])) == 2
    assert all(n.endswith((".pdf", ".xlsx")) for n in attachments_of(msgs[0]))
    body = html_of(msgs[0]) + text_of(msgs[0])
    assert not PAGE_TOKEN.search(body) and not STOP_TOKEN.search(body)  # a test has no link (part 97)
    run = rows("SELECT kind, status, report_id FROM scheduled_report_runs WHERE id = :i", i=out["run_id"])[0]
    assert (run["kind"], run["status"], run["report_id"]) == ("test", "sent", None)
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.test_sent'") >= 1
    assert q1("SELECT count(*) FROM scheduled_reports") == 0  # nothing saved, nothing scheduled (part 15)


def test_a_failed_test_says_the_servers_words(clients, box):
    box.fail = mailer.SendFailure("550 5.1.1 mailbox unavailable", "MESSAGE_FATAL", "send")
    r = clients[DEV].post("/api/reports/test", json={"definition": definition()}, headers=H)
    assert r.status_code == 502 and r.json()["code"] == "SEND_FAILED"
    assert "550 5.1.1 mailbox unavailable" in r.json()["detail"]


def test_no_mail_server_is_a_refusal(clients, box, monkeypatch):
    monkeypatch.setattr(mailer, "servers", lambda: [])
    r = clients[DEV].post("/api/reports/test", json={"definition": definition()}, headers=H)
    assert r.status_code == 409 and r.json()["code"] == "NO_MAIL_SERVER"
    out = create(clients[DEV], definition(name="No server"))
    r = clients[DEV].post(f"/api/reports/{out['id']}/send-now", headers=H)
    assert r.status_code == 409 and r.json()["code"] == "NO_MAIL_SERVER"
    assert r.json()["detail"].startswith("“No server” was not sent, because no outgoing mail server is set up.")
    assert clients[DEV].get("/api/reports/options").json()["mail"]["configured"] is False


def test_test_sends_are_rate_limited(clients, box):
    uid = q1("SELECT id FROM users WHERE email = :e", e=DEV)
    run_sql("INSERT INTO rate_limit_hits (bucket, key, cost) SELECT 'report_test', :k, 1 FROM generate_series(1, 10)",
            k=str(uid))
    r = clients[DEV].post("/api/reports/test", json={"definition": definition()}, headers=H)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED" and int(r.headers["Retry-After"]) > 0
    assert box.messages == []


# ---------------------------------------------------------------- send now, sent history, the public page
@pytest.fixture
def sent(clients, box, ids):
    """A report sent now to two outside addresses and one account; returns (report, run id, tokens per address)."""
    wipe_reports()
    out = create(clients[DEV], definition(name="Shared", recipients=("ada@outside.example.com",
                                                                     "bob@outside.example.com", DEV2)))
    r = clients[DEV].post(f"/api/reports/{out['id']}/send-now", headers=H)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    assert wait_run(run_id) == "sent"
    tokens = {}
    reader = TestClient(clients[DEV].app, client=("10.44.9.9", 51000))
    for m in box.wait_for(3):
        body = html_of(m)
        page = PAGE_TOKEN.search(body).group(1)
        # the files were attached, so the e-mail has no file links; the page carries them (part 96)
        tokens[m["To"]] = {"page": page, "stop": STOP_TOKEN.search(body).group(1),
                           "files": sorted(set(FILE_TOKEN.findall(reader.get(f"/r/{page}").text)))}
        assert len(tokens[m["To"]]["files"]) == 2
    return out, run_id, tokens


def test_send_now_sends_one_email_each_with_their_own_links(sent, box):
    out, run_id, tokens = sent
    assert len(box.messages) == 3
    assert len({t["page"] for t in tokens.values()}) == 3  # one link per recipient
    for address, t in tokens.items():
        purpose, rid, rkey = links.verify(t["page"])
        assert (purpose, rid, rkey) == ("page", run_id, links.recipient_key(address))
    for m in box.messages:
        assert len(attachments_of(m)) == 2 and not m["Subject"].startswith("[Test]")
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.send_now' AND entity_id = :i",
              i=str(out["id"])) == 1
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.sent' AND details->>'run_id' = :r",
              r=str(run_id)) == 1
    details = q1("SELECT details::text FROM audit_logs WHERE action = 'report.sent' AND details->>'run_id' = :r",
                 r=str(run_id))
    assert "outside.example.com" not in details and "page." not in details


def test_sent_history_and_its_files(sent, clients, ids):
    out, run_id, _ = sent
    items = clients[DEV2].get(f"/api/reports/runs?report_id={out['id']}").json()
    assert items["total"] == 1
    row = items["items"][0]
    assert row["status"] == "sent" and row["kind"] == "send_now" and row["recipients"]["sent"] == 3
    assert row["files"] == {"pdf": True, "xlsx": True} and row["files_kept"] and row["period_label"]
    detail = clients[DEV].get(f"/api/reports/runs/{run_id}").json()
    assert {d["address"] for d in detail["deliveries"]} == {"ada@outside.example.com", "bob@outside.example.com", DEV2}
    assert all(d["server_name"] for d in detail["deliveries"])
    f = clients[DEV].get(f"/api/reports/runs/{run_id}/files/pdf")
    assert f.status_code == 200 and f.content.startswith(b"%PDF") and "attachment" in f.headers["content-disposition"]
    assert clients[DEV].get(f"/api/reports/runs/{run_id}/files/xlsx").status_code == 200
    assert clients[DEV].get(f"/api/reports/runs/{run_id}/files/doc").status_code == 404
    assert clients[BDEV].get(f"/api/reports/runs/{run_id}").status_code == 404
    assert clients[BDEV].get(f"/api/reports/runs/{run_id}/files/pdf").status_code == 404
    assert clients[SUPER].get(f"/api/reports/runs/{run_id}").status_code == 404
    assert clients[BDEV].get("/api/reports/runs").json()["total"] == 0


def _public(app, ip="10.44.0.1"):
    return TestClient(app, client=(ip, 51000))


def test_the_page_opens_signed_out_with_its_headers(app, sent):
    out, run_id, tokens = sent
    c = _public(app)
    r = c.get(f"/r/{tokens['ada@outside.example.com']['page']}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert r.headers["cache-control"] == "no-store" and r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["content-security-policy"] == ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                                                    "form-action 'self'")
    assert "set-cookie" not in r.headers and not c.cookies
    assert "<script" not in r.text.lower()
    assert "Shared" in r.text


def test_files_behind_their_own_links(app, sent):
    _, run_id, tokens = sent
    t = tokens["bob@outside.example.com"]
    c = _public(app, "10.44.0.2")
    kinds = {}
    for token in t["files"]:
        r = c.get(f"/api/r/f/{token}")
        assert r.status_code == 200, r.text
        assert r.headers["x-robots-tag"].startswith("noindex") and "attachment" in r.headers["content-disposition"]
        kinds[token.split(".")[0]] = r.content
    assert kinds["pdf"].startswith(b"%PDF") and kinds["xlsx"].startswith(b"PK")
    page_token = t["page"]
    assert c.get(f"/api/r/f/{page_token}").status_code == 404  # a page token never opens a file
    assert "This link has expired." in c.get(f"/r/{t['files'][0]}").text  # a file token never opens the page


def test_forged_and_unreached_links_get_the_expired_face(app, sent):
    _, run_id, tokens = sent
    c = _public(app, "10.44.0.3")
    good = tokens["ada@outside.example.com"]["page"]
    for bad in (good[:-1] + ("A" if good[-1] != "A" else "B"), good[:20], "nonsense",
                links.mint("page", run_id, "mallory@outside.example.com"),  # signed, but never sent there
                links.mint("page", run_id + 999, "ada@outside.example.com")):
        r = c.get(f"/r/{bad}")
        assert r.status_code == 200 and "This link has expired." in r.text
        assert "Shared" not in r.text and "/api/r/f/" not in r.text
        assert c.get(f"/api/r/f/{bad.replace('page.', 'pdf.', 1)}").status_code == 404


def test_the_window_is_judged_on_the_server(app, sent):
    _, run_id, tokens = sent
    t = tokens["ada@outside.example.com"]
    run_sql("UPDATE scheduled_report_deliveries SET sent_at = now() - interval '31 days' WHERE run_id = :r", r=run_id)
    c = _public(app, "10.44.0.4")
    r = c.get(f"/r/{t['page']}")
    assert "This link has expired." in r.text and "/api/r/f/" not in r.text
    assert all(c.get(f"/api/r/f/{f}").status_code == 404 for f in t["files"])


def test_the_page_shows_the_snapshot_not_a_rebuild(app, sent):
    _, run_id, tokens = sent
    run_sql("UPDATE scheduled_report_runs SET snapshot = jsonb_set(snapshot, '{report_name}', "
            "'\"Frozen name as sent\"') WHERE id = :r", r=run_id)
    r = _public(app, "10.44.0.5").get(f"/r/{tokens['ada@outside.example.com']['page']}")
    assert "Frozen name as sent" in r.text


def test_stop_asks_then_stops_only_that_report_for_that_address(app, sent, clients):
    out, run_id, tokens = sent
    c = _public(app, "10.44.0.6")
    stop = tokens["ada@outside.example.com"]["stop"]
    r = c.get(f"/r/s/{stop}")
    assert r.status_code == 200 and "Shared" in r.text and "<form" in r.text.lower()
    assert r.headers["x-robots-tag"] == "noindex, nofollow"
    assert "ada@outside.example.com" in str(clients[DEV].get(f"/api/reports/{out['id']}").json())  # nothing yet
    r = c.post(f"/r/s/{stop}")
    assert r.status_code == 200
    rec = clients[DEV].get(f"/api/reports/{out['id']}").json()["definition"]["recipients"]
    assert [x["address"] for x in rec] == ["bob@outside.example.com", DEV2]
    assert q1("SELECT stopped_at IS NOT NULL FROM scheduled_report_deliveries WHERE run_id = :r AND address = :a",
              r=run_id, a="ada@outside.example.com")
    page = c.get(f"/r/{tokens['ada@outside.example.com']['page']}")
    assert "This link was stopped." in page.text and "/api/r/f/" not in page.text
    assert "This link was stopped." not in c.get(f"/r/{tokens['bob@outside.example.com']['page']}").text
    details = q1("SELECT details::text FROM audit_logs WHERE action = 'report.stopped_by_recipient' ORDER BY id DESC LIMIT 1")
    assert details and "ada@" not in details and "stop." not in details
    assert c.post(f"/r/s/{stop}").status_code == 200  # pressing again says the same
    assert q1("SELECT count(*) FROM audit_logs WHERE action = 'report.stopped_by_recipient'") == 1
    assert c.get("/r/s/stop.1.0000000000000000.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA").status_code == 200


def test_taken_off_the_list_stops_the_link(app, sent, clients):
    out, run_id, tokens = sent
    detail = clients[DEV].get(f"/api/reports/{out['id']}").json()
    d = detail["definition"]
    d["recipients"] = [x for x in d["recipients"] if x["address"] != "bob@outside.example.com"]
    assert clients[DEV].put(f"/api/reports/{out['id']}", json={"definition": d, "updated_at": detail["updated_at"]},
                            headers=H).status_code == 200
    assert "This link was stopped." in _public(app, "10.44.0.7").get(f"/r/{tokens['bob@outside.example.com']['page']}").text


def test_a_deleted_owner_is_named_an_admin_on_old_links(app, sent, ids):
    out, run_id, tokens = sent
    run_sql("UPDATE users SET is_active = false WHERE id = :i", i=ids[DEV])
    try:
        r = _public(app, "10.44.0.8").get(f"/r/{tokens['ada@outside.example.com']['page']}")
        assert r.status_code == 200 and "An admin" in r.text and "Dana Dev" not in r.text
    finally:
        run_sql("UPDATE users SET is_active = true WHERE id = :i", i=ids[DEV])


def test_public_endpoints_are_rate_limited(app, sent):
    _, run_id, tokens = sent
    ip = "10.44.0.9"
    run_sql("INSERT INTO rate_limit_hits (bucket, key, cost) SELECT b, :k, 1 FROM "
            "(VALUES ('report_public_page', 120), ('report_public_file', 60), ('report_stop', 20)) AS v(b, n), "
            "generate_series(1, v.n)", k=f"ip:{ip}")
    c = _public(app, ip)
    t = tokens["ada@outside.example.com"]
    for path in (f"/r/{t['page']}", f"/api/r/f/{t['files'][0]}", f"/r/s/{t['stop']}"):
        r = c.get(path)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0, path
        assert r.headers["x-robots-tag"].startswith("noindex")
