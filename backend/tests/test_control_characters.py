"""NUL and other control characters never reach PostgreSQL, and internal errors are not shown to users."""

from sqlalchemy.exc import DataError

from app.ai.provider import clean_json, clean_text_value
from app.mail.parse import parse_raw
from app.processing.text_extraction import clean_text
from app.worker.runner import _classify


def test_ai_output_is_cleaned_recursively():
    raw = {"skills": [{"name": "SEO\u0000", "evidence": "Social Media Marketing \u0000 and \x07 more"}],
           "summary": "Line one\nLine\ttwo\x1f", "key\u0000": 3, "flag": True, "n": None}
    assert clean_json(raw) == {"skills": [{"name": "SEO", "evidence": "Social Media Marketing  and  more"}],
                               "summary": "Line one\nLine\ttwo", "key": 3, "flag": True, "n": None}
    assert clean_text_value("a\x00b\r\nc") == "ab\r\nc"  # only control characters go; line breaks stay


def test_extracted_text_has_no_control_characters():
    assert clean_text("Name\x00 Surname\x0c\nSkills:\tSEO\x7f") == "Name Surname\nSkills: SEO"


def test_email_headers_and_file_names_are_cleaned():
    raw = (b"From: Mano\x00 Saran <mano@example.com>\r\nSubject: CV\x00 for marketing\r\n"
           b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=XX\r\n\r\n"
           b"--XX\r\nContent-Type: text/plain\r\n\r\nHello\x00 team\r\n"
           b"--XX\r\nContent-Type: application/pdf\r\nContent-Disposition: attachment; filename=\"resume\x00.pdf\"\r\n"
           b"Content-Transfer-Encoding: base64\r\n\r\nJVBERi0=\r\n--XX--\r\n")
    m = parse_raw(raw)
    assert "\x00" not in (m.from_name or "") + m.subject + m.body_text
    assert m.subject == "CV for marketing" and m.attachments[0].filename == "resume.pdf"


def test_unexpected_errors_show_no_internal_details():
    exc = DataError("UPDATE candidate_documents SET extracted_json=...", {"extracted_json": {"cv": {"full_name": "JORDAN MILLS"}}},
                    Exception("unsupported Unicode escape sequence"))
    message, retry = _classify(exc)
    assert retry is True and "DataError" in message and "Retry" in message
    assert "UPDATE" not in message and "JORDAN MILLS" not in message and "extracted_json" not in message
