# featureos:scheduled-reports-module@1.0.10
"""The Summary board's content (parts 75-88, 162): tiles, chart payloads (contract §3.3), the tables below and their
words. B2 draws it; nothing on it is computed twice.

Two boards:

* **track** (a report about the whole business): Track A = jobs a team member added, done when the job has a
  shortlist; its funnel Added → Read by AI → Candidates scored → Good match found → Shortlisted. Candihub sets no
  deadline on a job, so Track A overdue is not counted ("—", and Notes say why). Track B = rejection e-mails: passed
  = sent, failed = failed, not checked yet = waiting before the due day, overdue = past the company's own due day and
  not sent; skipped e-mails are counted apart. Groups = jobs (one company) or companies (several). Types = the score
  bands of the applicants the e-mails answer. People = the team member who added the job.
* **company** (a report about chosen companies): no oversight badge and no issue charts — six company tiles, six
  company charts, key points and a By company table (part 162). Candihub keeps no money, so the money slots carry CV
  and job counts, and Notes say so.

The board counts the reader's whole scope (part 86): a developer's own company, the super admin's companies.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.reports import catalogue
from app.reports import data as dt
from app.reports import explain as ex
from app.reports import login_history as lh
from app.reports import model as m

UTC = timezone.utc
BUCKETS = ["1–7 days", "8–30 days", "31–60 days", "Over 60 days"]
TYPE_LEGEND = ["Sent", "Waiting, not yet due", "Failed", "Skipped"]
MAX_GROUPS = 6
MAX_CHASE = 10
DROP_TEXT = (
    "{n} never read by the AI",
    "{n} read but with no candidate scored",
    "{n} scored but with no strong or good match",
    "{n} with a good match but nobody shortlisted",
)


# ---------------------------------------------------------------- shared
def weeks(f: dt.Frame, n: int = 8) -> list[tuple[str, datetime, datetime]]:
    """The last ``n`` Monday-to-Sunday weeks (report zone) ending with the week the period ends in."""
    tz = ex.tz(f.zone)
    last_day = (ex.local(f.end, f.zone) - timedelta(microseconds=1)).date()
    monday = last_day - timedelta(days=last_day.weekday())
    out = []
    for i in range(n - 1, -1, -1):
        a = monday - timedelta(weeks=i)
        b = a + timedelta(days=7)
        s = datetime(a.year, a.month, a.day, tzinfo=tz).astimezone(UTC)
        e = datetime(b.year, b.month, b.day, tzinfo=tz).astimezone(UTC)
        out.append((ex.short_day(a), s, e))
    return out


def _tile(slot: int, label: str, value: Any, display: str, line1: str, line2: str, *, tone: m.Tone, counts: str,
          formula: str | None, source: str, why: str | None = None, warn: bool = False) -> m.BoardTile:
    if why is None and value is None:
        why = "Nothing to work this out from yet."
    elif why is None and ex.is_number(value) and value == 0:
        why = f"None: {counts[0].lower() + counts[1:]} — nothing of this in the report's dates."
    return m.BoardTile(slot=slot, label=label, display=display, value=value, line1=line1, line2=line2,
                       line2_warning=warn, tone=tone,
                       explain=m.Explain(counts=counts, formula=formula, why=why, source=source))


def _measure(key: str, title: str, columns: list[m.Column], rows: list[list[m.Cell]], kinds: list[list[str]] | None,
             zone: str) -> m.Table:
    """A measure table: each row's cells are displayed by their own kind (a rate row among counts)."""
    disp = []
    for i, r in enumerate(rows):
        row_kinds = kinds[i] if kinds else [c.kind for c in columns]
        disp.append([dt.cell_text(v, k, zone) for v, k in zip(r, row_kinds)])
    return m.Table(key=key, title=title, columns=columns, rows=rows, display=disp, total_rows=len(rows))


def _about(f: dt.Frame, workspace: str, covers: str, report: str, made_at: datetime) -> list[list[str]]:
    """About this report (part 84): Setting · Value; the three dates carry a third cell, the report zone's
    wall-clock time as ISO without an offset (Excel dates carry no zone)."""
    last = f.end - timedelta(microseconds=1)
    return [
        ["Workspace", workspace], ["Covers", covers], ["Report", report],
        ["Period from", ex.when(f.start, f.zone), ex.wall_iso(f.start, f.zone)],
        ["Period to", ex.when(last, f.zone), ex.wall_iso(last, f.zone)],
        ["Made", ex.when(made_at, f.zone), ex.wall_iso(made_at, f.zone)],
        ["Timezone", f.period.zone_label],
    ]


def _at_a_glance(tiles: list[m.BoardTile]) -> list[list[str]]:
    return [[t.label, t.display, t.explain.counts, t.explain.formula or (t.explain.why or "—")] for t in tiles]


def _tile_notes(tiles: list[m.BoardTile]) -> list[list[str]]:
    out = []
    for t in tiles:
        text = t.explain.formula or t.explain.why or t.explain.counts
        out.append([f"Tile {t.slot} — {t.label}", f"{t.explain.counts}. {text}"])
    return out


def _empty(payload: dict[str, Any], is_empty: bool, sentence: str) -> dict[str, Any]:
    if is_empty:
        payload["empty_text"] = sentence
    return payload


def funnel_payload(steps: list[m.FunnelStep]) -> dict[str, Any]:
    """The step funnel (chart 2): counts with their share of the first step, and the biggest fall named (part 107).
    The first of equal falls is the one named."""
    first = steps[0].count if steps else 0
    drop = None
    best = 0
    for i in range(1, len(steps)):
        fall = steps[i - 1].count - steps[i].count
        if fall > best:
            best = fall
            drop = {"index": i, "count": fall,
                    "text": f"Biggest drop: {DROP_TEXT[i - 1].format(n=ex.plural(fall, 'job'))}"
                            + (" — the very first step." if i == 1 else ".")}
    return _empty({"steps": [{"label": s.label, "count": s.count,
                              "share_display": ex.rate(ex.ratio(s.count, first))} for s in steps], "drop": drop},
                  first == 0, "No job yet: nothing to follow through the steps.")


def donut_payload(done: int, started: int, not_started: int) -> dict[str, Any]:
    """The status donut (chart 1): Track A by status; overdue is not counted (no job deadline), so it is null."""
    total = done + started + not_started
    return _empty({"total": total, "slices": [
        {"label": "Shortlisted", "count": done, "tone": "ok"},
        {"label": "Read, nobody shortlisted", "count": started, "tone": "warn"},
        {"label": "Not read yet", "count": not_started, "tone": "grey"}],
        "overdue": None, "centre": {"display": ex.rate(ex.ratio(done, total)), "word": "shortlisted"}},
        total == 0, "No job yet: the ring fills once a team member adds a job.")


# ================================================================ the track board
def track_board(db: Session, f: dt.Frame, *, title: str, subtitle: str, about: list[list[str]]) -> m.Board:
    jobs_all, jobs_total = dt.jobs_facts(db, f)
    pop = [j for j in jobs_all if j.status != "archived" and j.created_at < f.end]
    done = [j for j in pop if j.shortlisted > 0]
    started = [j for j in pop if j.read and j.shortlisted == 0]
    not_started = [j for j in pop if not j.read and j.shortlisted == 0]
    rate_a = ex.ratio(len(done), len(pop))
    wk = f.end - timedelta(days=7)
    pop_wk = [j for j in pop if j.created_at < wk]
    done_wk = [j for j in pop_wk if j.shortlisted_at is not None and j.shortlisted_at < wk]
    rate_a_wk = ex.ratio(len(done_wk), len(pop_wk))
    steps = dt.track_a_steps(pop)

    rf = dt.rejection_facts(db, f)
    rt = dt.rejection_total(rf)
    rate_b = rt.rate
    share_b = ex.ratio(rt.overdue, rt.total)

    # The second rate: CVs that arrived in the period and were read by the AI (and the same seven days before).
    # "Read" needs processed_at: a file stopped at upload as an exact copy is marked duplicate but was never read,
    # so it counts as received and not as read, the same as the CV reading part's "Read by the AI".
    w = f.where("d.company_id")
    cv = dt.q(db, "SELECT count(*) FILTER (WHERE d.created_at >= :s AND d.created_at < :e), "
                  "count(*) FILTER (WHERE d.created_at >= :s AND d.created_at < :e AND d.status = ANY(:rd) "
                  "  AND d.processed_at IS NOT NULL), "
                  "count(*) FILTER (WHERE d.created_at >= :ws AND d.created_at < :we), "
                  "count(*) FILTER (WHERE d.created_at >= :ws AND d.created_at < :we AND d.status = ANY(:rd) "
                  "  AND d.processed_at IS NOT NULL) "
                  f"FROM candidate_documents d WHERE {w} AND d.created_at >= :ws AND d.created_at < :e",
              f.params(rd=list(dt.READ_DOCS), ws=f.start - timedelta(days=7), we=f.end - timedelta(days=7))).one()
    cv_n, cv_read, cv_n_wk, cv_read_wk = (int(x) for x in cv)
    rate_cv, rate_cv_wk = ex.ratio(cv_read, cv_n), ex.ratio(cv_read_wk, cv_n_wk)

    tf = dt.team_facts(db, f)
    on = [s for s in tf.staff if s.is_active]
    signed = sum(1 for s in on if tf.in_period.get(s.id))
    before = lh.totals(db, [s.id for s in on], f.start - timedelta(days=7), f.end - timedelta(days=7), "successful", f.zone)
    signed_wk = sum(1 for s in on if before.get(s.id) and before[s.id].logins)

    va, vb, vcv = ex.rate_verdict(rate_a), ex.rate_verdict(rate_b), ex.rate_verdict(rate_cv)
    vb_share = ex.share_verdict(rt.overdue, rt.total)
    src_jobs, src_rej = "Jobs & matching", "Settings → Rejection e-mails"
    oldest = ex.duration(rt.oldest) if rt.oldest is not None else None
    tiles = [
        _tile(1, "Jobs with a shortlist", rate_a, ex.rate(rate_a),
              f"{ex.count(len(done))} of {ex.count(len(pop))} · target 88%" if pop else "No job yet",
              ex.week_line(rate_a, rate_a_wk), tone=ex.verdict_tone(va) if rate_a is not None else "slate",
              counts="Jobs (open or being prepared) with at least one candidate on their shortlist",
              formula=ex.formula("Shortlist rate", ("jobs with a shortlist", len(done)), "÷", ("jobs", len(pop)),
                                 result=ex.rate(rate_a)) if pop else None, source=src_jobs,
              why=None if pop else "No job has been added yet, so there is nothing to divide by."),
        _tile(2, "Jobs overdue", None, ex.DASH, "Not counted: Candihub sets no deadline on a job",
              "No due date exists to be late against", tone="slate",
              counts="Jobs past a deadline — Candihub keeps no deadline on a job", formula=None, source=src_jobs,
              why="Not counted: a job in Candihub has no due date, so no job can be late. This is not zero."),
        _tile(3, "Rejection e-mails sent of those due", rate_b, ex.rate(rate_b),
              f"{ex.count(rt.sent)} of {ex.plural(rt.checked_or_due, 'rejection e-mail')}" if rt.checked_or_due
              else "Nothing due yet",
              f"Sent this period: {ex.count(rt.sent_p)}" + (f" (period before {ex.count(rt.sent_pp)})"
                                                             if f.compare and rt.sent_pp is not None else ""),
              tone=ex.verdict_tone(vb) if rate_b is not None else "slate",
              counts="Rejection e-mails sent, of those sent, failed or past their due day",
              formula=ex.formula("Rejection rate", ("sent", rt.sent), "÷",
                                 ("sent, failed or past their due day", rt.checked_or_due), result=ex.rate(rate_b))
              if rt.checked_or_due else None, source=src_rej,
              why=None if rt.checked_or_due else "No rejection e-mail has come due yet, so there is nothing to divide by."),
        _tile(4, "Rejection e-mails past their due day", rt.overdue, ex.count(rt.overdue),
              f"{ex.rate(share_b)} of all rejection e-mails" if rt.total else "No rejection e-mail yet",
              f"Oldest: {oldest} late" if rt.overdue and oldest else "None is late",
              tone=ex.verdict_tone(vb_share) if rt.total else "slate", warn=bool(rt.overdue),
              counts="Rejection e-mails past their due day and not sent, now",
              formula=ex.formula("Overdue share", ("past their due day", rt.overdue), "÷",
                                 ("all rejection e-mails", rt.total), result=ex.rate(share_b)) if rt.total else None,
              source=src_rej,
              why=("None is late: every e-mail whose due day passed was sent, skipped or failed." if rt.total else
                   "No rejection e-mail has been recorded yet.") if not rt.overdue else None),
        _tile(5, "CVs read by the AI", rate_cv, ex.rate(rate_cv),
              f"{ex.count(cv_read)} of {ex.plural(cv_n, 'CV')} read" if cv_n else "Nothing received yet",
              ex.week_line(rate_cv, rate_cv_wk), tone=ex.verdict_tone(vcv) if rate_cv is not None else "slate",
              counts="CVs that arrived in the period and the AI has read",
              formula=ex.formula("Read rate", ("CVs read", cv_read), "÷", ("CVs received", cv_n), result=ex.rate(rate_cv))
              if cv_n else None, source="Processing center",
              why=None if cv_n else "No CV arrived in the period, so there is nothing to divide by."),
        _tile(6, "Team members who signed in", signed, f"{ex.count(signed)} of {ex.count(len(on))}",
              "team members", f"{ex.count(signed_wk)} the seven days before", tone="slate",
              counts="Team members with an account who signed in during the period",
              formula=ex.formula("Activity", ("team members who signed in", signed), "of",
                                 ("team members with an account", len(on)), result=ex.rate(ex.ratio(signed, len(on))))
              if on else None, source="Settings → Users",
              why=None if signed or not on else "Nobody signed in during the period."),
    ]

    # ---- charts
    donut = donut_payload(len(done), len(started), len(not_started))
    first = steps[0].count
    funnel = funnel_payload(steps)
    drop = funnel["drop"]

    groups = _groups(f, pop, rf)
    shown = sorted(groups, key=lambda g: (g["rate_a"] is None, g["rate_a"] if g["rate_a"] is not None else 2,
                                          g["rate_b"] if g["rate_b"] is not None else 2, g["label"].lower()))
    by_group = _empty({"groups": [{"label": g["label"], "rate_a": g["rate_a"], "rate_b": g["rate_b"],
                                   "note_a": None if g["rate_a"] is not None else "no job yet",
                                   "note_b": None if g["rate_b"] is not None else "no rejection e-mail yet",
                                   "overdue": None} for g in shown[:MAX_GROUPS]],
                       "cut": {"shown": MAX_GROUPS, "total": len(groups)} if len(groups) > MAX_GROUPS else None,
                       "target": ex.TARGET}, not groups, "Nothing to compare yet: no job and no rejection e-mail.")

    wks = weeks(f)
    wk_rows = _week_rejections(db, f, wks)
    weeks_payload = []
    for label, s, e in wks:
        p = [j for j in pop if j.created_at < e]
        scored = sum(1 for j in p if j.scored_at is not None and j.scored_at < e)
        short = sum(1 for j in p if j.shortlisted_at is not None and j.shortlisted_at < e)
        due, sent = wk_rows.get(s, (0, 0))
        weeks_payload.append({"label": label, "bar1": due, "bar2": sent,
                              "line_a": ex.ratio(scored, len(p)), "line_b": ex.ratio(short, len(p))})
    la, lb = weeks_payload[-1]["line_a"], weeks_payload[-1]["line_b"]
    weeks_chart = _empty({"weeks": weeks_payload, "bar_labels": ["Came due", "Sent"],
                          "line_labels": ["Jobs scored", "Jobs shortlisted"],  # short: the legend fits 80 px a label
                          "last": {"a": f"{ex.rate(la)} scored", "b": f"{ex.rate(lb)} shortlisted"}},
                         not any(w["bar1"] or w["bar2"] or w["line_a"] for w in weeks_payload),
                         "Nothing in the last 8 weeks: no rejection e-mail came due and no job was scored.")
    how_late = _empty({"buckets": BUCKETS, "track_a": None, "track_b": rt.buckets}, False, "")
    if not any(rt.buckets):
        how_late["empty_text"] = "Nothing is late: no rejection e-mail is past its due day."
    types = []
    for key, label, _rule in dt.BANDS:
        c = dt.rejection_total(rf, lambda k, key=key: k[2] == key)
        types.append({"label": label, "passed": c.sent, "unchecked": c.waiting, "failed": c.failed,
                      "not_started": c.skipped, "overdue": c.overdue})
    by_type = _empty({"types": types, "legend": TYPE_LEGEND}, rt.total == 0,
                     "No rejection e-mail yet, so no score band to show.")
    charts = [
        m.BoardChart(1, "donut", "Jobs by status", f"{ex.plural(len(pop), 'job')} · {ex.count(len(done))} shortlisted", donut),
        m.BoardChart(2, "funnel", "From job to shortlist", f"{ex.plural(first, 'job')} through five steps", funnel),
        m.BoardChart(3, "by_group", f"By {'company' if f.multi else 'job'}",
                     (f"Lowest {MAX_GROUPS} of {len(groups)}" if len(groups) > MAX_GROUPS else
                      f"{ex.plural(len(groups), 'company' if f.multi else 'job', 'companies' if f.multi else 'jobs')}")
                     + " · shortlist rate and rejection rate", by_group),
        m.BoardChart(4, "weeks", "Last 8 weeks", f"Rejection e-mails due and sent; jobs scored and shortlisted, "
                     f"{wks[0][0]} – {ex.range_label(wks[-1][1], wks[-1][2], f.zone)}", weeks_chart),
        m.BoardChart(5, "how_late", "How late", f"{ex.plural(rt.overdue, 'rejection e-mail')} past the due day · "
                     "jobs not counted (no deadline)", how_late),
        m.BoardChart(6, "by_type", "By score band", f"{ex.plural(rt.total, 'rejection e-mail')} by the applicant's band",
                     by_type),
    ]

    # ---- chase first: the team member who added the job, most rejection e-mails past their due day first
    by_job = {j.id: j for j in jobs_all}
    people: dict[str, dict[str, Any]] = {}
    for (cid, jid, _band), c in rf.items():
        if not c.overdue or jid not in by_job:
            continue
        j = by_job[jid]
        key = f"{j.created_by}" if j.created_by is not None else "former:"
        p = people.setdefault(key, {"name": j.added_by, "group": f.company(cid) if f.multi else "Jobs they added",
                                    "b": 0, "oldest": 0.0, "jobs": set()})
        p["b"] += c.overdue
        p["oldest"] = max(p["oldest"], c.oldest or 0)
        p["jobs"].add(jid)
    chase = sorted(people.values(), key=lambda p: (-p["b"], -p["oldest"], p["name"].lower()))[:MAX_CHASE]
    chase_rows: list[list[m.Cell]] = [
        [p["name"], p["group"], None, p["b"],
         f"{ex.plural(p['b'], 'rejection e-mail')} past the due day on {ex.plural(len(p['jobs']), 'job')} · "
         f"oldest {ex.duration(p['oldest'])} late"] for p in chase]

    # ---- oversight
    oversight = [
        m.OversightRow("Jobs with a shortlist (Track A rate)", ex.rate(rate_a) if pop else "— nothing to divide: no job yet",
                       rate_a, va),
        m.OversightRow("Jobs overdue, of all", "— not counted: Candihub sets no deadline on a job", None, "Not counted"),
        m.OversightRow("Rejection e-mails sent of those due (Track B rate)",
                       ex.rate(rate_b) if rt.checked_or_due else "— nothing due yet", rate_b, vb),
        m.OversightRow("CVs read by the AI (second rate)", ex.rate(rate_cv) if cv_n else "— no CV received yet",
                       rate_cv, vcv),
        m.OversightRow("Rejection e-mails past their due day, of all",
                       f"{ex.count(rt.overdue)} of {ex.count(rt.total)} ({ex.rate(share_b)})" if rt.total else
                       "— no rejection e-mail yet", share_b, vb_share),
    ]
    worst = ex.worst([o.result for o in oversight])

    # ---- key points (five)
    drop_line = f" {drop['text']}" if drop else ""
    if pop:
        kp1 = (f"{'Only ' if va != 'On track' else ''}{ex.rate(rate_a)} of jobs have a shortlist "
               f"({ex.count(len(done))} of {ex.count(len(pop))}).{drop_line}")
    else:
        kp1 = "No job yet: nothing to shortlist."
    rb_late = [f"{ex.plural(n, 'is', 'are')} {b} past the due day" for n, b in zip(rt.buckets, BUCKETS) if n]
    kp3 = (f"Rejection rate {ex.rate(rate_b)}: {ex.count(rt.sent)} of {ex.plural(rt.checked_or_due, 'due e-mail')} "
           f"sent." + (f" {ex.count(rt.overdue)} past the due day; the oldest is {oldest} late." if rt.overdue else
                       " None is past its due day.")) if rt.checked_or_due else \
        "No rejection e-mail has come due yet."
    rated = [g for g in groups if g["rate_a"] is not None]
    noun = "company" if f.multi else "job"
    if len(rated) >= 2:
        hi = max(rated, key=lambda g: (g["rate_a"], g["label"]))
        lo = min(rated, key=lambda g: (g["rate_a"], g["label"]))
        kp4 = (f"Best {noun}: {hi['label']}, {ex.rate(hi['rate_a'])} of jobs shortlisted. {lo['label']} is at "
               f"{ex.rate(lo['rate_a'])}.") if f.multi else \
            f"{ex.plural(sum(1 for g in rated if g['rate_a']), 'job')} of {len(rated)} have a shortlist; " \
            f"{ex.plural(sum(1 for g in rated if not g['rate_a']), 'job')} have nobody shortlisted yet."
    else:
        kp4 = f"Only {ex.plural(len(rated), noun, 'companies' if f.multi else 'jobs')} to compare, so no best or worst."
    kp5 = (f"Chase first: {chase[0]['name']} — {ex.plural(chase[0]['b'], 'rejection e-mail')} past the due day."
           if chase else "Nobody to chase: no rejection e-mail of a job is past its due day.")
    key_points = [
        m.KeyPoint("dot", ex.verdict_tone(va), kp1),
        m.KeyPoint("dot", "slate", "Jobs have no deadline in Candihub, so no job is counted as overdue."),
        m.KeyPoint("dot", ex.verdict_tone(vb), kp3 + (" " + "; ".join(rb_late) + "." if rb_late else "")),
        m.KeyPoint("up", "ok", kp4),
        m.KeyPoint("square", "brand", kp5),
    ]

    # ---- measure tables
    shortlisted_p = sum(1 for j in pop if j.shortlisted_at is not None and f.start <= j.shortlisted_at < f.end)
    rej_jobs = {jid for (_c, jid, _b), c in rf.items() if c.total}
    gap = sum(1 for j in done if j.id not in rej_jobs)
    track_a = _measure("track_a", "Jobs (Track A)",
                       [m.Column("measure", "Measure", "text", "What is counted."),
                        m.Column("jobs", "Jobs", "count", "Jobs open or being prepared (archived jobs are left out).")],
                       [["Jobs", len(pop)], ["Read by the AI (started)", len(pop) - len(not_started)],
                        ["Shortlisted (done)", len(done)], ["Not read yet (not started)", len(not_started)],
                        ["Overdue", None], ["Shortlist rate", rate_a],
                        ["Added in this period", sum(1 for j in pop if f.start <= j.created_at < f.end)],
                        ["Shortlisted in this period (first shortlist)", shortlisted_p],
                        ["Shortlisted, no rejection e-mail yet", gap]],
                       [["text", "count"]] * 5 + [["text", "rate"]] + [["text", "count"]] * 3, f.zone)
    band_cols = [m.Column("measure", "Measure", "text", "What is counted.")] + \
        [m.Column(k, label, "count", rule + ".") for k, label, rule in dt.BANDS] + \
        [m.Column("total", "Total", "count", "Every band together.")]

    def by_band(attr: str) -> list[m.Cell]:
        vals = [getattr(dt.rejection_total(rf, lambda k, key=key: k[2] == key), attr) for key, _l, _r in dt.BANDS]
        return [*vals, getattr(rt, attr)]

    status_now = _measure("status_now", "Status now — rejection e-mails by score band", band_cols,
                          [["Sent", *by_band("sent")], ["Waiting, not yet due", *by_band("waiting")],
                           ["Failed", *by_band("failed")], ["Skipped", *by_band("skipped")],
                           ["Past their due day", *by_band("overdue")]], None, f.zone)
    last = f.end - timedelta(microseconds=1)
    in_period = _measure("in_period", f"In this period — {ex.day(f.start, f.zone)} to {ex.day(last, f.zone)}", band_cols,
                         [["Sent", *by_band("sent_p")], ["Failed", *by_band("failed_p")],
                          ["Skipped", *by_band("skipped_p")], ["Came due", *by_band("due_p")]], None, f.zone)

    # ---- the breakdown: one row per group with every figure
    bcols = [m.Column("group", "Company" if f.multi else "Job", "text", "The group the row is about."),
             m.Column("jobs", "Jobs", "count", "Jobs open or being prepared."),
             m.Column("done", "Shortlisted", "count", "Jobs with a shortlist."),
             m.Column("rate_a", "Shortlist rate", "rate", "Shortlisted jobs ÷ jobs."),
             m.Column("sent", "Rejections sent", "count", "Sent, all time."),
             m.Column("failed", "Failed", "count", "Failed, all time."),
             m.Column("overdue", "Past due day", "count", "Past the due day and not sent, now."),
             m.Column("rate_b", "Rejection rate", "rate", "Sent ÷ (sent + failed + past due day)."),
             m.Column("sent_p", "Sent this period", "count", "Sent between the report's dates.")]
    brows = [[g["label"], g["jobs"], g["done"], g["rate_a"], g["sent"], g["failed"], g["overdue"], g["rate_b"],
              g["sent_p"]] for g in sorted(groups, key=lambda g: g["label"].lower())]
    breakdown = dt.table(f, "breakdown", f"By {'company' if f.multi else 'job'}", bcols, brows,
                         "companies" if f.multi else "jobs", limit=0 if len(brows) <= dt.LIST_CAP else dt.LIST_CAP)

    notes = _track_notes(f, tiles, jobs_total, len(jobs_all))
    return m.Board(mode="track", title=title, badge=worst, subtitle=subtitle, tiles=tiles, charts=charts,
                   at_a_glance=_at_a_glance(tiles), key_points=key_points, chase_first=chase_rows,
                   oversight=oversight, oversight_worst=worst, measure_tables=[track_a, status_now, in_period],
                   breakdown=breakdown, about=about, notes=notes)


def _groups(f: dt.Frame, pop: list[dt.Job], rf: dict) -> list[dict[str, Any]]:
    out: dict[Any, dict[str, Any]] = {}

    def g(key: Any, label: str) -> dict[str, Any]:
        return out.setdefault(key, {"label": label, "jobs": 0, "done": 0, "sent": 0, "failed": 0, "overdue": 0,
                                    "sent_p": 0, "checked": 0})

    if f.multi:
        for c in f.companies:
            g(c.id, c.name)
        for j in pop:
            x = g(j.company_id, f.company(j.company_id))
            x["jobs"] += 1
            x["done"] += j.shortlisted > 0
        for (cid, _jid, _b), c in rf.items():
            x = g(cid, f.company(cid))
            x["sent"] += c.sent
            x["failed"] += c.failed
            x["overdue"] += c.overdue
            x["sent_p"] += c.sent_p
            x["checked"] += c.checked_or_due
    else:
        ids = {j.id for j in pop}
        for j in pop:
            x = g(j.id, j.title)
            x["jobs"] = 1
            x["done"] = int(j.shortlisted > 0)
        for (_cid, jid, _b), c in rf.items():
            if jid not in ids:
                continue
            x = out[jid]
            x["sent"] += c.sent
            x["failed"] += c.failed
            x["overdue"] += c.overdue
            x["sent_p"] += c.sent_p
            x["checked"] += c.checked_or_due
    res = []
    for x in out.values():
        if f.multi and not x["jobs"] and not x["checked"] and not x["sent_p"]:
            continue
        x["rate_a"] = ex.ratio(x["done"], x["jobs"])
        x["rate_b"] = ex.ratio(x["sent"], x["checked"])
        res.append(x)
    return res


def _week_rejections(db: Session, f: dt.Frame, wks: list[tuple[str, datetime, datetime]]) -> dict[datetime, tuple[int, int]]:
    """Per week: rejection e-mails that came due, and that were sent."""
    starts = [s for _l, s, _e in wks]
    ends = [e for _l, _s, e in wks]
    rows = dt.q(db, f"WITH r AS ({dt.due_sql(f)}) "
                    "SELECT w.s, (SELECT count(*) FROM r WHERE r.due_at >= w.s AND r.due_at < w.e), "
                    "(SELECT count(*) FROM r WHERE r.status = 'sent' AND r.sent_at >= w.s AND r.sent_at < w.e) "
                    "FROM unnest(CAST(:ws AS timestamptz[]), CAST(:we AS timestamptz[])) AS w(s, e)",
                f.params(ws=starts, we=ends)).all()
    return {r[0]: (int(r[1]), int(r[2])) for r in rows}


def _track_notes(f: dt.Frame, tiles: list[m.BoardTile], jobs_total: int, jobs_read: int) -> list[list[str]]:
    t = catalogue.TRACKS
    notes = [
        ["Track A — jobs", t.track_a + ". Archived jobs are left out."],
        ["Track A steps", " → ".join(t.track_a_steps) + ". A job counts at a step only when it reached every step "
                          "before it, so each step is part of the one before."],
        ["Track A overdue", "Not counted: Candihub sets no deadline on a job, so no job can be late. The figure is "
                            "“—”, which is not zero."],
        ["Track B — rejection e-mails", t.track_b + ". Skipped e-mails (not sent by a rule) are counted apart."],
        ["Track B overdue", t.track_b_overdue + ": each company's own delay, days after the CV arrived."],
        ["Groups", "Companies, when the report covers several; the jobs, when it covers one."],
        ["Types", "The score band of the applicant each rejection e-mail answers: Strong 80+, Good 65–79, Partial "
                  "50–64, Weak under 50. Strong applicants are never rejected automatically."],
        ["People", t.people + "."],
        ["Status now", "As things stand when the report was made."],
        ["In this period", f"What happened between {f.period.label} ({f.period.zone_label})."],
        ["The period", f"{f.period.label}, from midnight to midnight in {f.period.zone_label}."],
        ["Rates", "Shortlist rate = jobs with a shortlist ÷ jobs. Rejection rate = sent ÷ (sent + failed + past the "
                  "due day). Read rate = CVs read ÷ CVs received."],
        ["Last week", "What the tiles compare with: the same figure seven days before the period ended. Candihub keeps "
                      "a job's status as it stands now, so last week's jobs use today's statuses."],
        ["The charts", "Pictures of the tables below: every figure on a chart is in a table on this sheet."],
        ["Oversight", "Rates: under 78% needs attention, 78% to 87% watch, 88% or more on track. Overdue shares: 10% "
                      "or more needs attention, any overdue watch, none on track. Nothing to divide: not counted."],
        ["Colours", "Red needs attention, amber is watched, green is on track, slate is not judged."],
        ["Money", "Candihub keeps no money, so no figure on this report is money (parts 140, 147)."],
        ["Outside systems", "No outside system reports these figures: every number is from Candihub's own records "
                            "(part 144)."],
    ]
    if jobs_total > jobs_read:
        notes.append(["Size", f"The job list stops at {ex.count(dt.LIST_CAP)} jobs (of {ex.count(jobs_total)}); the "
                              "board's job figures count the newest ones read."])
    notes += _tile_notes(tiles)
    notes += [[f"Code · {c.code}", c.meaning] for c in (*dt.BAND_CODES, *dt.REJECTION_CODES, *dt.JOB_CODES)]
    return notes


# ================================================================ the company board (part 162)
def company_board(db: Session, f: dt.Frame, *, title: str, subtitle: str, about: list[list[str]]) -> m.Board:
    cf = dt.company_facts(db, f)
    tf = dt.team_facts(db, f)
    on = [s for s in tf.staff if s.is_active]
    active = [s for s in on if tf.active(s)]
    new = [s for s in tf.staff if f.start <= s.created_at < f.end]
    left = [s for s in tf.staff if not s.is_active and s.switched_off_at and f.start <= s.switched_off_at < f.end]
    off_all = [s for s in tf.staff if not s.is_active]
    prev_new = sum(1 for s in tf.staff if f.prev_start <= s.created_at < f.prev_end) if f.compare else None
    rate = ex.ratio(len(active), len(on))
    cvs = sum(d["cvs"] for d in cf.values())
    uploaded = sum(d["uploaded"] for d in cf.values())
    emailed = sum(d["emailed"] for d in cf.values())
    jobs_open = sum(d["jobs_open"] for d in cf.values())
    prev_cvs = None
    if f.compare:
        pw = f.person_where("d.company_id", "d.uploaded_by", keep="d.source = 'email'")
        prev_cvs = dt.q(db, f"SELECT count(*) FROM candidate_documents d WHERE {f.where('d.company_id')} AND {pw} "
                            "AND d.created_at >= :ps AND d.created_at < :pe", f.params()).scalar_one()
    switched_off = [c for c in f.companies if not c.is_active]
    nobody = [c for c in f.companies if cf[c.id]["on"] and not cf[c.id]["active"]]
    v = ex.rate_verdict(rate)
    tiles = [
        _tile(1, "Companies in this report", len(f.companies), ex.count(len(f.companies)),
              f"{ex.count(len(switched_off))} switched off" if switched_off else "All switched on",
              f"{ex.plural(len(nobody), 'company', 'companies')} with nobody active" if nobody else
              "Someone active at every company", tone="slate", warn=bool(nobody),
              counts="The chosen companies that still exist", formula=None, source="Companies"),
        _tile(2, "Team members active", rate, ex.rate(rate),
              f"{ex.count(len(active))} of {ex.plural(len(on), 'team member')}" if on else "No team member yet",
              "No comparison for a company report", tone=ex.verdict_tone(v) if rate is not None else "slate",
              counts="Team members who signed in during the last 30 days, of those with an account",
              formula=ex.formula("Active rate", ("signed in during the last 30 days", len(active)), "÷",
                                 ("team members with an account", len(on)), result=ex.rate(rate)) if on else None,
              source="Settings → Users", why=None if on else "No team member has an account, so there is nothing to divide by."),
        _tile(3, "New team members", len(new), ex.count(len(new)), f"joined {f.period.label}",
              f"Period before: {ex.count(prev_new)}" if prev_new is not None else "No earlier period to compare",
              tone="slate", counts="Accounts made in the period", formula=None, source="Settings → Users",
              why=f"Nobody joined between {f.period.label}." if not new else None),
        _tile(4, "Team members switched off", len(left), ex.count(len(left)), "switched off in the period",
              f"{ex.count(len(off_all))} switched off in all", tone="warn" if left else "slate",
              counts="Accounts switched off in the period (Candihub never deletes an account)", formula=None,
              source="Settings → Users", why="Nobody was switched off in the period." if not left else None),
        _tile(5, "CVs received", cvs, ex.count(cvs), f"{ex.count(uploaded)} uploaded · {ex.count(emailed)} from the HR inbox",
              f"Period before: {ex.count(prev_cvs)}" if prev_cvs is not None else "No earlier period to compare",
              tone="slate", counts="CV files that reached the chosen companies in the period",
              formula=ex.formula("CVs received", ("uploaded", uploaded), "+", ("from the HR inbox", emailed),
                                 result=ex.count(cvs)), source="Candidates",
              why=f"No CV arrived between {f.period.label}." if not cvs else None),
        _tile(6, "Jobs open", jobs_open, ex.count(jobs_open),
              f"across {ex.plural(sum(1 for d in cf.values() if d['jobs_open']), 'company', 'companies')}",
              "As it stands now", tone="slate", counts="Jobs open when the report was made", formula=None,
              source="Jobs & matching", why="No chosen company has an open job." if not jobs_open else None),
    ]
    rows_sorted = sorted(f.companies, key=lambda c: c.name.lower())
    act = [{"label": c.name, "active": cf[c.id]["active"], "total": cf[c.id]["on"]} for c in rows_sorted]
    standing = [{"label": "Active", "count": len(active), "tone": "ok"},
                {"label": "Gone quiet", "count": len(on) - len(active), "tone": "warn"},
                {"label": "Switched off", "count": len(off_all), "tone": "grey"}]
    wks = weeks(f)
    jl = [{"label": label, "joined": sum(1 for x in tf.staff if s <= x.created_at < e),
           "left": sum(1 for x in tf.staff if x.switched_off_at and s <= x.switched_off_at < e)}
          for label, s, e in wks]
    quiet = sorted(({"label": c.name, "count": cf[c.id]["quiet"]} for c in rows_sorted),
                   key=lambda r: (-r["count"], r["label"].lower()))
    sources = [{"label": "Uploaded by the team", "count": uploaded}, {"label": "From the HR inbox", "count": emailed}]
    jobs_rows = sorted(({"label": c.name, "count": cf[c.id]["jobs_open"]} for c in rows_sorted),
                       key=lambda r: (-r["count"], r["label"].lower()))
    charts = [
        m.BoardChart(1, "activity_by_company", "Activity by company", "Team members active in the last 30 days, of those "
                     "with an account", _empty({"rows": act}, not any(r["total"] for r in act),
                                                "No team member has an account at the chosen companies.")),
        m.BoardChart(2, "people_standing", "Where the people stand", f"{ex.plural(len(tf.staff), 'person', 'people')} "
                     "in this report", _empty({"parts": standing}, not tf.staff, "Nobody is in this report yet.")),
        m.BoardChart(3, "joined_left", "Joined and switched off", f"Last 8 weeks, {wks[0][0]} – "
                     f"{ex.range_label(wks[-1][1], wks[-1][2], f.zone)}",
                     _empty({"weeks": jl}, not any(w["joined"] or w["left"] for w in jl),
                            "Nobody joined or was switched off in the last 8 weeks.")),
        m.BoardChart(4, "quiet_by_company", "Gone quiet by company", "Switched on, no sign-in in 30 days",
                     _empty({"rows": quiet}, not any(r["count"] for r in quiet), "Nobody has gone quiet.")),
        m.BoardChart(5, "cvs_by_source", "CVs by source", f"{ex.plural(cvs, 'CV')} in the period",
                     _empty({"rows": sources}, cvs == 0, "No CV arrived in the period.")),
        m.BoardChart(6, "jobs_open", "Jobs open by company", f"{ex.plural(jobs_open, 'job')} open now",
                     _empty({"rows": jobs_rows}, jobs_open == 0, "No chosen company has an open job.")),
    ]
    most_quiet = quiet[0] if quiet and quiet[0]["count"] else None
    key_points = [
        m.KeyPoint("dot", ex.verdict_tone(v) if rate is not None else "slate",
                   f"{'Only ' if v not in ('On track', 'Not counted') else ''}{ex.rate(rate)} of team members signed "
                   f"in during the last 30 days ({ex.count(len(active))} of {ex.count(len(on))})." if on else
                   "No team member has an account at the chosen companies."),
        m.KeyPoint("dot", "warn" if left else "ok",
                   f"{ex.plural(len(new), 'person', 'people')} joined and {ex.count(len(left))} "
                   f"{'was' if len(left) == 1 else 'were'} switched off in the period."),
        m.KeyPoint("dot", "warn" if most_quiet else "ok",
                   f"Most gone quiet: {most_quiet['label']}, {ex.plural(most_quiet['count'], 'team member')} with no "
                   "sign-in in 30 days." if most_quiet else "Nobody has gone quiet: everyone signed in during the last 30 days."),
        m.KeyPoint("up", "ok", f"{ex.plural(cvs, 'CV')} arrived: {ex.count(uploaded)} uploaded and {ex.count(emailed)} "
                               "from the HR inbox." if cvs else "No CV arrived in the period."),
        m.KeyPoint("square", "brand", f"{ex.plural(jobs_open, 'job')} open now." + (
            f" Most at {jobs_rows[0]['label']} ({ex.count(jobs_rows[0]['count'])})." if jobs_open and len(jobs_rows) > 1
            else "")),
    ]
    people = _measure("people", "People", [m.Column("measure", "Measure", "text", "What is counted."),
                                            m.Column("people", "People", "count", "Team members in this report.")],
                      [["Team members with an account", len(on)], ["Active (signed in, last 30 days)", len(active)],
                       ["Gone quiet", len(on) - len(active)], ["Joined in the period", len(new)],
                       ["Switched off in the period", len(left)], ["Switched off, all", len(off_all)],
                       ["Active rate", rate]], [["text", "count"]] * 6 + [["text", "rate"]], f.zone)
    breakdown = by_company_table(f, cf)
    notes = [
        ["People", "Team members (staff accounts) of the chosen companies; where people were picked, only those. A "
                   "person is counted once."],
        ["Active", "Signed in during the 30 days before the period ended."],
        ["Gone quiet", "Switched on, with no sign-in in those 30 days."],
        ["Switched off", "Candihub switches accounts off and never deletes them; the date is the latest switch-off in "
                         "the audit log, or “date not kept”."],
        ["Comparisons", "New people and CVs compare with the period before. Active people get no comparison: Candihub "
                        "keeps no history of who was active (part 158)."],
        ["Money", "Candihub keeps no revenue, contracts, renewals or licences, so the money tiles carry CV and job "
                  "counts instead (parts 140, 147)."],
        ["Company-owned counts", "CVs, jobs and candidates belong to the company, so they count the whole company even "
                                 "where people were picked — except CVs a picked person uploaded (part 158)."],
        ["The period", f"{f.period.label}, in {f.period.zone_label}."],
        ["Colours", "Red needs attention, amber is watched, green is on track, slate is not judged."],
    ] + _tile_notes(tiles)
    return m.Board(mode="company", title=title, badge=None, subtitle=subtitle, tiles=tiles, charts=charts,
                   at_a_glance=_at_a_glance(tiles), key_points=key_points, chase_first=[], oversight=[],
                   oversight_worst=None, measure_tables=[people], breakdown=breakdown, about=about, notes=notes)


def by_company_table(f: dt.Frame, cf: dict[int, dict[str, Any]], *, key: str = "by_company") -> m.Table:
    """By company (parts 159, 162): one row per chosen company with every people and intake figure."""
    cols = [m.Column("company", "Company", "text", "A chosen company."),
            m.Column("counted", "Who is counted", "text", "All people (live), or the people picked."),
            m.Column("people", "People", "count", "Team members in this report, switched off ones included."),
            m.Column("active", "Active", "count", "Signed in during the last 30 days."),
            m.Column("activity", "Activity %", "rate", "Active ÷ team members with an account."),
            m.Column("new", "New", "count", "Joined in the period."),
            m.Column("left", "Switched off", "count", "Switched off in the period."),
            m.Column("quiet", "Gone quiet", "count", "Switched on, no sign-in in 30 days."),
            m.Column("cvs", "CVs received", "count", "CVs that arrived in the period."),
            m.Column("jobs_open", "Jobs open", "count", "Jobs open now."),
            m.Column("candidates", "Candidates on file", "count", "Candidates not archived, now.")]
    rows = []
    for c in sorted(f.companies, key=lambda c: c.name.lower()):
        d = cf[c.id]
        counted = "All people" if c.id not in f.picked else ex.plural(len(f.picked[c.id]), "person picked",
                                                                      "people picked")
        rows.append([c.name, counted, d["people"], d["active"], ex.ratio(d["active"], d["on"]), d["new"], d["left"],
                     d["quiet"], d["cvs"], d["jobs_open"], d["candidates"]])
    return dt.table(f, key, "By company", cols, rows, "companies", limit=0)
