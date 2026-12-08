"""E-mail parsing, credential encryption and the Gmail/OAuth client (Google mocked with httpx.MockTransport)."""

import base64
from email.message import EmailMessage
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.mail import gmail
from app.mail.parse import parse_raw
from app.services import crypto


# ---------------------------------------------------------------- parsing
def _email(subject="Application for Data Analyst", sender="Rahul Verma <rahul@example.com>") -> EmailMessage:
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "hr@company.example.com"
    m["Subject"] = subject
    m.set_content("Dear HR,\nPlease find my resume attached.\nRegards, Rahul")
    return m


def test_parse_attachments_body_and_sender():
    m = _email()
    m.add_attachment(b"%PDF-1.7 fake", maintype="application", subtype="pdf", filename="Rahul_Resume.pdf")
    m.add_attachment(b"\x89PNG\r\n\x1a\n", maintype="image", subtype="png", filename="signature.png")
    p = parse_raw(m.as_bytes())
    assert p.from_address == "rahul@example.com" and p.from_name == "Rahul Verma"
    assert p.subject == "Application for Data Analyst"
    assert "resume attached" in p.body_text
    assert [(a.filename, a.content_type) for a in p.attachments] == [("Rahul_Resume.pdf", "application/pdf"),
                                                                       ("signature.png", "image/png")]
    assert p.attachments[0].data == b"%PDF-1.7 fake"


def test_parse_forwarded_email_attachments():
    inner = _email(subject="My CV", sender="candidate@example.com")
    inner.add_attachment(b"PK\x03\x04docx", maintype="application",
                         subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename="cv.docx")
    outer = _email(subject="Fwd: My CV", sender="Recruiter <recruiter@agency.example.com>")
    outer.add_attachment(inner)
    p = parse_raw(outer.as_bytes())
    assert [a.filename for a in p.attachments] == ["cv.docx"]
    assert p.attachments[0].data == b"PK\x03\x04docx"


def test_parse_non_ascii_file_name_and_html_body():
    m = EmailMessage()
    m["From"] = "José <jose@example.com>"
    m["Subject"] = "Candidatura \u2014 Résumé"
    m.add_alternative("<html><body><p>Hola,&nbsp;adjunto mi <b>CV</b></p><script>x()</script></body></html>", subtype="html")
    m.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="Résumé José.pdf")
    p = parse_raw(m.as_bytes())
    assert p.attachments[0].filename == "Résumé José.pdf"
    assert p.subject == "Candidatura \u2014 Résumé"
    assert "adjunto mi CV" in p.body_text and "x()" not in p.body_text


def test_parse_garbage_does_not_crash():
    p = parse_raw(b"this is not an e-mail at all")
    assert p.attachments == [] and p.from_address is None


# ---------------------------------------------------------------- encryption
def test_encrypt_roundtrip_and_tamper_detection():
    token = crypto.encrypt("1//refresh-token-value")
    assert "refresh-token-value" not in token
    assert crypto.decrypt(token) == "1//refresh-token-value"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(token[:-4] + "AAAA")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("not-a-token")


# ---------------------------------------------------------------- Gmail / OAuth client
@pytest.fixture
def google():
    calls: list[httpx.Request] = []
    state = {"handler": None}

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return state["handler"](request)

    gmail.set_transport(httpx.MockTransport(handle))
    yield calls, state
    gmail.set_transport(None)


def test_authorization_url_requests_offline_read_and_send_access():
    url = gmail.authorization_url("123-abc.apps.googleusercontent.com", "STATE")
    q = parse_qs(urlparse(url).query)
    assert url.startswith(gmail.AUTH_URL)
    # Google's account picker (several mailboxes) and consent every time (a refresh token is always issued).
    # Read the inbox; send only rejection e-mails.
    assert q["scope"] == [f"{gmail.SCOPE} {gmail.SEND_SCOPE}"] and q["access_type"] == ["offline"] and q["prompt"] == ["select_account consent"]
    assert q["state"] == ["STATE"] and q["redirect_uri"][0].endswith("/api/pipeline/gmail/callback")
    assert "login_hint" not in q
    # Reconnecting a mailbox preselects its address.
    again = parse_qs(urlparse(gmail.authorization_url("123-abc.apps.googleusercontent.com", "S", "hr@example.com")).query)
    assert again["login_hint"] == ["hr@example.com"]


def test_exchange_and_refresh(google):
    calls, state = google
    state["handler"] = lambda r: httpx.Response(200, json={"access_token": "at", "expires_in": 3599,
                                                           "refresh_token": "rt", "scope": gmail.SCOPE})
    t = gmail.exchange_code("cid", "secret", "code-1")
    assert (t.access_token, t.refresh_token, t.expires_in) == ("at", "rt", 3599)
    body = parse_qs(calls[-1].content.decode())
    assert body["grant_type"] == ["authorization_code"] and body["code"] == ["code-1"]
    assert gmail.refresh_access_token("cid", "secret", "rt") == ("at", 3599)
    assert parse_qs(calls[-1].content.decode())["grant_type"] == ["refresh_token"]


@pytest.mark.parametrize("status,body,exc,retryable", [
    (400, {"error": "invalid_grant"}, gmail.ReauthRequired, False),
    (401, {"error": "invalid_client"}, gmail.GmailError, False),
    (503, {}, gmail.GmailError, True),
])
def test_token_errors(google, status, body, exc, retryable):
    _, state = google
    state["handler"] = lambda r: httpx.Response(status, json=body)
    with pytest.raises(exc) as e:
        gmail.refresh_access_token("cid", "secret", "rt")
    assert e.value.retryable is retryable


def test_network_failure_is_retryable(google):
    _, state = google

    def boom(r):
        raise httpx.ConnectError("down")
    state["handler"] = boom
    with pytest.raises(gmail.GmailError) as e:
        gmail.refresh_access_token("cid", "secret", "rt")
    assert e.value.retryable


def test_api_refreshes_once_on_401_then_succeeds(google):
    calls, state = google
    seen = []

    def handle(r):
        seen.append(r.headers["Authorization"])
        if r.headers["Authorization"] == "Bearer old":
            return httpx.Response(401, json={"error": {"message": "expired"}})
        return httpx.Response(200, json={"emailAddress": "HR@Company.example.com"})
    state["handler"] = handle
    client = gmail.GmailClient(lambda force: "new" if force else "old")
    assert client.profile_email() == "hr@company.example.com"
    assert seen == ["Bearer old", "Bearer new"]


def test_api_permission_and_availability_errors(google):
    _, state = google
    client = gmail.GmailClient(lambda force: "tok")
    state["handler"] = lambda r: httpx.Response(403, json={"error": {"errors": [{"reason": "insufficientPermissions"}]}})
    with pytest.raises(gmail.ReauthRequired):
        client.profile_email()
    state["handler"] = lambda r: httpx.Response(403, json={"error": {"message": "Gmail API has not been used in project 1",
                                                                     "errors": [{"reason": "accessNotConfigured"}]}})
    with pytest.raises(gmail.GmailError, match="not enabled"):
        client.profile_email()
    state["handler"] = lambda r: httpx.Response(429, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}})
    with pytest.raises(gmail.GmailError) as e:
        client.profile_email()
    assert e.value.retryable
    state["handler"] = lambda r: httpx.Response(401, json={})
    with pytest.raises(gmail.ReauthRequired):
        client.profile_email()


def test_list_paginates_and_raw_is_decoded(google):
    _, state = google
    raw = b"From: a@example.com\r\nSubject: hi\r\n\r\nbody"

    def handle(r: httpx.Request):
        if r.url.path.endswith("/messages"):
            page = r.url.params.get("pageToken")
            if page is None:
                return httpx.Response(200, json={"messages": [{"id": "m3"}, {"id": "m2"}], "nextPageToken": "p2"})
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        assert r.url.params["format"] == "raw"
        return httpx.Response(200, json={"id": "m1", "threadId": "t1", "internalDate": "1764200000000",
                                         "raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")})
    state["handler"] = handle
    client = gmail.GmailClient(lambda force: "tok")
    assert client.list_message_ids("has:attachment", 100) == ["m3", "m2", "m1"]
    m = client.get_raw("m1")
    assert m.raw == raw and m.internal_date_ms == 1764200000000 and m.thread_id == "t1"


def test_revoke_never_raises(google):
    _, state = google

    def boom(r):
        raise httpx.ConnectError("down")
    state["handler"] = boom
    gmail.revoke("token")  # no exception
