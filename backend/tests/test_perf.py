# featureos:page-performance@1.2.0
"""Page performance, without a database: limits and their units, rules, recipients, "How to resolve", the server
timing headers, the collector's validation and the Fix prompt."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.api.performance import CallIn, LoadIn, TrackIn, user_hash
from app.perf import catalog, monitor, prompt, stats, timing
from app.perf import config as cfg

TH = cfg.DEFAULT_THRESHOLDS


# ---------------------------------------------------------------- limits are seconds, figures are milliseconds
def test_a_healthy_page_is_healthy_the_ms_versus_seconds_trap():
    # 406 ms against a 2 s limit: a limit read as milliseconds would call every page critical
    assert cfg.level_of(406, TH, "pageLoad") == "healthy"
    assert cfg.level_of(2000, TH, "pageLoad") == "healthy"  # "over 2 seconds": the limit itself is not over it
    assert cfg.level_of(2001, TH, "pageLoad") == "warning"
    assert cfg.level_of(3500, TH, "pageLoad") == "slow"
    assert cfg.level_of(4001, TH, "pageLoad") == "critical"
    assert cfg.level_of(900, TH, "ttfb") == "warning"  # 0.8 s = 800 ms
    assert cfg.level_of(2.5, TH, "errorRate") == "warning"  # percentages are compared as they are
    assert cfg.level_of(None, TH, "pageLoad") == "healthy"
    assert cfg.limit_ms(TH, "pageLoad", "critical") == 4000 and cfg.limit_ms(TH, "errorRate", "critical") == 5


def test_status_is_the_worst_of_load_ttfb_lcp_and_errors():
    f = {"p95": 1200, "ttfb_p95": 300, "lcp_p75": 4100, "error_pct": 0.0}
    assert stats.status_of(f, TH) == "critical"
    assert stats.status_of(None, TH) == "none"
    assert stats.status_of({"p95": 406, "ttfb_p95": None, "lcp_p75": None, "error_pct": 0.0}, TH) == "healthy"


def test_formatting_matches_the_screen():
    assert stats.fmt_ms(406) == "406 ms"
    assert stats.fmt_ms(1940) == "1.9 s"
    assert stats.fmt_ms(137_000) == "2 min 17 s"
    assert stats.fmt_ms(3_900_000) == "1 h 05 min"
    assert stats.fmt_ms(None) == "—"
    assert stats.fmt_pct(2) == "2 %" and stats.fmt_pct(2.5) == "2.5 %" and stats.fmt_pct(None) == "—"
    assert stats.fmt_limit(0.8) == "800 ms"


# ---------------------------------------------------------------- settings validation
def test_thresholds_are_checked():
    assert cfg.clean_thresholds(TH) == TH
    bad = {**TH, "pageLoad": {"warning": 3, "slow": 2, "critical": 4}}
    with pytest.raises(cfg.ConfigError, match=r"Page load time: Warning ≤ Slow ≤ Critical\."):
        cfg.clean_thresholds(bad)
    for value in (0, -1, "", "123456789", "abc", True, float("nan")):
        with pytest.raises(cfg.ConfigError):
            cfg.clean_thresholds({**TH, "lcp": {"warning": value, "slow": 3, "critical": 4}})
    with pytest.raises(cfg.ConfigError, match="needs a Warning"):
        cfg.clean_thresholds({"pageLoad": TH["pageLoad"]})
    with pytest.raises(cfg.ConfigError, match="Unknown metric"):
        cfg.clean_thresholds({**TH, "cpu": {"warning": 1, "slow": 2, "critical": 3}})
    assert cfg.clean_thresholds({"pageLoad": {"warning": "1.5", "slow": None}}, partial=True) == {"pageLoad": {"warning": 1.5}}


def test_rules_are_whole_numbers_of_at_least_one():
    rules = cfg.clean_rules({**cfg.DEFAULT_RULES, "windowMinutes": "7"})
    assert rules["windowMinutes"] == 7 and rules["recoveryEmail"] is True
    for value in (0, -3, 1.5, "1.5", "abc", "", None, True, 999999):
        with pytest.raises(cfg.ConfigError, match="must be a whole number of at least 1"):
            cfg.clean_rules({**cfg.DEFAULT_RULES, "cooldownMinutes": value})


def test_recipients_are_checked_and_deduplicated():
    r = cfg.clean_recipients({"adminRecipients": ["Ops@Example.com", "ops@example.com ", "dev@example.org"],
                              "copyAdmins": "critical", "copySuperAdmins": True})
    assert r == {"adminRecipients": ["ops@example.com", "dev@example.org"], "copyAdmins": "critical", "copySuperAdmins": True}
    with pytest.raises(cfg.ConfigError, match="Invalid Email ID: not-an-email. Fix or remove it to save."):
        cfg.clean_recipients({"adminRecipients": ["not-an-email"]})
    with pytest.raises(cfg.ConfigError):
        cfg.clean_recipients({"adminRecipients": [], "copyAdmins": "sometimes"})
    with pytest.raises(cfg.ConfigError, match="At most 50"):
        cfg.clean_emails([f"u{i}@example.com" for i in range(51)])
    with pytest.raises(cfg.ConfigError):
        cfg.clean_email("a" * 120 + "@example.com")


def test_overrides_merge_value_by_value():
    th = cfg.merge(TH, {"pageLoad": {"warning": 1}}, {"pageLoad": {"critical": 6}, "nope": {"warning": 1}})
    assert th["pageLoad"] == {"warning": 1.0, "slow": 3, "critical": 6.0}
    assert TH["pageLoad"]["warning"] == 2  # the defaults are never changed in place


# ---------------------------------------------------------------- "How to resolve"
def _fig(**kw):
    base = {"loads": 40, "users": 3, "avg_ms": 800.0, "p50": 700.0, "p95": 1200.0, "ttfb_p95": 300.0, "lcp_p75": 900.0,
            "error_pct": 0.0, "failed_loads": 0.0}
    base.update(kw)
    base["parts"] = kw.get("parts", stats.time_parts({**base, "wall_sum": 0, "calls_sum": 0}))
    return base


def test_resolve_says_nothing_to_do_when_healthy_and_nothing_when_unopened():
    r = stats.resolve(_fig(), TH, [], [], [])
    assert r["kind"] == "ok" and r["text"] == "Nothing to do — within every limit"
    assert stats.resolve(None, TH, [], [], []) is None


def test_failed_requests_win_a_tie_and_name_the_call():
    eps = [{"m": "GET", "p": "/api/candidates", "calls": 40, "failed": 3, "no_reply": 0, "failed_status": 500,
            "avg_ms": 200.0, "server_ms": 150.0, "db_ms": 100.0, "kb": 4.0}]
    r = stats.resolve(_fig(error_pct=7.5, failed_loads=3.0, p95=4500.0), TH, eps, [], [])
    assert r["kind"] == "failing" and "GET /api/candidates returned 500 on 3 of 40 calls" in r["text"]


def test_a_slow_page_is_explained_by_its_biggest_part():
    parts = {"db": 1500.0, "api": 200.0, "network": 100.0, "render": 200.0}
    cmds = [{"label": "candidates.select", "m": "GET", "p": "/api/candidates", "runs": 40, "total": 60000.0, "avg": 1500.0, "max": 3000.0}]
    r = stats.resolve(_fig(avg_ms=2000.0, p50=1900.0, p95=3600.0, parts=parts), TH, [], cmds, [])
    assert r["kind"] == "db" and r["text"] == "Add an index for candidates.select behind GET /api/candidates"
    assert r["link"] == "db"


def test_slow_only_on_some_opens():
    r = stats.resolve(_fig(avg_ms=600.0, p50=400.0, p95=2500.0), TH, [], [], [])
    assert r["kind"] == "spread"


def test_time_parts_never_exceed_the_open():
    f = {"loads": 2, "avg_ms": 500.0, "wall_sum": 4000.0, "calls_sum": 1000.0, "db_sum": 400.0, "server_sum": 700.0}
    p = stats.time_parts(f)
    assert abs(sum(p.values()) - 500.0) < 1e-6 and p["render"] == 0.0
    assert stats.time_parts({"loads": 0}) is None


# ---------------------------------------------------------------- server timing
def test_statements_are_labelled_by_table_and_command_only():
    assert timing.label('SELECT candidates.id FROM candidates WHERE email = %(e)s') == "candidates.select"
    assert timing.label("INSERT INTO perf_loads (route) VALUES (%(r)s)") == "perf_loads.insert"
    assert timing.label('UPDATE "users" SET x = 1') == "users.update"
    assert timing.label("DELETE FROM jobs WHERE id = 3") == "jobs.delete"
    assert timing.label("WITH x AS (SELECT 1) SELECT * FROM job_descriptions") is not None
    assert timing.label("SELECT set_config('app.company_id', '1', true)") is None
    assert timing.label("select 1") is None


def test_timing_headers():
    t, token = timing.start()
    try:
        t.db_ms, t.db_count = 12.5, 3
        t.commands = {"candidates.select": [2, 10.0, 7.0], "users.select": [1, 2.5, 2.5]}
        h = timing.headers(t, 40.0)
    finally:
        timing.stop(token)
    assert h["Server-Timing"] == 'app;dur=40.0, db;dur=12.5;desc="3"'
    assert h["X-Perf-DB"] == "candidates.select~2~10.0~7.0|users.select~1~2.5~2.5"
    t2, token2 = timing.start()
    timing.stop(token2)
    assert "X-Perf-DB" not in timing.headers(t2, 1.0)


# ---------------------------------------------------------------- the collector
def _load(**kw):
    base = {"route": "/candidates", "kind": "spa", "ms": 406, "device": "desktop", "browser": "Chrome", "calls": []}
    base.update(kw)
    return base


def test_reports_are_validated():
    TrackIn(loads=[_load()])
    with pytest.raises(ValidationError):
        TrackIn(loads=[])
    with pytest.raises(ValidationError):
        TrackIn(loads=[_load()] * 11)
    with pytest.raises(ValidationError):
        LoadIn(**_load(ms=-1))
    with pytest.raises(ValidationError):
        LoadIn(**_load(ms=120001))
    with pytest.raises(ValidationError):
        LoadIn(**_load(device="fridge"))
    with pytest.raises(ValidationError):
        LoadIn(**_load(calls=[{"m": "GET", "p": "/api/x", "s": 200, "ms": 1}] * 41))
    with pytest.raises(ValidationError):
        CallIn(m="GET", p="https://evil.example/api", s=200, ms=1)
    with pytest.raises(ValidationError):
        CallIn(m="GET", p="/api/candidates?q=secret", s=200, ms=1)
    with pytest.raises(ValidationError):
        CallIn(m="TRACE", p="/api/x", s=200, ms=1)


def test_api_paths_are_patterns_never_records():
    assert CallIn(m="GET", p="/api/candidates/123/documents", s=200, ms=1).p == "/api/candidates/:id/documents"
    assert CallIn(m="GET", p="/api/exports/artefacts/0b6a1f0e-3c2d-4b5a-9e8f-7d6c5b4a3f2e", s=200, ms=1).p == \
        "/api/exports/artefacts/:id"
    assert CallIn(m="GET", p="/api/jobs/:id/match", s=200, ms=1).p == "/api/jobs/:id/match"
    c = CallIn(m="GET", p="/api/x", s=200, ms=1, q=[["candidates.select", 2, 5.0, 3.0], ["DROP TABLE x;--.select", 1, 1, 1]])
    assert c.q == [["candidates.select", 2, 5.0, 3.0]]  # anything that is not table.command is dropped


def test_the_person_is_a_daily_hash():
    a, b = user_hash(7, "2026-12-09"), user_hash(7, "2026-12-10")
    assert len(a) == 16 and int(a, 16) >= 0 and a != b and a == user_hash(7, "2026-12-09") and a != user_hash(8, "2026-12-09")


def test_catalog_routes_are_patterns():
    assert catalog.known("/candidates/:id") and not catalog.known("/candidates/12") and not catalog.known("/performance")
    assert len({p.route for p in catalog.PAGES}) == len(catalog.PAGES)
    assert all(p.kind in catalog.KINDS for p in catalog.PAGES)


# ---------------------------------------------------------------- e-mails and the Fix prompt
def test_alert_message_carries_the_figures():
    subject, text, html = monitor.message("critical", "Candidates", "/candidates", "Acme <b>", 4600, 4000,
                                          datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc), 12, 1200, None)
    assert subject == "[Candihub] Critical: Candidates is slow for Acme <b>"
    assert "4.6 s" in text and "4.0 s" in text and "09/12/2026 10:00 UTC" in text
    assert "Acme &lt;b&gt;" in html and "Acme <b>" not in html


def test_the_fix_prompt_is_deterministic():
    page = {"route": "/candidates", "name": "Candidates", "kind": "list"}
    f = _fig(avg_ms=2000.0, p50=1900.0, p95=3600.0, parts={"db": 1500.0, "api": 200.0, "network": 100.0, "render": 200.0})
    cmds = [{"label": "candidates.select", "m": "GET", "p": "/api/candidates", "runs": 40, "total": 60000.0, "avg": 1500.0, "max": 3000.0}]
    r = stats.resolve(f, TH, [], cmds, [])
    one = prompt.page_section(page, f, TH, r, [], cmds, "Acme", "Today", None)
    two = prompt.page_section(page, f, TH, r, [], cmds, "Acme", "Today", None)
    assert one == two
    assert one.startswith("# Fix page speed — Candidates (/candidates)")
    assert "Do NOT change any business logic" in one and "candidates.select" in one
    assert prompt.filename(["/candidates/:id"], "7d") == "fix-page-speed-candidates-7d.md"
    assert prompt.filename(["/jobs", "/candidates"], "today") == "fix-page-speed-2-pages-today.md"
    assert prompt.known_routes(["/jobs", "/nope", "/dashboard"]) == ["/dashboard", "/jobs"]
