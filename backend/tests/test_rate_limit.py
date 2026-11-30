# featureos:global-header@1.0.0
"""Rate limiting: the parts that need no database (messages, wait times, policies, the off switch)."""

import pytest

from app.services import rate_limit
from app.services.rate_limit import POLICIES, Policy, RateLimited, message_for, period_text, retry_after_seconds, wait_text


def test_wait_text_rounds_up_and_reads_plainly():
    assert wait_text(1) == "1 second"
    assert wait_text(0.2) == "1 second"
    assert wait_text(45) == "45 seconds"
    assert wait_text(60) == "1 minute"
    assert wait_text(61) == "2 minutes"  # never tells the user to come back too early
    assert wait_text(900) == "15 minutes"
    assert wait_text(3600) == "1 hour"
    assert wait_text(3601) == "2 hours"


def test_period_text():
    assert period_text(3600) == "hour"
    assert period_text(7200) == "2 hours"
    assert period_text(600) == "10 minutes"


def test_retry_after_is_when_enough_old_hits_leave_the_window():
    window = 900
    # (age in seconds, cost), oldest first
    hits = [(800.0, 1), (500.0, 1), (100.0, 1)]
    assert retry_after_seconds(hits, limit=5, window=window, cost=1) == 0  # room left
    assert retry_after_seconds(hits, limit=3, window=window, cost=1) == pytest.approx(100.0)  # the oldest leaves first
    assert retry_after_seconds(hits, limit=3, window=window, cost=2) == pytest.approx(400.0)  # two have to leave
    assert retry_after_seconds([], limit=3, window=window, cost=3) == 0


def test_retry_after_with_weighted_hits():
    # 1000 per hour, 900 used by two uploads; a batch of 300 needs the first upload (600) to leave the window
    hits = [(3000.0, 600), (60.0, 300)]
    assert retry_after_seconds(hits, limit=1000, window=3600, cost=300) == pytest.approx(600.0)
    assert retry_after_seconds(hits, limit=1000, window=3600, cost=100) == 0


def test_messages():
    login = POLICIES["login_account_ip"]
    assert message_for(login, 900) == "Too many sign-in attempts for this account. Try again in 15 minutes"
    upload = POLICIES["cv_upload"]
    assert message_for(upload, 1200, cost=300, remaining=100) == (
        "Only 100 more CVs can be sent right now, and this has 300. Send fewer, or try again in 20 minutes")
    assert message_for(upload, 1200, cost=1, remaining=0) == "Too many CV uploads. Try again in 20 minutes"
    assert message_for(upload, 3600, cost=5000) == "At most 1000 CVs are allowed per hour. Send fewer at once"
    for p in POLICIES.values():  # no trailing period and no exclamation marks in interface text
        m = message_for(p, 30)
        assert not m.endswith(".") and "!" not in m and "\u2014" not in m


def test_policies_are_sane():
    for name, p in POLICIES.items():
        assert p.name == name and p.limit >= 1 and 10 <= p.window <= rate_limit.RETENTION_SECONDS
    # The hourly CV allowance must fit the largest batch the super admin can allow (settings: up to 1000 files)
    assert POLICIES["cv_upload"].limit >= 1000
    # Sign-in: the per-address-and-account limit is the tightest, the per-network one the loosest
    assert POLICIES["login_account_ip"].limit < POLICIES["login_account"].limit < POLICIES["login_ip"].limit


def test_cost_over_the_limit_is_refused_without_a_database(monkeypatch):
    monkeypatch.setattr(rate_limit, "enabled", lambda: True)
    with pytest.raises(RateLimited) as e:
        rate_limit.take([("cv_upload", "1", 1001)])
    assert e.value.retry_after == 3600 and "At most 1000 CVs" in str(e.value)
    with pytest.raises(ValueError):
        rate_limit.take([("ai_summary", "1", 0)])


def test_switched_off_records_nothing(monkeypatch):
    monkeypatch.setattr(rate_limit, "enabled", lambda: False)
    assert rate_limit.take([("login_ip", "1.2.3.4", 1)]) == []
    rate_limit.enforce("ai_summary", 1)  # no database touched, no error


def test_http_error_carries_retry_after():
    exc = RateLimited(Policy("x", 1, 60, "tries"), 42)
    err = rate_limit.http_error(exc)
    assert err.status_code == 429 and err.headers == {"Retry-After": "42"} and err.detail == "Too many tries. Try again in 42 seconds"


def test_long_keys_are_clipped():
    assert len(rate_limit._clip("x" * 1000)) == rate_limit.MAX_KEY_LENGTH
    assert rate_limit._clip("") == "unknown"
    assert rate_limit.login_key("a@b.c", None) == "a@b.c|unknown"
