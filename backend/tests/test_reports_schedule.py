# featureos:scheduled-reports-module@1.0.10
"""When a scheduled report goes out and which dates it covers (app/reports/schedule.py): the next three sends as real
dates, the wall clock kept through daylight saving, monthly on the 29th-31st, and the closed period before each send
(daily = the day before, weekly = the Monday-Sunday before, monthly = the month before). No database."""

from datetime import datetime, timedelta, timezone

import pytest

from app.reports.model import ScheduleDef
from app.reports.schedule import (date_display, latest_slot, next_run, next_runs, period_between, period_for,
                                  preview_period, previous_period, range_label, when_display, zone_label)

UTC = timezone.utc


def at(*a):
    return datetime(*a, tzinfo=UTC)


def sched(cadence="weekly", weekdays=(1,), month_day=1, time="09:00", zone="Asia/Kolkata"):
    return ScheduleDef(cadence=cadence, weekdays=list(weekdays), month_day=month_day, time=time, zone=zone)


# ---------------------------------------------------------------- next sends
def test_weekly_monday_nine_in_kolkata_gives_three_mondays():
    runs = next_runs(sched(), at(2026, 11, 18, 12, 0))  # a Wednesday
    assert runs == [at(2026, 11, 23, 3, 30), at(2026, 11, 30, 3, 30), at(2026, 12, 7, 3, 30)]


def test_three_runs_are_always_three():
    for cadence, days in (("daily", (1, 2, 3, 4, 5)), ("weekly", (5,)), ("monthly", ())):
        assert len(next_runs(sched(cadence, days, month_day=31), at(2026, 1, 1))) == 3


def test_daily_goes_only_on_the_ticked_days():
    runs = next_runs(sched("daily", (1, 2, 3, 4, 5), zone="UTC"), at(2026, 11, 20, 10, 0), 3)  # Friday after 9:00
    assert [r.isoweekday() for r in runs] == [1, 2, 3]
    assert runs[0] == at(2026, 11, 23, 9, 0)


def test_daily_or_weekly_with_no_day_has_no_send():
    assert next_runs(sched("daily", ()), at(2026, 1, 1)) == []
    assert next_runs(sched("weekly", ()), at(2026, 1, 1)) == []
    assert next_run(sched("daily", ()), at(2026, 1, 1)) is None


def test_strictly_after():
    s = sched(zone="UTC")
    assert next_run(s, at(2026, 11, 23, 9, 0)) == at(2026, 11, 30, 9, 0)
    assert next_run(s, at(2026, 11, 23, 8, 59)) == at(2026, 11, 23, 9, 0)


@pytest.mark.parametrize("day,expected", [
    (31, [(2027, 1, 31), (2027, 2, 28), (2027, 3, 31), (2027, 4, 30)]),
    (30, [(2027, 1, 30), (2027, 2, 28), (2027, 3, 30), (2027, 4, 30)]),
    (29, [(2028, 1, 29), (2028, 2, 29), (2028, 3, 29), (2028, 4, 29)]),
])
def test_monthly_on_29_to_31_uses_the_last_day_of_a_shorter_month(day, expected):
    year = expected[0][0]
    runs = next_runs(sched("monthly", month_day=day, zone="UTC"), at(year - 1, 12, 31, 12, 0), 4)
    assert [(r.year, r.month, r.day) for r in runs] == expected


def test_the_wall_clock_holds_through_daylight_saving():
    s = sched("daily", range(1, 8), time="09:00", zone="Europe/London")
    runs = next_runs(s, at(2026, 3, 27, 12, 0), 3)  # BST starts on Sunday 29 March 2026
    assert runs == [at(2026, 3, 28, 9, 0), at(2026, 3, 29, 8, 0), at(2026, 3, 30, 8, 0)]


def test_a_skipped_time_runs_at_the_first_minute_after_it():
    s = sched("daily", range(1, 8), time="02:30", zone="America/New_York")
    runs = next_runs(s, at(2026, 3, 7, 12, 0), 2)  # 8 March 2026: 2:00 → 3:00
    assert runs[0] == at(2026, 3, 8, 7, 0)  # 3:00 EDT
    assert runs[1] == at(2026, 3, 9, 6, 30)


def test_a_time_that_happens_twice_runs_once():
    s = sched("daily", range(1, 8), time="01:30", zone="Europe/London")
    runs = next_runs(s, at(2026, 10, 24, 12, 0), 2)  # 25 October 2026: 2:00 BST → 1:00 GMT
    assert runs == [at(2026, 10, 25, 0, 30), at(2026, 10, 26, 1, 30)]


def test_latest_slot_sends_only_the_newest_missed_one():
    s = sched("daily", range(1, 8), zone="UTC")
    assert latest_slot(s, at(2026, 11, 10, 9, 0), at(2026, 11, 13, 10, 0)) == at(2026, 11, 13, 9, 0)
    assert latest_slot(s, at(2026, 11, 13, 9, 0), at(2026, 11, 13, 9, 0, 30)) == at(2026, 11, 13, 9, 0)
    assert latest_slot(s, at(2026, 11, 14, 9, 0), at(2026, 11, 13, 9, 0)) is None


# ---------------------------------------------------------------- periods
def test_daily_covers_the_previous_calendar_day_in_the_report_zone():
    p = period_for("daily", at(2026, 11, 18, 3, 30), "Asia/Kolkata")
    assert p.label == "Tue 17 Nov 2026"
    assert datetime.fromisoformat(p.start) == at(2026, 11, 16, 18, 30)
    assert datetime.fromisoformat(p.end) == at(2026, 11, 17, 18, 30)
    assert p.zone == "Asia/Kolkata" and p.zone_label == "Asia/Kolkata (GMT+5:30)"


@pytest.mark.parametrize("due", [at(2026, 11, 16, 3, 30), at(2026, 11, 18, 3, 30), at(2026, 11, 22, 18, 0)])
def test_weekly_covers_the_previous_monday_to_sunday(due):
    p = period_for("weekly", due, "Asia/Kolkata")
    assert p.label == "9–15 Nov 2026"
    assert datetime.fromisoformat(p.start) == at(2026, 11, 8, 18, 30)
    assert datetime.fromisoformat(p.end) == at(2026, 11, 15, 18, 30)


def test_monthly_covers_the_previous_calendar_month():
    assert period_for("monthly", at(2026, 12, 1, 3, 30), "Asia/Kolkata").label == "November 2026"
    p = period_for("monthly", at(2027, 1, 15, 9, 0), "UTC")
    assert p.label == "December 2026"
    assert (datetime.fromisoformat(p.start), datetime.fromisoformat(p.end)) == (at(2026, 12, 1), at(2027, 1, 1))


def test_two_sends_for_one_slot_cover_the_same_dates():
    a = period_for("weekly", at(2026, 11, 16, 3, 30), "Asia/Kolkata")
    b = period_for("weekly", at(2026, 11, 16, 3, 31), "Asia/Kolkata")
    assert a == b


def test_a_week_across_the_clock_change_is_seven_local_days():
    p = period_for("weekly", at(2026, 10, 26, 9, 0), "Europe/London")
    assert p.label == "19–25 Oct 2026"
    start, end = datetime.fromisoformat(p.start), datetime.fromisoformat(p.end)
    assert (start, end) == (at(2026, 10, 18, 23, 0), at(2026, 10, 26, 0, 0))
    assert end - start == timedelta(days=7, hours=1)


def test_previous_period_is_the_same_kind_immediately_before():
    week = period_for("weekly", at(2026, 11, 16, 3, 30), "Asia/Kolkata")
    assert previous_period(week, "weekly").label == "2–8 Nov 2026"
    assert previous_period(week, "weekly").end == week.start
    month = period_for("monthly", at(2026, 3, 2), "UTC")
    assert month.label == "February 2026"
    assert previous_period(month, "monthly").label == "January 2026"
    day = period_for("daily", at(2026, 1, 1, 12), "UTC")
    assert day.label == "Wed 31 Dec 2025"
    assert previous_period(day, "daily").label == "Tue 30 Dec 2025"


def test_period_labels_across_months_and_years():
    from datetime import date

    assert range_label(date(2026, 9, 29), date(2026, 10, 5)) == "29 Sep – 5 Oct 2026"
    assert range_label(date(2025, 12, 29), date(2026, 1, 4)) == "29 Dec 2025 – 4 Jan 2026"
    assert period_for("weekly", at(2026, 1, 5, 9), "UTC").label == "29 Dec 2025 – 4 Jan 2026"


def test_a_stored_run_rebuilds_the_same_period():
    for cadence, due in (("daily", at(2026, 11, 18, 3, 30)), ("weekly", at(2026, 11, 18, 3, 30)),
                         ("monthly", at(2026, 12, 1, 3, 30))):
        p = period_for(cadence, due, "Asia/Kolkata")
        again = period_between(datetime.fromisoformat(p.start), datetime.fromisoformat(p.end), "Asia/Kolkata", cadence)
        assert again == p
        assert period_between(datetime.fromisoformat(p.start), datetime.fromisoformat(p.end), "Asia/Kolkata") == p


def test_preview_shows_the_next_sends_period():
    p, send_at = preview_period(sched(), at(2026, 11, 18, 12, 0))
    assert send_at == at(2026, 11, 23, 3, 30)
    assert p.label == "16–22 Nov 2026"


@pytest.mark.parametrize("zone,when,label", [
    ("Asia/Kolkata", at(2026, 1, 1), "Asia/Kolkata (GMT+5:30)"),
    ("Asia/Calcutta", at(2026, 1, 1), "Asia/Kolkata (GMT+5:30)"),
    ("Asia/Kathmandu", at(2026, 1, 1), "Asia/Kathmandu (GMT+5:45)"),
    ("Europe/London", at(2026, 1, 1), "Europe/London (GMT)"),
    ("Europe/London", at(2026, 7, 1), "Europe/London (GMT+1)"),
    ("America/New_York", at(2026, 7, 1), "America/New_York (GMT-4)"),
    ("UTC", at(2026, 7, 1), "UTC (GMT)"),
])
def test_zone_label(zone, when, label):
    assert zone_label(zone, when) == label


def test_displays():
    assert when_display(at(2026, 12, 14, 3, 30), "Asia/Kolkata") == "Mon 14 Dec 2026, 9:00 AM"
    assert when_display(at(2026, 12, 14, 13, 45), "UTC") == "Mon 14 Dec 2026, 1:45 PM"
    assert date_display(at(2026, 12, 31, 20, 0), "Asia/Kolkata") == "1 Jan 2027"


def test_naive_times_are_refused():
    with pytest.raises(ValueError):
        next_runs(sched(), datetime(2026, 1, 1))
