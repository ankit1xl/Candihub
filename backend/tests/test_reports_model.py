# featureos:scheduled-reports-module@1.0.10
"""The shared report types: the definition and the report model round-trip through JSON unchanged (the run's
snapshot is what the public page draws), and wrong shapes are refused. No database."""

import json

import pytest

from app.reports import catalogue
from app.reports import model as m


def _model() -> m.ReportModel:
    explain = m.Explain(counts="CVs that arrived in the period", formula="Read rate = read (16) ÷ received (28) = 57%",
                        why=None, source="candidate_documents")
    fig = m.Figure("received", "CVs received", 28, "28", "count", 20, "20", "Up 8 on the week before", "brand", explain)
    none = m.Figure("median", "Median time to read", None, "—", "duration", explain=m.Explain("Time to read", why="No CV was read"))
    table = m.Table("jobs", "Jobs", [m.Column("job", "Job"), m.Column("scored", "Scored", "count", "Candidates scored")],
                    [["Engineer", 12], ["Designer", None]], [["Engineer", "12"], ["Designer", "—"]], 2, None,
                    [m.Code("ready", "Read by AI and open")])
    about = m.About("What arrived", "candidate_documents", "One CV", "Count")
    section = m.Section("cvs_received", "CVs received", "CV intake", "line", "28 CVs arrived.", about, [fig, none],
                        m.Standing("Where they came from", [m.StandingPart("Uploaded", 8, "brand"), m.StandingPart("HR inbox", 20, "ok")]),
                        [m.FunnelStep("Received", 28), m.FunnelStep("Read", 16)], table)
    login = m.LoginHistory("2026-11-10", "2026-11-16", "Same dates as the report", "Successful logins",
                           [m.Column("at", "Signed in at", "datetime")],
                           [m.LoginGroup("Ada Lovelace", "Acme", "Developer", "Active", [["2026-11-10T09:00:00+00:00", "Signed in"]],
                                         [["Candihub", 1]], 1)], 1, False, [["People", 1]])
    board = m.Board("track", "Acme — Weekly hiring", "Watch", "Covers: Acme", [
        m.BoardTile(1, "Jobs shortlisted", "57%", 0.57, "16 of 28 · target 88%", "No change on last week (57%)", tone="alert")],
        [m.BoardChart(1, "donut", "Jobs by status", "28 jobs", {"slices": [{"label": "Done", "count": 16, "tone": "ok"}]})],
        [["Jobs shortlisted", "57%", "…", "Shortlisted rate = shortlisted (16) ÷ open (28) = 57%"]],
        [m.KeyPoint("dot", "alert", "Only 57% …")], [["Ada", "Engineering", 0, 2, "2 rejection e-mails overdue"]],
        [m.OversightRow("Track A rate", "57%", 0.57, "Needs attention")], "Needs attention", [table], table,
        [["Workspace", "Acme"]], [["Rates", "…"]])
    period = m.Period("2026-11-10T00:00:00+00:00", "2026-11-17T00:00:00+00:00", "10–16 Nov 2026", "UTC", "UTC (GMT+0)")
    return m.ReportModel(m.SCHEMA_VERSION, m.PRODUCT, m.SCOPE_WORD, "scheduled", "Acme", "Weekly hiring", "weekly", "Weekly",
                         "companies", period, None, "2026-11-17T09:00:00+00:00", "Mon 17 Nov 2026, 9:00 AM", "Ada Lovelace",
                         m.Covers("Covers: Acme (all people) · Products: all", [m.CoveredCompany(3, "Acme", "all")]),
                         "", [section], [m.Sheet("login_history", "Login history", about, None, login)], board,
                         m.Formats(True, True, True), False, list(catalogue.EXCLUDED), [], "Acme")


def test_the_report_model_round_trips_through_json():
    model = _model()
    data = json.loads(json.dumps(m.to_json(model), ensure_ascii=False))
    assert m.ReportModel.from_json(data) == model


def test_the_definition_round_trips_and_has_defaults():
    d = m.ReportDefinition.from_json({"name": "Weekly", "parts": ["jobs"],
                                      "companies": [{"id": 3, "people": [1, 2]}, {"id": 4, "people": "all"}]})
    assert d.schedule.cadence == "weekly" and d.row_limit == m.DEFAULT_ROW_LIMIT and d.formats.pdf
    assert m.ReportDefinition.from_json(m.to_json(d)) == d


@pytest.mark.parametrize("bad", [
    {"mode": "everything"},
    {"parts": "jobs"},
    {"row_limit": "10"},
    {"row_limit": True},
    {"companies": [{"id": "3"}]},
    {"companies": [{"id": 3, "people": "some"}]},
    {"schedule": {"cadence": "hourly"}},
    {"formats": {"pdf": "yes"}},
    {"login": {"kinds": "all"}},
])
def test_wrong_shapes_are_refused(bad):
    with pytest.raises(ValueError):
        m.ReportDefinition.from_json(bad)


def test_the_catalogue_has_five_facts_per_part_and_known_roles():
    assert 6 <= len(catalogue.PARTS) <= 12
    assert len(set(catalogue.PART_KEYS)) == len(catalogue.PART_KEYS)
    for p in catalogue.PARTS:
        assert all([p.label, p.source, p.one_row, p.measured, p.summary, p.line, p.company_line]), p.key
        assert p.group in catalogue.GROUPS and set(p.roles) <= set(catalogue.REPORT_ROLES)
    assert catalogue.allowed("developer", "jobs") and not catalogue.allowed("developer", "companies")
    assert not catalogue.allowed("recruiter", "jobs") and catalogue.parts_for("employee") == []
    for s in catalogue.STARTS:
        assert set(s.parts) <= set(catalogue.PART_KEYS) and set(s.sheets) <= set(m.EXTRA_SHEETS)
