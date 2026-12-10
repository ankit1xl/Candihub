# featureos:scheduled-reports-module@1.0.10
"""The report model's words and numbers without a database (parts 2, 48, 105, 127-139, 173, 182): the display of
counts, rates and durations, the one formula format, the fair comparison, the verdict edges, the login dates, the
options built per role, and the privacy rule that no query selects a column on the exclusion list."""

import ast
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.reports import builder, catalogue
from app.reports import explain as ex
from app.reports import login_history as lh
from app.reports import model as m

UTC = timezone.utc
REPORTS = Path(__file__).resolve().parents[1] / "app" / "reports"


# ---------------------------------------------------------------- display
@pytest.mark.parametrize("n,shown", [(0, "0"), (7, "7"), (1204, "1,204"), (1_000_000, "1,000,000"), (None, "—"),
                                     (float("nan"), "—"), (float("inf"), "—")])
def test_counts(n, shown):
    assert ex.count(n) == shown


@pytest.mark.parametrize("r,shown", [(None, "—"), (0, "0%"), (0.004, "<1%"), (0.57, "57%"), (0.875, "88%"),
                                     (0.996, "99%"), (1, "100%"), (float("nan"), "—")])
def test_rates_never_round_to_a_false_0_or_100(r, shown):
    assert ex.rate(r) == shown


@pytest.mark.parametrize("s,shown", [(None, "—"), (0, "0 s"), (1.24, "1.2 s"), (45, "45 s"), (45 * 60, "45 min"),
                                     (3 * 3600 + 12 * 60, "3 h 12 min"), (2 * 3600, "2 h"),
                                     (4 * 86400 + 2 * 3600, "4 days 2 h"), (1 * 86400, "1 day"),
                                     (128_471 * 60, "89 days")])
def test_durations_read_as_people_say_them(s, shown):
    assert ex.duration(s) == shown


def test_age_says_just_now():
    assert ex.age(12) == "Just now" and ex.age(3600) == "1 h"


def test_ratio_is_unknown_with_nothing_to_divide():
    assert ex.ratio(3, 0) is None and ex.ratio(None, 4) is None and ex.ratio(1, 4) == 0.25


# ---------------------------------------------------------------- the formula format (part 129)
def test_the_formula_format():
    f = ex.formula("Read rate", ("CVs read", 16), "÷", ("CVs received", 28), result="57%")
    assert f == "Read rate = CVs read (16) ÷ CVs received (28) = 57%"
    assert ex.formula_problem(f) is None
    assert ex.formula("Median time to read", ("the middle of the read times of CVs read", 1204), result="2 h") == \
        "Median time to read = the middle of the read times of CVs read (1,204) = 2 h"


@pytest.mark.parametrize("bad", ["226 ÷ 3,776 = 6%", "Churn rate = 226 ÷ 3,776 = 6%",
                                 "Churn = left (226) ÷ 3,776 = 6%", "Churn rate: 57%", " 5 + 3 = 8"])
def test_a_bare_formula_is_a_defect(bad):
    assert ex.formula_problem(bad) is not None


# ---------------------------------------------------------------- comparisons (parts 105, 137)
def test_count_change_only_against_a_fair_earlier_figure():
    assert ex.count_change(12, None) == ex.NO_FAIR_CHANGE
    assert ex.count_change(217, 9) == ex.NO_FAIR_CHANGE          # never "↑1971%"
    assert ex.count_change(20, 20) == "same"
    assert ex.count_change(58, 50) == "↑ 16%"
    assert ex.count_change(77, 100) == "↓ 23%"
    assert ex.count_change(100, 99) == "↑ 1%"


def test_rate_and_duration_changes():
    assert ex.rate_change(0.62, 0.57) == "↑ 5 pts" and ex.rate_change(0.5, 0.5) == "same"
    assert ex.rate_change(None, 0.5) is None
    assert ex.duration_change(600, 300) == "↑ 5 min" and ex.duration_change(301, 300) == "same"


def test_a_figure_without_a_previous_period_has_no_change():
    f = ex.figure("n", "CVs received", 40, counts="CVs", source="x", previous=12, compare=False)
    assert f.delta_display is None and f.previous is None and f.previous_display is None
    g = ex.figure("n", "CVs received", 40, counts="CVs", source="x", previous=20, compare=True)
    assert g.delta_display == "↑ 100%" and g.previous_display == "20"


def test_every_zero_and_every_dash_says_why():
    zero = ex.figure("n", "CVs received", 0, counts="CVs", source="x")
    none = ex.figure("m", "Median time", None, unit="duration", counts="time", source="x")
    assert zero.display == "0" and zero.explain.why
    assert none.display == "—" and none.explain.why and none.value is None
    assert ex.figure("n", "CVs", 5, counts="CVs", source="x").explain.why is None


def test_week_line():
    assert ex.week_line(0.57, 0.57) == "No change on last week (57%)"
    assert ex.week_line(0.62, 0.57) == "Up 5 pts on last week (57%)"
    assert ex.week_line(0.5, None) == "Nothing to compare with last week"
    assert ex.week_line(12, 10, unit="count") == "Up 2 on last week (10)"


# ---------------------------------------------------------------- verdicts (part 82)
@pytest.mark.parametrize("r,v", [(0.88, "On track"), (0.95, "On track"), (0.87, "Watch"), (0.78, "Watch"),
                                 (0.779, "Needs attention"), (0.0, "Needs attention"), (None, "Not counted")])
def test_rate_verdict_edges(r, v):
    assert ex.rate_verdict(r) == v


@pytest.mark.parametrize("part,whole,v", [(10, 100, "Needs attention"), (9, 100, "Watch"), (1, 1000, "Watch"),
                                          (0, 100, "On track"), (0, 0, "Not counted"), (None, 5, "Not counted")])
def test_share_verdict_edges(part, whole, v):
    assert ex.share_verdict(part, whole) == v


def test_the_worst_verdict():
    assert ex.worst(["On track", "Watch", "Not counted"]) == "Watch"
    assert ex.worst(["Not counted", "Not counted"]) == "Not counted"
    assert ex.worst(["Watch", "Needs attention", "On track"]) == "Needs attention"


# ---------------------------------------------------------------- dates
def test_dates_in_the_report_zone_through_a_clock_change():
    at = datetime(2026, 11, 2, 14, 41, tzinfo=UTC)
    assert ex.when(at, "America/New_York") == "Mon 2 Nov 2026, 9:41 AM"     # EST after the change
    assert ex.when(datetime(2026, 10, 30, 13, 41, tzinfo=UTC), "America/New_York") == "Fri 30 Oct 2026, 9:41 AM"
    assert ex.clock(datetime(2026, 11, 16, 13, 11, tzinfo=UTC), "Asia/Kolkata") == "6:41 PM"
    assert ex.wall_iso(datetime(2026, 11, 16, 13, 11, tzinfo=UTC), "Asia/Kolkata") == "2026-11-16T18:41:00"


def test_range_labels():
    s, e = datetime(2026, 10, 5, tzinfo=UTC), datetime(2026, 10, 12, tzinfo=UTC)
    assert ex.range_label(s, e, "UTC") == "5 Oct – 11 Oct 2026"
    assert ex.range_label(s, datetime(2026, 10, 6, tzinfo=UTC), "UTC") == "Mon 5 Oct 2026"
    assert ex.range_label(datetime(2025, 12, 29, tzinfo=UTC), datetime(2026, 1, 5, tzinfo=UTC), "UTC") == \
        "29 Dec 2025 – 4 Jan 2026"


PERIOD = m.Period("2026-11-09T00:00:00+00:00", "2026-11-16T00:00:00+00:00", "9–15 Nov 2026", "UTC", "UTC (GMT+0)")
NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)


def test_login_dates_follow_the_choice():
    d = lh.dates_for(m.LoginFilter(), PERIOD, NOW, "UTC")
    assert (d.start, d.end) == (datetime(2026, 11, 9, tzinfo=UTC), datetime(2026, 11, 16, tzinfo=UTC))
    assert d.label == "Same dates as the report: 9–15 Nov 2026"
    d = lh.dates_for(m.LoginFilter(dates="last_30"), PERIOD, NOW, "UTC")
    assert d.end == NOW and (d.end - d.start).days == 30
    d = lh.dates_for(m.LoginFilter(dates="custom", date_from="2026-11-12", date_to="2026-11-19"), PERIOD, NOW,
                     "Asia/Kolkata")
    assert d.start == datetime(2026, 11, 11, 18, 30, tzinfo=UTC) and d.end == datetime(2026, 11, 19, 18, 30, tzinfo=UTC)
    assert d.short == "12 Nov – 19 Nov 2026" and d.note is None


def test_login_custom_dates_are_capped_and_reversed_ones_fall_back():
    d = lh.dates_for(m.LoginFilter(dates="custom", date_from="2025-01-01", date_to="2026-06-30"), PERIOD, NOW, "UTC")
    assert (d.end - d.start).days == m.LOGIN_CUSTOM_MAX_DAYS and d.note
    d = lh.dates_for(m.LoginFilter(dates="custom", date_from="2026-11-20", date_to="2026-11-01"), PERIOD, NOW, "UTC")
    assert d.how == "same dates as the report" and d.note


def test_person_lines():
    t = lh.Totals(logins=9, failed=1, days=4, ok_days=4, failed_days=1)
    assert lh._person_line(t, "successful", None) == "Total — 9 logins on 4 days"
    assert lh._person_line(t, "successful", "Candihub") == "Candihub — 9 logins on 4 days"
    assert lh._person_line(t, "both", None) == "Total — 9 logged in on 4 days · 1 failed"
    assert lh._person_line(lh.Totals(), "successful", None) == "No logins in this period"
    assert lh._person_line(lh.Totals(), "failed", None) == "No failed logins in this period"


# ---------------------------------------------------------------- options per role (parts 5, 48)
DEV = builder.Viewer(7, "developer", 3, "Ada Lovelace")
SUPER = builder.Viewer(1, "super_admin", None, "Root Admin")


def _keys(opts):
    return [p["key"] for g in opts["groups"] for p in g["parts"]]


def test_each_role_is_offered_its_own_list():
    dev, sup = builder.options_out(None, DEV), builder.options_out(None, SUPER)
    assert len(_keys(dev)) == 10 and "companies" not in _keys(dev) and "page_speed" not in _keys(dev)
    assert len(_keys(sup)) == 12 and {"companies", "page_speed"} <= set(_keys(sup))
    assert "Platform" not in [g["label"] for g in dev["groups"]]
    assert all(not p["locked"] for g in dev["groups"] for p in g["parts"])        # nothing greyed: not offered
    plat = [p for g in sup["groups"] for p in g["parts"] if p["group"] == "Platform"]
    assert all(p["locked_reason"] for p in plat)                                 # the lock travels with the part
    assert [s["key"] for s in sup["sheets"]] == list(m.EXTRA_SHEETS)
    assert dev["excluded"] == list(catalogue.EXCLUDED) and dev["login_not_kept"]


def test_starts_are_real_definitions_for_the_role():
    dev = builder.options_out(None, DEV, zone="Asia/Kolkata")
    assert dev["starts"][0]["key"] == "custom"
    keys = [s["key"] for s in dev["starts"]]
    assert "weekly_platform" not in keys
    for s in dev["starts"]:
        d = m.ReportDefinition.from_json(s["definition"])
        assert d.schedule.zone == "Asia/Kolkata"
        assert all(catalogue.allowed("developer", p) for p in d.parts)
        if d.mode == "companies":
            assert [c.id for c in d.companies] == [3]
        if not d.parts and d.sheets:
            assert not d.formats.pdf and d.formats.xlsx                      # Excel-only switches PDF off (187)
    sup = builder.options_out(None, SUPER)
    assert "weekly_platform" in [s["key"] for s in sup["starts"]]


# ---------------------------------------------------------------- privacy: the exclusion list is applied first (part 2)
FORBIDDEN = ("email", "phone", "phone_digits", "location", "summary", "extracted_text", "extracted_json",
             "page_texts", "raw_text", "original_filename", "storage_path", "subject", "from_address", "from_name",
             "to_address", "to_name", "note", "notes", "password_hash", "ip_address", "content", "reason",
             "last_error", "cause", "assignees", "mailbox", "gmail_id", "refresh_token_enc", "client_secret_enc",
             "access_token_enc", "error_message", "sha256", "body", "message_id_header", "industries", "current_title")
_SQL_HINT = re.compile(r"\b(SELECT|FROM|WHERE|JOIN|FILTER|GROUP BY)\b")


def _sql_strings(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _SQL_HINT.search(node.value):
            out.append(node.value)
        elif isinstance(node, ast.JoinedStr):
            text_ = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if _SQL_HINT.search(text_):
                out.append(text_)
    return out


@pytest.mark.parametrize("module", ["data.py", "board.py", "login_history.py", "people.py", "builder.py"])
def test_no_query_selects_an_excluded_column(module):
    for sql in _sql_strings(REPORTS / module):
        for col in FORBIDDEN:
            assert not re.search(rf"\.{col}\b|\b{col}\s*(,|FROM)", sql), f"{module}: {col} in {sql[:120]}"
        assert "SELECT *" not in sql and ".*" not in sql, f"{module}: a star select in {sql[:120]}"
        assert "ip_address" not in sql


def test_login_reads_never_join_with_or():
    for sql in (lh.TOTALS_SQL, lh.SIZE_SQL, lh.ROWS_SQL, lh.LAST_SQL):
        assert " OR " not in sql.upper()
        assert lh.INDEX_PREDICATE in sql                    # the partial index's predicate, written out (part 188)


def test_the_excluded_list_is_said_and_the_by_person_sheet_has_no_email_column():
    assert any("staff e-mail" in x for x in catalogue.EXCLUDED)
    assert "email" not in json.dumps(builder.SHEET_INFO["by_person"]).lower().replace("e-mail address", "")
