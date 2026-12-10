"""Rejection e-mails end to end: real database, real CV processing, a fake Google (OAuth, Gmail read and send).

Run with TEST_DATABASE_URL pointing at a throwaway PostgreSQL database (the schema is dropped and recreated).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.message import EmailMessage

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, update  # noqa: E402

from app.ai.provider import set_provider_override  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from app import tenancy  # noqa: E402
from tests.dbkit import company_id, engine, member  # noqa: E402
from app.mail import gmail, poller  # noqa: E402
from app.mail import rejections as R  # noqa: E402
from app.matching import auto  # noqa: E402
from app.matching import config as C  # noqa: E402
from app.models import (  # noqa: E402
    AppSetting,
    CompanySetting,
    AuditLog,
    Candidate,
    CandidateJobScore,
    JobDescription,
    MailConnection,
    MailMessage,
    MailRejection,
    Notification,
    Shortlist,
    ShortlistCandidate,
    User,
)
from app.security import hash_password  # noqa: E402
from app.services import rate_limit  # noqa: E402
from app.services.rate_limit import Policy  # noqa: E402
from tests.fakes import SyntheticProvider, cv_fixture, cv_text  # noqa: E402
from tests.test_integration import drain_queue, make_docx  # noqa: E402
from tests.test_pipeline_integration import (  # noqa: E402
    CLIENT_ID,
    CLIENT_SECRET,
    FIXTURES,
    FakeGoogle,
    callback,
    connect,
    email,
    mailbox,
)

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
NAMES = ["Nina Patel", "Omar Haddad", "Priya Nair", "Quinn Baker", "Rosa Diaz", "Tariq Aziz", "Uma Rao", "Victor Hugo",
         "Wendy Chen", "Xavier Ruiz", "Yara Said", "Zane Cole", "Amir Khan", "Bea Lund", "Cleo Park", "Dev Shah",
         "Eli Stone", "Fay Wong", "Gus Lima", "Hana Mori"]
PEOPLE = {f"rej-{i}": cv_fixture(
    n, f"{n.split()[0].lower()}@applicants.example.org", f"+1 555 0199 {100 + i}", "Software Engineer",
    f"{n} builds software.", [("Some Co", "Engineer", "2021-01", "present", ["Built web services"], ["Python"])],
    [("Python", "experience", None)]) for i, n in enumerate(NAMES)}
DOCX = {n: make_docx(cv_text(k, PEOPLE[k])) for k, n in zip(PEOPLE, NAMES)}


def ago(days: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=days)


def login(app, address: str) -> TestClient:
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"email": address, "password": PW}, headers=H).status_code == 200
    return c


@pytest.fixture(scope="module")
def ctx():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    set_provider_override(SyntheticProvider(FIXTURES | PEOPLE))
    google = FakeGoogle()
    gmail.set_transport(httpx.MockTransport(google.handle))
    original = rate_limit.POLICIES["rejection_test"]
    # The scores are set by each test; the automatic scoring (tested on its own) stays out of the way.
    real_spec = auto._current_spec
    auto._current_spec = lambda db, job: None
    from app.main import app

    with TestClient(app) as admin:
        with session_scope() as db:
            # "admin" is the company's developer; the super admin only sets the shared Google app (a platform setting).
            for address, role, name in (("root@example.com", "super_admin", "Root Admin"),
                                        ("admin@example.com", "developer", "Test Admin"),
                                        ("rita@example.com", "recruiter", "Rita Recruiter"),
                                        ("viewer@example.com", "employee", "Victor Viewer")):
                db.add(member(email=address, full_name=name, role=role, password_hash=hash_password(PW)))
        assert admin.post("/api/auth/login", json={"email": "admin@example.com", "password": PW}, headers=H).status_code == 200
        assert login(app, "root@example.com").put("/api/pipeline/gmail/credentials",
                                                  json={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET},
                                                  headers=H).status_code == 200
        yield {"app": app, "admin": admin, "rita": login(app, "rita@example.com"),
               "viewer": login(app, "viewer@example.com"), "google": google}
    rate_limit.POLICIES["rejection_test"] = original
    auto._current_spec = real_spec
    gmail.set_transport(None)
    set_provider_override(None)


# ---------------------------------------------------------------- helpers
def add_inbox(c: TestClient, account: str, can_send: bool = True) -> int:
    """Connect an inbox that reads e-mails from 60 days back."""
    where = callback(c, connect(c), f"{'good' if can_send else 'readonly'}:{account}")
    assert "gmail=connected" in where and (("send=no" in where) != can_send), where
    mid = mailbox(c, account)["id"]
    assert mailbox(c, account)["can_send"] is can_send
    assert c.put(f"/api/pipeline/gmail/mailboxes/{mid}", json={"import_since": ago(60).isoformat()},
                 headers=H).status_code == 200
    return mid


def deliver(google: FakeGoogle, inbox: str, msgs: list[tuple[EmailMessage, datetime]]) -> None:
    """E-mails arrive; the inbox is checked and the CVs are read."""
    for m, at in msgs:
        google.add(m, at, to=inbox)
    with session_scope() as db:
        conn = db.execute(select(MailConnection).where(MailConnection.email == inbox)).scalar_one()
        conn.check_requested = True
        cid = conn.id
    with tenancy.use(tenancy.company(company_id())):  # as the poller runs it: inside the inbox's company
        poller.poll_mailbox(cid)
    drain_queue()


def cv_mail(name: str, subject: str = "Application", sender: str | None = None, inbox: str = "") -> EmailMessage:
    first = name.split()[0].lower()
    return email(subject, sender or f"{name} <{first}@applicants.example.org>", [(f"{first}_cv.docx", DOCX[name])],
                 to=inbox)


def message_id(inbox: str, sender: str) -> int:
    with session_scope() as db:
        return db.execute(select(MailMessage.id).where(MailMessage.mailbox == inbox,
                                                       MailMessage.from_address == sender.lower())
                          .order_by(MailMessage.id.desc()).limit(1)).scalar_one()


def candidate(name: str) -> int:
    with session_scope() as db:
        return db.execute(select(Candidate.id).where(Candidate.full_name == name)).scalar_one()


def job(title: str) -> int:
    with session_scope() as db:
        j = JobDescription(title=title, status="ready", source_type="text", score_spec_hash=f"hash-{title}")
        db.add(j)
        db.flush()
        return j.id


def score(cand: int, job_id: int, value: float) -> None:
    with session_scope() as db:
        h = db.get(JobDescription, job_id).score_spec_hash
        db.add(CandidateJobScore(candidate_id=cand, job_id=job_id, model_version=C.MODEL_VERSION, final_score=value,
                                 score_upper_bound=value, evidence_coverage=1.0, mandatory_status="met",
                                 band=C.band(value)[0], criterion_scores={}, features={}, spec_hash=h))


def switch_on(c: TestClient, since_days: float = 45, **kw) -> dict:
    r = c.put("/api/rejections/settings", json={"enabled": True, "company": "Acme", **kw}, headers=H)
    assert r.status_code == 200, r.text
    with session_scope() as db:  # as if it had been on for a while
        row = db.get(CompanySetting, (company_id(), R.ROW))
        row.value = {**row.value, "enabled_since": ago(since_days).isoformat()}
    return r.json()


def state(c: TestClient, mid: int) -> dict:
    r = c.get(f"/api/rejections/messages/{mid}")
    assert r.status_code == 200, r.text
    return r.json()


def row(mid: int) -> MailRejection | None:
    with session_scope() as db:
        r = db.execute(select(MailRejection).where(MailRejection.message_id == mid)).scalar_one_or_none()
        if r is not None:
            db.expunge(r)
        return r


def sent_to(google: FakeGoogle, address: str) -> list[EmailMessage]:
    out = []
    for _, raw in google.sent:
        m = message_from_bytes(raw, policy=policy.default)
        if address.lower() in str(m["To"]).lower():
            out.append(m)
    return out


def run() -> bool:
    return R.run_due(force=True)


# ---------------------------------------------------------------- tests
def test_settings_and_template(ctx):
    rita, viewer, admin = ctx["rita"], ctx["viewer"], ctx["admin"]
    assert viewer.get("/api/rejections/settings").status_code == 403
    s = rita.get("/api/rejections/settings").json()
    assert (s["enabled"], s["days"], s["bands"], s["company"]) == (False, 14, ["weak"], "1XL Infra")  # its own name
    assert s["subject"] == R.DEFAULT_SUBJECT and s["body"] == R.DEFAULT_BODY and s["test_to"] == "rita@example.com"
    assert [b["key"] for b in s["band_options"]] == ["weak", "partial", "good"]  # Strong is never offered
    for text_ in (s["subject"], s["body"]):
        assert "—" not in text_ and "–" not in text_  # no dashes in the default wording
    assert {p["key"] for p in s["placeholders"]} == {"first_name", "full_name", "role", "company", "applied_date"}

    def put(**body):
        return rita.put("/api/rejections/settings", json=body, headers=H)

    for bad, words in (({"days": 0}, "1 to 90"), ({"days": 91}, "1 to 90"), ({"bands": []}, "at least one"),
                       ({"bands": ["strong"]}, "at least one"), ({"subject": "  "}, "subject"),
                       ({"body": "\n\n"}, "message"), ({"subject": "Hi {name}"}, "{name} is not a fill-in"),
                       ({"enabled": True, "company": "   "}, "company name"), ({"subject": "x" * 201, "company": "Acme"}, "200")):
        r = put(**bad)
        assert r.status_code == 400 and words in r.json()["detail"], (bad, r.text)
    assert viewer.put("/api/rejections/settings", json={"days": 5}, headers=H).status_code == 403

    r = put(enabled=True, company="  Acme   Ltd ", days=10, bands=["partial", "weak"], subject="  Your  application ",
            body="Dear {first_name},\r\n\r\nNo.   \r\n")
    assert r.status_code == 200, r.text
    s = r.json()
    assert (s["enabled"], s["days"], s["bands"], s["company"]) == (True, 10, ["weak", "partial"], "Acme Ltd")
    assert s["subject"] == "Your application" and s["body"] == "Dear {first_name},\n\nNo."
    since = datetime.fromisoformat(s["enabled_since"])
    assert abs((since - datetime.now(timezone.utc)).total_seconds()) < 60
    assert put(days=11).json()["enabled_since"] == s["enabled_since"]  # stays on: the start date stays
    assert put(enabled=False).json()["enabled_since"] is None
    with session_scope() as db:
        logged = db.execute(select(AuditLog).where(AuditLog.action == "rejection.settings_updated")
                            .order_by(AuditLog.id)).scalars().all()
        assert len(logged) == 3 and logged[0].details["enabled"] is True and "bands" in logged[0].details["changed"]
    assert admin.get("/api/rejections/settings").status_code == 200  # the developer too
    root = login(ctx["app"], "root@example.com")
    assert root.get("/api/rejections/settings").status_code == 403  # never the super admin: it is company data
    assert put(subject=R.DEFAULT_SUBJECT, body=R.DEFAULT_BODY, days=14, bands=["weak"]).status_code == 200


def test_rejection_goes_from_the_inbox_that_received_it(ctx):
    admin, rita, viewer, google = ctx["admin"], ctx["rita"], ctx["viewer"], ctx["google"]
    inbox = "jobs@alpha.example.com"
    add_inbox(admin, inbox)
    java, data = job("Java Developer (Remote)"), job("Data Analyst")
    deliver(google, inbox, [
        (cv_mail("Nina Patel", "Application for Java Developer", inbox=inbox), ago(20.1)),  # names the role
        (cv_mail("Omar Haddad", "My CV", inbox=inbox), ago(20)),                           # no role named
        (cv_mail("Priya Nair", "Java developer application", inbox=inbox), ago(3)),        # not due yet
    ])
    nina, omar, priya = candidate("Nina Patel"), candidate("Omar Haddad"), candidate("Priya Nair")
    score(nina, java, 40.0)
    score(nina, data, 70.0)    # better for another role, but she applied for Java Developer
    score(omar, java, 55.0)    # his best: Partial match
    score(omar, data, 45.0)
    score(priya, java, 30.0)
    m_nina, m_omar = message_id(inbox, "nina@applicants.example.org"), message_id(inbox, "omar@applicants.example.org")
    m_priya = message_id(inbox, "priya@applicants.example.org")

    # Switched off: nothing is planned or sent.
    assert state(rita, m_nina)["state"] == "off"
    assert run() is False and google.sent == []

    switch_on(rita, days=14, bands=["weak"])
    n = state(rita, m_nina)
    assert (n["state"], n["role"], n["role_source"], n["band"], n["score"]) == ("planned", "Java Developer (Remote)",
                                                                                "subject", "weak", 40.0)
    assert abs((datetime.fromisoformat(n["due_at"]) - ago(6.1)).total_seconds()) < 120
    assert n["to_address"] == "nina@applicants.example.org" and n["candidate_name"] == "Nina Patel"
    assert n["can_manage"] is True and {r["title"] for r in n["roles"]} == {"Java Developer (Remote)", "Data Analyst"}
    o = state(rita, m_omar)
    assert (o["state"], o["role"], o["role_source"], o["band"]) == ("not_planned", "Java Developer (Remote)", "best",
                                                                     "partial")
    assert o["reason"] == "Partial match for Java Developer (Remote): not one of the scores chosen for rejection e-mails"
    p = state(rita, m_priya)
    assert p["state"] == "planned" and datetime.fromisoformat(p["due_at"]) > datetime.now(timezone.utc)
    v = state(viewer, m_nina)  # anyone may see it; only recruiters get the controls
    assert v["state"] == "planned" and v["can_manage"] is False and v["roles"] == []

    up = rita.get("/api/rejections/upcoming?state=all").json()
    assert [i["message_id"] for i in up["items"]][:1] == [m_nina] and up["total"] >= 3
    assert {i["message_id"] for i in rita.get("/api/rejections/upcoming").json()["items"]} >= {m_nina, m_priya}
    assert viewer.get("/api/rejections/upcoming").status_code == 403

    # The day has come for Nina: one new e-mail, from the inbox that received her CV, to the address it came from.
    assert run() is True
    mails = sent_to(google, "nina@applicants.example.org")
    assert len(mails) == 1 and len(google.sent) == 1 and google.sent[0][0] == inbox
    m = mails[0]
    assert m["From"].addresses[0].addr_spec == inbox and m["From"].addresses[0].display_name == "Acme"
    assert m["To"].addresses[0].addr_spec == "nina@applicants.example.org"
    assert m["To"].addresses[0].display_name == "Nina Patel"
    assert str(m["Subject"]) == "Your application for Java Developer (Remote) at Acme"
    assert m["Auto-Submitted"] == "auto-generated" and m["In-Reply-To"] is None  # a new e-mail, not a reply
    body = m.get_content()
    assert body.startswith("Dear Nina,") and "the Java Developer (Remote) position at Acme" in body
    assert "The Acme Hiring Team" in body and "{" not in body and "—" not in body
    r = row(m_nina)
    assert (r.status, r.job_id, r.band, r.to_address, r.from_address, r.attempts) == (
        "sent", java, "weak", "nina@applicants.example.org", inbox, 1)
    assert r.sent_at and r.gmail_id and r.message_id_header == m["Message-ID"] and r.candidate_id == nina
    assert row(m_omar).status == "skipped" and row(m_omar).reason == "Partial match for Java Developer (Remote): not one of the scores chosen for rejection e-mails"
    assert row(m_priya) is None  # not due: nothing decided yet

    s = state(rita, m_nina)
    assert s["state"] == "sent" and s["sent_at"]
    hist = rita.get("/api/rejections/history?status=sent").json()
    assert hist["total"] == 1 and hist["items"][0]["to_address"] == "nina@applicants.example.org"
    assert hist["items"][0]["role"] == "Java Developer (Remote)" and hist["items"][0]["band_label"] == "Weak match"
    assert rita.get("/api/rejections/history?status=skipped&q=omar").json()["total"] == 1
    assert rita.get("/api/rejections/history?status=skipped&q=nobody").json()["total"] == 0

    # Nothing goes out twice, and the Pipeline knows which e-mail it is about.
    assert run() is False and len(google.sent) == 1
    item = next(i for i in admin.get("/api/pipeline/cvs").json()["items"] if i["candidate_id"] == nina)
    assert item["message_id"] == m_nina
    counts = rita.get("/api/rejections/settings").json()["counts"]
    assert counts["sent"] == 1 and counts["skipped"] == 1 and counts["planned"] >= 1


def test_who_never_gets_one(ctx):
    admin, rita, google = ctx["admin"], ctx["rita"], ctx["google"]
    inbox = "hr@bravo-corp.example.com"
    add_inbox(admin, inbox)
    role = job("Product Designer")
    deliver(google, inbox, [
        (cv_mail("Quinn Baker", "Product Designer", inbox=inbox), ago(20)),                         # shortlisted
        (cv_mail("Rosa Diaz", "Product Designer", inbox=inbox), ago(20)),                           # archived
        (cv_mail("Tariq Aziz", "Fwd: CV for Product Designer", sender="Agency <cv@agency.example.net>",
                 inbox=inbox), ago(20)),
        (cv_mail("Uma Rao", "Product Designer", sender="no-reply@jobs-board.example.net", inbox=inbox), ago(20)),
        (cv_mail("Victor Hugo", "Product Designer", sender="Rita <rita@example.com>", inbox=inbox), ago(20)),
        (cv_mail("Wendy Chen", "Product Designer", sender="Boss <boss@bravo-corp.example.com>", inbox=inbox), ago(20)),
        (cv_mail("Xavier Ruiz", "Product Designer", inbox=inbox), ago(50)),                          # before it was on
        (cv_mail("Yara Said", "Product Designer", inbox=inbox), ago(20)),                           # held
        (cv_mail("Zane Cole", "Product Designer", inbox=inbox), ago(20)),                           # good score
    ])
    two = email("Two CVs", "Agency <two@agency2.example.net>",
                [("amir.docx", DOCX["Amir Khan"]), ("bea.docx", DOCX["Bea Lund"])], to=inbox)
    deliver(google, inbox, [(two, ago(20))])
    for name in ("Quinn Baker", "Rosa Diaz", "Tariq Aziz", "Uma Rao", "Victor Hugo", "Wendy Chen", "Xavier Ruiz",
                 "Yara Said", "Amir Khan", "Bea Lund"):
        score(candidate(name), role, 20.0)
    score(candidate("Zane Cole"), role, 66.0)
    with session_scope() as db:
        sl = Shortlist(job_id=role, name="Designers")
        db.add(sl)
        db.flush()
        db.add(ShortlistCandidate(shortlist_id=sl.id, candidate_id=candidate("Quinn Baker")))
    assert admin.patch(f"/api/candidates/{candidate('Rosa Diaz')}", json={"status": "archived"}, headers=H).status_code == 200
    switch_on(rita, days=14, bands=["weak", "partial"], since_days=30)

    def mid(sender: str) -> int:
        return message_id(inbox, sender)

    yara = mid("yara@applicants.example.org")
    r = rita.post(f"/api/rejections/messages/{yara}/hold", headers=H)
    assert r.status_code == 200 and r.json()["state"] == "held" and r.json()["held_by"] == "Rita Recruiter"
    assert ctx["viewer"].post(f"/api/rejections/messages/{yara}/hold", headers=H).status_code == 403

    expected = {
        "quinn@applicants.example.org": ("not_planned", "Shortlisted for Product Designer"),
        "rosa@applicants.example.org": ("not_planned", "The candidate is archived"),
        "cv@agency.example.net": ("not_planned", "A forwarded e-mail: the sender is not the applicant"),
        "no-reply@jobs-board.example.net": ("not_planned", "Sent from a no-reply or system address"),
        "rita@example.com": ("not_planned", "Sent by a member of your team (a forwarded CV)"),
        "boss@bravo-corp.example.com": ("not_planned", "Sent from your own company's domain (likely a forwarded CV)"),
        "xavier@applicants.example.org": ("not_covered", "Received before rejection e-mails were switched on"),
        "yara@applicants.example.org": ("held", None),
        "zane@applicants.example.org": ("not_planned", "Good match for Product Designer: not one of the scores chosen for rejection e-mails"),
        "two@agency2.example.net": ("not_planned", "The e-mail holds CVs of more than one person"),
    }
    for sender, (st, reason) in expected.items():
        got = state(rita, mid(sender))
        assert (got["state"], got["reason"]) == (st, reason), (sender, got)

    assert run() is False and not [a for a, _ in google.sent if a == inbox]
    for sender, (st, reason) in expected.items():
        r = row(mid(sender))
        if st == "not_planned":
            assert r.status == "skipped" and r.reason == reason, sender
        elif st == "held":
            assert r.status == "held"
        else:
            assert r is None, sender  # never covered: nothing recorded
    # Decided once: a skipped e-mail cannot be held any more, and a held one waits for a person.
    r = rita.post(f"/api/rejections/messages/{mid('zane@applicants.example.org')}/hold", headers=H)
    assert r.status_code == 400 and "already decided" in r.json()["detail"]

    # "Send as planned" again: past its day, it goes out on the next pass.
    r = rita.post(f"/api/rejections/messages/{yara}/release", headers=H)
    assert r.status_code == 200 and r.json()["state"] == "planned"
    assert run() is True and len(sent_to(google, "yara@applicants.example.org")) == 1
    with session_scope() as db:
        actions = {a for a, in db.execute(select(AuditLog.action).where(AuditLog.entity_id == str(yara)))}
    assert {"rejection.held", "rejection.released"} <= actions


def test_role_choice_and_one_per_role(ctx):
    admin, rita, google = ctx["admin"], ctx["rita"], ctx["google"]
    inbox = "careers@charlie.example.com"
    add_inbox(admin, inbox)
    tester, writer = job("QA Tester"), job("Technical Writer")
    deliver(google, inbox, [(cv_mail("Cleo Park", "Hello", inbox=inbox), ago(20)),
                            (cv_mail("Cleo Park", "Hello again", inbox=inbox), ago(19))])  # same person twice
    cleo = candidate("Cleo Park")
    score(cleo, tester, 30.0)
    score(cleo, writer, 35.0)
    switch_on(rita, days=14, bands=["weak"], since_days=30)
    first = message_id(inbox, "cleo@applicants.example.org")
    with session_scope() as db:
        both = db.execute(select(MailMessage.id).where(MailMessage.mailbox == inbox).order_by(MailMessage.id)).scalars().all()
    a, b = both
    assert state(rita, a)["role"] == "Technical Writer" and state(rita, a)["role_source"] == "best"

    # A recruiter knows better: she applied for QA Tester.
    r = rita.put(f"/api/rejections/messages/{a}/role", json={"job_id": tester}, headers=H)
    assert r.status_code == 200 and (r.json()["role"], r.json()["role_source"], r.json()["chosen_by"]) == (
        "QA Tester", "recruiter", "Rita Recruiter")
    assert rita.put(f"/api/rejections/messages/{a}/role", json={"job_id": 999999}, headers=H).status_code == 400
    assert run() is True
    # Her second e-mail is about the role with the best score: one for each role, never two for the same one.
    assert sorted(str(m["Subject"]) for m in sent_to(google, "cleo@applicants.example.org")) == [
        "Your application for QA Tester at Acme", "Your application for Technical Writer at Acme"]
    assert row(a).role_title == "QA Tester" and row(b).status == "sent" and row(b).role_title == "Technical Writer"
    r = rita.put(f"/api/rejections/messages/{b}/role", json={"job_id": None}, headers=H)
    assert r.status_code == 400 and "already sent" in r.json()["detail"]
    assert first == b

    # The same person and role again later: not a second e-mail.
    deliver(google, inbox, [(cv_mail("Cleo Park", "QA Tester", inbox=inbox), ago(18))])
    third = message_id(inbox, "cleo@applicants.example.org")
    assert state(rita, third)["reason"] == "A rejection for QA Tester already went to this address on " + R.day_text(
        row(a).sent_at)
    assert run() is False and len(sent_to(google, "cleo@applicants.example.org")) == 2


def test_inbox_without_permission_and_daily_limit(ctx, monkeypatch):
    admin, rita, google = ctx["admin"], ctx["rita"], ctx["google"]
    inbox = "talent@delta.example.com"
    mid_inbox = add_inbox(admin, inbox, can_send=False)
    role = job("Support Agent")
    deliver(google, inbox, [(cv_mail("Dev Shah", "Support Agent", inbox=inbox), ago(20)),
                            (cv_mail("Eli Stone", "Support Agent", inbox=inbox), ago(20))])
    for name in ("Dev Shah", "Eli Stone"):
        score(candidate(name), role, 10.0)
    switch_on(rita, days=14, bands=["weak"], since_days=30)
    dev, eli = message_id(inbox, "dev@applicants.example.org"), message_id(inbox, "eli@applicants.example.org")
    s = state(rita, dev)
    assert s["state"] == "waiting" and "not allowed to send" in s["reason"]
    inboxes = {i["email"]: i for i in rita.get("/api/rejections/settings").json()["inboxes"]}
    assert inboxes[inbox]["can_send"] is False and "Reconnect" in inboxes[inbox]["problem"]
    assert run() is False and not sent_to(google, "dev@applicants.example.org")
    assert row(dev).status == "scheduled" and row(dev).next_attempt_at is not None  # looked at again later

    # Reconnected without ticking send again: still waiting, and still not looked at before their time.
    assert "send=no" in callback(admin, connect(admin, mid_inbox), f"readonly:{inbox}")
    assert row(dev).next_attempt_at is not None

    # Reconnected with permission to send: they are looked at on the next pass (no 15-minute wait) and go out,
    # within Gmail's daily limit.
    assert "gmail=reconnected" in callback(admin, connect(admin, mid_inbox), f"good:{inbox}")
    assert row(dev).next_attempt_at is None and row(eli).next_attempt_at is None
    monkeypatch.setattr(R, "DAILY_LIMIT", 1)
    assert run() is True
    assert len(sent_to(google, "dev@applicants.example.org")) + len(sent_to(google, "eli@applicants.example.org")) == 1
    waiting = state(rita, eli if sent_to(google, "dev@applicants.example.org") else dev)
    assert waiting["state"] == "waiting" and "in the last 24 hours" in waiting["reason"]
    monkeypatch.setattr(R, "DAILY_LIMIT", 300)
    # Switching the inbox off and on again also wakes the waiting one.
    for on in (False, True):
        assert admin.put(f"/api/pipeline/gmail/mailboxes/{mid_inbox}", json={"enabled": on}, headers=H).status_code == 200
    assert row(dev).next_attempt_at is None and row(eli).next_attempt_at is None
    assert run() is True
    assert len(sent_to(google, "dev@applicants.example.org")) == len(sent_to(google, "eli@applicants.example.org")) == 1


def test_errors_retries_and_never_twice(ctx):
    admin, rita, google = ctx["admin"], ctx["rita"], ctx["google"]
    inbox = "people@echo.example.com"
    add_inbox(admin, inbox)
    role = job("Office Manager")
    names = ["Fay Wong", "Gus Lima", "Hana Mori"]
    deliver(google, inbox, [(cv_mail(n, "Office Manager", inbox=inbox), ago(20)) for n in names])
    for n in names:
        score(candidate(n), role, 15.0)
    switch_on(rita, days=14, bands=["weak"], since_days=30)
    fay, gus, hana = (message_id(inbox, f"{n.split()[0].lower()}@applicants.example.org") for n in names)
    with session_scope() as db:  # one at a time, so each answer below meets the e-mail it is meant for
        for m in (gus, hana):
            db.add(MailRejection(message_id=m, status="held"))

    # Gmail busy: tried again later.
    google.send_errors = [(503, "backendError")]
    assert run() is False
    r = row(fay)
    assert (r.status, r.attempts) == ("scheduled", 1) and r.next_attempt_at > datetime.now(timezone.utc)
    assert "temporarily" in r.last_error or "for now" in r.last_error
    assert state(rita, fay)["state"] == "planned"

    # The answer of the next try is lost on the way, but the e-mail went out: the Sent folder says so.
    google.lost_replies = 1
    with session_scope() as db:
        db.execute(update(MailRejection).where(MailRejection.message_id == fay).values(next_attempt_at=None))
    assert run() is False and len(sent_to(google, "fay@applicants.example.org")) == 1
    with session_scope() as db:
        db.execute(update(MailRejection).where(MailRejection.message_id == fay).values(next_attempt_at=None))
    assert run() is True  # found in Sent: recorded as sent, not sent again
    assert len(sent_to(google, "fay@applicants.example.org")) == 1 and row(fay).status == "sent"

    # Refused for good (a bad address, say): failed, and the team hears about it. "Try again" then works.
    with session_scope() as db:
        db.execute(update(MailRejection).where(MailRejection.message_id == gus).values(status="scheduled"))
    google.send_errors = [(400, "invalidArgument")]
    assert run() is False
    r = row(gus)
    assert r.status == "failed" and "refused" in r.reason
    with session_scope() as db:
        uid = db.execute(select(User.id).where(User.email == "rita@example.com")).scalar_one()
        note = db.execute(select(Notification).where(Notification.user_id == uid, Notification.kind == "rejection_failed")
                          .order_by(Notification.id.desc())).scalars().first()
        assert note is not None and "".join(p["text"] for p in note.parts).startswith("1 rejection e-mail could not")
    assert rita.get("/api/rejections/history?status=failed").json()["total"] >= 1
    assert rita.post(f"/api/rejections/messages/{fay}/retry", headers=H).status_code == 400  # only failed ones
    r = rita.post(f"/api/rejections/messages/{gus}/retry", headers=H)
    assert r.status_code == 200 and r.json()["state"] == "planned"
    assert run() is True and len(sent_to(google, "gus@applicants.example.org")) == 1 and row(gus).status == "sent"

    # A server that stopped while sending: on the next pass it checks Sent first, then sends once.
    with session_scope() as db:
        db.execute(update(MailRejection).where(MailRejection.message_id == hana).values(
            status="sending", message_id_header="<stopped@echo.example.com>", updated_at=ago(1)))
    assert run() is True
    hana_mails = sent_to(google, "hana@applicants.example.org")
    assert len(hana_mails) == 1 and hana_mails[0]["Message-ID"] == "<stopped@echo.example.com>"
    assert row(hana).status == "sent" and row(hana).attempts == 2

    # Permission to send taken away: the inbox is marked, the developers are told, the e-mail waits.
    deliver(google, inbox, [(cv_mail("Amir Khan", "Office Manager", sender="Amir <amir.k@applicants.example.org>",
                                     inbox=inbox), ago(20))])
    amir = message_id(inbox, "amir.k@applicants.example.org")
    score(candidate("Amir Khan"), role, 15.0)
    google.no_send.add(inbox)
    assert state(rita, amir)["state"] == "planned"
    assert run() is False
    assert row(amir).status == "scheduled" and mailbox(admin, inbox)["can_send"] is False
    with session_scope() as db:
        admin_id = db.execute(select(User.id).where(User.email == "admin@example.com")).scalar_one()
        texts = ["".join(p["text"] for p in n.parts) for n in db.execute(
            select(Notification).where(Notification.user_id == admin_id, Notification.kind == "inbox_attention")).scalars()]
    assert any("cannot send rejection e-mails" in t for t in texts)
    google.no_send.discard(inbox)


def test_test_email_and_late_ones(ctx, monkeypatch):
    admin, rita, google = ctx["admin"], ctx["rita"], ctx["google"]
    inbox = "hr@foxtrot.example.com"
    mid = add_inbox(admin, inbox)
    readonly = add_inbox(admin, "hr2@foxtrot.example.com", can_send=False)
    body = {"mailbox_id": mid, "subject": "About {role}", "body": "Hi {first_name}, {applied_date}", "company": "Acme"}
    r = rita.post("/api/rejections/test", json=body, headers=H)
    assert r.status_code == 200 and r.json()["to"] == "rita@example.com"
    m = sent_to(google, "rita@example.com")[-1]
    assert str(m["Subject"]).startswith("[Test] About ") and m.get_content().startswith("Hi Alex, ")
    assert rita.post("/api/rejections/test", json=body | {"mailbox_id": readonly}, headers=H).status_code == 400
    assert rita.post("/api/rejections/test", json=body | {"subject": "{oops}"}, headers=H).status_code == 400
    assert ctx["viewer"].post("/api/rejections/test", json=body, headers=H).status_code == 403
    rate_limit.POLICIES["rejection_test"] = Policy("rejection_test", 1, 3600, "test e-mails")
    try:
        assert rita.post("/api/rejections/test", json=body, headers=H).status_code == 429
    finally:
        rate_limit.POLICIES["rejection_test"] = Policy("rejection_test", 10, 3600, "test e-mails")

    # A CV that is still being scored long after its day: given up, never sent weeks late.
    role = job("Night Porter")
    deliver(google, inbox, [(cv_mail("Bea Lund", "Night Porter", sender="Bea <bea.l@applicants.example.org>",
                                     inbox=inbox), ago(40))])
    switch_on(rita, days=14, bands=["weak"], since_days=45)
    bea = message_id(inbox, "bea.l@applicants.example.org")
    assert state(rita, bea)["state"] == "waiting"  # no score for any open role yet
    assert run() is False
    r = row(bea)
    assert r.status == "skipped" and r.reason.startswith("Not sent: the CV is being scored")
    assert role


def test_names_and_template_rendering():
    assert R.names("JANE DOE", None) == ("Jane Doe", "Jane")
    assert R.names(None, "jo@x.com") == ("Candidate", "Candidate")
    assert R.names(None, "Lee O'Neil") == ("Lee O'Neil", "Lee")
    assert R.roles_in_subject("RE: application - Senior Java Developer", {1: "Java Developer", 2: "Developer",
                                                                            3: "Senior Java Developer (Remote)"}) == [3]
    assert R.roles_in_subject("C++ engineer role", {1: "C++ Engineer", 2: "C Engineer"}) == [1]
    assert R.roles_in_subject(None, {1: "QA"}) == []
    raw, mid = R.build_email("hr@a.example.com", "x@b.example.org", "Zoë Ünal", "Hi\r\nBcc: evil@x.org", "Body", "Acme")
    m = message_from_bytes(raw, policy=policy.default)
    assert m["Bcc"] is None and str(m["Subject"]) == "Hi Bcc: evil@x.org" and m["To"].addresses[0].display_name == "Zoë Ünal"
    with pytest.raises(ValueError):
        R.build_email("hr@a.example.com", "not an address", None, "s", "b", "")
