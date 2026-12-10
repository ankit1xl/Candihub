# featureos:scheduled-reports-module@1.0.10
"""Scheduled reports send files with their email: attachments on the message, through the pool, and send_report.
A stand-in transport captures the message; no database and no network."""

import pytest

from app.services import email_kinds, mailer


def _server(i):
    return mailer.SmtpConfig(f"smtp{i}.example.com", 587, "starttls", f"user{i}@example.com", f"password-{i}",
                             f"no-reply{i}@example.com", "Candihub", id=i, name=f"Server {i}")


@pytest.fixture
def box(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "servers", lambda: [_server(1)])
    monkeypatch.setattr(mailer, "record_health", lambda sid, f: None)
    monkeypatch.setattr(mailer, "_record_events", lambda evs: None)
    mailer.set_transport(lambda cfg, msg: sent.append(msg))
    yield sent
    mailer.set_transport(None)


PDF = mailer.Attachment("acme-weekly-report-2026-11-18.pdf", b"%PDF-1.7 test", "application/pdf")
XLSX = mailer.Attachment("acme-weekly-report-2026-11-18.xlsx", b"PK\x03\x04 test",
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def test_a_message_without_attachments_is_unchanged():
    msg = mailer.build_message(_server(1), "ada@example.com", "Subject", "text", "<p>html</p>")
    assert msg.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in msg.iter_parts()] == ["text/plain", "text/html"]


def test_attachments_follow_the_text_and_html():
    msg = mailer.build_message(_server(1), "ada@example.com", "Subject", "text", "<p>html</p>", [PDF, XLSX])
    assert msg.get_content_type() == "multipart/mixed"
    body = msg.get_body(("html", "plain"))
    assert body is not None and body.get_content_type() == "text/html"
    files = list(msg.iter_attachments())
    assert [f.get_filename() for f in files] == [PDF.filename, XLSX.filename]
    assert [f.get_content_type() for f in files] == [PDF.mime_type, XLSX.mime_type]
    assert files[0].get_content() == PDF.content and files[1].get_content() == XLSX.content


def test_send_report_delivers_through_the_pool_with_its_files(box):
    used = mailer.send_report("ada@example.com", "Weekly report", "text", "<p>html</p>", [PDF])
    assert used.id == 1 and len(box) == 1
    assert [f.get_filename() for f in box[0].iter_attachments()] == [PDF.filename]
    assert box[0]["To"] == "ada@example.com"


def test_deliver_keeps_its_four_argument_form(box):
    mailer.deliver("ada@example.com", "Hi", "t", "<p>h</p>")
    assert list(box[0].iter_attachments()) == []


@pytest.mark.parametrize("name", ["", "a\r\nb.pdf", 'a".pdf', "../a.pdf", "a\\b.pdf"])
def test_an_attachment_needs_a_plain_name(name):
    with pytest.raises(ValueError):
        mailer.Attachment(name, b"x", "application/pdf")


def test_an_attachment_type_is_type_and_subtype():
    with pytest.raises(ValueError):
        mailer.Attachment("a.pdf", b"x", "pdf")


def test_report_emails_are_listed_as_left_out_of_email_settings():
    assert "report.recipient" in email_kinds.LEFT_OUT
