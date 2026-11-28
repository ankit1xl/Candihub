"""Helpers shared by the list endpoints (no database needed)."""

import pytest
from fastapi import HTTPException

from app.api.listing import csv_values, like, period_start, search_text


def test_like_matches_wildcards_literally():
    assert like("50%") == r"%50\%%"
    assert like("first_name") == r"%first\_name%"
    assert like("a\\b") == r"%a\\b%"
    assert like("  padded ") == "%padded%"


def test_search_text_ignores_blank_input():
    assert search_text(None) is None
    assert search_text("   ") is None
    assert search_text(" python ") == "python"


def test_csv_values_rejects_unknown_values():
    assert csv_values(None, ("a", "b"), "status") == []
    assert csv_values("b, a,,b", ("a", "b"), "status") == ["b", "a"]
    with pytest.raises(HTTPException) as e:
        csv_values("a,zzz", ("a", "b"), "status")
    assert e.value.status_code == 400 and "zzz" in e.value.detail


def test_period_start():
    assert period_start(None) is None and period_start("all") is None
    assert period_start("7d") is not None
    with pytest.raises(HTTPException):
        period_start("1y")
