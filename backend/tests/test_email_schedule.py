# featureos:mail-summary@1.0.0
"""Summary schedules (no database): the shared cases the screen also checks, words, zones and validation.

frontend/src/lib/emailSchedule.vectors.json is read by this file and by frontend/src/lib/emailSchedule.test.ts, so
the "Next summaries" the schedule dialog shows are the times the server uses. Regenerate it from this module rather
than editing it by hand.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import email_schedule as es
from app.services.email_schedule import MESSAGES, Schedule, canonical, clock, next_run, next_runs, schedule_errors, valid_zone, words

VECTORS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "emailSchedule.vectors.json"
if not VECTORS.parent.is_dir():  # a backend-only checkout (for example a server image) has no frontend
    pytest.skip("the frontend is not in this checkout", allow_module_level=True)
DATA = json.loads(VECTORS.read_text(encoding="utf-8"))


def at(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def sched(raw: dict) -> Schedule:
    return Schedule(raw["frequency"], raw["everyHours"], raw["timeOfDay"], tuple(raw["weekdays"]))


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["name"] for c in DATA["cases"]])
def test_shared_case(case):
    runs = next_runs(sched(case["schedule"]), case["zone"], at(case["after"]), case["count"])
    assert runs == [at(r) for r in case["runs"]]
    assert all(r.tzinfo is not None and r.utcoffset() == timedelta(0) for r in runs)
    assert words(sched(case["schedule"])) == case["words"]


@pytest.mark.parametrize("item", DATA["words"], ids=[w["words"] for w in DATA["words"]])
def test_shared_words(item):
    assert words(sched(item["schedule"])) == item["words"]


def test_shared_clock_and_names():
    for t, text in DATA["clock"]:
        assert clock(t) == text
    assert DATA["renamed"] == es.RENAMED


def test_cases_cover_what_the_spec_asks_for():
    names = "\n".join(c["name"] for c in DATA["cases"])
    for n in es.EVERY_HOURS:
        assert f"every {n} hours" in names
    for word in ("Asia/Calcutta", "hourly", "Mon+Fri", "no day", "skipped hour", "doubled hour", "London", "Lord Howe"):
        assert word in names


def test_next_run_and_aware_times():
    s = Schedule()
    assert next_run(s, "Asia/Kolkata", at("2026-12-09T10:12:00Z")) == at("2026-12-09T12:30:00Z")
    assert next_run(Schedule("WEEKLY", 4, "09:00", ()), "UTC", at("2026-12-09T10:12:00Z")) is None
    with pytest.raises(ValueError):
        next_runs(s, "UTC", datetime(2026, 12, 9, 10, 0))


def test_daily_time_stays_on_the_wall_clock_through_daylight_saving():
    runs = next_runs(Schedule(time_of_day="18:00"), "Europe/London", at("2026-03-27T12:00:00Z"), 4)
    assert [r.astimezone(es.zone("Europe/London")).strftime("%H:%M") for r in runs] == ["18:00"] * 4


def test_canonical_and_valid_zone():
    assert canonical("Asia/Calcutta") == "Asia/Kolkata"
    assert canonical("Europe/Kiev") == "Europe/Kyiv"
    assert canonical("Etc/UTC") == "UTC"
    assert canonical("Asia/Kolkata") == "Asia/Kolkata"
    for z in ("Asia/Kolkata", "Asia/Calcutta", "UTC", "Etc/UTC", "America/Argentina/Buenos_Aires", "Australia/Lord_Howe"):
        assert valid_zone(z), z
    for z in ("", None, 5, "localtime", "Factory", "Mars/Olympus", "../etc/passwd", "x" * 65, "C:\\Windows"):
        assert not valid_zone(z), z


GOOD = {"frequency": "DAILY", "everyHours": 4, "timeOfDay": "18:00", "weekdays": [1, 2, 3, 4, 5]}


def test_schedule_errors_accepts_a_good_schedule():
    assert schedule_errors(GOOD, True) == {}
    assert schedule_errors({**GOOD, "frequency": "WEEKLY", "weekdays": [7]}, True) == {}
    assert schedule_errors({**GOOD, "timeOfDay": "00:45"}, True) == {}


@pytest.mark.parametrize("field,value", [
    ("frequency", "MONTHLY"), ("frequency", None),
    ("everyHours", 5), ("everyHours", True), ("everyHours", "4"), ("everyHours", None),
    ("timeOfDay", "18:10"), ("timeOfDay", "24:00"), ("timeOfDay", "6:00"), ("timeOfDay", 1800), ("timeOfDay", "18:00 "),
    ("weekdays", [0]), ("weekdays", [8]), ("weekdays", [1, 1]), ("weekdays", "1,2"), ("weekdays", [True]), ("weekdays", None),
])
def test_schedule_errors_names_the_field(field, value):
    assert schedule_errors({**GOOD, field: value}, True) == {field: MESSAGES[field]}


def test_no_day_is_an_error_only_for_a_weekly_summary():
    weekly = {**GOOD, "frequency": "WEEKLY", "weekdays": []}
    assert schedule_errors(weekly, True) == {"weekdays": "Choose at least one day."}
    assert schedule_errors(weekly, False) == {}
    assert schedule_errors({**GOOD, "weekdays": []}, True) == {}


def test_messages_are_plain():
    assert MESSAGES["weekdays"] == "Choose at least one day."
    assert MESSAGES["everyHours"] == "Choose 2, 3, 4, 6, 8 or 12 hours."
    assert all(m.endswith(".") for m in MESSAGES.values())


def test_vectors_are_utc_iso():
    for c in DATA["cases"]:
        for r in c["runs"] + [c["after"]]:
            assert r.endswith("Z") and at(r).tzinfo == timezone.utc
