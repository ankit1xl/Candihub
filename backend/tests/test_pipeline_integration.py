"""End-to-end e-mail pipeline against PostgreSQL + pgvector.

Google (OAuth + Gmail API) is replaced by an in-process fake (httpx.MockTransport) and the AI by
the synthetic provider. Covers: Gmail settings → OAuth connect → polling → CV detection →
ingestion → processing → AI not-a-CV safety net → automatic scoring against every job (no
"Match" click) → exactly-once processing → token refresh / revocation → deletion.
"""

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.message import EmailMessage
from urllib.parse import parse_qs, urlparse

import pytest

pytestmark = pytest.mark.integration
if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL not set", allow_module_level=True)

import httpx  # noqa: E402
import pymupdf  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.ai.provider import set_provider_override  # noqa: E402
from tests.dbkit import company_session as session_scope  # noqa: E402
from tests.dbkit import company_id, engine, member  # noqa: E402
from app.mail import gmail, poller  # noqa: E402
from app.models import MailConnection, MailOAuthClient, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from tests.fakes import SyntheticProvider, cv_fixture, cv_text  # noqa: E402
from tests.test_integration import JD, drain_queue, make_docx  # noqa: E402

H = {"X-Requested-With": "XMLHttpRequest"}
CLIENT_ID = "1234567890-testclient.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-test-secret-value"
# A second Google app: a mailbox of another Workspace organisation signs in with its own Client ID.
OWN_ID = "5555555555-ownclient.apps.googleusercontent.com"
OWN_SECRET = "GOCSPX-own-app-secret"
CLIENTS = {CLIENT_ID: CLIENT_SECRET, OWN_ID: OWN_SECRET}
HR = "hr@company.example.com"
CAREERS = "careers@company.example.com"
INFRA = "hr@infra.example.com"

PAT = cv_fixture(
    "Pat Rivera", "pat@example.com", "+1 555 0101 100", "Python Developer",
    "Backend developer building APIs with Python, FastAPI and PostgreSQL.",
    [("Acme Corp", "Backend Developer", "2021-02", "2025-10",
      ["Developed REST APIs using FastAPI and Python", "Optimized PostgreSQL database performance",
       "Built scalable backend applications"], ["Python", "FastAPI", "PostgreSQL"])],
    [("Python", "experience", None), ("FastAPI", "experience", None), ("PostgreSQL", "experience", None),
     ("Docker", "skills_list", None)],
    education=["Bachelor of Computer Science"],
)
DANA = cv_fixture(
    "Dana Lee", "dana@example.com", "+1 555 0101 200", "Data Analyst",
    "Analyst building dashboards and SQL reports.",
    [("Retail Co", "Data Analyst", "2020-01", "2025-06", ["Built dashboards in Power BI", "Wrote SQL reports"],
      ["Power BI", "SQL"])],
    [("Power BI", "experience", None), ("SQL", "experience", None)],
)
SAM = cv_fixture(
    "Sam Okafor", "sam@example.com", "+1 555 0101 300", "Junior Python Developer",
    "Junior developer working with Flask and Python.",
    [("Startup Ltd", "Junior Developer", "2024-01", "present", ["Built web applications using Flask and Python",
                                                                "Wrote REST APIs"], ["Python", "Flask"])],
    [("Python", "experience", None), ("Flask", "experience", None)],
)
# Passes the rule-based detector (CV-like layout) but the AI says it is not a CV.
NOT_CV = {**cv_fixture("Training Team", "training@example.com", "+1 555 0101 900", "Course outline",
                       "Course outline for the internal Python training programme.",
                       [("Company Academy", "Course", "2024-01", "2024-03", ["Week 1: Python basics"], ["Python"])],
                       [("Python", "experience", None)]),
          "document_is_cv": False}
LEE = cv_fixture(
    "Lee Wong", "lee@example.com", "+1 555 0101 400", "Backend Engineer",
    "Engineer building Python services.",
    [("Cloud Ltd", "Backend Engineer", "2022-04", "present", ["Built REST APIs with FastAPI and Python"], ["Python", "FastAPI"])],
    [("Python", "experience", None), ("FastAPI", "experience", None)],
)
FIXTURES = {"mail-pat": PAT, "mail-dana": DANA, "mail-sam": SAM, "mail-notcv": NOT_CV, "mail-lee": LEE, "jd-python": JD}


def make_pdf(body: str) -> bytes:
    doc = pymupdf.open()
    lines = body.split("\n")
    for start in range(0, len(lines), 55):
        page = doc.new_page()
        y = 50
        for line in lines[start:start + 55]:
            page.insert_text((40, y), line[:110], fontsize=9)
            y += 13
    return doc.tobytes()


COURSE_PDF = make_pdf(cv_text("mail-notcv", NOT_CV))
PAT_DOCX = make_docx(cv_text("mail-pat", PAT))  # one file: sending it twice must be recognised as the same CV
INVOICE_PDF = make_pdf("TAX INVOICE\nInvoice No: INV-77\nBill To: Company Ltd\nGSTIN: 27AABCN1234F1Z5\n"
                       "Sub Total 15,000\nTotal Amount Due 17,700\nPayment terms: 15 days\n" + "Line item details. " * 30)


# ---------------------------------------------------------------- fake Google
class FakeBox:
    """One Gmail account: its messages (newest first, like Gmail) and its own id counter."""

    def __init__(self):
        self.messages: dict[str, tuple[int, bytes]] = {}
        self.order: list[str] = []
        self.n = 0
        self.sent: dict[str, str] = {}   # Gmail id -> Message-ID of the e-mails it sent


class FakeGoogle:
    """Google OAuth + Gmail for several accounts. Message ids restart at msg001 in every account, as they may in
    real Gmail, so "already imported" must be tracked per mailbox."""

    def __init__(self):
        self.boxes: dict[str, FakeBox] = {}
        self.access_tokens: dict[str, str] = {}   # access token → account
        self.revoked: set[str] = set()            # accounts whose refresh token was revoked
        self.issued_by: dict[str, str] = {}       # account → Client ID that issued its refresh token
        self.fail_list: set[str] = set()          # accounts whose message list fails (503)
        self.refreshes = 0
        self.revoke_calls = 0
        self.raw_fetches = 0
        self.list_calls = 0
        self.fail_raw: set[str] = set()           # message ids whose download fails (503)
        self.sent: list[tuple[str, bytes]] = []   # (account, raw e-mail) sent through the API
        self.send_errors: list[tuple[int, str]] = []   # the next sends answer with these (status, reason), in turn
        self.lost_replies = 0                     # the next sends go out, but the answer is lost (503)
        self.no_send: set[str] = set()            # accounts without the gmail.send permission
        self.n = 0

    def box(self, account: str) -> FakeBox:
        return self.boxes.setdefault(account, FakeBox())

    def add(self, msg: EmailMessage, received: datetime | None = None, to: str = HR) -> str:
        b = self.box(to)
        b.n += 1
        gid = f"msg{b.n:03d}"
        ms = int((received or datetime.now(timezone.utc)).timestamp() * 1000)
        b.messages[gid] = (ms, msg.as_bytes())
        b.order.insert(0, gid)  # newest first, like Gmail
        return gid

    def _token(self, prefix: str, account: str) -> str:
        self.n += 1
        t = f"{prefix}-{self.n}"
        self.access_tokens[t] = account
        return t

    def handle(self, r: httpx.Request) -> httpx.Response:
        url = str(r.url)
        if url.startswith(gmail.TOKEN_URL):
            form = parse_qs(r.content.decode())
            cid = form["client_id"][0]
            if CLIENTS.get(cid) != form["client_secret"][0]:
                return httpx.Response(401, json={"error": "invalid_client"})
            if form["grant_type"] == ["authorization_code"]:
                code = form["code"][0]
                account = code.split(":", 1)[1] if ":" in code else HR   # "good" or "good:<account>"
                if code == "no-gmail-scope":
                    return httpx.Response(200, json={"access_token": self._token("at", HR), "expires_in": 3599,
                                                     "refresh_token": f"rt-{HR}", "scope": "openid"})
                assert form["redirect_uri"][0].endswith("/api/pipeline/gmail/callback")
                self.revoked.discard(account)
                self.issued_by[account] = cid
                # "readonly:<account>": the person unticked the permission to send.
                scope = gmail.SCOPE if code.startswith("readonly:") else f"{gmail.SCOPE} {gmail.SEND_SCOPE}"
                if code.startswith("readonly:"):
                    self.no_send.add(account)
                else:
                    self.no_send.discard(account)
                return httpx.Response(200, json={"access_token": self._token("at", account), "expires_in": 3599,
                                                 "refresh_token": f"rt-{account}", "scope": scope})
            account = form["refresh_token"][0].removeprefix("rt-")
            if account in self.revoked or not form["refresh_token"][0].startswith("rt-"):
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been revoked."})
            if self.issued_by.get(account, CLIENT_ID) != cid:  # a refresh token works only with its own app
                return httpx.Response(400, json={"error": "unauthorized_client", "error_description": "Unauthorized"})
            self.refreshes += 1
            return httpx.Response(200, json={"access_token": self._token("refreshed", account), "expires_in": 3599,
                                             "scope": gmail.SCOPE})
        if url.startswith(gmail.REVOKE_URL):
            self.revoke_calls += 1
            return httpx.Response(200)
        assert url.startswith(gmail.API_BASE), url
        token = r.headers.get("Authorization", "").removeprefix("Bearer ")
        account = self.access_tokens.get(token)
        if account is None:
            return httpx.Response(401, json={"error": {"code": 401, "message": "Invalid Credentials"}})
        path = r.url.path.split("/users/me", 1)[1]
        if path == "/profile":
            return httpx.Response(200, json={"emailAddress": account})
        b = self.box(account)
        if path == "/messages/send":
            assert r.method == "POST"
            if account in self.no_send:
                return httpx.Response(403, json={"error": {"code": 403, "message": "Request had insufficient authentication scopes.",
                                                           "errors": [{"reason": "insufficientPermissions"}]}})
            if self.send_errors:
                status, reason = self.send_errors.pop(0)
                return httpx.Response(status, json={"error": {"code": status, "message": reason, "errors": [{"reason": reason}]}})
            raw = base64.urlsafe_b64decode(json.loads(r.content)["raw"])
            self.sent.append((account, raw))
            gid = f"sent{len(b.sent) + 1:03d}"
            b.sent[gid] = message_from_bytes(raw)["Message-ID"]
            if self.lost_replies:
                self.lost_replies -= 1
                return httpx.Response(503, json={"error": {"message": "backend error"}})
            return httpx.Response(200, json={"id": gid, "threadId": gid, "labelIds": ["SENT"]})
        if path == "/messages" and "rfc822msgid:" in r.url.params["q"]:
            want = r.url.params["q"].split("rfc822msgid:", 1)[1].split()[0].strip("<>")
            found = [g for g, mid in b.sent.items() if (mid or "").strip("<>") == want]
            return httpx.Response(200, json={"messages": [{"id": g, "threadId": g} for g in found]} if found else {})
        if path == "/messages":
            if account in self.fail_list:
                return httpx.Response(503, json={"error": {"message": "backend error"}})
            self.list_calls += 1
            q = r.url.params["q"]
            assert "has:attachment" in q and ("after:" in q or "before:" in q)
            # Newest first by date, as Gmail lists them; "after:" / "before:" take epoch seconds.
            ids = sorted(b.order, key=lambda g: -b.messages[g][0])
            if "after:" in q:
                after = int(q.split("after:", 1)[1].split()[0]) * 1000
                ids = [g for g in ids if b.messages[g][0] >= after]
            if "before:" in q:
                before = int(q.split("before:", 1)[1].split()[0]) * 1000
                ids = [g for g in ids if b.messages[g][0] < before]
            start = int(r.url.params.get("pageToken") or 0)
            size = int(r.url.params.get("maxResults") or 100)
            page = ids[start:start + size]
            body: dict = {"messages": [{"id": g, "threadId": g} for g in page]} if page else {}
            if start + size < len(ids):
                body["nextPageToken"] = str(start + size)
            return httpx.Response(200, json=body)
        gid = path.rsplit("/", 1)[1]
        if gid in self.fail_raw:
            return httpx.Response(503, json={"error": {"message": "backend error"}})
        self.raw_fetches += 1
        ms, raw = b.messages[gid]
        return httpx.Response(200, json={"id": gid, "threadId": gid, "internalDate": str(ms),
                                         "raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")})


def email(subject: str, sender: str, attachments: list[tuple[str, bytes]] = (), body="Please find attached.",
          to: str = HR) -> EmailMessage:
    m = EmailMessage()
    m["From"] = sender
    m["To"] = to
    m["Subject"] = subject
    m.set_content(body)
    for name, data in attachments:
        maintype, subtype = {"pdf": ("application", "pdf"), "png": ("image", "png"), "doc": ("application", "msword")}.get(
            name.rsplit(".", 1)[-1], ("application", "vnd.openxmlformats-officedocument.wordprocessingml.document"))
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return m


@pytest.fixture(scope="module")
def ctx():
    with engine.begin() as conn:
        conn.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    provider = SyntheticProvider(FIXTURES)
    set_provider_override(provider)
    google = FakeGoogle()
    gmail.set_transport(httpx.MockTransport(google.handle))
    from app.main import app

    with TestClient(app) as c:
        with session_scope() as db:
            db.add(member(email="admin@example.com", full_name="Test Admin", role="super_admin",
                        password_hash=hash_password("correct-horse-42")))
            db.add(member(email="dev@example.com", full_name="Dee Developer", role="developer",
                        password_hash=hash_password("correct-horse-42")))
            db.add(member(email="viewer@example.com", full_name="Viewer", role="employee",
                        password_hash=hash_password("correct-horse-42")))
        # The company's developer works the pipeline; the super admin owns the shared Google app (a platform setting).
        assert c.post("/api/auth/login", json={"email": "dev@example.com", "password": "correct-horse-42"},
                      headers=H).status_code == 200
        c.sup = TestClient(app)  # type: ignore[attr-defined]
        assert c.sup.post("/api/auth/login", json={"email": "admin@example.com", "password": "correct-horse-42"},
                          headers=H).status_code == 200
        yield c, provider, google
    gmail.set_transport(None)
    set_provider_override(None)


def poll():
    """Ask every mailbox for a check and run one poll round."""
    with session_scope() as db:
        for m in poller.mailboxes(db):
            m.check_requested = True
    return poller.poll_once()


def mailbox(c, email_: str = HR) -> dict | None:
    return next((m for m in c.get("/api/pipeline/gmail").json()["mailboxes"] if m["email"] == email_), None)


def cvs(c, view="received"):
    r = c.get(f"/api/pipeline/cvs?view={view}")
    assert r.status_code == 200, r.text
    return r.json()


def connect(c, mailbox_id=None):
    r = c.post("/api/pipeline/gmail/connect", json={"mailbox_id": mailbox_id} if mailbox_id else {}, headers=H)
    assert r.status_code == 200, r.text
    state = parse_qs(urlparse(r.json()["auth_url"]).query)["state"][0]
    return state


# ---------------------------------------------------------------- tests
def test_gmail_settings_and_oauth_connect(ctx):
    c, _, google = ctx
    g = c.get("/api/pipeline/gmail").json()
    assert g["configured"] is False and g["mailboxes"] == [] and g["max_mailboxes"] == 10
    assert g["redirect_uri"].endswith("/api/pipeline/gmail/callback") and g["poll_interval_seconds"] == 120
    assert c.post("/api/pipeline/gmail/connect", headers=H).status_code == 400  # no credentials yet

    bad = c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": "not-a-client-id", "client_secret": CLIENT_SECRET}, headers=H)
    assert bad.status_code == 400
    r = c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["configured"] and CLIENT_SECRET not in r.text
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT client_secret_enc FROM mail_oauth_client")).scalar()
    assert stored and CLIENT_SECRET not in stored  # encrypted at rest

    # Updating only the Client ID keeps the stored secret.
    assert c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": CLIENT_ID}, headers=H).status_code == 200

    auth = c.post("/api/pipeline/gmail/connect", headers=H)
    q = parse_qs(urlparse(auth.json()["auth_url"]).query)
    assert q["client_id"] == [CLIENT_ID] and q["access_type"] == ["offline"]
    assert q["scope"] == [f"{gmail.SCOPE} {gmail.SEND_SCOPE}"]  # read, and send rejection e-mails
    assert "select_account" in q["prompt"][0] and "login_hint" not in q  # adding: Google's account picker
    state = q["state"][0]

    # A forged / tampered state is rejected.
    r = c.get("/api/pipeline/gmail/callback", params={"state": state + "x", "code": "c"}, follow_redirects=False)
    assert r.status_code == 303 and "gmail=error" in r.headers["location"]
    # The state can never be used as a login session.
    assert TestClient(c.app, cookies={"ats_session": state}).get("/api/auth/me").status_code == 401
    # Missing Gmail permission (granular consent unticked).
    r = c.get("/api/pipeline/gmail/callback", params={"state": connect(c), "code": "no-gmail-scope"}, follow_redirects=False)
    assert "gmail=error" in r.headers["location"] and "not+granted" in r.headers["location"]
    # The user cancels on Google's consent screen.
    r = c.get("/api/pipeline/gmail/callback", params={"state": connect(c), "error": "access_denied"}, follow_redirects=False)
    assert "gmail=denied" in r.headers["location"]
    assert c.get("/api/pipeline/gmail").json()["mailboxes"] == []

    r = c.get("/api/pipeline/gmail/callback", params={"state": connect(c), "code": "good"}, follow_redirects=False)
    assert r.status_code == 303 and "/settings?tab=gmail&gmail=connected" in r.headers["location"], r.headers["location"]
    m = mailbox(c)
    assert m["connected"] and m["status"] == "connected" and m["import_since"] and m["enabled"] and m["cvs_imported"] == 0
    with engine.connect() as conn:
        rt = conn.execute(text("SELECT refresh_token_enc FROM mail_connections")).scalar()
    assert rt and "rt-" not in rt

    # Reconnecting a mailbox preselects it at Google; signing in to another account is refused.
    q = parse_qs(urlparse(c.post("/api/pipeline/gmail/connect", json={"mailbox_id": m["id"]}, headers=H).json()["auth_url"]).query)
    assert q["login_hint"] == [HR]
    r = c.get("/api/pipeline/gmail/callback", params={"state": connect(c, m["id"]), "code": f"good:{CAREERS}"}, follow_redirects=False)
    assert "gmail=error" in r.headers["location"] and "signed+in+as" in r.headers["location"]
    assert len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == 1
    assert c.post("/api/pipeline/gmail/connect", json={"mailbox_id": 9999}, headers=H).status_code == 404

    # Viewers can see the mailboxes but not the credentials, and cannot change anything.
    v = TestClient(c.app)
    assert v.post("/api/auth/login", json={"email": "viewer@example.com", "password": "correct-horse-42"}, headers=H).status_code == 200
    vg = v.get("/api/pipeline/gmail").json()
    assert vg["client_id"] is None and vg["mailboxes"][0]["email"] == HR
    assert v.post("/api/pipeline/gmail/connect", headers=H).status_code == 403
    assert v.delete(f"/api/pipeline/gmail/mailboxes/{m['id']}", headers=H).status_code == 403
    assert v.put(f"/api/pipeline/gmail/mailboxes/{m['id']}", json={"enabled": False}, headers=H).status_code == 403
    assert v.post(f"/api/pipeline/gmail/mailboxes/{m['id']}/check", headers=H).status_code == 403
    assert v.put("/api/pipeline/gmail/credentials", json={"client_id": CLIENT_ID}, headers=H).status_code == 403


def test_poll_imports_only_cvs(ctx):
    c, provider, google = ctx
    old = datetime.now(timezone.utc) - timedelta(days=3)
    google.add(email("Old application", "old@example.com", [("Old_Resume.docx", make_docx(cv_text("mail-sam", SAM)))]), old)
    pat_docx = PAT_DOCX
    google.add(email("Application for Python Developer", "Pat Rivera <pat@example.com>",
                     [("Pat_Rivera_Resume.docx", pat_docx), ("signature.png", b"\x89PNG\r\n\x1a\n" + b"0" * 4000)]))
    google.add(email("Invoice INV-77", "billing@vendor.example.com", [("INV-77.pdf", INVOICE_PDF)]))
    google.add(email("Training material", "academy@company.example.com",
                     [("python-course.pdf", COURSE_PDF)]))
    google.add(email("Fwd from our own mailbox", HR, [("Someone_CV.docx", make_docx(cv_text("mail-sam", SAM)))]))
    inner = email("CV", "dana@example.com", [("dana.pdf", make_pdf(cv_text("mail-dana", DANA)))])
    fwd = email("Fwd: candidate for analyst role", "Agency <agent@agency.example.com>")
    fwd.add_attachment(inner)
    google.add(fwd)
    google.add(email("Resending my CV", "pat@example.com", [("Pat Rivera CV.docx", pat_docx)]))
    google.add(email("Application", "x@example.com", [("Old_Format_CV.doc", b"\xd0\xcf\x11\xe0" + b"0" * 5000)]))

    res = poll()
    assert res is not None and res.processed == 7 and res.imported == 3, res  # old e-mail not listed
    drain_queue()

    received = {i["filename"]: i for i in cvs(c)["items"]}
    assert set(received) == {"Pat_Rivera_Resume.docx", "dana.pdf", "Pat Rivera CV.docx"}, received
    assert received["Pat_Rivera_Resume.docx"]["status"] == "completed"
    assert received["Pat_Rivera_Resume.docx"]["candidate_name"] == "Pat Rivera"
    assert received["Pat_Rivera_Resume.docx"]["cv_band"] == "likely"
    assert received["Pat Rivera CV.docx"]["status"] == "duplicate"
    assert received["Pat Rivera CV.docx"]["candidate_id"] == received["Pat_Rivera_Resume.docx"]["candidate_id"]
    assert received["dana.pdf"]["candidate_name"] == "Dana Lee"
    assert received["dana.pdf"]["from_address"] == "agent@agency.example.com"

    ignored = {i["filename"]: i for i in cvs(c, "ignored")["items"]}
    assert set(ignored) == {"signature.png", "INV-77.pdf", "python-course.pdf", "Old_Format_CV.doc"}, ignored
    assert ignored["INV-77.pdf"]["cv_band"] == "unlikely"
    assert ignored["python-course.pdf"]["status"] == "not_cv"  # AI safety net
    assert ".doc" in ignored["Old_Format_CV.doc"]["note"]

    with engine.connect() as conn:
        own = conn.execute(text("SELECT status, note FROM mail_messages WHERE subject = 'Fwd from our own mailbox'")).one()
        assert own.status == "ignored" and "connected mailbox" in own.note
        notcv = conn.execute(text("SELECT candidate_id, storage_path FROM candidate_documents WHERE status = 'not_cv'")).one()
        assert notcv.candidate_id is None and notcv.storage_path is None  # no candidate, file not kept
        assert conn.execute(text("SELECT COUNT(*) FROM candidates")).scalar() == 2
        sources = {s for (s,) in conn.execute(text("SELECT DISTINCT source FROM candidate_documents"))}
        assert sources == {"email"}

    s = c.get("/api/pipeline/summary").json()
    assert s["counts"]["received_total"] == 3 and s["counts"]["ignored"] == 4 and s["counts"]["processing"] == 0
    assert s["mailboxes"][0]["last_success_at"] and s["mailboxes"][0]["status"] == "connected"
    assert s["mailboxes"][0]["cvs_imported"] == 3 and s["poll_interval_seconds"] == 120

    # Exactly once: polling again fetches and imports nothing.
    fetches, extracts = google.raw_fetches, provider.extract_calls
    res = poll()
    assert res.processed == 0 and google.raw_fetches == fetches
    drain_queue()
    assert provider.extract_calls == extracts


def test_scores_are_automatic_for_new_jobs_and_new_cvs(ctx):
    c, provider, google = ctx
    r = c.post("/api/jobs", json={"text": "SYNTHETIC-ID: jd-python\n" + "We are hiring a Python Backend Developer. " * 3}, headers=H)
    job_id = r.json()["id"]
    drain_queue()
    assert c.get(f"/api/jobs/{job_id}/scores").status_code == 400  # not confirmed yet
    assert c.post(f"/api/jobs/{job_id}/confirm", headers=H).status_code == 200
    drain_queue()  # embeddings, then job_score scores every candidate automatically

    page = c.get(f"/api/jobs/{job_id}/scores").json()
    assert page["total"] == 2 and page["updating"] is False
    names = [x["candidate_name"] for x in page["results"]]
    assert names == ["Pat Rivera", "Dana Lee"], names
    assert page["results"][0]["documented_match_score"] > page["results"][1]["documented_match_score"]
    assert page["results"][0]["band"] and page["results"][0]["required_groups"]
    assert page["run"]["mode"] == "automatic"

    # A new CV arrives by e-mail: it is scored against the job without anyone clicking "Match".
    calls = (provider.extract_calls, provider.embed_calls)
    google.add(email("Application - Python role", "sam@example.com", [("Sam_Okafor_CV.docx", make_docx(cv_text("mail-sam", SAM)))]))
    assert poll().imported == 1
    drain_queue()
    assert provider.extract_calls == calls[0] + 1  # only the new CV's extraction; scoring uses no AI
    page = c.get(f"/api/jobs/{job_id}/scores").json()
    assert page["total"] == 3
    sam = next(i for i in cvs(c)["items"] if i["filename"] == "Sam_Okafor_CV.docx")
    assert sam["status"] == "completed" and sam["scores"] and sam["scores"][0]["job_id"] == job_id
    assert sam["scores"][0]["job_title"] and sam["scores"][0]["band_label"]

    cand = c.get(f"/api/candidates/{sam['candidate_id']}/scores").json()
    assert [i["job_id"] for i in cand["items"]] == [job_id] and cand["ready_jobs"] == 1
    ids = ",".join(str(x["candidate_id"]) for x in page["results"][:2])
    cmp = c.get(f"/api/jobs/{job_id}/scores/compare?ids={ids}").json()
    assert len(cmp["candidates"]) == 2 and cmp["job_spec"]["required_groups"]

    # Scores are deterministic: re-scoring gives identical results.
    before = {x["candidate_id"]: x["documented_match_score"] for x in page["results"]}
    from app import tenancy
    from app.matching.auto import score_job
    assert score_job(job_id) == 0  # outside a company (no tenant) nothing is visible: fail closed
    with tenancy.use(tenancy.company(company_id())):  # as the worker runs it
        assert score_job(job_id) == 3
    after = {x["candidate_id"]: x["documented_match_score"] for x in c.get(f"/api/jobs/{job_id}/scores").json()["results"]}
    assert before == after

    # Editing the requirements hides old scores until the job is confirmed again, then re-scores all.
    job = c.get(f"/api/jobs/{job_id}").json()
    reqs = [{"kind": r["kind"], "text": r["text"], "is_mandatory": r["is_mandatory"], "is_core": r["is_core"],
             "items": r["items"]} for r in job["requirements"] if r["text"] != "Containers"]
    assert c.put(f"/api/jobs/{job_id}/requirements", json={"requirements": reqs}, headers=H).status_code == 200
    assert c.get(f"/api/jobs/{job_id}/scores").status_code == 400
    assert c.post(f"/api/jobs/{job_id}/confirm", headers=H).status_code == 200
    drain_queue()
    page = c.get(f"/api/jobs/{job_id}/scores").json()
    assert page["total"] == 3
    assert all("Containers" not in [g["name"] for g in r["required_groups"]] for r in page["results"])
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM candidate_job_scores WHERE job_id = :j"), {"j": job_id}).scalar() == 3

    # Archived candidates drop out of the job's scores; restoring them brings them back.
    dana = next(x for x in page["results"] if x["candidate_name"] == "Dana Lee")
    assert c.patch(f"/api/candidates/{dana['candidate_id']}", json={"status": "archived"}, headers=H).status_code == 200
    drain_queue()
    assert c.get(f"/api/jobs/{job_id}/scores").json()["total"] == 2
    assert c.patch(f"/api/candidates/{dana['candidate_id']}", json={"status": "active"}, headers=H).status_code == 200
    drain_queue()
    assert c.get(f"/api/jobs/{job_id}/scores").json()["total"] == 3

    dash = c.get("/api/dashboard").json()
    jm = next(j for j in dash["job_matches"] if j["job_id"] == job_id)
    assert jm["scored"] == 3 and jm["top_candidate"] == "Pat Rivera"
    assert jm["strong"] + jm["good"] + jm["partial"] + jm["weak"] == 3

    # Dashboard overview: period figures, funnel, per-day buckets and the best new matches.
    final = c.get(f"/api/jobs/{job_id}/scores").json()["results"]
    with engine.connect() as conn:
        received = conn.execute(text("SELECT COUNT(*) FROM candidate_documents WHERE status <> 'not_cv'")).scalar()
        read = conn.execute(text("SELECT COUNT(*) FROM candidate_documents WHERE status = 'completed'")).scalar()
    ov = c.get("/api/dashboard/overview?days=14&tz=Asia/Kolkata").json()
    assert ov["days"] == 14 and ov["timezone"] == "Asia/Kolkata"
    cur = ov["current"]
    assert cur["received"] == received and cur["read"] == read and cur["pending"] == 0
    assert cur["scored"] == 3
    assert cur["good"] == sum(1 for r in final if r["documented_match_score"] >= 65)
    assert cur["strong"] == sum(1 for r in final if r["documented_match_score"] >= 80)
    assert ov["previous"] == {"received": 0, "read": 0, "pending": 0, "scored": 0, "good": 0, "strong": 0}
    strong_names = [r["candidate_name"] for r in final if r["documented_match_score"] >= 80]
    assert [s["candidate_name"] for s in ov["strong_candidates"]] == strong_names[:5]
    assert all(s["score"] >= 80 for s in ov["strong_candidates"])
    assert sum(d["count"] for d in ov["by_day"]) == received
    best = ov["best_matches"]
    assert [b["candidate_name"] for b in best] == [r["candidate_name"] for r in final]
    assert [b["score"] for b in best] == sorted((b["score"] for b in best), reverse=True)
    assert best[0]["job_id"] == job_id and best[0]["band_label"] and best[0]["received_at"]
    assert any(b["source"] == "email" for b in best)
    assert c.get("/api/dashboard/overview?tz=Not/AZone").json()["timezone"] == "UTC"
    assert c.get("/api/dashboard/overview?days=0").status_code == 422
    # Archived candidates are left out of the best matches.
    assert c.patch(f"/api/candidates/{dana['candidate_id']}", json={"status": "archived"}, headers=H).status_code == 200
    assert "Dana Lee" not in [b["candidate_name"] for b in c.get("/api/dashboard/overview").json()["best_matches"]]
    assert c.patch(f"/api/candidates/{dana['candidate_id']}", json={"status": "active"}, headers=H).status_code == 200
    drain_queue()


def test_lists_filter_and_page_on_the_server(ctx):
    """Every list the app pages through: filters narrow the total, pages never overlap, bad values are a 400."""
    c, _, _ = ctx

    def pages_of(url: str, size: int, key: str = "items") -> list[list]:
        sep = "&" if "?" in url else "?"
        first = c.get(f"{url}{sep}limit={size}&offset=0").json()
        out = [first[key]]
        for off in range(size, first["total"], size):
            out.append(c.get(f"{url}{sep}limit={size}&offset={off}").json()[key])
        return out

    # ---- e-mailed CVs: status + search
    every = c.get("/api/pipeline/cvs").json()
    assert every["total"] == 4
    assert {i["filename"] for i in c.get("/api/pipeline/cvs?status=duplicate").json()["items"]} == {"Pat Rivera CV.docx"}
    assert c.get("/api/pipeline/cvs?status=completed").json()["total"] == 3
    assert c.get("/api/pipeline/cvs?status=processing,failed").json()["total"] == 0
    assert {i["filename"] for i in c.get("/api/pipeline/cvs?q=agency.example").json()["items"]} == {"dana.pdf"}
    assert {i["candidate_name"] for i in c.get("/api/pipeline/cvs?q=rivera").json()["items"]} == {"Pat Rivera"}
    assert c.get("/api/pipeline/cvs?q=nobody-like-this").json() == {"total": 0, "items": []}
    assert {i["filename"] for i in c.get("/api/pipeline/cvs?view=ignored&status=not_cv").json()["items"]} == {"python-course.pdf"}
    # Unsupported types (.doc, images) are skipped by the pre-check like non-CVs; nothing here failed validation.
    assert {i["filename"] for i in c.get("/api/pipeline/cvs?view=ignored&status=ignored").json()["items"]} == \
        {"signature.png", "INV-77.pdf", "Old_Format_CV.doc"}
    assert c.get("/api/pipeline/cvs?view=ignored&status=rejected").json()["total"] == 0
    assert c.get("/api/pipeline/cvs?view=ignored&status=ignored,not_cv").json()["total"] == 4
    assert c.get("/api/pipeline/cvs?status=not_cv").status_code == 400  # not a status of the received view
    assert c.get("/api/pipeline/cvs?status=bogus").status_code == 400
    pages = pages_of("/api/pipeline/cvs", 3)
    ids = [i["id"] for p in pages for i in p]
    assert len(pages) == 2 and len(ids) == len(set(ids)) == 4

    # ---- the flow strip: each stage count equals the list it opens
    counts = c.get("/api/pipeline/summary").json()["counts"]
    items = every["items"]
    scored = [i for i in items if i["scores"]]
    strong = [i for i in items if i["scores"] and i["scores"][0]["score"] >= 80]
    assert counts["received_total"] == 4 and counts["read_total"] == 3 and counts["processing"] == 0
    assert counts["scored_total"] == len(scored) == c.get("/api/pipeline/cvs?status=scored").json()["total"] == 4
    assert counts["strong_total"] == len(strong) == c.get("/api/pipeline/cvs?status=strong").json()["total"]
    assert {i["filename"] for i in c.get("/api/pipeline/cvs?status=strong").json()["items"]} == {i["filename"] for i in strong}
    assert counts["ignored"] == 4
    # Everything in this test arrived today.
    assert [counts[f"{k}_today"] for k in ("received", "read", "scored", "strong", "ignored")] == \
        [counts[k] for k in ("received_total", "read_total", "scored_total", "strong_total", "ignored")]

    # ---- job scores: candidate search, band, mandatory; the rank stays the overall rank
    job = c.get("/api/jobs?status=ready").json()["items"][0]
    scores = c.get(f"/api/jobs/{job['id']}/scores").json()["results"]
    sam = next(r for r in scores if r["candidate_name"] == "Sam Okafor")
    only = c.get(f"/api/jobs/{job['id']}/scores?q=okafor").json()
    assert only["total"] == 1 and only["results"][0]["rank"] == sam["rank"]
    band = scores[0]["band"]
    by_band = c.get(f"/api/jobs/{job['id']}/scores?band={band}").json()
    assert by_band["total"] == sum(1 for r in scores if r["band"] == band) and all(r["band"] == band for r in by_band["results"])
    status = scores[0]["mandatory_requirement_status"]
    assert c.get(f"/api/jobs/{job['id']}/scores?mandatory={status}").json()["total"] == \
        sum(1 for r in scores if r["mandatory_requirement_status"] == status)
    assert c.get(f"/api/jobs/{job['id']}/scores?band=excellent").status_code == 400
    assert c.get(f"/api/jobs/{job['id']}/scores?mandatory=maybe").status_code == 400
    assert [len(p) for p in pages_of(f"/api/jobs/{job['id']}/scores", 2, "results")] == [2, 1]

    # ---- jobs: search, status, sort, pages
    c.post("/api/jobs", json={"title": "Office manager 50%_part-time", "department": "Operations", "manual": True}, headers=H)
    c.post("/api/jobs", json={"title": "Data engineer", "location": "Remote", "manual": True}, headers=H)
    jobs = c.get("/api/jobs").json()
    assert jobs["total"] == 3 and jobs["status_counts"]["ready"] == 1
    assert [j["title"] for j in c.get("/api/jobs?q=operations").json()["items"]] == ["Office manager 50%_part-time"]
    assert [j["title"] for j in c.get("/api/jobs?q=50%25_").json()["items"]] == ["Office manager 50%_part-time"]
    assert c.get("/api/jobs?q=%25").json()["total"] == 1  # "%" is matched literally, not as a wildcard
    assert c.get("/api/jobs?status=ready").json()["total"] == 1
    titles = [j["title"] for j in c.get("/api/jobs?sort=title").json()["items"]]
    assert titles == sorted(titles, key=str.lower)
    assert c.get("/api/jobs?status=open").status_code == 400
    assert c.get("/api/jobs?sort=random").status_code == 422
    assert [len(p) for p in pages_of("/api/jobs", 2)] == [2, 1]

    # ---- documents: search, status, source, the counts of a batch
    docs = c.get("/api/documents").json()
    assert docs["total"] == sum(docs["filtered_counts"].values())
    assert c.get("/api/documents?source=upload").json()["total"] == 0
    assert c.get("/api/documents?source=email").json()["total"] == docs["total"]
    assert {d["filename"] for d in c.get("/api/documents?q=dana").json()["items"]} == {"dana.pdf"}
    nc = c.get("/api/documents?status=not_cv").json()
    assert nc["total"] == 1 and nc["filtered_counts"] == docs["filtered_counts"]  # counts ignore the status filter
    assert c.get("/api/documents?status=sideways").status_code == 400
    assert c.get("/api/documents?batch_ids=not-a-uuid").status_code == 400

    # ---- processing jobs: type, status, search, total
    proc = c.get("/api/processing").json()
    assert proc["total"] == sum(proc["counts"].values())
    cv_jobs = c.get("/api/processing?job_type=cv_process").json()
    assert cv_jobs["total"] > 0 and {j["job_type"] for j in cv_jobs["items"]} == {"cv_process"}
    assert c.get("/api/processing?job_type=cv_score,job_score&status=completed").json()["total"] > 0
    assert {j["label"] for j in c.get("/api/processing?q=dana.pdf").json()["items"]} == {"dana.pdf"}
    assert c.get("/api/processing?job_type=cooking").status_code == 400
    assert [len(p) for p in pages_of("/api/processing", 5)][:1] == [5]


def test_not_cv_file_uploaded_manually_is_processed(ctx):
    c, _, _ = ctx
    r = c.post("/api/documents/upload", files=[("files", ("course.pdf", COURSE_PDF, "application/pdf"))], headers=H)
    assert r.status_code == 200 and r.json()["counts"]["queued"] == 1, r.text
    drain_queue()
    with engine.connect() as conn:
        row = conn.execute(text("SELECT status, source, candidate_id FROM candidate_documents WHERE original_filename = 'python-course.pdf'")).one()
    assert row.status == "completed" and row.source == "upload" and row.candidate_id is not None


def callback(c, state: str, code: str = "good") -> str:
    r = c.get("/api/pipeline/gmail/callback", params={"state": state, "code": code}, follow_redirects=False)
    assert r.status_code == 303
    return r.headers["location"]


def test_token_refresh_failures_and_remove(ctx):
    c, _, google = ctx
    mid = mailbox(c)["id"]
    # Expired access token: refreshed automatically.
    with session_scope() as db:
        db.get(MailConnection, mid).access_token_expires = datetime.now(timezone.utc) - timedelta(minutes=1)
    refreshes = google.refreshes
    assert poll() is not None and google.refreshes == refreshes + 1

    # Access token rejected early by Gmail: refreshed once and retried.
    google.access_tokens.clear()
    assert poll() is not None and google.refreshes == refreshes + 2
    assert mailbox(c)["status"] == "connected"

    # Gmail temporarily down: error is shown, polling continues later.
    google.fail_list.add(HR)
    assert poll() is None
    m = mailbox(c)
    assert m["status"] == "error" and "temporarily unavailable" in m["last_error"]
    google.fail_list.clear()
    assert poll() is not None
    assert mailbox(c)["status"] == "connected"

    # Access revoked in the Google account: reconnect required, polling stops.
    google.revoked.add(HR)
    google.access_tokens.clear()
    assert poll() is None
    m = mailbox(c)
    assert m["status"] == "reauth_required" and m["connected"] is False and "Reconnect" in m["last_error"]
    with session_scope() as db:
        assert poller.is_due(db.get(MailConnection, mid)) is False
    assert c.post("/api/pipeline/gmail/check", headers=H).status_code == 400
    assert c.post(f"/api/pipeline/gmail/mailboxes/{mid}/check", headers=H).status_code == 400

    # Reconnecting the same mailbox keeps the import start date (no re-import of old mail) and adds nothing.
    since = m["import_since"]
    assert "gmail=reconnected" in callback(c, connect(c, mid))
    m = mailbox(c)
    assert m["status"] == "connected" and m["import_since"] == since and m["id"] == mid
    assert len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == 1

    # Switch off / on, label and options validation.
    url = f"/api/pipeline/gmail/mailboxes/{mid}"
    assert c.put(url, json={"enabled": False}, headers=H).json()["enabled"] is False
    assert poll() is None
    assert c.post("/api/pipeline/gmail/check", headers=H).status_code == 400
    assert c.put(url, json={"enabled": True}, headers=H).status_code == 200
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    assert c.put(url, json={"import_since": future}, headers=H).status_code == 400
    assert c.put(url, json={"label": "  HR inbox  "}, headers=H).json()["label"] == "HR inbox"
    assert c.put(url, json={"label": "x" * 61}, headers=H).status_code == 422
    assert c.put("/api/pipeline/gmail/mailboxes/9999", json={"enabled": True}, headers=H).status_code == 404
    assert c.post("/api/pipeline/gmail/check", headers=H).status_code == 200
    assert c.post(f"/api/pipeline/gmail/mailboxes/{mid}/check", headers=H).status_code == 200

    # Remove: access revoked at Google, CVs and e-mail history kept.
    received = cvs(c)["total"]
    revokes = google.revoke_calls
    g = c.delete(url, headers=H).json()
    assert g["mailboxes"] == [] and g["configured"] is True
    assert google.revoke_calls == revokes + 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM mail_connections")).scalar() == 0
        kept = conn.execute(text("SELECT COUNT(*), COUNT(connection_id) FROM mail_messages WHERE mailbox = :m"), {"m": HR}).one()
    assert kept[0] > 0 and kept[1] == 0
    assert cvs(c)["total"] == received
    assert poll() is None
    assert c.delete(url, headers=H).status_code == 404


def test_multiple_mailboxes(ctx):
    c, provider, google = ctx
    now = datetime.now(timezone.utc)

    # Adding a removed mailbox again: its history is linked back and its old e-mails are not imported again.
    received = cvs(c)["total"]
    assert "gmail=connected" in callback(c, connect(c))
    hr = mailbox(c)
    assert hr["cvs_imported"] == received  # every CV so far came through this mailbox
    assert c.put(f"/api/pipeline/gmail/mailboxes/{hr['id']}", json={"import_since": (now - timedelta(days=2)).isoformat()},
                 headers=H).status_code == 200
    fetches = google.raw_fetches
    assert poll() is not None and google.raw_fetches == fetches and cvs(c)["total"] == received

    # A second mailbox. Its message ids restart at msg001, like the first mailbox's.
    assert "gmail=connected" in callback(c, connect(c), f"good:{CAREERS}")
    careers = mailbox(c, CAREERS)
    assert careers and careers["id"] != hr["id"] and careers["connected"] and careers["cvs_imported"] == 0
    extracts = provider.extract_calls
    assert google.add(email("Application", "Lee Wong <lee@example.com>", [("Lee_CV.docx", make_docx(cv_text("mail-lee", LEE)))],
                            to=CAREERS), to=CAREERS) == "msg001"
    # The same CV that already came in through the HR mailbox: recognised, no second AI call.
    google.add(email("Fwd: candidate", "Agency <cv@agency.example.com>", [("Pat_Rivera_Resume.docx", PAT_DOCX)], to=CAREERS), to=CAREERS)
    res = poll()
    assert res is not None and careers["id"] in res.mailboxes and res.imported == 1
    drain_queue()
    assert provider.extract_calls == extracts + 1  # Lee only
    rows = {i["filename"]: i for i in c.get(f"/api/pipeline/cvs?mailbox={careers['id']}").json()["items"]}
    assert set(rows) == {"Lee_CV.docx", "Pat_Rivera_Resume.docx"}
    assert rows["Pat_Rivera_Resume.docx"]["status"] == "duplicate" and rows["Lee_CV.docx"]["status"] == "completed"
    assert rows["Lee_CV.docx"]["mailbox"] == CAREERS and rows["Lee_CV.docx"]["mailbox_id"] == careers["id"]
    assert c.get(f"/api/pipeline/cvs?mailbox={hr['id']}").json()["total"] == received
    assert cvs(c)["total"] == received + 2
    assert mailbox(c, CAREERS)["cvs_imported"] == 2
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM mail_messages WHERE gmail_id = 'msg002'")).scalar() == 2  # one per mailbox
    s = c.get("/api/pipeline/summary").json()
    assert {m["email"] for m in s["mailboxes"]} == {HR, CAREERS} and s["counts"]["received_total"] == received + 2
    assert c.get("/api/pipeline/cvs?mailbox=0").status_code == 422

    # Fair turns: a mailbox with a backlog takes one batch per round and the other mailbox is not held up.
    original = poller.MAX_MESSAGES_PER_POLL
    poller.MAX_MESSAGES_PER_POLL = 1
    try:
        for i in range(3):
            google.add(email(f"Invoice {i}", "billing@vendor.example.com", [(f"INV-{i}.pdf", INVOICE_PDF)]), to=HR)
        google.add(email("Invoice C", "billing@vendor.example.com", [("INV-C.pdf", INVOICE_PDF)], to=CAREERS), to=CAREERS)
        res = poll()
        assert res is not None and set(res.mailboxes) == {hr["id"], careers["id"]} and res.processed == 2
        with session_scope() as db:
            assert db.get(MailConnection, hr["id"]).check_requested is True       # HR has more waiting
            assert db.get(MailConnection, careers["id"]).check_requested is False
            assert poller.due_mailbox_ids(db)[0] == hr["id"]                     # and goes first next round
        assert poller.poll_once().processed == 1 and poller.poll_once().processed == 1
        with session_scope() as db:
            assert db.get(MailConnection, hr["id"]).check_requested is False
    finally:
        poller.MAX_MESSAGES_PER_POLL = original
    skipped = {i["filename"] for i in cvs(c, "ignored")["items"]}
    assert {"INV-0.pdf", "INV-1.pdf", "INV-2.pdf", "INV-C.pdf"} <= skipped

    # One mailbox losing access does not stop the other.
    google.revoked.add(CAREERS)
    google.access_tokens = {t: a for t, a in google.access_tokens.items() if a != CAREERS}
    google.add(email("Invoice 9", "billing@vendor.example.com", [("INV-9.pdf", INVOICE_PDF)]), to=HR)
    res = poll()
    assert res is not None and res.mailboxes == [hr["id"]] and res.processed == 1
    assert mailbox(c, CAREERS)["status"] == "reauth_required" and mailbox(c)["status"] == "connected"
    assert "INV-9.pdf" in {i["filename"] for i in cvs(c, "ignored")["items"]}

    # At most 10 mailboxes, also when the limit is reached while someone is on Google's sign-in page.
    state = connect(c)
    with session_scope() as db:
        for i in range(8):
            db.add(MailConnection(email=f"box{i}@company.example.com", status="not_connected", enabled=True))
    assert c.post("/api/pipeline/gmail/connect", headers=H).status_code == 400
    assert "At+most+10" in callback(c, state, "good:new@company.example.com")
    assert len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == 10
    for m in c.get("/api/pipeline/gmail").json()["mailboxes"]:
        if m["email"].startswith("box"):
            assert c.delete(f"/api/pipeline/gmail/mailboxes/{m['id']}", headers=H).status_code == 200
    assert len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == 2

    # A different Google app (Client ID) cannot use the existing tokens: every mailbox must reconnect.
    other = "9876543210-otherclient.apps.googleusercontent.com"
    assert c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": other}, headers=H).status_code == 200
    assert c.put("/api/pipeline/gmail/credentials", json={"client_id": other}, headers=H).status_code == 403
    g = c.get("/api/pipeline/gmail").json()
    assert all(not m["connected"] and m["status"] == "not_connected" for m in g["mailboxes"])
    assert c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": CLIENT_ID}, headers=H).status_code == 200
    assert "gmail=reconnected" in callback(c, connect(c, hr["id"]))
    assert mailbox(c)["connected"] and not mailbox(c, CAREERS)["connected"]


def pending_rows() -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT COUNT(*) FROM mail_connections WHERE status = 'pending'")).scalar()


def connect_own(c, client_id=OWN_ID, secret=OWN_SECRET) -> dict:
    r = c.post("/api/pipeline/gmail/connect", json={"client_id": client_id, "client_secret": secret}, headers=H)
    assert r.status_code == 200, r.text
    return parse_qs(urlparse(r.json()["auth_url"]).query)


def expire_token(mailbox_id: int) -> None:
    with session_scope() as db:
        db.get(MailConnection, mailbox_id).access_token_expires = datetime.now(timezone.utc) - timedelta(minutes=1)


def test_mailbox_with_its_own_google_app(ctx):
    c, _, google = ctx
    hr = mailbox(c)
    count = len(c.get("/api/pipeline/gmail").json()["mailboxes"])
    url = "/api/pipeline/gmail/connect"
    assert c.post(url, json={"client_id": OWN_ID}, headers=H).status_code == 400              # the secret is needed
    assert c.post(url, json={"client_id": "not-an-id", "client_secret": OWN_SECRET}, headers=H).status_code == 400

    # Adding a mailbox with its own app: Google is asked with that app, and the mailbox only appears once signed in.
    q = connect_own(c)
    assert q["client_id"] == [OWN_ID] and "login_hint" not in q
    assert len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == count and pending_rows() == 1
    assert "gmail=connected" in callback(c, q["state"][0], f"good:{INFRA}")
    infra = mailbox(c, INFRA)
    assert infra["connected"] and infra["own_app"] and infra["client_id"] == OWN_ID and not mailbox(c)["own_app"]
    assert google.issued_by[INFRA] == OWN_ID and pending_rows() == 0
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT client_secret_enc FROM mail_connections WHERE email = :e"), {"e": INFRA}).scalar()
    assert stored and OWN_SECRET not in stored and OWN_SECRET not in c.get("/api/pipeline/gmail").text

    # Its access token is refreshed with its own app (the fake refuses any other app).
    expire_token(infra["id"])
    refreshes = google.refreshes
    res = poll()
    assert res is not None and infra["id"] in res.mailboxes and google.refreshes > refreshes
    assert mailbox(c, INFRA)["status"] == "connected"

    # Reconnecting uses its own app; a Client ID for a known mailbox goes through its Google app setting instead.
    q = parse_qs(urlparse(c.post(url, json={"mailbox_id": infra["id"]}, headers=H).json()["auth_url"]).query)
    assert q["client_id"] == [OWN_ID] and q["login_hint"] == [INFRA]
    assert c.post(url, json={"mailbox_id": infra["id"], "client_id": OWN_ID, "client_secret": OWN_SECRET},
                  headers=H).status_code == 400

    # A different shared Client ID disconnects only the mailboxes that use the shared app.
    other = "9876543210-otherclient.apps.googleusercontent.com"
    assert c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": other}, headers=H).status_code == 200
    g = {m["email"]: m for m in c.get("/api/pipeline/gmail").json()["mailboxes"]}
    assert not g[HR]["connected"] and g[INFRA]["connected"]
    assert c.sup.put("/api/pipeline/gmail/credentials", json={"client_id": CLIENT_ID}, headers=H).status_code == 200
    assert "gmail=reconnected" in callback(c, connect(c, hr["id"]))

    # A cancelled or failed sign-in leaves nothing behind.
    assert "gmail=denied" in c.get("/api/pipeline/gmail/callback", params={"state": connect_own(c)["state"][0],
                                    "error": "access_denied"}, follow_redirects=False).headers["location"]
    assert "gmail=error" in callback(c, connect_own(c, secret="GOCSPX-wrong-secret")["state"][0], "good:new@infra.example.com")
    assert pending_rows() == 0 and len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == count + 1
    # So does a sign-in that is never finished.
    with session_scope() as db:
        db.add(MailConnection(status="pending", enabled=True, client_id=OWN_ID, client_secret_enc="x",
                              created_at=datetime.now(timezone.utc) - timedelta(hours=1)))
    assert pending_rows() == 1
    connect(c)
    assert pending_rows() == 0

    # Moving a mailbox to its own app: only that mailbox signs in again.
    app_url = f"/api/pipeline/gmail/mailboxes/{hr['id']}/google-app"
    assert c.put(app_url, json={"client_id": OWN_ID}, headers=H).status_code == 400            # the secret is needed
    g = {m["email"]: m for m in c.put(app_url, json={"client_id": OWN_ID, "client_secret": OWN_SECRET}, headers=H).json()["mailboxes"]}
    assert g[HR]["own_app"] and not g[HR]["connected"] and "Reconnect" in g[HR]["last_error"] and g[INFRA]["connected"]
    q = parse_qs(urlparse(c.post(url, json={"mailbox_id": hr["id"]}, headers=H).json()["auth_url"]).query)
    assert q["client_id"] == [OWN_ID]
    assert "gmail=reconnected" in callback(c, connect(c, hr["id"]))
    assert google.issued_by[HR] == OWN_ID
    expire_token(hr["id"])
    assert poll() is not None and mailbox(c)["status"] == "connected"
    # A new secret for the same Client ID keeps the mailbox connected.
    assert c.put(app_url, json={"client_id": OWN_ID, "client_secret": OWN_SECRET}, headers=H).status_code == 200
    assert mailbox(c)["connected"]
    # Back to the shared app: reconnect.
    m = {x["email"]: x for x in c.put(app_url, json={"client_id": None}, headers=H).json()["mailboxes"]}[HR]
    assert not m["own_app"] and not m["connected"] and m["client_id"] is None
    assert "gmail=reconnected" in callback(c, connect(c, hr["id"]))
    assert google.issued_by[HR] == CLIENT_ID and mailbox(c)["connected"]

    # Adding, with its own app, an address that is already a mailbox reconnects it with that app: no duplicate.
    assert "gmail=reconnected" in callback(c, connect_own(c)["state"][0])
    assert mailbox(c)["own_app"] and mailbox(c)["id"] == hr["id"] and pending_rows() == 0
    assert len(c.get("/api/pipeline/gmail").json()["mailboxes"]) == count + 1
    # And adding it with the shared app moves it back.
    assert "gmail=reconnected" in callback(c, connect(c))
    assert not mailbox(c)["own_app"] and google.issued_by[HR] == CLIENT_ID

    # Viewers see which app a mailbox uses, never its Client ID, and cannot change it.
    v = TestClient(c.app)
    assert v.post("/api/auth/login", json={"email": "viewer@example.com", "password": "correct-horse-42"}, headers=H).status_code == 200
    vm = next(m for m in v.get("/api/pipeline/gmail").json()["mailboxes"] if m["email"] == INFRA)
    assert vm["own_app"] and vm["client_id"] is None
    assert v.put(app_url, json={"client_id": None}, headers=H).status_code == 403
    assert v.post(url, json={"client_id": OWN_ID, "client_secret": OWN_SECRET}, headers=H).status_code == 403


def test_deleting_a_candidate_erases_their_email_records(ctx):
    c, _, _ = ctx
    sam = next(i for i in cvs(c)["items"] if i["filename"] == "Sam_Okafor_CV.docx")
    assert c.delete(f"/api/candidates/{sam['candidate_id']}", headers=H).status_code == 200
    assert all(i["filename"] != "Sam_Okafor_CV.docx" for i in cvs(c)["items"])
    with engine.connect() as conn:
        row = conn.execute(text("SELECT from_address, subject FROM mail_messages WHERE subject IS NULL "
                                "AND note LIKE 'Removed%'")).first()
        assert row is not None
        assert conn.execute(text("SELECT COUNT(*) FROM candidate_job_scores WHERE candidate_id = :c"),
                            {"c": sam["candidate_id"]}).scalar() == 0
