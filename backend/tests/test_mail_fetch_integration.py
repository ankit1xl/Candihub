"""Fetch older CVs, end to end against PostgreSQL + pgvector with the fake Google of the pipeline tests.

Covers: only e-mails from before the inbox's start date, only e-mails never checked before (failed ones are tried
again), exactly the number asked for, every fetch reaching further back, "no older e-mails left", walking back
past many checked e-mails, cancelling, Gmail outages and lost access, inboxes switched off or removed, the shared
lock with the regular check, roles, rate limit, notifications and the audit log.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.ai.provider import set_provider_override  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from app import tenancy  # noqa: E402
from tests.dbkit import company_id, engine, member  # noqa: E402
from app.mail import fetch, gmail, poller  # noqa: E402
from app.models import AuditLog, MailConnection, MailFetch, MailMessage, Notification, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import notifications, rate_limit  # noqa: E402
from app.services.rate_limit import Policy  # noqa: E402
from tests.fakes import SyntheticProvider, cv_text  # noqa: E402
from tests.test_integration import drain_queue, make_docx  # noqa: E402
from tests.test_pipeline_integration import (  # noqa: E402
    CLIENT_ID,
    CLIENT_SECRET,
    DANA,
    FIXTURES,
    INVOICE_PDF,
    LEE,
    PAT_DOCX,
    SAM,
    FakeGoogle,
    callback,
    connect,
    email,
    mailbox,
)

H = {"X-Requested-With": "XMLHttpRequest"}
PW = "correct-horse-42"
DANA_DOCX = make_docx(cv_text("mail-dana", DANA))
SAM_DOCX = make_docx(cv_text("mail-sam", SAM))
LEE_DOCX = make_docx(cv_text("mail-lee", LEE))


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
    set_provider_override(SyntheticProvider(FIXTURES))
    google = FakeGoogle()
    gmail.set_transport(httpx.MockTransport(google.handle))
    # Many fetches are started below; the limit itself is tested on its own.
    original = rate_limit.POLICIES["mailbox_fetch"]
    rate_limit.POLICIES["mailbox_fetch"] = Policy("mailbox_fetch", 1000, 3600, "requests to fetch older CVs")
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
    rate_limit.POLICIES["mailbox_fetch"] = original
    gmail.set_transport(None)
    set_provider_override(None)
    fetch._paused.clear()


def add_inbox(c: TestClient, account: str) -> int:
    """Connect a Gmail account; like every new inbox, it imports e-mails from now on."""
    assert "gmail=connected" in callback(c, connect(c), f"good:{account}")
    return mailbox(c, account)["id"]


def start(c: TestClient, mailbox_id: int, count: int):
    return c.post(f"/api/pipeline/gmail/mailboxes/{mailbox_id}/fetch-older", json={"count": count}, headers=H)


def info(c: TestClient, mailbox_id: int) -> dict:
    r = c.get(f"/api/pipeline/gmail/mailboxes/{mailbox_id}/fetch-older")
    assert r.status_code == 200, r.text
    return r.json()


def run_all(turns: int = 300) -> None:
    for _ in range(turns):
        if not fetch.run_due():
            return
    raise AssertionError("fetches did not finish")


def row(fetch_id: int) -> MailFetch:
    with session_scope() as db:
        f = db.get(MailFetch, fetch_id)
        db.expunge(f)
        return f


def checked_ids(account: str) -> dict[str, tuple[str, int]]:
    with session_scope() as db:
        return {g: (s, a) for g, s, a in db.execute(select(MailMessage.gmail_id, MailMessage.status, MailMessage.attempts)
                                                     .where(MailMessage.mailbox == account))}


def notes(user_email: str, kind: str = "inbox_fetch") -> list[str]:
    with session_scope() as db:
        uid = db.execute(select(User.id).where(User.email == user_email)).scalar_one()
        rows = db.execute(select(Notification.parts).where(Notification.user_id == uid, Notification.kind == kind)
                          .order_by(Notification.id)).scalars()
        return ["".join(p["text"] for p in parts) for parts in rows]


def note_parts(user_email: str, kind: str = "inbox_fetch") -> list[list[dict]]:
    with session_scope() as db:
        uid = db.execute(select(User.id).where(User.email == user_email)).scalar_one()
        return list(db.execute(select(Notification.parts).where(Notification.user_id == uid, Notification.kind == kind)
                               .order_by(Notification.id)).scalars())


def near(at: datetime | None, want: datetime) -> bool:
    return at is not None and abs((at - want).total_seconds()) < 60


def span(f: MailFetch) -> str:
    """The dates of a fetch as its notification spells them without the browser: "27 Nov 2026 to 2 Dec 2026"."""
    return notifications.date_part(f.oldest_at, f.newest_at)["text"]


def mark(account: str, mailbox_id: int, gid: str, status: str, received: datetime | None, attempts: int = 1) -> None:
    with session_scope() as db:
        db.add(MailMessage(gmail_id=gid, mailbox=account, connection_id=mailbox_id, status=status, attempts=attempts,
                           received_at=received))


# ---------------------------------------------------------------- tests
def test_fetch_reads_only_older_emails_never_checked(ctx):
    admin, rita, viewer, google = ctx["admin"], ctx["rita"], ctx["viewer"], ctx["google"]
    a = "hr@alpha.example.com"
    mid = add_inbox(admin, a)

    # A new e-mail: the regular check imports it. Older e-mails (before the inbox started importing) are left alone.
    google.add(email("Application", "Lee Wong <lee@example.com>", [("Lee_CV.docx", LEE_DOCX)], to=a), to=a)
    o1 = google.add(email("CV", "Pat <pat@example.com>", [("Pat_Rivera_Resume.docx", PAT_DOCX)], to=a), ago(5), to=a)
    o2 = google.add(email("Invoice", "billing@vendor.example.com", [("INV-1.pdf", INVOICE_PDF)], to=a), ago(10), to=a)
    o3 = google.add(email("Application", "Dana <dana@example.com>", [("Dana_CV.docx", DANA_DOCX)], to=a), ago(20), to=a)
    o4 = google.add(email("Fwd: CV", "Agency <cv@agency.example.com>", [("Pat_Rivera_Resume.docx", PAT_DOCX)], to=a), ago(30), to=a)
    o5 = google.add(email("Application", "Sam <sam@example.com>", [("Sam_CV.docx", SAM_DOCX)], to=a), ago(40), to=a)
    o6 = google.add(email("Invoice", "billing@vendor.example.com", [("INV-2.pdf", INVOICE_PDF)], to=a), ago(50), to=a)
    with session_scope() as db:
        db.get(MailConnection, mid).check_requested = True
    res = poller.poll_once()
    assert res is not None and res.imported == 1
    assert set(checked_ids(a)) == {"msg001"}

    i = info(admin, mid)
    with session_scope() as db:
        since = db.get(MailConnection, mid).import_since
    assert datetime.fromisoformat(i["received_before"]) == since
    assert i["already_checked"] == 0 and i["unavailable"] is None and i["active"] is None and i["last"] is None
    assert i["max_request"] == 2000
    assert viewer.get(f"/api/pipeline/gmail/mailboxes/{mid}/fetch-older").status_code == 200  # reading is open

    # Who may start one, and what may be asked.
    assert start(viewer, mid, 5).status_code == 403
    assert start(rita, mid, 0).status_code == 422 and start(rita, mid, 2001).status_code == 422
    assert rita.post(f"/api/pipeline/gmail/mailboxes/{mid}/fetch-older", json={}, headers=H).status_code == 422
    assert start(rita, 999999, 5).status_code == 404

    # The 2 most recent older e-mails.
    r = start(rita, mid, 2)
    assert r.status_code == 200, r.text
    f1 = r.json()
    assert f1["status"] == "queued" and f1["requested"] == 2 and f1["requested_by"] == "Rita Recruiter"
    assert f1["mailbox_id"] == mid and f1["mailbox"] == a and f1["checked"] == 0
    assert start(admin, mid, 5).status_code == 409  # one at a time per inbox
    assert info(admin, mid)["active"]["id"] == f1["id"]
    assert [x["id"] for x in admin.get("/api/pipeline/summary").json()["fetches"]] == [f1["id"]]
    raw = google.raw_fetches
    run_all()
    done = row(f1["id"])
    assert (done.status, done.checked, done.imported, done.no_cv, done.duplicates, done.exhausted) == ("completed", 2, 1, 1, 0, False)
    assert done.started_at and done.finished_at and done.error is None
    assert google.raw_fetches == raw + 2
    assert set(checked_ids(a)) == {"msg001", o1, o2}
    # The dates it covered: the newest and oldest of the e-mails it checked.
    assert near(done.newest_at, ago(5)) and near(done.oldest_at, ago(10))
    assert notes("rita@example.com") == [f"Fetched older e-mails from {a}: 1 new CV in 2 e-mails received {span(done)}"]
    dated = [p for p in note_parts("rita@example.com")[0] if "date" in p]
    assert len(dated) == 1 and datetime.fromisoformat(dated[0]["date"]) == done.oldest_at
    assert datetime.fromisoformat(dated[0]["until"]) == done.newest_at
    last = info(admin, mid)["last"]
    assert datetime.fromisoformat(last["oldest"]) == done.oldest_at and datetime.fromisoformat(last["newest"]) == done.newest_at
    assert notes("admin@example.com") == []  # only the person who asked

    # The next fetch carries on further back: never the same e-mail twice, and it says when nothing is left.
    i = info(admin, mid)
    assert i["already_checked"] == 2 and i["active"] is None and i["last"]["id"] == f1["id"]
    f2 = start(admin, mid, 10).json()
    run_all()
    done = row(f2["id"])
    assert (done.status, done.checked, done.imported, done.duplicates, done.no_cv, done.exhausted) == ("completed", 4, 2, 1, 1, True)
    assert set(checked_ids(a)) == {"msg001", o1, o2, o3, o4, o5, o6}
    assert google.raw_fetches == raw + 6
    assert near(done.newest_at, ago(20)) and near(done.oldest_at, ago(50))  # only what this fetch checked
    assert notes("admin@example.com") == [
        f"Fetched older e-mails from {a}: 2 new CVs in 4 e-mails received {span(done)}, 1 already on file. "
        "No older e-mails left"]
    assert done.cursor_at is not None and abs((done.cursor_at - ago(50)).total_seconds()) < 60

    f3 = start(admin, mid, 5).json()
    run_all()
    done = row(f3["id"])
    assert (done.status, done.checked, done.exhausted) == ("completed", 0, True)
    assert done.oldest_at is None and done.newest_at is None
    assert not any("date" in p for p in note_parts("admin@example.com")[-1])
    assert google.raw_fetches == raw + 6

    # The regular check does not read them again, and they are in the Pipeline like any e-mailed CV.
    with session_scope() as db:
        db.get(MailConnection, mid).check_requested = True
    poller.poll_once()
    assert google.raw_fetches == raw + 6
    items = admin.get(f"/api/pipeline/cvs?mailbox={mid}").json()["items"]
    assert sorted(x["filename"] for x in items) == ["Dana_CV.docx", "Lee_CV.docx", "Pat_Rivera_Resume.docx",
                                                    "Pat_Rivera_Resume.docx", "Sam_CV.docx"]
    assert [x["filename"] for x in items][0] == "Lee_CV.docx"  # sorted by the date each e-mail arrived
    drain_queue()
    statuses = {x["filename"]: x["status"] for x in admin.get(f"/api/pipeline/cvs?mailbox={mid}").json()["items"]}
    assert statuses["Dana_CV.docx"] == "completed" and statuses["Sam_CV.docx"] == "completed"
    assert mailbox(admin, a)["cvs_imported"] == 5

    with session_scope() as db:
        actions = list(db.execute(select(AuditLog.action, AuditLog.entity_id).where(AuditLog.action.like("gmail.fetch%"))
                                  .order_by(AuditLog.id)))
    assert actions == [("gmail.fetch_started", str(f1["id"])), ("gmail.fetch_started", str(f2["id"])),
                       ("gmail.fetch_started", str(f3["id"]))]


def test_fetch_skips_checked_emails_and_retries_failed_ones(ctx):
    admin, google = ctx["admin"], ctx["google"]
    b = "hr@bravo.example.com"
    mid = add_inbox(admin, b)
    gids = [google.add(email(f"Invoice {n}", "billing@vendor.example.com", [(f"INV-{n}.pdf", INVOICE_PDF)], to=b),
                       ago(n), to=b) for n in (1, 2, 3, 4)]
    mark(b, mid, gids[0], "processed", ago(1))
    mark(b, mid, gids[1], "failed", ago(2), attempts=1)          # tried again
    mark(b, mid, gids[3], "failed", ago(4), attempts=poller.MAX_MESSAGE_ATTEMPTS)  # given up on: skipped
    assert info(admin, mid)["already_checked"] == 3

    f = start(admin, mid, 2).json()
    run_all()
    done = row(f["id"])
    assert (done.status, done.checked, done.no_cv, done.exhausted) == ("completed", 2, 2, False)
    seen = checked_ids(b)
    assert seen[gids[1]] == ("ignored", 2) and seen[gids[2]] == ("ignored", 1)
    assert seen[gids[0]] == ("processed", 1) and seen[gids[3]] == ("failed", poller.MAX_MESSAGE_ATTEMPTS)

    f = start(admin, mid, 2).json()
    run_all()
    done = row(f["id"])
    assert (done.checked, done.exhausted) == (0, True)


def test_fetch_walks_back_past_many_checked_emails(ctx, monkeypatch):
    admin, google = ctx["admin"], ctx["google"]
    monkeypatch.setattr(fetch, "PAGE", 2)
    monkeypatch.setattr(fetch, "SCAN_PAGES", 1)  # one short list request per turn
    cc = "hr@charlie.example.com"
    mid = add_inbox(admin, cc)
    gids = [google.add(email(f"Invoice {n}", "billing@vendor.example.com", [(f"INV-{n}.pdf", INVOICE_PDF)], to=cc),
                       ago(n), to=cc) for n in range(1, 8)]
    for n, gid in enumerate(gids[:5], start=1):
        mark(cc, mid, gid, "ignored", ago(n))

    f = start(admin, mid, 2).json()
    lists = google.list_calls
    turns = 0
    while fetch.run_due():
        turns += 1
        assert turns < 10
    done = row(f["id"])
    assert (done.status, done.checked, done.exhausted) == ("completed", 2, False)
    assert set(checked_ids(cc)) == set(gids)
    # One list request per turn, each below the oldest e-mail reached so far, never from the top again.
    assert turns == 6 and google.list_calls - lists == 6

    f = start(admin, mid, 3).json()
    run_all()
    assert (row(f["id"]).checked, row(f["id"]).exhausted) == (0, True)


def test_cancel_keeps_what_was_done(ctx, monkeypatch):
    admin, rita, viewer, google = ctx["admin"], ctx["rita"], ctx["viewer"], ctx["google"]
    monkeypatch.setattr(fetch, "BATCH", 1)
    d = "hr@delta.example.com"
    mid = add_inbox(admin, d)
    for n in (1, 2, 3):
        google.add(email(f"Invoice {n}", "billing@vendor.example.com", [(f"INV-{n}.pdf", INVOICE_PDF)], to=d), ago(n), to=d)
    f = start(admin, mid, 3).json()
    assert fetch.run_due() is True
    assert row(f["id"]).checked == 1 and row(f["id"]).status == "running"
    before = len(notes("admin@example.com"))

    assert viewer.post(f"/api/pipeline/gmail/fetches/{f['id']}/cancel", headers=H).status_code == 403
    r = rita.post(f"/api/pipeline/gmail/fetches/{f['id']}/cancel", headers=H)
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["checked"] == 1
    assert rita.post(f"/api/pipeline/gmail/fetches/{f['id']}/cancel", headers=H).status_code == 400
    assert rita.post("/api/pipeline/gmail/fetches/999999/cancel", headers=H).status_code == 404
    assert fetch.run_due() is False and row(f["id"]).checked == 1
    assert len(notes("admin@example.com")) == before  # no note for a cancel: the person cancelling knows

    f = start(admin, mid, 5).json()
    run_all()
    assert (row(f["id"]).checked, row(f["id"]).exhausted) == (2, True)
    assert len(checked_ids(d)) == 3
    with session_scope() as db:
        assert db.execute(select(AuditLog.id).where(AuditLog.action == "gmail.fetch_cancelled")).first() is not None


def test_cancelled_during_a_batch(ctx, monkeypatch):
    admin, google = ctx["admin"], ctx["google"]
    e = "hr@echo.example.com"
    mid = add_inbox(admin, e)
    for n in (1, 2, 3):
        google.add(email(f"Invoice {n}", "billing@vendor.example.com", [(f"INV-{n}.pdf", INVOICE_PDF)], to=e), ago(n), to=e)
    f = start(admin, mid, 3).json()
    real = poller.process_message

    def cancel_after_first(*a, **kw):
        out = real(*a, **kw)
        with session_scope() as db:
            fetch.cancel(db, db.get(MailFetch, f["id"]))
        return out

    monkeypatch.setattr(fetch, "process_message", cancel_after_first)
    fetch.run_due()
    done = row(f["id"])
    assert (done.status, done.checked) == ("cancelled", 1)  # stopped after the e-mail in hand, which still counts


def test_counts_follow_every_email(ctx, monkeypatch):
    """The Pipeline's strip shows the counts while a batch runs, not only when it ends."""
    admin, google = ctx["admin"], ctx["google"]
    k = "hr@kilo.example.com"
    mid = add_inbox(admin, k)
    google.add(email("CV", "Dana <dana@example.com>", [("Dana_CV.docx", DANA_DOCX)], to=k), ago(1), to=k)
    for n in (2, 3):
        google.add(email(f"Invoice {n}", "billing@vendor.example.com", [(f"INV-{n}.pdf", INVOICE_PDF)], to=k), ago(n), to=k)
    f = start(admin, mid, 3).json()
    seen: list[tuple[int, int, str]] = []
    dates: list[tuple[datetime | None, datetime | None]] = []
    real = poller.process_message

    def watch(*a, **kw):
        r = row(f["id"])
        seen.append((r.checked, r.no_cv, r.status))
        dates.append((r.oldest_at, r.newest_at))
        return real(*a, **kw)

    monkeypatch.setattr(fetch, "process_message", watch)
    assert fetch.run_due() is True
    assert seen == [(0, 0, "running"), (1, 0, "running"), (2, 1, "running")]
    done = row(f["id"])
    assert (done.status, done.checked, done.no_cv, done.duplicates, done.exhausted) == ("completed", 3, 2, 1, False)
    assert abs((done.cursor_at - ago(3)).total_seconds()) < 60
    # The dates grow with the counts: newest first, so the oldest end moves back with every e-mail.
    assert dates[0] == (None, None)
    assert near(dates[1][0], ago(1)) and near(dates[1][1], ago(1))
    assert near(dates[2][0], ago(2)) and near(dates[2][1], ago(1))
    assert near(done.oldest_at, ago(3)) and near(done.newest_at, ago(1))


def test_a_stopped_fetch_says_how_far_it_got(ctx):
    admin, google = ctx["admin"], ctx["google"]
    j = "hr@lima.example.com"
    mid = add_inbox(admin, j)
    google.add(email("Invoice 1", "billing@vendor.example.com", [("INV-1.pdf", INVOICE_PDF)], to=j), ago(1), to=j)
    f = start(admin, mid, 5).json()
    with session_scope() as db:
        r = db.get(MailFetch, f["id"])
        r.checked, r.oldest_at, r.newest_at = 3, ago(9), ago(2)
    with tenancy.use(tenancy.company(company_id())):  # as the worker runs it: inside the fetch's company
        fetch._give_up(f["id"], "Something broke")
    done = row(f["id"])
    assert done.status == "failed"
    assert notes("admin@example.com")[-1] == (
        f"Fetching older e-mails from {j} stopped after 3 e-mails received {span(done)}: Something broke")


def test_gmail_outage_and_lost_access(ctx, monkeypatch):
    admin, google = ctx["admin"], ctx["google"]
    g = "hr@golf.example.com"
    mid = add_inbox(admin, g)
    first = google.add(email("Invoice 1", "billing@vendor.example.com", [("INV-1.pdf", INVOICE_PDF)], to=g), ago(1), to=g)
    google.add(email("Invoice 2", "billing@vendor.example.com", [("INV-2.pdf", INVOICE_PDF)], to=g), ago(2), to=g)

    # Gmail unavailable for a while: the fetch waits and tries again; nothing is recorded for the e-mail it missed.
    google.fail_raw.add(first)
    f = start(admin, mid, 2).json()
    assert fetch.run_due() is True
    waiting = row(f["id"])
    assert waiting.status == "running" and waiting.checked == 0 and "temporarily unavailable" in waiting.error
    assert fetch.run_due() is False  # paused for a minute
    google.fail_raw.clear()
    fetch._paused.clear()
    run_all()
    done = row(f["id"])
    assert (done.status, done.checked, done.error) == ("completed", 2, None)

    # Unavailable for too long: it stops and says why.
    monkeypatch.setattr(fetch, "RETRY_PAUSE", 0.0)
    monkeypatch.setattr(fetch, "MAX_TRANSIENT_FAILURES", 2)
    google.add(email("Invoice 3", "billing@vendor.example.com", [("INV-3.pdf", INVOICE_PDF)], to=g), ago(3), to=g)
    google.fail_list.add(g)
    f = start(admin, mid, 1).json()
    run_all()
    google.fail_list.discard(g)
    assert row(f["id"]).status == "failed" and "Gmail stayed unavailable" in row(f["id"]).error
    assert "stopped: Gmail stayed unavailable" in notes("admin@example.com")[-1]

    # Access revoked: the fetch stops and the inbox asks to be signed in again.
    f = start(admin, mid, 1).json()
    google.revoked.add(g)
    google.access_tokens = {t: acc for t, acc in google.access_tokens.items() if acc != g}
    with session_scope() as db:
        db.get(MailConnection, mid).access_token_expires = ago(1)
    run_all()
    assert row(f["id"]).status == "failed" and "Reconnect" in row(f["id"]).error
    assert mailbox(admin, g)["status"] == "reauth_required"
    r = start(admin, mid, 1)
    assert r.status_code == 400 and "not connected" in r.json()["detail"]
    assert info(admin, mid)["unavailable"].startswith("The inbox is not connected")


def test_inbox_switched_off_or_removed(ctx):
    admin, google = ctx["admin"], ctx["google"]
    h = "hr@hotel.example.com"
    mid = add_inbox(admin, h)
    google.add(email("Invoice 1", "billing@vendor.example.com", [("INV-1.pdf", INVOICE_PDF)], to=h), ago(1), to=h)
    url = f"/api/pipeline/gmail/mailboxes/{mid}"
    assert admin.put(url, json={"enabled": False}, headers=H).status_code == 200
    r = start(admin, mid, 5)
    assert r.status_code == 400 and "switched off" in r.json()["detail"]
    assert admin.put(url, json={"enabled": True}, headers=H).status_code == 200

    f = start(admin, mid, 5).json()
    assert admin.put(url, json={"enabled": False}, headers=H).status_code == 200
    run_all()
    assert row(f["id"]).status == "failed" and "switched off" in row(f["id"]).error
    assert admin.put(url, json={"enabled": True}, headers=H).status_code == 200

    f = start(admin, mid, 5).json()
    assert admin.delete(url, headers=H).status_code == 200
    with session_scope() as db:
        assert db.get(MailFetch, f["id"]) is None  # removed with its inbox
    assert fetch.run_due() is False


def test_fetch_waits_while_the_regular_check_reads_the_inbox(ctx):
    admin, google = ctx["admin"], ctx["google"]
    i = "hr@india.example.com"
    mid = add_inbox(admin, i)
    google.add(email("Invoice 1", "billing@vendor.example.com", [("INV-1.pdf", INVOICE_PDF)], to=i), ago(1), to=i)
    f = start(admin, mid, 1).json()
    with poller.mailbox_lock(mid) as got:  # held on another connection, as by the regular check in another process
        assert got
        assert fetch.run_step(f["id"]) is False and row(f["id"]).status == "queued"
    run_all()
    assert row(f["id"]).status == "completed" and row(f["id"]).checked == 1
    with engine.connect() as conn:  # every lock was released
        assert conn.execute(text("SELECT COUNT(*) FROM pg_locks WHERE locktype = 'advisory'")).scalar() == 0


def test_starting_fetches_is_rate_limited(ctx, monkeypatch):
    admin, google = ctx["admin"], ctx["google"]
    j = "hr@juliet.example.com"
    mid = add_inbox(admin, j)
    monkeypatch.setitem(rate_limit.POLICIES, "mailbox_fetch", Policy("mailbox_fetch", 1, 3600, "requests to fetch older CVs"))
    with session_scope() as db:
        db.add(member(email="quota@example.com", full_name="Quota Recruiter", role="recruiter", password_hash=hash_password(PW)))
    q = login(ctx["app"], "quota@example.com")
    assert start(q, mid, 1).status_code == 200
    run_all()
    r = start(q, mid, 1)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    assert "Too many requests to fetch older CVs" in r.json()["detail"]


def test_summary_lists_recent_fetches_only(ctx):
    admin = ctx["admin"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE mail_fetches SET finished_at = now() - interval '2 hours' WHERE mailbox <> 'hr@juliet.example.com'"))
    fetches = admin.get("/api/pipeline/summary").json()["fetches"]
    assert fetches and all(x["mailbox"] == "hr@juliet.example.com" for x in fetches)
    assert {"id", "mailbox_id", "requested", "checked", "imported", "duplicates", "no_cv", "failed", "exhausted",
            "status", "error", "requested_by", "received_before", "reached"} <= set(fetches[0])
