# featureos:scheduled-reports-module@1.0.10
"""Sample report models for the output tests (B2) and the sample files the lead opens in a browser.

Hand-built ``ReportModel`` values covering what the outputs must survive: empty sections, figures that are unknown
("—"), a deleted member, a company report with one company and with several, login history, the super admin's
platform report, very long names, and more than a thousand rows. Counts only: no candidate name, e-mail, phone,
address or CV text appears anywhere — rows are per job, per company or per staff account (full name only)."""

from __future__ import annotations

from app.reports import model as m

LONG = ("Senior Platform Reliability Engineer for the Distributed Payments and Settlement Systems Group, "
        "Bengaluru and Remote across India — Night Shift Rotation with On-Call Duties")
ZONE = "Asia/Kolkata"
ZONE_LABEL = "Asia/Kolkata (GMT+5:30)"
WEEK = m.Period("2026-11-09T18:30:00+00:00", "2026-11-16T18:30:00+00:00", "10–16 Nov 2026", ZONE, ZONE_LABEL)
PREV = m.Period("2026-11-02T18:30:00+00:00", "2026-11-09T18:30:00+00:00", "3–9 Nov 2026", ZONE, ZONE_LABEL)


def _ex(counts: str, formula: str | None = None, why: str | None = None, source: str = "") -> m.Explain:
    return m.Explain(counts=counts, formula=formula, why=why, source=source)


def _fig(key, label, value, display, *, unit="count", prev=None, prev_d=None, delta=None, tone=None, counts="",
         formula=None, why=None, source="") -> m.Figure:
    return m.Figure(key, label, value, display, unit, prev, prev_d, delta, tone, _ex(counts, formula, why, source))


def _about(what: str) -> m.About:
    return m.About(what=what, source="Candihub's own records for the period", one_row="One job, CV or account",
                   measured="Counted within the report's period, in the report's time zone")


def _sections(*, empty: bool = False, big: int = 0, long_names: bool = False, compare: bool = True) -> list[m.Section]:
    n = 0 if empty else 28
    read = 0 if empty else 16
    d = (lambda s: s) if compare else (lambda s: None)
    cvs = m.Section(
        "cvs_received", "CVs received", "CV intake", "How many CVs arrived, and how many were uploaded or came in by e-mail",
        "No CVs arrived in this period." if empty else f"{n} CVs arrived: 8 uploaded and 20 from the HR inbox.",
        _about("How many CVs arrived in the period, and how they came in"),
        figures=[
            _fig("received", "CVs received", n, f"{n}", prev=None if empty else 20, prev_d=None if empty else "20",
                 delta=d(None if empty else "↑ 40%"), tone="brand", counts="CVs that arrived in the period",
                 why="No CV was uploaded and nothing reached the HR inbox in this period." if empty else None,
                 source="CVs screen"),
            _fig("read_rate", "CVs read by the AI", None if empty else 0.57, "—" if empty else "57%", unit="rate",
                 prev=None if empty else 0.57, prev_d=None if empty else "57%", delta=d(None if empty else "same"),
                 tone="warn", counts=f"{read} of {n} CVs read by the AI",
                 formula=None if empty else f"Read rate = CVs read ({read}) ÷ CVs received ({n}) = 57%",
                 why="— means nothing to divide: no CV arrived." if empty else None, source="CVs screen"),
            _fig("median_read", "Median time to read", None if empty else 7500, "—" if empty else "2 h 5 min",
                 unit="duration", counts="Half the CVs were read faster than this",
                 formula=None if empty else "Median time to read = middle of 16 times from arrival to read = 2 h 5 min",
                 why="No CV was read in this period." if empty else None),
            _fig("failed", "CVs the AI could not read", 0, "0", delta=d(None if empty else "↓ 100%"), tone="ok",
                 counts="CVs that failed to read",
                 why="Every CV that arrived was read, or none arrived." if not empty else "No CV arrived in this period."),
            _fig("inbox", "From the HR inbox", 0 if empty else 20, "0" if empty else "20", counts="CVs that came by e-mail",
                 why="Nothing reached the HR inbox." if empty else None),
        ],
        standing=None if empty else m.Standing("Where the CVs stand", [m.StandingPart("Read", 16, "ok"),
                                                                       m.StandingPart("Waiting", 9, "warn"),
                                                                       m.StandingPart("Could not read", 3, "grey")]),
        funnel=None if empty else [m.FunnelStep("Received", 28), m.FunnelStep("Read by AI", 16),
                                   m.FunnelStep("Scored against a job", 12), m.FunnelStep("Shortlisted", 3)],
        empty=empty, empty_line="No CVs arrived in this period." if empty else None)

    job_rows = []
    job_display = []
    count = big or (0 if empty else 4)
    for i in range(count):
        title = (LONG if (long_names and i == 0) else f"Job {i + 1:04d} — Backend engineer")
        added_by = "Deleted member" if i == 1 else ("Asha Verma" if i % 2 == 0 else "former: Ravi Kumar")
        rate = None if i == 2 else round(((i * 37) % 100) / 100, 2)
        job_rows.append([title, added_by, (i * 7) % 50, (i * 3) % 11, rate, "2026-11-1%d" % (i % 9), "ready" if i % 5 else "draft",
                         None if i == 3 else 3600 * (i % 30) + 300])
        job_display.append([title, added_by, f"{(i * 7) % 50:,}", f"{(i * 3) % 11:,}", "—" if rate is None else f"{round(rate * 100)}%",
                            f"1{i % 9} Nov 2026", "Open" if i % 5 else "Draft",
                            "—" if i == 3 else f"{i % 30} h 5 min"])
    total = count
    cols = [m.Column("job", "Job", "text", "The job's title as the team typed it"),
            m.Column("added_by", "Added by", "text", "The team member who added the job; Deleted member when the account is gone"),
            m.Column("scored", "Candidates scored", "count", "Candidates scored against this job"),
            m.Column("good", "Good matches", "count", "Candidates in the Strong or Good band"),
            m.Column("rate", "Shortlist rate", "rate", "Shortlisted ÷ scored; — when nobody was scored"),
            m.Column("added", "Added on", "date", "The day the job was added"),
            m.Column("status", "Status", "text", "Open: candidates are scored against it. Draft: not yet read"),
            m.Column("age", "Time to first match", "duration", "From the job being added to its first good match")]
    jobs_table = m.Table("jobs", "Jobs", cols, job_rows, job_display, total,
                         None if count <= 10 else f"Showing all {count:,} jobs.",
                         [m.Code("Open", "Read by the AI; candidates are scored against it. Set by Candihub when reading ends."),
                          m.Code("Draft", "Saved but not read yet. Set by the team member who added it.")])
    jobs = m.Section(
        "jobs", "Jobs", "Jobs and matching", "Which jobs are open, and how far each has come",
        "No jobs were open in this period." if count == 0 else f"{count:,} jobs open; 2 added in the period.",
        _about("Each job, with how far it has come"),
        figures=[_fig("open", "Jobs open", count, f"{count:,}", tone="slate", counts="Jobs open at the end of the period",
                      why="No job is open." if count == 0 else None),
                 _fig("added", "Jobs added", 0 if empty else 2, "0" if empty else "2",
                      prev=None if empty else 1, prev_d=None if empty else "1",
                      counts="Jobs added in the period", why="No job was added in this period." if empty else None)],
        table=jobs_table if count else m.Table("jobs", "Jobs", cols, [], [], 0, None, []),
        empty=count == 0, empty_line="No jobs were open in this period." if count == 0 else None,
        notes=["Candihub sets no deadline on a job, so no job is counted overdue."])

    bands = m.Table("bands", "Score bands", [m.Column("band", "Band", "text", "The score band"),
                                            m.Column("from", "From score", "count", "The lowest score in the band"),
                                            m.Column("count", "Candidates", "count", "Candidate–job scores in the band")],
                    [["Strong", 80, 0 if empty else 5], ["Good", 65, 0 if empty else 9], ["Partial", 50, 0 if empty else 11],
                     ["Weak", 0, 0 if empty else 30]],
                    [["Strong", "80", "0" if empty else "5"], ["Good", "65", "0" if empty else "9"],
                     ["Partial", "50", "0" if empty else "11"], ["Weak", "0", "0" if empty else "30"]], 4, None,
                    [m.Code("Strong", "Score 80 or more. Set by Candihub's scoring, never by hand."),
                     m.Code("Good", "Score 65 to 79."), m.Code("Partial", "Score 50 to 64."), m.Code("Weak", "Score under 50.")])
    matches = m.Section(
        "matches", "Match quality", "Jobs and matching", "How many candidates match each open job well",
        "0 strong and 0 good matches across 0 open jobs." if empty else "5 strong and 9 good matches across 4 open jobs.",
        _about("How well candidates match the open jobs"),
        figures=[_fig("strong", "Strong matches", 0 if empty else 5, "0" if empty else "5", tone="ok",
                      counts="Candidate–job scores of 80 or more",
                      why="No candidate was scored against an open job." if empty else None),
                 _fig("good_rate", "Good or strong", None if empty else 0.25, "—" if empty else "25%", unit="rate",
                      counts="Share of scores in the Good or Strong band",
                      formula=None if empty else "Good-or-strong share = Good or Strong scores (14) ÷ all scores (55) = 25%",
                      why="Nothing to divide: no scores." if empty else None)],
        table=bands, empty=empty)

    team_rows, team_disp = [], []
    people = [("Asha Verma", "Developer", "Active", "2026-11-15T10:12:00+05:30"),
              ("Deleted member", "Recruiter", "Deleted member", None),
              ("Ravi Kumar", "Recruiter", "Switched off", "2026-10-02T09:00:00+05:30"),
              ("Meera Iyer", "Employee", "Gone quiet", "2026-09-01T17:40:00+05:30")]
    for name, role, status, last in ([] if empty else people):
        team_rows.append([name, role, status, last, "Signed in during the last 30 days" if status == "Active" else
                          ("No sign-in in 30 days, account still on" if status == "Gone quiet" else
                           ("Switched off by an admin" if status == "Switched off" else "The account no longer exists"))])
        team_disp.append([name, role, status, "—" if last is None else "15 Nov 2026, 10:12 AM", team_rows[-1][-1]])
    team = m.Section(
        "team", "Team activity", "Team", "Who on the team uses Candihub, and who has gone quiet",
        "No team member has an account." if empty else "1 of 3 team members signed in during the last 30 days.",
        _about("Who on the team uses Candihub"),
        figures=[_fig("active", "Team members active", None if empty else 0.33, "—" if empty else "33%", unit="rate",
                      counts="1 of 3 accounts signed in during the last 30 days",
                      formula=None if empty else "Active share = signed in within 30 days (1) ÷ accounts on (3) = 33%",
                      why="No account to count." if empty else None, tone="alert")],
        table=m.Table("team", "Team members",
                      [m.Column("person", "Team member", "text", "Full name; Deleted member when no name was kept"),
                       m.Column("role", "Role", "text", "Candihub role"),
                       m.Column("status", "Status", "text", "Active, Gone quiet, Switched off or Deleted member"),
                       m.Column("last", "Last sign-in", "datetime", "The last successful sign-in, report zone"),
                       m.Column("why", "Why this status", "text", "The rule that set the status")],
                      team_rows, team_disp, len(team_rows), None,
                      [m.Code("Gone quiet", "Account on, no sign-in in 30 days. Set by Candihub from the sign-in log.")]),
        empty=empty, empty_line="No team member has an account." if empty else None)
    return [cvs, jobs, matches, team]


def _track_board(title: str, covers: str, *, empty: bool = False) -> m.Board:
    tone_a = "slate" if empty else "alert"
    tiles = [
        m.BoardTile(1, "Jobs shortlisted", "—" if empty else "57%", None if empty else 0.57,
                    "nothing to divide yet" if empty else "16 of 28 · target 88%",
                    "No change on last week (57%)", tone=tone_a,
                    explain=_ex("Jobs that have a shortlist", None if empty else "Shortlisted rate = jobs with a shortlist (16) ÷ jobs open (28) = 57%",
                                "No job is open, so there is nothing to divide." if empty else None)),
        m.BoardTile(2, "Jobs overdue", "—", None, "Not counted", "Candihub sets no deadline on a job", tone="slate",
                    explain=_ex("Jobs past a deadline", None, "Candihub sets no deadline on a job.")),
        m.BoardTile(3, "Rejection e-mails sent", "—" if empty else "67%", None if empty else 0.67,
                    "nothing to divide yet" if empty else "16 of 24 rejection e-mails",
                    "Rejection e-mails this period: 0 (3–9 Nov 2026: 0)" if empty else "Rejection e-mails this period: 24 (3–9 Nov 2026: 18)",
                    tone="slate" if empty else "warn",
                    explain=_ex("Rejection e-mails sent of those due", None if empty else "Sent rate = sent (16) ÷ sent or due (24) = 67%",
                                "No rejection e-mail was due." if empty else None)),
        m.BoardTile(4, "Rejection e-mails overdue", "0" if empty else "3", 0 if empty else 3,
                    "0% of all rejection e-mails" if empty else "3% of all rejection e-mails",
                    "None overdue" if empty else "Oldest: 31 days late", line2_warning=not empty,
                    tone="ok" if empty else "warn",
                    explain=_ex("Rejection e-mails past their due day and not sent", None if empty else
                                "Overdue share = overdue (3) ÷ all rejection e-mails (96) = 3%",
                                "Nothing is past its due day." if empty else None)),
        m.BoardTile(5, "Good match found", "—" if empty else "43%", None if empty else 0.43,
                    "nothing scored yet" if empty else "12 of 28 jobs", "No change on last week (43%)",
                    tone="slate" if empty else "alert",
                    explain=_ex("Jobs with at least one Strong or Good match", None if empty else
                                "Coverage = jobs with a good match (12) ÷ jobs open (28) = 43%",
                                "No job is open." if empty else None)),
        m.BoardTile(6, "Team members active", "0 of 0" if empty else "9 of 14", 0 if empty else 9, "people",
                    "0 shortlists last week" if empty else "11 shortlists last week", tone="slate",
                    explain=_ex("Team members who signed in during the period", None if empty else
                                "Active share = signed in during the period (9) ÷ accounts (14) = 64%",
                                "No account exists yet." if empty else None)),
    ]
    e = "Nothing in this period yet." if empty else None
    charts = [
        m.BoardChart(1, "donut", "Jobs by status", "0 jobs" if empty else "28 jobs: 16 shortlisted, 7 started, 5 not started",
                     {"total": 0 if empty else 28,
                      "slices": [] if empty else [{"label": "Shortlisted", "count": 16, "tone": "ok"},
                                                 {"label": "Started, no shortlist", "count": 7, "tone": "brand"},
                                                 {"label": "Not started", "count": 5, "tone": "grey"}],
                      "overdue": None, "centre": {"display": "—" if empty else "57%", "word": "done"},
                      **({"empty_text": "No jobs yet."} if empty else {})}),
        m.BoardChart(2, "funnel", "From added to shortlisted", "0 jobs" if empty else "28 jobs added",
                     {"steps": [] if empty else [
                         {"label": "Added", "count": 28, "share_display": "100%"},
                         {"label": "Read by AI", "count": 25, "share_display": "89%"},
                         {"label": "Candidates scored", "count": 22, "share_display": "79%"},
                         {"label": "Good match found", "count": 12, "share_display": "43%"},
                         {"label": "Shortlisted", "count": 16 if False else 10, "share_display": "36%"}],
                      "drop": None if empty else {"index": 3, "count": 10, "text": "Biggest drop: 10 jobs scored but with no good match"},
                      **({"empty_text": "No jobs yet."} if empty else {})}),
        m.BoardChart(3, "by_group", "By job", "lowest 6 of 9 jobs" if not empty else "No jobs yet",
                     {"groups": [] if empty else [
                         {"label": LONG, "rate_a": 0.0, "rate_b": None, "note_a": None, "note_b": "no rejection due yet", "overdue": 2},
                         {"label": "Data analyst <Pune> & \"Mumbai\"", "rate_a": 0.25, "rate_b": 0.5, "note_a": None, "note_b": None, "overdue": 0},
                         {"label": "Backend engineer", "rate_a": 0.6, "rate_b": 0.9, "note_a": None, "note_b": None, "overdue": 1},
                         {"label": "QA lead", "rate_a": None, "rate_b": 1.0, "note_a": "no candidate yet", "note_b": None, "overdue": 0},
                         {"label": "Designer", "rate_a": 0.88, "rate_b": 0.95, "note_a": None, "note_b": None, "overdue": 0},
                         {"label": "Recruiter", "rate_a": 1.0, "rate_b": 1.0, "note_a": None, "note_b": None, "overdue": 0}],
                      "cut": None if empty else {"shown": 6, "total": 9}, "target": 0.88,
                      **({"empty_text": "Nothing to compare yet."} if empty else {})}),
        m.BoardChart(4, "weeks", "Last 8 weeks", "Rejection e-mails sent and due; jobs started and shortlisted",
                     {"weeks": [{"label": f"{d} Nov" if i > 3 else f"{d} Oct", "bar1": 0 if empty else (i * 3) % 13, "bar2": 0 if empty else (i * 2) % 9,
                                 "line_a": None if empty else 0.4 + i * 0.05, "line_b": None if empty else 0.3 + i * 0.03}
                                for i, d in enumerate([22, 29, 5, 12, 19, 26, 2, 9])],
                      "bar_labels": ["Due", "Sent"], "line_labels": ["started", "shortlisted"],
                      "last": {"a": "—" if empty else "75% started", "b": "—" if empty else "51% shortlisted"},
                      **({"empty_text": "Nothing in the last 8 weeks."} if empty else {})}),
        m.BoardChart(5, "how_late", "How late", "Rejection e-mails past their due day",
                     {"buckets": ["1–7 days", "8–30 days", "31–60 days", "Over 60 days"], "track_a": None,
                      "track_b": [0, 0, 0, 0] if empty else [1, 1, 1, 0]}),
        m.BoardChart(6, "by_type", "By score band", "Candidate–job scores by band",
                     {"types": [] if empty else [
                         {"label": "Strong match", "passed": 4, "unchecked": 1, "failed": 0, "not_started": 0, "overdue": 0},
                         {"label": "Good match", "passed": 5, "unchecked": 3, "failed": 1, "not_started": 2, "overdue": 1},
                         {"label": "Partial match", "passed": 2, "unchecked": 6, "failed": 2, "not_started": 1, "overdue": 0},
                         {"label": "Weak match", "passed": 0, "unchecked": 10, "failed": 15, "not_started": 5, "overdue": 3}],
                      "legend": ["Sent", "Not checked yet", "Failed", "Not started"],
                      **({"empty_text": "No scores yet."} if empty else {})}),
    ]
    measure = m.Table("track_a", "Jobs", [m.Column("measure", "Measure", "text", "What is counted"),
                                          m.Column("jobs", "Jobs", "count", "Jobs, whole scope")],
                      [["Jobs open", 0 if empty else 28], ["Shortlisted", 0 if empty else 16], ["Shortlist rate", None if empty else 0.57]],
                      [["Jobs open", "0" if empty else "28"], ["Shortlisted", "0" if empty else "16"], ["Shortlist rate", "—" if empty else "57%"]], 3)
    status_now = m.Table("status_now", "Status now", [m.Column("measure", "Measure", "text", "What is counted"),
                                                       m.Column("strong", "Strong match", "count", "Strong band"),
                                                       m.Column("good", "Good match", "count", "Good band")],
                         [["Sent", 4, 5], ["Failed", 0, 1]], [["Sent", "4", "5"], ["Failed", "0", "1"]], 2)
    breakdown = m.Table("by_group", "By job", [m.Column("group", "Job", "text", "The job"),
                                                m.Column("people", "Team members", "count", "People who worked on it"),
                                                m.Column("rate_a", "Shortlist rate", "rate", "Shortlisted ÷ scored"),
                                                m.Column("overdue", "Rejections overdue", "count", "Past the due day, not sent")],
                        [] if empty else [[LONG, 3, 0.0, 2], ["Backend engineer", 2, 0.6, 1], ["Designer", 1, None, 0]],
                        [] if empty else [[LONG, "3", "0%", "2"], ["Backend engineer", "2", "60%", "1"], ["Designer", "1", "—", "0"]],
                        0 if empty else 3)
    glance = [[t.label, t.display, t.explain.counts, t.explain.formula or (t.explain.why or "—")] for t in tiles]
    return m.Board(
        "track", title, None if empty else "Needs attention", f"{covers} · Weekly report · 10–16 Nov 2026 · Made Mon 17 Nov 2026, 9:00 AM, {ZONE_LABEL}",
        tiles, charts, glance,
        [m.KeyPoint("dot", "slate" if empty else "alert", "No job is open yet, so nothing is shortlisted." if empty else
                    "Only 57% of jobs have a shortlist (16 of 28). The biggest drop: 10 jobs scored but with no good match."),
         m.KeyPoint("dot", "slate", "No job is counted overdue: Candihub sets no deadline on a job."),
         m.KeyPoint("dot", "slate" if empty else "warn", "No rejection e-mail was due." if empty else
                    "Rejection e-mails sent: 67%, 16 of 24 due. 1 is 31–60 days overdue."),
         m.KeyPoint("up", "ok", "Nothing to compare yet." if empty else "Best job: Recruiter, 100% shortlisted. Senior Platform … is at 0%."),
         m.KeyPoint("square", "slate", "No one to chase." if empty else "Chase first: Asha Verma — 2 rejection e-mails overdue.")],
        [] if empty else [["Asha Verma", "Backend engineer", 0, 2, "2 rejection e-mails overdue"],
                          ["Deleted member", "Designer", 0, 1, "1 rejection e-mail overdue"],
                          ["Ravi Kumar (former)", "QA lead", 0, 0, "no rejection due yet"]],
        [m.OversightRow("Jobs shortlisted", "—" if empty else "57%", None if empty else 0.57, "Not counted" if empty else "Needs attention"),
         m.OversightRow("Jobs overdue, of all", "— nothing to count: no deadline", None, "Not counted"),
         m.OversightRow("Rejection e-mails sent", "—" if empty else "67%", None if empty else 0.67, "Not counted" if empty else "Needs attention"),
         m.OversightRow("Good match found", "—" if empty else "43%", None if empty else 0.43, "Not counted" if empty else "Needs attention"),
         m.OversightRow("Rejection e-mails overdue, of all", "0 of 0" if empty else "3 of 96 (3%)", None, "Not counted" if empty else "Watch")],
        None if empty else "Needs attention", [measure, status_now], breakdown,
        [["Workspace", "Candihub platform"], ["Covers", covers], ["Report", title],
         ["Period from", "2026-11-10T00:00:00"], ["Period to", "2026-11-16T23:59:59"], ["Made", "2026-11-17T09:00:00"],
         ["Timezone", ZONE_LABEL]],
        [["Jobs (Track A)", "A job a team member added; done when it has a shortlist."],
         ["Rejection e-mails (Track B)", "Sent = passed; failed = failed; scheduled or held before its due day = not checked yet."],
         ["Rates", "Shortlist rate = jobs with a shortlist ÷ jobs open."],
         ["Oversight", "Under 78% needs attention, under 88% watch, else on track."]])


def _company_board(title: str, covers: str, companies: list[str]) -> m.Board:
    tiles = [
        m.BoardTile(1, "Companies", str(len(companies)), len(companies), f"{len(companies)} chosen", "all still on", tone="slate",
                    explain=_ex("Companies this report covers")),
        m.BoardTile(2, "Active team members", "64%", 0.64, "9 of 14 signed in", "No comparison for a company report", tone="warn",
                    explain=_ex("Accounts with a sign-in in the last 30 days", "Active share = signed in within 30 days (9) ÷ accounts on (14) = 64%")),
        m.BoardTile(3, "New team members", "2", 2, "joined in the period", "3–9 Nov 2026: 0", tone="slate",
                    explain=_ex("Accounts created in the period")),
        m.BoardTile(4, "Switched off", "1", 1, "accounts switched off", "Ravi Kumar, 2 Oct", tone="slate",
                    explain=_ex("Accounts switched off in the period")),
        m.BoardTile(5, "CVs received", "1,204", 1204, "uploaded and from the HR inbox", "3–9 Nov 2026: 1,013", tone="slate",
                    explain=_ex("CVs that arrived in the period")),
        m.BoardTile(6, "Jobs open", "0", 0, "no job is open", "Add a job to start scoring", tone="slate",
                    explain=_ex("Jobs open at the end of the period", why="No company in this report has an open job.")),
    ]
    rows = [{"label": c, "active": 3 + i, "total": 5 + i} for i, c in enumerate(companies)]
    charts = [
        m.BoardChart(1, "activity_by_company", "Activity by company", "team members who signed in", {"rows": rows}),
        m.BoardChart(2, "people_standing", "Where the people stand", "14 accounts",
                     {"parts": [{"label": "Active", "count": 9, "tone": "ok"}, {"label": "Gone quiet", "count": 4, "tone": "warn"},
                                {"label": "Switched off", "count": 1, "tone": "grey"}]}),
        m.BoardChart(3, "joined_left", "Joined vs switched off", "last 8 weeks",
                     {"weeks": [{"label": f"W{i + 1}", "joined": i % 3, "left": 1 if i == 5 else 0} for i in range(8)]}),
        m.BoardChart(4, "quiet_by_company", "Gone quiet by company", "no sign-in in 30 days",
                     {"rows": [{"label": c, "count": i % 3} for i, c in enumerate(companies)]}),
        m.BoardChart(5, "cvs_by_source", "CVs by source", "1,204 CVs",
                     {"rows": [{"label": "Uploaded", "count": 380}, {"label": "HR inbox", "count": 824}]}),
        m.BoardChart(6, "jobs_open", "Jobs open by company", "0 jobs open",
                     {"rows": [], "empty_text": "No company has an open job."}),
    ]
    by_company = m.Table("by_company", "By company",
                         [m.Column("company", "Company", "text", "The company"), m.Column("people", "Team members", "count", "Accounts"),
                          m.Column("active", "Active", "count", "Signed in within 30 days"), m.Column("rate", "Active share", "rate", "Active ÷ accounts")],
                         [[c, 5 + i, 3 + i, (3 + i) / (5 + i)] for i, c in enumerate(companies)],
                         [[c, str(5 + i), str(3 + i), f"{round(100 * (3 + i) / (5 + i))}%"] for i, c in enumerate(companies)], len(companies))
    return m.Board("company", title, None, f"{covers} · Weekly report · 10–16 Nov 2026 · Made Mon 17 Nov 2026, 9:00 AM, {ZONE_LABEL}",
                   tiles, charts, [[t.label, t.display, t.explain.counts, t.explain.formula or t.explain.why or "—"] for t in tiles],
                   [m.KeyPoint("dot", "warn", "64% of team members signed in during the last 30 days (9 of 14)."),
                    m.KeyPoint("dot", "slate", "2 joined and 1 was switched off."),
                    m.KeyPoint("square", "slate", "No company has an open job.")],
                   [], [], None, [], by_company,
                   [["Workspace", title.split(" — ")[0]], ["Covers", covers], ["Period from", "2026-11-10T00:00:00"],
                    ["Period to", "2026-11-16T23:59:59"], ["Made", "2026-11-17T09:00:00"], ["Timezone", ZONE_LABEL]],
                   [["Active", "Signed in during the last 30 days."], ["Gone quiet", "Account on, no sign-in in 30 days."]])


def _login(companies: list[str], rows_per_person: int = 3) -> m.LoginHistory:
    groups = []
    for ci, company in enumerate(companies):
        for pi, (person, role, status) in enumerate([("Asha Verma", "Developer", "Active"), ("Deleted member", "Recruiter", "Deleted member"),
                                                      ("Meera Iyer", "Employee", "Gone quiet")]):
            n = 0 if pi == 2 else rows_per_person
            rows = [[f"2026-11-{10 + (k % 7):02d}T{9 + k % 8:02d}:{(k * 7) % 60:02d}:00+05:30",
                     "Signed in" if k % 4 else "Failed", "Password" if k % 2 else "E-mail code"] for k in range(n)]
            groups.append(m.LoginGroup(person, company, role, status, rows, [["Candihub", n]], n))
    total = sum(g.total for g in groups)
    return m.LoginHistory("2026-11-10", "2026-11-16", "Same dates as the report: 10–16 Nov 2026", "Both: successful and failed",
                          [m.Column("at", "Signed in at", "datetime", "Date and time, report zone"),
                           m.Column("result", "Result", "text", "Signed in or Failed"),
                           m.Column("method", "Signed in with", "text", "Password or e-mail code")],
                          groups, total, False,
                          [["Team members", len(groups)], ["Logins", total], ["Failed", total // 4], ["Days with a login", 7]],
                          "Device and browser, country and time spent are not kept by Candihub.")


def _by_person(companies: list[str], n: int) -> m.Table:
    cols = [m.Column("name", "Team member", "text", "Full name"), m.Column("role", "Role", "text", "Candihub role"),
            m.Column("company", "Company", "text", "The company"), m.Column("status", "Status", "text", "Active / Gone quiet / Switched off"),
            m.Column("last", "Last sign-in", "datetime", "Report zone"), m.Column("joined", "Joined", "date", "Account created"),
            m.Column("logins", "Logins (total)", "count", "Successful sign-ins in the login dates")]
    rows, disp = [], []
    for i in range(n):
        name = "Deleted member" if i % 97 == 1 else f"Team member {i + 1:04d}"
        company = companies[i % len(companies)]
        rows.append([name, "Recruiter", company, "Active" if i % 3 else "Gone quiet", None if i % 5 == 0 else "2026-11-15T10:12:00+05:30",
                     "2025-03-01", i % 40])
        disp.append([name, "Recruiter", company, rows[-1][3], "—" if rows[-1][4] is None else "15 Nov 2026, 10:12 AM", "1 Mar 2025", str(i % 40)])
    return m.Table("by_person", "By person", cols, rows, disp, n, None, [])


def sample_model(kind: str = "platform", *, big: int = 0, test: bool = False) -> m.ReportModel:
    """kind: platform (super admin, business mode, several companies) · company_one · company_many · empty ·
    long (very long names) · large (1,000+ rows: pass big)."""
    empty = kind == "empty"
    long_names = kind in ("long", "large")
    if kind in ("company_one", "company_many"):
        companies = (["Acme Hiring Pvt Ltd"] if kind == "company_one" else
                     ["Acme Hiring Pvt Ltd", "Beta & Sons <Talent>", "1XL Infra"])
        covers = ("Covers: Acme Hiring Pvt Ltd (all people) · Products: all" if kind == "company_one" else
                  "Covers: Acme Hiring Pvt Ltd (3 people), Beta & Sons <Talent> (all people), 1XL Infra (all people) · Products: all")
        name = "Weekly team activity"
        workspace = companies[0] if kind == "company_one" else "Candihub platform"
        board = _company_board(f"{workspace} — {name}", covers, companies)
        sections = _sections(compare=True)
        sheets = [m.Sheet("by_company", "By company", _about("One row per chosen company"), board.breakdown),
                  m.Sheet("by_person", "By person", _about("One row per team member (full name only)"), _by_person(companies, big or 40)),
                  m.Sheet("login_history", "Login history", _about("Every login of every team member in the report"),
                          None, _login(companies, rows_per_person=max(3, (big // (len(companies) * 2)) if big else 3)))]
        mode = "companies"
        single = companies[0] if kind == "company_one" else None
        covered = [m.CoveredCompany(i + 1, c, "all" if i else 3) for i, c in enumerate(companies)]
        left_out = ["Gamma Corp (no longer in Candihub)"] if kind == "company_many" else []
    else:
        name = ("Weekly hiring summary for every company on the platform, with CV intake, matching, shortlists and "
                "rejection e-mails" if long_names else "Weekly hiring summary")
        covers = "Covers: all companies · Products: all"
        workspace = "Candihub platform"
        board = _track_board(f"{workspace} — {name}", covers, empty=empty)
        sections = _sections(empty=empty, big=big, long_names=long_names, compare=not empty)
        jobs_table = sections[1].table
        sheets = [] if empty else [m.Sheet("by_job", "By job", _about("One row per job"), jobs_table)]
        mode, single, covered, left_out = "business", None, [], []
    return m.ReportModel(
        m.SCHEMA_VERSION, m.PRODUCT, m.SCOPE_WORD, "test" if test else "scheduled", workspace, name, "weekly", "Weekly", mode,
        WEEK, None if empty else PREV, "2026-11-17T03:30:00+00:00", "Mon 17 Nov 2026, 9:00 AM", "Asha Verma",
        m.Covers(covers, covered, left_out),
        "" if empty else "Numbers for the Monday stand-up. The jobs sheet has every open role.\nAsk me about anything odd.",
        sections, sheets, board, m.Formats(True, True, True), empty, [
            "candidates' names, e-mails, phones, addresses and links", "CV text and files", "staff e-mail addresses"],
        ["Lists are capped at 20,000 rows."] + (["Gamma Corp was left out: it is no longer in Candihub."] if left_out else []),
        single)
