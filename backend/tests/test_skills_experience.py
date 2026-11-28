"""Unit tests for skill normalization and employment duration calculations."""

from datetime import date

import pytest

from app.processing.experience import Interval, merge_intervals, parse_cv_date, resolve_role_dates, total_months
from app.processing.skills import canonical_name, mentioned_in, related_skills, skill_slug


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("JS", "JavaScript"),
        ("ReactJS", "React"),
        ("React.js", "React"),
        ("Postgres", "PostgreSQL"),
        ("K8s", "Kubernetes"),
        ("Amazon Web Services", "AWS"),
        ("MS Excel", "Microsoft Excel"),
        ("python 3", "Python"),
        ("  Node JS ", "Node.js"),
        ("RESTful APIs", "REST API"),
        ("C#", "C#"),
        ("c++", "C++"),
        ("Python (advanced)", "Python"),
    ],
)
def test_aliases(raw, expected):
    assert canonical_name(raw) == expected


@pytest.mark.parametrize("a,b", [("Java", "JavaScript"), ("MySQL", "PostgreSQL"), ("Flask", "FastAPI"), ("C", "C++"), ("C#", "C++")])
def test_distinct_technologies_never_merge(a, b):
    assert canonical_name(a) != canonical_name(b)


def test_unknown_skill_kept_tidy():
    assert canonical_name("  Quantum Widgets ") == "Quantum Widgets"
    assert canonical_name("") is None


def test_related_but_not_equal():
    assert "FastAPI" in related_skills("Flask")
    assert "Flask" not in related_skills("Flask")


def test_slugs_are_distinct_and_alphanumeric():
    slugs = {skill_slug(s) for s in ["C", "C++", "C#", ".NET", "Node.js", "Java", "JavaScript"]}
    assert len(slugs) == 7
    assert all(s.isalnum() for s in slugs)


def test_mentioned_in_word_boundaries():
    text = "built services in java and c++ with postgres".lower()
    assert mentioned_in(text, "Java")
    assert not mentioned_in(text, "JavaScript")
    assert mentioned_in(text, "C++")
    assert not mentioned_in(text, "C")
    assert mentioned_in(text, "PostgreSQL")  # via alias "postgres"


def test_parse_dates():
    assert parse_cv_date("2022-01").value == date(2022, 1, 1)
    assert parse_cv_date("2019").precision == "year"
    assert parse_cv_date("Present").is_present
    assert parse_cv_date("sometime").value is None
    assert parse_cv_date("2022-13").value is None


def test_inclusive_duration():
    d = resolve_role_dates("2022-01", "2025-12", today=date(2026, 6, 1))
    assert d.duration_months == 48


def test_current_role_uses_today_and_never_future():
    d = resolve_role_dates("2025-01", "present", today=date(2025, 6, 15))
    assert d.is_current and d.duration_months == 6
    future = resolve_role_dates("2025-01", "2027-01", today=date(2025, 6, 15))
    assert future.duration_months == 6


def test_unknown_dates():
    d = resolve_role_dates(None, "2020-01", today=date(2025, 1, 1))
    assert d.duration_months is None and d.date_precision == "unknown"


def test_merge_overlaps_and_adjacent():
    ivs = [Interval(0, 11), Interval(6, 17), Interval(18, 23), Interval(40, 41)]
    assert merge_intervals(ivs) == [Interval(0, 23), Interval(40, 41)]
    assert total_months(ivs) == 26
