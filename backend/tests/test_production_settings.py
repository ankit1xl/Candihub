"""Production is the default, with HTTPS-only cookies, and unsafe production settings stop the start."""

import pytest

from app.config import Settings
from app.main import check_production_settings

GOOD_SECRET = "x" * 48


def settings(**over) -> Settings:
    # _env_file=None: only what is passed here (and the process environment) counts, not backend/.env.
    # The test suite itself runs as development (conftest), so production is stated here explicitly.
    base = {"environment": "production", "cookie_secure": True, "jwt_secret": GOOD_SECRET,
            "public_app_url": "https://ats.example.com"}
    return Settings(_env_file=None, **(base | over))


def test_defaults_are_production_with_secure_cookies(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    s = Settings(_env_file=None)
    assert s.environment == "production" and s.cookie_secure is True


def test_production_accepts_a_sound_setup():
    check_production_settings(settings())
    check_production_settings(settings(public_app_url="http://localhost:5173"))  # browsers allow Secure cookies here


@pytest.mark.parametrize("secret", ["change-me-in-production", "short-but-16-chars-x"])
def test_production_needs_a_real_jwt_secret(secret):
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        check_production_settings(settings(jwt_secret=secret))


def test_secure_cookies_need_https():
    with pytest.raises(RuntimeError, match="needs HTTPS"):
        check_production_settings(settings(public_app_url="http://ats.example.com"))
    # An explicit COOKIE_SECURE=false (e.g. a trusted network without HTTPS) is the operator's choice.
    check_production_settings(settings(public_app_url="http://10.0.0.5:8000", cookie_secure=False))


def test_development_skips_the_checks():
    check_production_settings(settings(environment="development", jwt_secret="change-me-in-production",
                                       public_app_url="http://192.168.1.20:5173"))
