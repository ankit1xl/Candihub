# featureos:global-header@1.0.0
"""Global search: one index every module contributes to, ranked in a fixed order and filtered by permission.

* **One shape.** Every searchable record enters ``search_documents`` as module, type, reference, title, one line of
  context, status, date and link. The palette, the results page and the endpoints never know what a candidate or a
  job is; each module registers a :class:`Provider` that turns its records into that shape.
* **Fixed ranking**, not a tuned score: 1000 the reference or title equals the query, 500 starts with it, 200 the
  title contains it, 100 the context line contains it, 80 several words that all appear. Ties go to the newest.
  Queries and fields are normalised (trimmed, lower-cased, accents removed), so "jose" finds "José".
* **Permission on the index, not on the screen.** Every document belongs to a company (row-level security: other
  companies' documents do not exist for the caller, not even as a count). Within it, a document is visible when the
  caller's role is in ``roles`` (empty = everyone) and, when ``owner_id`` is set, the caller owns it. Account entries
  are also ``platform_visible``: the super admin, who sees no company's records, finds every account. Hidden documents
  are never returned, never counted in a facet or a total; only ``withheld`` reveals them, as a bare number.
* **Fresh.** After any commit that created, changed or deleted a tracked record, its document is rewritten (or
  removed) from the committed data, so a rolled-back write never appears. On start-up the index is filled for
  modules that are empty or whose provider changed (``backfill_if_needed``), and every night at 02:00
  ``reconcile`` re-reads recent changes and drops documents whose record is gone.
"""

from __future__ import annotations

import logging
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, any_, case, delete, event, false, func, literal, or_, select, text, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import tenancy
from app.db import SessionLocal
from app.models import AppSetting, Candidate, JobDescription, SearchDocument, User

log = logging.getLogger("ats.search")

D = SearchDocument
PAGE_SIZE = 8
MAX_QUERY = 200
VERSIONS_KEY = "search_index_versions"
RECONCILE_KEY = "search_reconcile_last"
RECONCILE_LOCK = (724003, 1)  # pg_try_advisory_lock(namespace, id); 724001 migrations, 724002 rate limits
LIKE_ESCAPE = "\\"
SORTS = ("relevance", "newest", "oldest")
DATE_RANGES = ("", "7", "30", "90", "custom")

SCORE_EXACT, SCORE_PREFIX, SCORE_TITLE, SCORE_SUB, SCORE_WORDS = 1000, 500, 200, 100, 80


# ---------------------------------------------------------------- matching
def normalize(value: str | None) -> str:
    """Lower-case, accents removed, whitespace collapsed: "  José  Fernández " -> "jose fernandez"."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.lower().split())


def ref_query(q_norm: str) -> str:
    """References are shown as "#12" and stored as "12": "#12" and "12" both find record 12."""
    return q_norm.lstrip("#").strip()


def score(q_norm: str, ref_norm: str, title_norm: str, sub_norm: str) -> int:
    """The fixed ranking, in Python. The SQL in :func:`_score_expr` is the same rule; tests hold them together."""
    if not q_norm:
        return 0
    qr = ref_query(q_norm)
    if (qr and ref_norm == qr) or title_norm == q_norm:
        return SCORE_EXACT
    if (qr and ref_norm.startswith(qr)) or title_norm.startswith(q_norm):
        return SCORE_PREFIX
    if q_norm in title_norm:
        return SCORE_TITLE
    if q_norm in sub_norm:
        return SCORE_SUB
    words = q_norm.split()
    if len(words) > 1 and all(w in title_norm or w in sub_norm for w in words):
        return SCORE_WORDS
    return 0


def _escape(value: str) -> str:
    return value.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", r"\%").replace("_", r"\_")


def _contains(column, value: str):
    return column.like(f"%{_escape(value)}%", escape=LIKE_ESCAPE)


def _starts(column, value: str):
    return column.like(f"{_escape(value)}%", escape=LIKE_ESCAPE)


def _score_expr(q_norm: str):
    qr = ref_query(q_norm)
    words = q_norm.split()
    ref_exact = (D.ref_norm == qr) if qr else false()
    ref_prefix = _starts(D.ref_norm, qr) if qr else false()
    all_words = and_(*[or_(_contains(D.title_norm, w), _contains(D.sub_norm, w)) for w in words]) if len(words) > 1 else false()
    return case(
        (or_(ref_exact, D.title_norm == q_norm), SCORE_EXACT),
        (or_(ref_prefix, _starts(D.title_norm, q_norm)), SCORE_PREFIX),
        (_contains(D.title_norm, q_norm), SCORE_TITLE),
        (_contains(D.sub_norm, q_norm), SCORE_SUB),
        (all_words, SCORE_WORDS),
        else_=0,
    )


def _match_clause(q_norm: str):
    """Rows that can score above zero (the same conditions as the score, so the database can skip the rest)."""
    qr = ref_query(q_norm)
    words = q_norm.split()
    conds = [_contains(D.title_norm, q_norm), _contains(D.sub_norm, q_norm)]
    if qr:
        conds += [_starts(D.ref_norm, qr)]
    if len(words) > 1:
        conds.append(and_(*[or_(_contains(D.title_norm, w), _contains(D.sub_norm, w)) for w in words]))
    return or_(*conds)


def _visible_expr(user: User):
    role_ok = or_(func.cardinality(D.roles) == 0, literal(user.role) == any_(D.roles))
    owner_ok = or_(D.owner_id.is_(None), D.owner_id == user.id)
    # Row-level security already hides other companies; the same rule is stated here so it holds on its own.
    if user.role == "super_admin":
        company_ok = D.platform_visible.is_(True)
    elif user.company_id is not None:
        company_ok = D.company_id == user.company_id
    else:
        company_ok = false()
    return and_(role_ok, owner_ok, company_ok)


def can_open(user: User, doc_roles: list[str], owner_id: int | None, company_id: int | None = None,
             platform_visible: bool = False) -> bool:
    """The visibility rule in Python (tests use it to check the SQL)."""
    if doc_roles and user.role not in doc_roles:
        return False
    if user.role == "super_admin":
        if not platform_visible:
            return False
    elif user.company_id is None or company_id != user.company_id:
        return False
    return owner_id is None or owner_id == user.id


# ---------------------------------------------------------------- providers
@dataclass
class Provider:
    module: str
    label: str
    icon: str
    types: tuple[str, ...]
    version: int
    model: type
    to_document: Callable[[Any], dict]
    can_view: Callable[[User], bool] = lambda _u: True  # may the caller see this module at all
    changed_since: Callable[[Session, datetime], Iterable[Any]] | None = None
    order: int = 0


PROVIDERS: dict[str, Provider] = {}
_MODEL_MODULE: dict[type, str] = {}


def register_search_provider(provider: Provider) -> None:
    PROVIDERS[provider.module] = provider
    _MODEL_MODULE[provider.model] = provider.module


def visible_modules(user: User) -> list[Provider]:
    return sorted((p for p in PROVIDERS.values() if p.can_view(user)), key=lambda p: p.order)


def _ref(record_id: int) -> str:
    return f"#{record_id}"


def _join(*parts: str | None) -> str:
    return " · ".join(p.strip() for p in parts if p and p.strip())


def _candidate_doc(c: Candidate) -> dict:
    return {
        "type": "Candidate", "ref_id": _ref(c.id), "title": (c.full_name or "").strip() or f"Candidate #{c.id}",
        "sub": _join(c.current_title, c.location, c.email), "status": "Archived" if c.status == "archived" else "Active",
        "date": c.updated_at or c.created_at, "href": f"/candidates/{c.id}", "owner_id": None, "roles": [],
        "company_id": c.company_id,
    }


JOB_STATUS = {"draft": "Draft", "processing": "Extracting requirements", "review": "Needs review",
              "embedding": "Preparing search", "ready": "Ready", "failed": "Failed", "archived": "Archived"}


def _job_doc(j: JobDescription) -> dict:
    return {
        "type": "Job", "ref_id": _ref(j.id), "title": (j.title or "").strip() or f"Job #{j.id}",
        "sub": _join(j.department, j.location), "status": JOB_STATUS.get(j.status, j.status.replace("_", " ").capitalize()),
        "date": j.updated_at or j.created_at, "href": f"/jobs/{j.id}/match" if j.status == "ready" else f"/jobs/{j.id}",
        "owner_id": None, "roles": [], "company_id": j.company_id,
    }


ROLE_LABEL = {"super_admin": "Super admin", "developer": "Developer", "recruiter": "Recruiter", "employee": "Employee"}
COMPANY_ROLES = ("employee", "recruiter", "developer")


def _user_doc(u: User) -> dict:
    return {
        "type": "Account", "ref_id": _ref(u.id), "title": (u.full_name or "").strip() or u.email,
        "sub": _join(u.email, ROLE_LABEL.get(u.role, u.role)), "status": "Active" if u.is_active else "Deactivated",
        "date": u.last_login_at or u.created_at, "href": "/settings?tab=users", "owner_id": None,
        # Accounts are managed by the company's developers (their own company's) and the super admin (all of them);
        # everyone else sees only a count.
        "roles": ["developer", "super_admin"], "company_id": u.company_id, "platform_visible": True,
    }


register_search_provider(Provider(
    module="candidates", label="Candidates", icon="users", types=("Candidate",), version=2, model=Candidate,
    to_document=_candidate_doc, can_view=lambda u: u.role in COMPANY_ROLES, order=1,
    changed_since=lambda db, at: db.execute(select(Candidate).where(
        or_(Candidate.updated_at >= at, Candidate.last_activity_at >= at, Candidate.created_at >= at))).scalars(),
))
register_search_provider(Provider(
    module="jobs", label="Jobs", icon="briefcase", types=("Job",), version=2, model=JobDescription,
    to_document=_job_doc, can_view=lambda u: u.role in COMPANY_ROLES, order=2,
    changed_since=lambda db, at: db.execute(select(JobDescription).where(
        or_(JobDescription.updated_at >= at, JobDescription.created_at >= at))).scalars(),
))
register_search_provider(Provider(
    module="people", label="People", icon="user-cog", types=("Account",), version=2, model=User,
    to_document=_user_doc, can_view=lambda u: u.role in ("developer", "super_admin"), order=3,
    changed_since=lambda db, at: db.execute(select(User)).scalars(),  # few rows and no updated_at: all of them
))


# ---------------------------------------------------------------- writing the index
def _row(module: str, doc: dict) -> dict:
    return {
        "module": module, "type": doc["type"], "ref_id": doc["ref_id"], "title": doc["title"][:500],
        "sub": (doc.get("sub") or "")[:500], "status": doc.get("status") or "",
        "date": doc.get("date") or datetime.now(timezone.utc), "href": doc["href"], "owner_id": doc.get("owner_id"),
        "roles": list(doc.get("roles") or []), "company_id": doc.get("company_id"),
        "platform_visible": bool(doc.get("platform_visible")), "title_norm": normalize(doc["title"])[:500],
        "sub_norm": normalize(doc.get("sub"))[:500], "ref_norm": normalize(ref_query(doc["ref_id"])),
    }


def upsert(db: Session, module: str, docs: Iterable[dict]) -> int:
    """Write documents for ``module``, keyed on (module, ref_id): repeating a call never duplicates."""
    rows = [_row(module, d) for d in docs]
    for i in range(0, len(rows), 500):
        chunk = rows[i:i + 500]
        stmt = insert(D).values(chunk)
        db.execute(stmt.on_conflict_do_update(
            index_elements=[D.module, D.ref_id],
            set_={c: stmt.excluded[c] for c in ("type", "title", "sub", "status", "date", "href", "owner_id", "roles",
                                                 "company_id", "platform_visible", "title_norm", "sub_norm",
                                                 "ref_norm")} | {"updated_at": func.now()},
        ))
    return len(rows)


def remove(db: Session, module: str, ref_ids: Iterable[str]) -> None:
    ids = list(ref_ids)
    if ids:
        db.execute(delete(D).where(D.module == module, D.ref_id.in_(ids)))


def refresh(pending: Iterable[tuple[str, int]]) -> None:
    """Re-read the given records from the committed data and rewrite (or remove) their documents."""
    by_module: dict[str, set[int]] = {}
    for module, record_id in pending:
        if module in PROVIDERS and record_id is not None:
            by_module.setdefault(module, set()).add(int(record_id))
    if not by_module:
        return
    try:
        # The ids come from the committing session's own writes; each document is rewritten with its record's company.
        with SessionLocal() as db:
            tenancy.bind(db, tenancy.SYSTEM)
            for module, ids in by_module.items():
                p = PROVIDERS[module]
                found = db.execute(select(p.model).where(p.model.id.in_(ids))).scalars().all()
                upsert(db, module, [p.to_document(r) for r in found])
                remove(db, module, [_ref(i) for i in ids - {r.id for r in found}])
            db.commit()
    except Exception:  # noqa: BLE001 - search must never break the write that triggered it; reconcile catches up
        log.exception("search index refresh failed for %s", by_module)


def _after_flush(session: Session, _ctx) -> None:
    pending = session.info.setdefault("search_pending", set())
    for obj in (*session.new, *session.dirty, *session.deleted):
        module = _MODEL_MODULE.get(type(obj))
        if module is not None:
            record_id = getattr(obj, "id", None)
            if record_id is not None:
                pending.add((module, record_id))


def _after_commit(session: Session) -> None:
    pending = session.info.pop("search_pending", None)
    if pending:
        refresh(pending)


_hooks_installed = False
_hooks_lock = threading.Lock()


def install_index_hooks() -> None:
    """Keep the index in step with every ORM write, in every process (API, worker, scripts)."""
    global _hooks_installed
    with _hooks_lock:
        if _hooks_installed:
            return
        event.listen(Session, "after_flush", _after_flush)
        event.listen(Session, "after_commit", _after_commit)
        _hooks_installed = True


def _all_records(db: Session, p: Provider) -> Iterator[Any]:
    yield from db.execute(select(p.model).execution_options(yield_per=500)).scalars()


def _rebuild_module(db: Session, p: Provider) -> int:
    seen: set[str] = set()
    batch: list[dict] = []
    written = 0
    for record in _all_records(db, p):
        doc = p.to_document(record)
        seen.add(doc["ref_id"])
        batch.append(doc)
        if len(batch) >= 500:
            written += upsert(db, p.module, batch)
            batch = []
    written += upsert(db, p.module, batch)
    stale = [r for r in db.execute(select(D.ref_id).where(D.module == p.module)).scalars() if r not in seen]
    remove(db, p.module, stale)
    return written


def backfill_if_needed(db: Session) -> dict[str, int]:
    """search-backfill: fill every module whose index is empty while it has records, or whose provider changed.

    Runs across every company (``SYSTEM`` scope), whatever the session's own tenant is."""
    with tenancy.scoped(db, tenancy.SYSTEM):
        return _backfill(db)


def _backfill(db: Session) -> dict[str, int]:
    setting = db.get(AppSetting, VERSIONS_KEY)
    versions = dict(setting.value) if setting and isinstance(setting.value, dict) else {}
    done: dict[str, int] = {}
    for p in PROVIDERS.values():
        indexed = db.execute(select(func.count()).select_from(D).where(D.module == p.module)).scalar_one()
        has_records = db.execute(select(p.model.id).limit(1)).first() is not None
        if versions.get(p.module) != p.version or (indexed == 0 and has_records):
            done[p.module] = _rebuild_module(db, p)
            versions[p.module] = p.version
    # Documents of modules that no longer exist
    db.execute(delete(D).where(D.module.not_in(list(PROVIDERS))))
    if setting is None:
        db.add(AppSetting(key=VERSIONS_KEY, value=versions))
    else:
        setting.value = versions
    return done


def reconcile(db: Session, now: datetime | None = None) -> dict[str, int]:
    """search-reconcile: re-write records changed in the last 25 hours and drop documents whose record is gone.

    Runs across every company (``SYSTEM`` scope), whatever the session's own tenant is."""
    with tenancy.scoped(db, tenancy.SYSTEM):
        return _reconcile(db, now)


def _reconcile(db: Session, now: datetime | None = None) -> dict[str, int]:
    since = (now or datetime.now(timezone.utc)) - timedelta(hours=25)
    out: dict[str, int] = {}
    for p in PROVIDERS.values():
        changed = list(p.changed_since(db, since)) if p.changed_since else list(_all_records(db, p))
        out[p.module] = upsert(db, p.module, [p.to_document(r) for r in changed])
        existing = {_ref(i) for i in db.execute(select(p.model.id)).scalars()}
        remove(db, p.module, [r for r in db.execute(select(D.ref_id).where(D.module == p.module)).scalars()
                              if r not in existing])
    return out


_reconciled_on: str | None = None  # this process already saw tonight's run (saves a query a minute)


def reconcile_nightly(now_local: datetime | None = None) -> bool:
    """Run :func:`reconcile` once a night, from 02:00 server time, in one process only."""
    global _reconciled_on
    local = now_local or datetime.now()
    if local.hour < 2:
        return False
    today = local.date().isoformat()
    if _reconciled_on == today and now_local is None:
        return False
    with SessionLocal() as db:
        tenancy.bind(db, tenancy.SYSTEM)  # every company's index rows are rewritten from their own records
        got = db.execute(text("SELECT pg_try_advisory_xact_lock(:a, :b)"),
                         {"a": RECONCILE_LOCK[0], "b": RECONCILE_LOCK[1]}).scalar()
        if not got:
            return False
        last = db.get(AppSetting, RECONCILE_KEY)
        if last is not None and last.value == today:
            _reconciled_on = today
            return False
        counts = reconcile(db)
        if last is None:
            db.add(AppSetting(key=RECONCILE_KEY, value=today))
        else:
            last.value = today
        db.commit()
    _reconciled_on = today
    log.info("search index reconciled: %s", counts)
    return True


# ---------------------------------------------------------------- reading the index
class SearchInputError(ValueError):
    """Bad search parameters (422)."""


def clean_query(q: str | None) -> str:
    value = (q or "").strip()
    if not value:
        raise SearchInputError("Type something to search for")
    if len(value) > MAX_QUERY:
        raise SearchInputError(f"Search text is limited to {MAX_QUERY} characters")
    return value


def _item(r) -> dict:
    return {"id": r.ref_id, "module": r.module, "type": r.type, "title": r.title, "sub": r.sub, "status": r.status,
            "date": r.date, "href": r.href}


def _scored(user: User, q_norm: str, modules: list[str]):
    """A subquery of every document matching the query in the given modules, with its score and visibility."""
    return (
        select(D.module, D.type, D.ref_id, D.title, D.sub, D.status, D.date, D.href,
               _score_expr(q_norm).label("score"), _visible_expr(user).label("visible"))
        .where(D.module.in_(modules), _match_clause(q_norm))
        .subquery()
    )


def palette(db: Session, user: User, q: str, module: str | None = None, per_group: int = 3) -> dict:
    """Palette results: visible matches grouped by module, best first, ``per_group`` rows each."""
    q_norm = normalize(clean_query(q))
    allowed = [p.module for p in visible_modules(user)]
    modules = [module] if module in allowed else allowed  # an unknown or hidden scope is ignored
    if not modules:
        return {"groups": [], "total": 0}
    s = _scored(user, q_norm, modules)
    part = {"partition_by": s.c.module}
    ranked = (
        select(s, func.row_number().over(**part, order_by=(s.c.score.desc(), s.c.date.desc(), s.c.ref_id)).label("rn"),
               func.count().over(**part).label("group_total"),
               func.max(s.c.score).over(**part).label("best"),
               func.max(s.c.date).over(**part).label("best_date"))
        .where(s.c.score > 0, s.c.visible.is_(True))
        .subquery()
    )
    rows = db.execute(select(ranked).where(ranked.c.rn <= per_group)
                      .order_by(ranked.c.best.desc(), ranked.c.best_date.desc(), ranked.c.module, ranked.c.rn)).all()
    groups: list[dict] = []
    for r in rows:
        if not groups or groups[-1]["module"] != r.module:
            groups.append({"module": r.module, "label": PROVIDERS[r.module].label, "total": int(r.group_total), "items": []})
        groups[-1]["items"].append(_item(r))
    return {"groups": groups, "total": sum(g["total"] for g in groups)}


@dataclass
class Filters:
    module: list[str] = field(default_factory=list)
    type: list[str] = field(default_factory=list)
    status: list[str] = field(default_factory=list)
    date: str = ""
    date_from: date | None = None
    date_to: date | None = None
    sort: str = "relevance"
    page: int = 1


def parse_filters(module: list[str], type_: list[str], status: list[str], date_range: str | None, date_from: str | None,
                  date_to: str | None, sort: str | None, page: int, today: date | None = None) -> Filters:
    """Validate the results page's parameters. Unknown facet values are kept here and dropped later (they come from
    shared links that outlive a release); an unknown date range is "any time"; bad dates and sorts are errors."""
    today = today or datetime.now(timezone.utc).date()
    sort = sort or "relevance"
    if sort not in SORTS:
        raise SearchInputError("Sort must be relevance, newest or oldest")
    if page < 1:
        raise SearchInputError("Page must be 1 or more")
    rng = date_range if date_range in DATE_RANGES else ""
    f = Filters(module=_dedupe(module), type=_dedupe(type_), status=_dedupe(status), date=rng, sort=sort, page=page)
    if rng == "custom":
        f.date_from, f.date_to = _parse_day(date_from, "From"), _parse_day(date_to, "To")
        if f.date_from > today or f.date_to > today:
            raise SearchInputError("Dates cannot be in the future")
        if f.date_to < f.date_from:
            raise SearchInputError("The To date cannot be before the From date")
    return f


def _dedupe(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip()[:100] for v in values if v and v.strip()))[:50]


def _parse_day(value: str | None, name: str) -> date:
    if not value:
        raise SearchInputError(f"{name} date is required for a custom range")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise SearchInputError(f"{name} date is not a valid date") from None


def _date_ok(s, f: Filters, now: datetime):
    if f.date in ("7", "30", "90"):
        return s.c.date >= now - timedelta(days=int(f.date))
    if f.date == "custom" and f.date_from and f.date_to:
        start = datetime.combine(f.date_from, datetime.min.time(), tzinfo=timezone.utc)
        end = datetime.combine(f.date_to + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        return and_(s.c.date >= start, s.c.date < end)
    return s.c.date.is_not(None)  # always true (date is required), but a column expression PostgreSQL can group by


FACETS = ("module", "type", "status")


def search_page(db: Session, user: User, q: str, f: Filters, now: datetime | None = None) -> dict:
    """The results page: one page of visible matches, facet counts that exclude their own selection, and the number
    of matches hidden by permission."""
    q_norm = normalize(clean_query(q))
    now = now or datetime.now(timezone.utc)
    modules = [p.module for p in visible_modules(user)]
    all_modules = list(PROVIDERS)  # hidden modules still count towards `withheld`
    s = _scored(user, q_norm, all_modules)
    date_ok = _date_ok(s, f, now).label("date_ok")
    combos = db.execute(
        select(s.c.visible, s.c.module, s.c.type, s.c.status, date_ok, func.count().label("n"))
        .where(s.c.score > 0)
        .group_by(s.c.visible, s.c.module, s.c.type, s.c.status, date_ok)
    ).all()
    shown = [c for c in combos if c.visible and c.module in modules]
    hidden = [c for c in combos if not (c.visible and c.module in modules)]

    # Only values this query can reach for this caller are valid; anything else from a shared link is ignored.
    reachable = {k: {getattr(c, k) for c in shown} for k in FACETS}
    selected = {k: [v for v in getattr(f, k) if v in reachable[k]] for k in FACETS}

    def keep(c, skip: str | None = None) -> bool:
        return c.date_ok and all(not selected[k] or getattr(c, k) in selected[k] for k in FACETS if k != skip)

    facets: dict[str, list[dict]] = {}
    for k in FACETS:
        counts: dict[str, int] = {}
        for c in shown:
            if keep(c, skip=k):
                counts[getattr(c, k)] = counts.get(getattr(c, k), 0) + int(c.n)
        for v in selected[k]:
            counts.setdefault(v, 0)  # a ticked value never vanishes from under the person
        values = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0]).lower()))
        facets[k] = [{"value": v, "count": n, **({"label": PROVIDERS[v].label} if k == "module" else {})}
                     for v, n in values]
    total = sum(int(c.n) for c in shown if keep(c))
    withheld = sum(int(c.n) for c in hidden if c.date_ok and all(
        not selected[k] or getattr(c, k) in selected[k] for k in FACETS))

    conds = [s.c.score > 0, s.c.visible.is_(True), s.c.module.in_(modules), _date_ok(s, f, now)]
    conds += [getattr(s.c, k).in_(selected[k]) for k in FACETS if selected[k]]
    order = {
        "relevance": (s.c.score.desc(), s.c.date.desc(), s.c.module, s.c.ref_id),
        "newest": (s.c.date.desc(), s.c.module, s.c.ref_id),
        "oldest": (s.c.date.asc(), s.c.module, s.c.ref_id),
    }[f.sort]
    rows = db.execute(select(s).where(*conds).order_by(*order)
                      .offset((f.page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).all()
    return {
        "items": [_item(r) for r in rows], "total": total, "page": f.page, "pageSize": PAGE_SIZE,
        "facets": facets, "withheld": withheld,
        "applied": {k: selected[k] for k in FACETS},
    }
