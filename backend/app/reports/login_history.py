# featureos:scheduled-reports-module@1.0.10
"""Sign-ins: the Login history sheet, the login counts of By person and Team activity, and the builder's size check
(parts 171-188).

Where they come from: ``audit_logs`` rows ``auth.login`` (a sign-in; ``details`` empty = password, ``{"method": …}``
= an e-mail code) and ``auth.login_failed`` (a refused password for a known account). ``auth.login_code_failed`` rows
name no account and are never tied to anyone, by e-mail or otherwise (part 180). Only the ``method`` key of the
details is read; the IP address is never read (part 178). Candihub is the only product; device, browser, country and
time spent are not kept, so they are not offered (part 177).

Speed (part 188) — every read goes through the partial indexes of migration 020, never through an ``OR``:

* totals: ONE exact grouped count over ``audit_logs_login_user_idx (user_id, created_at)`` with ``user_id = ANY``;
* rows (the Excel file only): one person at a time through the same index, ``CROSS JOIN LATERAL … ORDER BY
  created_at LIMIT <that person's share of the cap>``, so the list stops at the cap without reading past it;
* the size check is one count query;
* last sign-in per person: a backward index scan per person (LATERAL ``ORDER BY created_at DESC LIMIT 1``).

Every query repeats the index predicate ``action IN ('auth.login', 'auth.login_failed')`` literally so the planner
can use the partial index.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import tenancy
from app.reports import explain as ex
from app.reports import model as m
from app.reports.people import Staff, role_word

UTC = timezone.utc
OK, FAILED = "auth.login", "auth.login_failed"
INDEX_PREDICATE = "action IN ('auth.login', 'auth.login_failed')"
KINDS: dict[str, tuple[str, ...]] = {"successful": (OK,), "failed": (FAILED,), "both": (OK, FAILED)}
KINDS_LABEL = {"successful": "Successful logins only", "failed": "Failed logins only",
               "both": "Successful and failed logins"}
METHOD_WORD = {None: "Password", "password": "Password", "email_code": "E-mail code"}
NOT_KEPT = ("Candihub keeps how each person signed in (password or e-mail code) and failed passwords. Device and "
            "browser, country and time spent are not kept, so they are not offered; IP addresses are never read.")
LOGIN_COLUMN_OPTIONS = [{"key": "method", "label": "Signed in with",
                         "line": "Adds a column saying whether the person used their password or an e-mail code."}]
PRODUCTS = (m.PRODUCT,)


# ---------------------------------------------------------------- dates
@dataclass(frozen=True)
class Dates:
    start: datetime
    end: datetime           # exclusive
    label: str              # "Same dates as the report: 5–11 Oct 2026"
    short: str              # "5–11 Oct 2026"
    how: str                # "same dates as the report" / "last 30 days" / "custom dates"
    note: str | None = None


def dates_for(f: m.LoginFilter, period: m.Period, now: datetime, zone: str) -> Dates:
    """The dates a send's Login history covers (part 173): the report's own dates, the 30 days before the send, or
    the custom dates (inclusive, in the report's zone, at most 366 days)."""
    if f.dates == "last_30":
        s, e = now - timedelta(days=30), now
        short = ex.range_label(s, e, zone)
        return Dates(s, e, f"Last 30 days: {short}", short, "last 30 days")
    if f.dates == "custom":
        try:
            a, b = date.fromisoformat(f.date_from or ""), date.fromisoformat(f.date_to or "")
        except ValueError:
            a = b = None
        if a is not None and b is not None and a <= b:
            note = None
            if (b - a).days + 1 > m.LOGIN_CUSTOM_MAX_DAYS:
                b = a + timedelta(days=m.LOGIN_CUSTOM_MAX_DAYS - 1)
                note = f"The custom dates were cut to {m.LOGIN_CUSTOM_MAX_DAYS} days."
            tz = ex.tz(zone)
            s = datetime(a.year, a.month, a.day, tzinfo=tz).astimezone(UTC)
            nb = b + timedelta(days=1)
            e = datetime(nb.year, nb.month, nb.day, tzinfo=tz).astimezone(UTC)
            short = ex.range_label(s, e, zone)
            return Dates(s, e, f"Custom dates: {short}", short, "custom dates", note)
        s, e = ex.parse(period.start), ex.parse(period.end)
        return Dates(s, e, f"Same dates as the report: {period.label}", period.label, "same dates as the report",
                     "The custom dates are missing or reversed, so the report's own dates were used.")
    s, e = ex.parse(period.start), ex.parse(period.end)
    return Dates(s, e, f"Same dates as the report: {period.label}", period.label, "same dates as the report")


# ---------------------------------------------------------------- the four queries (part 188)
TOTALS_SQL = (
    "SELECT user_id, "
    "count(*) FILTER (WHERE action = 'auth.login'), "
    "count(*) FILTER (WHERE action = 'auth.login_failed'), "
    "count(DISTINCT (created_at AT TIME ZONE :z)::date), "
    "count(DISTINCT (created_at AT TIME ZONE :z)::date) FILTER (WHERE action = 'auth.login'), "
    "count(DISTINCT (created_at AT TIME ZONE :z)::date) FILTER (WHERE action = 'auth.login_failed') "
    f"FROM audit_logs WHERE {INDEX_PREDICATE} AND user_id = ANY(:ids) AND action = ANY(:k) "
    "AND created_at >= :s AND created_at < :e GROUP BY user_id")
SIZE_SQL = (f"SELECT count(*) FROM audit_logs WHERE {INDEX_PREDICATE} AND user_id = ANY(:ids) AND action = ANY(:k) "
            "AND created_at >= :s AND created_at < :e")
ROWS_SQL = (
    "SELECT p.uid, l.created_at, l.action, l.method "
    "FROM unnest(CAST(:uids AS bigint[]), CAST(:lims AS integer[])) AS p(uid, lim) "
    "CROSS JOIN LATERAL ("
    "  SELECT a.created_at, a.action, a.details ->> 'method' AS method FROM audit_logs a "
    f"  WHERE a.{INDEX_PREDICATE} AND a.user_id = p.uid AND a.action = ANY(:k) "
    "    AND a.created_at >= :s AND a.created_at < :e "
    "  ORDER BY a.created_at LIMIT p.lim) l")
LAST_SQL = (
    "SELECT p.uid, l.created_at FROM unnest(CAST(:ids AS bigint[])) AS p(uid) "
    "CROSS JOIN LATERAL (SELECT a.created_at FROM audit_logs a "
    f"  WHERE a.{INDEX_PREDICATE} AND a.user_id = p.uid AND a.action = 'auth.login' AND a.created_at < :b "
    "  ORDER BY a.created_at DESC LIMIT 1) l")


# ---------------------------------------------------------------- reads
@dataclass
class Totals:
    logins: int = 0          # successful
    failed: int = 0
    days: int = 0            # distinct days with a counted row (of the chosen kinds), in the report's zone
    ok_days: int = 0         # distinct days with a successful sign-in
    failed_days: int = 0

    def counted(self, kinds: str) -> int:
        return {"successful": self.logins, "failed": self.failed}.get(kinds, self.logins + self.failed)


def _actions(kinds: str) -> list[str]:
    return list(KINDS.get(kinds, KINDS["successful"]))


def totals(db: Session, user_ids: Iterable[int], start: datetime, end: datetime, kinds: str,
           zone: str) -> dict[int, Totals]:
    """One exact grouped count per person (part 188): the totals never come from the shortened list."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    with tenancy.scoped(db, tenancy.SYSTEM):
        rows = db.execute(text(TOTALS_SQL), {"ids": ids, "k": _actions(kinds), "s": start, "e": end,
                                             "z": _pg_zone(zone)}).all()
    return {r[0]: Totals(int(r[1]), int(r[2]), int(r[3]), int(r[4]), int(r[5])) for r in rows}


def size(db: Session, user_ids: Iterable[int], start: datetime, end: datetime, kinds: str) -> int:
    """The size check (part 179): one count query."""
    ids = sorted(set(user_ids))
    if not ids:
        return 0
    with tenancy.scoped(db, tenancy.SYSTEM):
        return int(db.execute(text(SIZE_SQL), {"ids": ids, "k": _actions(kinds), "s": start, "e": end}).scalar_one())


def rows(db: Session, budget: list[tuple[int, int]], start: datetime, end: datetime, kinds: str
         ) -> dict[int, list[tuple[datetime, str, str | None]]]:
    """Each person's logins, oldest first, through the per-person index: ``budget`` is ``[(user id, how many)]``."""
    budget = [(u, n) for u, n in budget if n > 0]
    if not budget:
        return {}
    out: dict[int, list[tuple[datetime, str, str | None]]] = defaultdict(list)
    with tenancy.scoped(db, tenancy.SYSTEM):
        params = {"uids": [u for u, _ in budget], "lims": [n for _, n in budget], "k": _actions(kinds),
                  "s": start, "e": end}
        for r in db.execute(text(ROWS_SQL), params):
            out[r[0]].append((r[1], r[2], r[3]))
    return out


def last_signins(db: Session, user_ids: Iterable[int], before: datetime) -> dict[int, datetime]:
    """Each person's latest successful sign-in before ``before``: one backward index probe per person."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    with tenancy.scoped(db, tenancy.SYSTEM):
        res = db.execute(text(LAST_SQL), {"ids": ids, "b": before}).all()
    return {r[0]: r[1] for r in res}


def _pg_zone(zone: str) -> str:
    """The zone name PostgreSQL is given for day boundaries (the canonical IANA name)."""
    try:
        return str(ex.tz(zone).key)  # type: ignore[union-attr]
    except AttributeError:
        return "UTC"


# ---------------------------------------------------------------- the sheet
@dataclass
class Person:
    staff: Staff
    picked: bool = False


@dataclass
class Built:
    history: m.LoginHistory
    totals: dict[int, Totals] = field(default_factory=dict)
    dates: Dates | None = None


def _day_word(n: int) -> str:
    return "day" if n == 1 else "days"


def _person_line(t: Totals | None, kinds: str, product: str | None) -> str:
    """``Candihub — 6 logins on 3 days`` / ``Total — 9 logins on 4 days`` / ``No logins in this period``."""
    lead = product if product else "Total"
    t = t or Totals()
    if kinds == "failed":
        if not t.failed:
            return "No failed logins in this period"
        return f"{lead} — {ex.plural(t.failed, 'failed login')} on {t.failed_days} {_day_word(t.failed_days)}"
    if kinds == "both":
        if not t.logins and not t.failed:
            return "No logins in this period"
        return (f"{lead} — {ex.count(t.logins)} logged in on {t.ok_days} {_day_word(t.ok_days)}"
                f" · {ex.count(t.failed)} failed")
    if not t.logins:
        return "No logins in this period"
    return f"{lead} — {ex.plural(t.logins, 'login')} on {t.ok_days} {_day_word(t.ok_days)}"


def status_of(s: Staff, zone: str) -> str:
    if s.is_active:
        return "Active"
    return f"Left on {ex.day(s.switched_off_at, zone)}" if s.switched_off_at else "Switched off (date not kept)"


def build(db: Session, people: list[Person], f: m.LoginFilter, period: m.Period, now: datetime, zone: str,
          *, with_rows: bool, cap: int = m.LOGIN_ROW_CAP) -> Built:
    """The Login history sheet: grouped company A→Z, person A→Z, logins oldest first; a count per product and a total
    under each person, every person listed (part 182). ``with_rows`` False reads the totals only (previews of the
    e-mail and the PDF, part 188)."""
    d = dates_for(f, period, now, zone)
    kinds = f.kinds if f.kinds in KINDS else "successful"
    ids = [p.staff.id for p in people]
    tot = totals(db, ids, d.start, d.end, kinds, zone)
    # Switched-off people who were not picked appear only when they logged in during these dates.
    shown = [p for p in people if p.staff.is_active or p.picked or tot.get(p.staff.id)
             or (p.staff.switched_off_at is not None and p.staff.switched_off_at >= d.start)]
    shown.sort(key=lambda p: (p.staff.company.lower(), p.staff.company_id, p.staff.name.lower(), p.staff.id))
    exact = sum(tot.get(p.staff.id, Totals()).counted(kinds) for p in shown)
    budget: list[tuple[int, int]] = []
    left = cap
    for p in shown:
        n = min(tot.get(p.staff.id, Totals()).counted(kinds), left)
        budget.append((p.staff.id, n))
        left -= n
    listed = rows(db, budget, d.start, d.end, kinds) if with_rows else {}
    with_method = "method" in (f.columns or [])
    columns = [m.Column("at", "Date and time", "datetime",
                        f"When the person signed in, in the report's time zone ({period.zone_label}).")]
    if kinds == "both":
        columns.append(m.Column("result", "Result", "text",
                                "✓ Logged in: the sign-in worked. ✗ Failed: a wrong password, or an account that "
                                "was switched off."))
    if with_method:
        columns.append(m.Column("method", "Signed in with", "text",
                                "Password, or an e-mail code sent to the person (Try another way)."))
    groups: list[m.LoginGroup] = []
    by_company: dict[tuple[str, int], list[int]] = defaultdict(list)
    for p in shown:
        s = p.staff
        t = tot.get(s.id)
        out_rows: list[list[m.Cell]] = []
        for at, action, method in listed.get(s.id, []):
            row: list[m.Cell] = [ex.local_iso(at, zone)]
            if kinds == "both":
                row.append("✓ Logged in" if action == OK else "✗ Failed — wrong password or switched-off account")
            if with_method:
                row.append(METHOD_WORD.get(method, "E-mail code") if action == OK else "Password")
            out_rows.append(row)
        counted = (t or Totals()).counted(kinds)
        days = {"successful": (t or Totals()).ok_days, "failed": (t or Totals()).failed_days}.get(kinds, (t or Totals()).days)
        per_product: list[list[m.Cell]] = []
        if counted:
            per_product.append([m.PRODUCT, counted, days, _person_line(t, kinds, m.PRODUCT)])
        per_product.append(["All products", counted, days, _person_line(t, kinds, None)])
        groups.append(m.LoginGroup(person=s.name, company=s.company, role=role_word(s.role), status=status_of(s, zone),
                                   rows=out_rows, per_product=per_product, total=counted))
        by_company[(s.company, s.company_id)].append(s.id)
    capped = exact > cap
    people_with = sum(1 for p in shown if tot.get(p.staff.id, Totals()).counted(kinds))
    noun = {"failed": "failed login"}.get(kinds, "login")
    sentence = (f"{ex.plural(exact, noun)} of {ex.plural(len(shown), 'person', 'people')}, {d.short} ({d.how}). "
                f"{KINDS_LABEL[kinds]}.")
    summary: list[list[m.Cell]] = [
        ["Summary", sentence],
        ["People listed", len(shown)],
        ["People with a login", people_with],
    ]
    if kinds in ("successful", "both"):
        summary.append(["Successful logins", sum((tot.get(i) or Totals()).logins for i in ids)])
    if kinds in ("failed", "both"):
        summary.append(["Failed logins", sum((tot.get(i) or Totals()).failed for i in ids)])
    summary.append(["Products", f"{m.PRODUCT} (the only product; every login is a {m.PRODUCT} login)"])
    summary.append(["Not kept", NOT_KEPT])
    for (cname, _cid), uids in sorted(by_company.items(), key=lambda kv: (kv[0][0].lower(), kv[0][1])):
        n = sum((tot.get(u) or Totals()).counted(kinds) for u in uids)
        if kinds == "both":
            ok = sum((tot.get(u) or Totals()).logins for u in uids)
            fl = sum((tot.get(u) or Totals()).failed for u in uids)
            band = f"{cname} · {ex.plural(len(uids), 'person', 'people')} · {ex.count(ok)} logged in · {ex.count(fl)} failed"
        else:
            band = f"{cname} · {ex.plural(len(uids), 'person', 'people')} · {ex.plural(n, noun)}"
        summary.append([f"Company · {cname}", band])
    notes = [x for x in (d.note,) if x]
    if capped:
        notes.append(f"This sheet lists the first {ex.count(cap)} of {ex.count(exact)} logins; the totals under each "
                     "person count every login.")
    if not with_rows and exact:
        notes.append("Every login is listed in the Login history sheet of the Excel file.")
    history = m.LoginHistory(
        date_from=ex.local(d.start, zone).date().isoformat(),
        date_to=(ex.local(d.end, zone) - timedelta(microseconds=1)).date().isoformat(),
        dates_label=d.label, kinds_label=KINDS_LABEL[kinds], columns=columns, groups=groups,
        total_rows=exact, capped=capped, summary=summary, note=" ".join(notes) or None)
    return Built(history, tot, d)


def about() -> m.About:
    return m.About(
        what="Every login of each person in the report — which day and what time — with a count per product and a "
             "total under each person. Press + / − in Excel to open or fold a person.",
        source="Candihub's sign-in log (the audit log's sign-ins and refused passwords), for the chosen companies' "
               "people only",
        one_row="One sign-in (or one refused password, when failed logins are chosen) of one person",
        measured="Logins are counted exactly; days count the distinct days in the report's time zone a person signed "
                 "in. Place is not kept (no country, no IP address); device and time spent are not kept either.")
