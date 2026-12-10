# featureos:scheduled-reports-module@1.0.10
"""Signed links of a report e-mail (app/reports/links.py, parts 89-99, 154): one per purpose, run and recipient,
refused by arithmetic when forged or truncated, keyed from the project's secret with a fixed label, no expiry inside,
no address in the link, and built on PUBLIC_APP_URL. No database."""

import hashlib
import hmac
from types import SimpleNamespace

import pytest

from app.reports import links

SECRET = "unit-test-secret-for-report-links-0123456789"


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    s = SimpleNamespace(jwt_secret=SECRET, public_app_url="https://app.example.test/")
    monkeypatch.setattr(links, "get_settings", lambda: s)
    return s


@pytest.mark.parametrize("purpose", ["page", "pdf", "xlsx", "stop"])
def test_round_trip(purpose):
    token = links.mint(purpose, 42, "Ada@Example.com")
    assert links.verify(token) == (purpose, 42, links.recipient_key("ada@example.com"))


def test_the_address_is_never_in_the_link():
    token = links.mint("page", 7, "ada@example.com")
    assert "ada" not in token and "example" not in token
    assert len(links.recipient_key("ada@example.com")) == 16


def test_one_link_per_recipient_per_send_and_purpose():
    a = links.mint("page", 7, "ada@example.com")
    assert a != links.mint("page", 7, "bob@example.com")
    assert a != links.mint("page", 8, "ada@example.com")
    assert a != links.mint("pdf", 7, "ada@example.com")
    assert links.recipient_key(" ADA@example.com ") == links.recipient_key("ada@example.com")


def test_a_token_for_one_purpose_never_names_another():
    purpose, run, rkey, sig = links.mint("page", 7, "ada@example.com").split(".")
    for other in ("pdf", "xlsx", "stop"):
        assert links.verify(f"{other}.{run}.{rkey}.{sig}") is None


def _flip(ch: str) -> str:
    return "B" if ch != "B" else "C"


@pytest.mark.parametrize("change", [
    lambda t: t[:-1] + _flip(t[-1]),                     # signature
    lambda t: t.replace(".7.", ".8.", 1),                # run
    lambda t: t.split(".")[0] + ".7." + "0" * 16 + "." + t.split(".")[3],  # recipient key
    lambda t: t[:-5],                                    # truncated
    lambda t: t + "x",                                   # extended
    lambda t: t.replace(".", "-"),                       # malformed
    lambda t: "page.07." + ".".join(t.split(".")[2:]),   # leading zero
    lambda t: t.upper(),
    lambda t: "",
    lambda t: "a" * 500,
    lambda t: ".".join(t.split(".")[:3]),
])
def test_forged_or_damaged_tokens_are_refused(change):
    token = links.mint("page", 7, "ada@example.com")
    assert links.verify(change(token)) is None


def test_non_text_is_refused():
    assert links.verify(None) is None  # type: ignore[arg-type]
    assert links.verify(123) is None  # type: ignore[arg-type]


def test_the_key_is_derived_from_the_project_secret_with_a_fixed_label(settings):
    token = links.mint("page", 7, "ada@example.com")
    key = hmac.new(SECRET.encode(), b"candihub/scheduled-reports/link-key/v1", hashlib.sha256).digest()
    rkey = hmac.new(key, b"recipient:ada@example.com", hashlib.sha256).hexdigest()[:16]
    assert token.split(".")[2] == rkey
    settings.jwt_secret = "another-secret-entirely-0123456789-abcdef"
    assert links.verify(token) is None  # rotating the secret retires every link


def test_no_expiry_inside_the_token():
    token = links.mint("page", 7, "ada@example.com")
    assert len(token.split(".")) == 4  # purpose, run, recipient, signature: nothing about time


def test_urls_use_the_configured_address_and_the_api_for_files():
    assert links.page_url(7, "ada@example.com").startswith("https://app.example.test/r/page.7.")
    assert links.file_url(7, "ada@example.com", "pdf").startswith("https://app.example.test/api/r/f/pdf.7.")
    assert links.file_url(7, "ada@example.com", "xlsx").startswith("https://app.example.test/api/r/f/xlsx.7.")
    assert links.stop_url(7, "ada@example.com").startswith("https://app.example.test/r/s/stop.7.")
    assert links.sign_in_url() == "https://app.example.test/login"
    with pytest.raises(ValueError):
        links.file_url(7, "ada@example.com", "page")


def test_mint_refuses_nonsense():
    with pytest.raises(ValueError):
        links.mint("open", 7, "ada@example.com")  # type: ignore[arg-type]
    for bad in (0, -1, True):
        with pytest.raises(ValueError):
            links.mint("page", bad, "ada@example.com")
