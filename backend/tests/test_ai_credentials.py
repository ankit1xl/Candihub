"""Checking an API key and endpoint before they are saved (no database)."""

import httpx
import pytest

from app.services import ai_credentials as ac
from app.services.ai_credentials import Credentials, CredentialsError

GOOD = "sk-proj-" + "a" * 40 + "abcd"


@pytest.fixture()
def provider():
    seen = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(str(r.url))
        auth = r.headers.get("Authorization")
        if r.url.host == "down.example.com":
            raise httpx.ConnectError("down")
        if r.url.host == "plain.example.com":
            return httpx.Response(404)
        if auth == "Bearer sk-ratelimited-key-000000000000":
            return httpx.Response(429)
        if auth != f"Bearer {GOOD}":
            return httpx.Response(401, json={"error": {"message": "Incorrect API key provided"}})
        return httpx.Response(200, json={"data": [{"id": "gpt-4.1-mini"}, {"id": "text-embedding-3-small"}]})

    ac.set_transport(httpx.MockTransport(handler))
    yield seen
    ac.set_transport(None)


def test_key_format():
    assert ac.clean_key(f"  {GOOD} ") == GOOD
    for bad in ("", "short", "sk-has spaces in the middle of it", "x" * 301):
        with pytest.raises(CredentialsError):
            ac.clean_key(bad)
    assert ac.key_hint(GOOD) == "sk-…abcd"


def test_endpoint_address():
    assert ac.clean_base_url(None) is None and ac.clean_base_url("  ") is None
    assert ac.clean_base_url("https://api.openai.com/v1/") is None  # OpenAI itself
    assert ac.clean_base_url("https://gateway.example.com/openai/v1/") == "https://gateway.example.com/openai/v1"
    assert ac.clean_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"
    for bad in ("http://gateway.example.com/v1", "ftp://x.example.com", "not a url", "https://" + "a" * 300):
        with pytest.raises(CredentialsError):
            ac.clean_base_url(bad)


def test_check_with_the_provider(provider):
    assert ac.check(Credentials(GOOD, None)) == {"ok": True, "models": 2}
    assert provider[-1] == "https://api.openai.com/v1/models"
    assert ac.check(Credentials(GOOD, "https://gateway.example.com/v1"))["ok"]
    assert provider[-1] == "https://gateway.example.com/v1/models"
    cases = [
        (Credentials("sk-wrong-key-00000000000000000", None), "rejected this API key"),
        (Credentials("sk-ratelimited-key-000000000000", None), "rate limiting"),
        (Credentials(GOOD, "https://down.example.com/v1"), "Could not reach"),
        (Credentials(GOOD, "https://plain.example.com/v1"), "not an OpenAI-compatible endpoint"),
    ]
    for creds, message in cases:
        with pytest.raises(CredentialsError) as e:
            ac.check(creds)
        assert message in str(e.value) and (creds.api_key or "") not in str(e.value)
