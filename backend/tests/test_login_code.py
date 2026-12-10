# featureos:sign-in-code@1.0.0 featureos:multi-smtp@1.0.0
"""Sign in with an email code, and outgoing email: the parts that need no database."""

import re

import pytest

from app.services import login_code, mailer
from app.services.login_code import LoginCodeError


def test_codes_are_six_digits_from_a_secure_source(monkeypatch):
    seen = {login_code.mint() for _ in range(2000)}
    assert all(re.fullmatch(r"[0-9]{6}", c) for c in seen)
    assert len(seen) > 1900  # spread over the whole range, not a short cycle
    monkeypatch.setattr(login_code.secrets, "randbelow", lambda n: 42)
    assert login_code.mint() == "000042"  # leading zeros are kept


def test_codes_are_stored_as_sha256():
    h = login_code.hash_code("048213")
    assert re.fullmatch(r"[0-9a-f]{64}", h) and "048213" not in h
    assert h == login_code.hash_code("048213") != login_code.hash_code("048214")


def test_email_is_trimmed_and_lower_cased():
    assert login_code.validate_email("  Alex.Morgan@Example.COM ") == "alex.morgan@example.com"
    for bad in ("", "alex", "alex@", "@example.com", "alex@example", "a b@example.com", "x" * 330 + "@example.com"):
        with pytest.raises(LoginCodeError) as e:
            login_code.validate_email(bad)
        assert e.value.status == 400 and e.value.message == "Enter a valid email address."


def test_code_must_be_exactly_six_digits():
    assert login_code.validate_code(" 048213 ") == "048213"
    for bad in ("", "12345", "1234567", "12a456", "12 456", "١٢٣٤٥٦"):
        with pytest.raises(LoginCodeError) as e:
            login_code.validate_code(bad)
        assert e.value.message == "Enter the 6-digit code from your email."


def test_messages_match_the_specification():
    assert login_code.INVALID == "That code is not right, or it has expired. Check the latest email or request a new code."
    assert login_code.EXHAUSTED == "Too many incorrect codes. Request a new one."
    for m in (login_code.INVALID, login_code.EXHAUSTED, login_code.HOURLY, login_code.UNAVAILABLE):
        assert "\u2014" not in m and "!" not in m  # no em dashes, no exclamation marks


# ---------------------------------------------------------------- outgoing email settings
@pytest.fixture
def production(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "environment", "production")


GOOD = {"host": "smtp.example.com", "port": 587, "security": "starttls", "username": "mailer@example.com",
        "password": "app-password", "from_email": "No-Reply@Example.com", "from_name": "Candihub"}


def test_mail_settings_are_validated(production):
    cfg = mailer._clean(GOOD, None)
    assert cfg.host == "smtp.example.com" and cfg.from_email == "no-reply@example.com" and cfg.password == "app-password"
    bad = [
        ({"host": "https://smtp.example.com"}, "host name"),
        ({"host": "smtp example.com"}, "host name"),
        ({"security": "plain"}, "secure the connection"),
        ({"security": "none"}, "only allowed in development"),
        ({"port": 70000}, "between 1 and 65535"),
        ({"port": "abc"}, "must be a number"),
        ({"password": None}, "Enter the password"),
        ({"from_email": "not-an-address"}, "address emails are sent from"),
    ]
    for patch, words in bad:
        with pytest.raises(mailer.MailError) as e:
            mailer._clean({**GOOD, **patch}, None)
        assert words in str(e.value), (patch, str(e.value))


def test_a_saved_password_is_kept_when_the_field_is_left_empty(production):
    assert mailer._clean({**GOOD, "password": ""}, "saved-secret").password == "saved-secret"


def test_header_injection_in_the_sender_name_is_neutralised(production):
    cfg = mailer._clean({**GOOD, "from_name": "Candihub\r\nBcc: victim@example.com"}, None)
    assert "\n" not in cfg.from_name and "\r" not in cfg.from_name
    msg = mailer.build_message(cfg, "alex@example.com", "Subject", "text", "<p>html</p>")
    assert msg["Bcc"] is None and msg["To"] == "alex@example.com"


def test_unencrypted_smtp_is_allowed_in_development_only():
    assert mailer._clean({**GOOD, "security": "none", "port": 1025, "username": "", "password": ""}, None).security == "none"


def test_messages_carry_text_and_html_and_mark_themselves_automatic(production):
    cfg = mailer._clean(GOOD, None)
    msg = mailer.build_message(cfg, "alex@example.com", "123456 is your Candihub sign-in code", "Code 123456", "<p>Code</p>")
    assert msg["From"] == "Candihub <no-reply@example.com>" and msg["Auto-Submitted"] == "auto-generated"
    assert {p.get_content_type() for p in msg.iter_parts()} == {"text/plain", "text/html"}


def test_layout_escapes_what_it_is_given():
    html = mailer.layout("<script>", "<p>body</p>", "reason <b>", "pre <x>")
    assert "<script>" not in html and "&lt;script&gt;" in html and "reason &lt;b&gt;" in html


def test_background_sends_never_raise(monkeypatch):
    import threading

    done = threading.Event()
    errors = []
    monkeypatch.setattr(mailer, "servers", lambda: [])  # nothing set up

    def failed(exc):
        errors.append(str(exc))
        done.set()

    mailer.send_detached("alex@example.com", "Subject", "text", "<p>html</p>", on_failure=failed)
    assert done.wait(5) and "No outgoing mail server" in errors[0]
