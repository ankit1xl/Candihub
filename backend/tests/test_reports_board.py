# featureos:scheduled-reports-module@1.0.10
"""The Summary board's content without a database (parts 78, 80, 88, 107): the funnel's subsets and its biggest drop,
the donut with nothing in it, the 8 weeks of the week chart, and payloads that never carry NaN."""

import json
import math
from datetime import datetime, timedelta, timezone

from app.reports import board as bd
from app.reports import data as dt
from app.reports import explain as ex
from app.reports import model as m

UTC = timezone.utc
T0 = datetime(2026, 11, 1, tzinfo=UTC)


def _job(i, status="ready", scored=0, good=0, shortlisted=0):
    return dt.Job(i, 1, f"Job {i}", status, T0, 5, "Ada Lovelace", scored=scored, strong=good, good=0,
                  shortlisted=shortlisted)


def _frame(start, end, zone="UTC"):
    period = m.Period(start.isoformat(), end.isoformat(), ex.range_label(start, end, zone), zone, zone)
    return dt.Frame([1], [dt.CompanyRow(1, "Acme", True, T0)], {}, start, end, None, None, end, zone, period, 10,
                    "business")


def test_the_funnel_steps_are_subsets_and_the_biggest_drop_is_named():
    jobs = [_job(1, "draft"), _job(2, "draft"), _job(3, "review"), _job(4, "ready", scored=3),
            _job(5, "ready", scored=4, good=1), _job(6, "ready", scored=2, good=2, shortlisted=1),
            _job(7, "draft", shortlisted=2)]   # shortlisted but never read: stops at step 1
    steps = dt.track_a_steps(jobs)
    counts = [s.count for s in steps]
    assert counts == [7, 4, 3, 2, 1]
    assert all(a >= b for a, b in zip(counts, counts[1:]))
    p = bd.funnel_payload(steps)
    assert p["drop"] == {"index": 1, "count": 3, "text": "Biggest drop: 3 jobs never read by the AI — the very first step."}
    assert [s["share_display"] for s in p["steps"]] == ["100%", "57%", "43%", "29%", "14%"]
    assert "empty_text" not in p


def test_a_later_biggest_drop_and_no_drop():
    steps = [m.FunnelStep(l, c) for l, c in zip(("Added", "Read by AI", "Candidates scored", "Good match found",
                                                  "Shortlisted"), (10, 9, 9, 2, 2))]
    assert bd.funnel_payload(steps)["drop"]["text"] == "Biggest drop: 7 jobs scored but with no strong or good match."
    flat = [m.FunnelStep("Added", 3)] + [m.FunnelStep(s, 3) for s in ("a", "b", "c", "d")]
    assert bd.funnel_payload(flat)["drop"] is None


def test_an_empty_workspace_draws_calm_payloads_without_nan():
    steps = dt.track_a_steps([])
    funnel = bd.funnel_payload(steps)
    donut = bd.donut_payload(0, 0, 0)
    assert funnel["empty_text"] and donut["empty_text"]
    assert donut["centre"]["display"] == "—" and donut["overdue"] is None
    for payload in (funnel, donut):
        text = json.dumps(payload, allow_nan=False)
        assert "NaN" not in text and "Infinity" not in text and "undefined" not in text


def test_the_donut_has_three_slices_and_overdue_is_not_counted():
    d = bd.donut_payload(16, 7, 5)
    assert d["total"] == 28 and [s["count"] for s in d["slices"]] == [16, 7, 5]
    assert d["centre"] == {"display": "57%", "word": "shortlisted"} and d["overdue"] is None


def test_eight_monday_weeks_end_with_the_period():
    f = _frame(datetime(2026, 11, 18, tzinfo=UTC), datetime(2026, 11, 19, tzinfo=UTC))   # a Wednesday
    w = bd.weeks(f)
    assert len(w) == 8
    assert w[-1][1] == datetime(2026, 11, 16, tzinfo=UTC) and w[-1][2] == datetime(2026, 11, 23, tzinfo=UTC)
    assert all(b[1] - a[1] == timedelta(days=7) for a, b in zip(w, w[1:]))
    assert all(s.weekday() == 0 for _l, s, _e in w)
    assert w[0][0] == "28 Sep"


def test_weeks_follow_the_report_zone():
    f = _frame(datetime(2026, 11, 8, 18, 30, tzinfo=UTC), datetime(2026, 11, 15, 18, 30, tzinfo=UTC), "Asia/Kolkata")
    w = bd.weeks(f)
    assert w[-1][1] == datetime(2026, 11, 8, 18, 30, tzinfo=UTC)       # Monday 9 Nov, midnight in Kolkata
    assert w[-1][0] == "9 Nov"


def test_rejection_counts_add_up_and_rates_are_unknown_with_nothing_due():
    a = dt.RejectionCounts(sent=2, failed=1, overdue=1, total=5, buckets=[1, 0, 0, 0], oldest=86400.0)
    b = dt.RejectionCounts(sent=1, overdue=2, total=3, buckets=[0, 2, 0, 0], oldest=3 * 86400.0, sent_pp=4)
    t = dt.RejectionCounts(sent_pp=None, failed_pp=None)
    t.add(a)
    t.add(b)
    assert (t.sent, t.failed, t.overdue, t.total, t.buckets, t.oldest, t.sent_pp) == (3, 1, 3, 8, [1, 2, 0, 0],
                                                                                     3 * 86400.0, 4)
    assert t.rate == 3 / 7
    assert dt.RejectionCounts().rate is None and not math.isnan(t.rate)


def test_tiles_explain_their_zero_and_their_dash():
    t = bd._tile(2, "Jobs overdue", None, "—", "Not counted", "", tone="slate", counts="Jobs past a deadline",
                 formula=None, source="Jobs")
    assert t.explain.why
    z = bd._tile(4, "Late", 0, "0", "", "", tone="ok", counts="Rejection e-mails past their due day", formula=None,
                 source="x")
    assert z.explain.why and z.explain.why.startswith("None:")
