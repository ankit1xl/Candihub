from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.api.listing import LIKE_ESCAPE, csv_values, like, search_text
from app.matching import config as C
from app.matching.engine import MatchError, run_match
from app.matching.explain import criteria_payload, explain
from app.matching.scoring import (
    CandidateFeatures,
    CriterionResult,
    JobSpec,
    MandatoryItem,
    ScoreResult,
    ScoringConfigError,
    rank_results,
)
from app.models import (
    Candidate,
    CandidateJobScore,
    JobDescription,
    MatchResult,
    MatchRun,
    ProcessingJob,
    Shortlist,
    ShortlistCandidate,
    User,
)
from app.security import DB, CurrentUser, Member, Recruiter
from app.services.audit import audit

router = APIRouter(tags=["matching"])


@router.get("/scoring-model")
def scoring_model(_: CurrentUser):  # the fixed model, no company data: the super admin sees it too
    """The fixed, backend-defined scoring model (read-only)."""
    return C.public_model()


def score_from_row(r: MatchResult | CandidateJobScore) -> ScoreResult:
    cs = dict(r.criterion_scores)
    items = [MandatoryItem(**i) for i in cs.pop("_mandatory_items", [])]
    rel = cs.pop("_relevant_experience_months", None)
    band = cs.pop("_band", None) or list(C.band(r.final_score))
    return ScoreResult(
        candidate_id=r.candidate_id, final_score=r.final_score, upper_bound=r.score_upper_bound,
        evidence_coverage=r.evidence_coverage, criteria={k: CriterionResult(**v) for k, v in cs.items()},
        mandatory_status=r.mandatory_status, mandatory_items=items, relevant_experience_months=rel,
        band=band[0], band_label=band[1],
    )


def run_spec(run: MatchRun) -> JobSpec | None:
    spec = run.config_snapshot.get("job_spec")
    if not spec or "required_groups" not in spec:
        return None  # run created by an earlier scoring model
    return JobSpec.from_dict(spec)


def result_payload(rank: int, s: ScoreResult, f: CandidateFeatures, spec: JobSpec, c: Candidate | None,
                   ranks: dict | None, rrf: float, shortlisted: bool) -> dict:
    return {
        "rank": rank,
        "candidate_id": s.candidate_id,
        "candidate_name": c.full_name if c else None,
        "current_role": c.current_title if c else None,
        "location": c.location if c else None,
        "total_experience_months": c.total_experience_months if c else None,
        "active_document_id": c.active_document_id if c else None,
        "documented_match_score": s.final_score,
        "score_upper_bound": s.upper_bound,
        "band": s.band,
        "band_label": s.band_label,
        "evidence_coverage": s.evidence_coverage,
        "relevant_experience_months": s.relevant_experience_months,
        "mandatory_requirement_status": s.mandatory_status,
        "mandatory_items": [vars(i) for i in s.mandatory_items],
        "score_breakdown": {k: round(v.score, 1) for k, v in s.criteria.items() if v.applicable},
        "criteria": criteria_payload(s),
        "retrieval": {"ranks": ranks or {}, "rrf": round(rrf, 6)},
        "shortlisted": shortlisted,
        **explain(s, f, spec),
    }


def _shortlisted_ids(db, job_id: int) -> set[int]:
    sl = db.execute(select(Shortlist).where(Shortlist.job_id == job_id)).scalar_one_or_none()
    if sl is None:
        return set()
    return {cid for (cid,) in db.execute(select(ShortlistCandidate.candidate_id).where(ShortlistCandidate.shortlist_id == sl.id))}


def run_out(run: MatchRun, user_name: str | None = None) -> dict:
    return {"id": run.id, "job_id": run.job_id, "mode": run.mode, "pool_size": run.pool_size,
            "retrieval_stats": run.retrieval_stats, "duration_ms": run.duration_ms, "created_at": run.created_at,
            "created_by": user_name, "model_version": run.config_snapshot.get("model_version"),
            "weights": run.config_snapshot.get("weights"), "outdated": run_spec(run) is None}


@router.post("/jobs/{job_id}/match")
def match_job(job_id: int, user: Recruiter, db: DB, limit: int = Query(50, ge=1, le=500)):
    try:
        run, _results = run_match(db, job_id, user.id)
    except (MatchError, ScoringConfigError) as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(db, user.id, "match.run", "job", job_id, {"run_id": run.id, "pool": run.pool_size})
    db.commit()
    return get_run(run.id, user, db, limit=limit, offset=0)


def _job_or_404(db, job_id: int) -> JobDescription:
    """A job of the caller's company (another company's, like a missing one, is "not found")."""
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job


@router.get("/jobs/{job_id}/runs")
def list_runs(job_id: int, _: Member, db: DB, limit: int = Query(20, ge=1, le=100)):
    _job_or_404(db, job_id)
    rows = db.execute(select(MatchRun, User.full_name).outerjoin(User, User.id == MatchRun.created_by)
                      .where(MatchRun.job_id == job_id).order_by(MatchRun.created_at.desc()).limit(limit)).all()
    return [run_out(r, name) for r, name in rows]


@router.get("/match-runs/{run_id}")
def get_run(run_id: int, _: Member, db: DB, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
            mandatory: str | None = None, min_score: float | None = None):
    run = db.get(MatchRun, run_id)
    if run is None:
        raise HTTPException(404, "Search not found")
    spec = run_spec(run)
    if spec is None:
        return {"run": run_out(run), "total": 0, "results": []}
    rows = db.execute(select(MatchResult).where(MatchResult.run_id == run_id).order_by(MatchResult.rank)).scalars().all()
    scored = []
    for r in rows:
        s = score_from_row(r)
        if mandatory and s.mandatory_status not in mandatory.split(","):
            continue
        if min_score is not None and s.final_score < min_score:
            continue
        scored.append((r, s))
    page = scored[offset: offset + limit]
    cands = {c.id: c for c in db.execute(select(Candidate).where(Candidate.id.in_([r.candidate_id for r, _ in page])))
             .scalars()} if page else {}
    sl = _shortlisted_ids(db, run.job_id)
    return {
        "run": run_out(run),
        "total": len(scored),
        "results": [result_payload(r.rank, s, CandidateFeatures.from_dict(r.features), spec, cands.get(r.candidate_id),
                                   r.retrieval_ranks, r.rrf_score, r.candidate_id in sl) for r, s in page],
    }


# ---------------------------------------------------------------- automatic scores (per job)
def _ready_job(db, job_id: int) -> JobDescription:
    job = db.get(JobDescription, job_id)
    if job is None:
        raise HTTPException(404, "Job description not found")
    if job.status != "ready":
        raise HTTPException(400, "Confirm the job requirements first")
    return job


def _live_scores(db, job: JobDescription) -> list[tuple[CandidateJobScore, ScoreResult]]:
    """Current scores of active candidates against the job's current requirements, ranked."""
    if not job.score_spec_hash:
        return []
    rows = db.execute(
        select(CandidateJobScore).join(Candidate, Candidate.id == CandidateJobScore.candidate_id)
        .where(CandidateJobScore.job_id == job.id, CandidateJobScore.spec_hash == job.score_spec_hash,
               Candidate.status == "active")
    ).scalars().all()
    by_id = {r.candidate_id: r for r in rows}
    ranked = rank_results([score_from_row(r) for r in rows])
    return [(by_id[s.candidate_id], s) for s in ranked]


def _scoring_pending(db, job_id: int) -> bool:
    return db.execute(select(ProcessingJob.id).where(
        ProcessingJob.status.in_(["queued", "running"]),
        ((ProcessingJob.job_type == "job_score") & (ProcessingJob.job_description_id == job_id))
        | ProcessingJob.job_type.in_(["cv_score", "cv_process"]),
    ).limit(1)).first() is not None


MANDATORY_STATUSES = ("met", "none", "requires_verification", "missing_evidence", "not_met")


def live_run_out(job: JobDescription, rows: list) -> dict:
    latest = max((r.computed_at for r, _ in rows), default=None)
    return {"id": 0, "job_id": job.id, "mode": "automatic", "pool_size": len(rows), "retrieval_stats": {},
            "duration_ms": None, "created_at": latest, "created_by": None, "model_version": C.MODEL_VERSION,
            "weights": dict(C.WEIGHTS), "outdated": False}


@router.get("/jobs/{job_id}/scores")
def job_scores(job_id: int, _: Member, db: DB, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
               mandatory: str | None = Query(None, max_length=200), min_score: float | None = Query(None, ge=0, le=100),
               band: str | None = Query(None, max_length=100), q: str | None = Query(None, max_length=200)):
    """Every active candidate's automatic score for this job (no search step). Ranks are over all candidates,
    so a filtered list keeps each candidate's overall rank."""
    job = _ready_job(db, job_id)
    ranked = _live_scores(db, job)
    spec = JobSpec.from_dict(job.score_spec) if job.score_spec else None
    mandatory_in = set(csv_values(mandatory, MANDATORY_STATUSES, "mandatory status"))
    bands_in = set(csv_values(band, tuple(k for _, k, _ in C.BANDS), "band"))
    matching_ids: set[int] | None = None
    if term := search_text(q):
        pattern = like(term)
        matching_ids = set(db.execute(select(Candidate.id).where(
            Candidate.id.in_([r.candidate_id for r, _ in ranked]),
            or_(Candidate.full_name.ilike(pattern, escape=LIKE_ESCAPE), Candidate.email.ilike(pattern, escape=LIKE_ESCAPE),
                Candidate.current_title.ilike(pattern, escape=LIKE_ESCAPE),
                Candidate.location.ilike(pattern, escape=LIKE_ESCAPE)))).scalars()) if ranked else set()
    filtered = [(rank, r, s) for rank, (r, s) in enumerate(ranked, start=1)
                if (not mandatory_in or s.mandatory_status in mandatory_in)
                and (not bands_in or s.band in bands_in)
                and (min_score is None or s.final_score >= min_score)
                and (matching_ids is None or r.candidate_id in matching_ids)]
    page = filtered[offset: offset + limit]
    cands = {c.id: c for c in db.execute(select(Candidate).where(Candidate.id.in_([r.candidate_id for _, r, _ in page])))
             .scalars()} if page else {}
    sl = _shortlisted_ids(db, job_id)
    return {
        "run": live_run_out(job, ranked),
        "total": len(filtered),
        "updating": _scoring_pending(db, job_id),
        "results": [result_payload(rank, s, CandidateFeatures.from_dict(r.features), spec, cands.get(r.candidate_id),
                                   {}, 0.0, r.candidate_id in sl) for rank, r, s in page] if spec else [],
    }


def _parse_ids(ids: str) -> list[int]:
    try:
        return [int(x) for x in ids.split(",") if x.strip()][:6]
    except ValueError:
        raise HTTPException(400, "ids must be a comma separated list of candidate ids") from None


def _compare_payload(db, job_id: int, spec: JobSpec, cids: list[int], rows: dict) -> list[dict]:
    """rows: candidate id -> (rank, row with .features, ScoreResult, retrieval ranks, rrf)."""
    cands = {c.id: c for c in db.execute(select(Candidate).where(Candidate.id.in_(cids))).scalars()}
    sl = _shortlisted_ids(db, job_id)
    out = []
    for cid in cids:
        if cid not in rows:
            continue
        rank, row, s, ranks, rrf = rows[cid]
        c = cands.get(cid)
        payload = result_payload(rank, s, CandidateFeatures.from_dict(row.features), spec, c, ranks, rrf, cid in sl)
        if c is not None:
            payload["education"] = [{"degree": e.degree, "field_of_study": e.field_of_study, "institution": e.institution}
                                    for e in c.education]
            payload["certifications"] = [x.name for x in c.certifications]
        out.append(payload)
    return out


@router.get("/jobs/{job_id}/scores/compare")
def compare_scores(job_id: int, _: Member, db: DB, ids: str = Query(..., max_length=200)):
    cids = _parse_ids(ids)
    job = _ready_job(db, job_id)
    if not job.score_spec:
        raise HTTPException(400, "Candidates have not been scored for this job yet")
    spec = JobSpec.from_dict(job.score_spec)
    ranked = _live_scores(db, job)
    rows = {r.candidate_id: (rank, r, s, {}, 0.0) for rank, (r, s) in enumerate(ranked, start=1) if r.candidate_id in cids}
    return {"run": live_run_out(job, ranked), "job": {"id": job.id, "title": job.title}, "job_spec": spec.to_dict(),
            "candidates": _compare_payload(db, job_id, spec, cids, rows)}


@router.get("/candidates/{candidate_id}/scores")
def candidate_scores(candidate_id: int, _: Member, db: DB):
    """This candidate's automatic score for every confirmed job."""
    if db.get(Candidate, candidate_id) is None:
        raise HTTPException(404, "Candidate not found")
    rows = db.execute(
        select(CandidateJobScore, JobDescription.title)
        .join(JobDescription, (JobDescription.id == CandidateJobScore.job_id) & (JobDescription.status == "ready")
              & (JobDescription.score_spec_hash == CandidateJobScore.spec_hash))
        .where(CandidateJobScore.candidate_id == candidate_id)
        .order_by(CandidateJobScore.final_score.desc(), JobDescription.id)
    ).all()
    items = []
    for r, title in rows:
        s = score_from_row(r)
        items.append({"job_id": r.job_id, "job_title": title, "score": round(s.final_score, 1),
                      "upper": round(s.upper_bound, 1), "band": s.band, "band_label": s.band_label,
                      "mandatory_status": s.mandatory_status, "computed_at": r.computed_at,
                      "criteria": criteria_payload(s)})
    pending = db.execute(select(ProcessingJob.id).where(
        ProcessingJob.status.in_(["queued", "running"]), ProcessingJob.job_type.in_(["cv_process", "cv_score", "job_score"])
    ).limit(1)).first() is not None
    ready = db.execute(select(func.count()).where(JobDescription.status == "ready")).scalar_one()
    return {"items": items, "updating": pending, "ready_jobs": ready}


# ---------------------------------------------------------------- comparison
@router.get("/match-runs/{run_id}/compare")
def compare(run_id: int, _: Member, db: DB, ids: str = Query(..., max_length=200)):
    cids = _parse_ids(ids)
    run = db.get(MatchRun, run_id)
    if run is None:
        raise HTTPException(404, "Search not found")
    spec = run_spec(run)
    if spec is None:
        raise HTTPException(400, "This search was made with an earlier scoring model. Run the search again.")
    found = db.execute(select(MatchResult).where(MatchResult.run_id == run_id, MatchResult.candidate_id.in_(cids))).scalars().all()
    rows = {r.candidate_id: (r.rank, r, score_from_row(r), r.retrieval_ranks, r.rrf_score) for r in found}
    out = _compare_payload(db, run.job_id, spec, cids, rows)
    job = db.get(JobDescription, run.job_id)
    return {"run": run_out(run), "job": {"id": job.id, "title": job.title} if job else None,
            "job_spec": spec.to_dict(), "candidates": out}


# ---------------------------------------------------------------- shortlists
def _shortlist(db, job_id: int, user_id: int | None, create: bool) -> Shortlist | None:
    sl = db.execute(select(Shortlist).where(Shortlist.job_id == job_id)).scalar_one_or_none()
    if sl is None and create:
        job = db.get(JobDescription, job_id)
        if job is None:
            raise HTTPException(404, "Job description not found")
        sl = Shortlist(job_id=job_id, name=f"{job.title} shortlist", created_by=user_id)
        db.add(sl)
        db.flush()
    return sl


@router.get("/jobs/{job_id}/shortlist")
def get_shortlist(job_id: int, _: Member, db: DB):
    _job_or_404(db, job_id)
    sl = _shortlist(db, job_id, None, create=False)
    if sl is None:
        return {"job_id": job_id, "items": []}
    rows = db.execute(
        select(ShortlistCandidate, Candidate, User.full_name).join(Candidate, Candidate.id == ShortlistCandidate.candidate_id)
        .outerjoin(User, User.id == ShortlistCandidate.added_by)
        .where(ShortlistCandidate.shortlist_id == sl.id).order_by(ShortlistCandidate.match_score.desc().nulls_last())
    ).all()
    return {"job_id": job_id, "items": [
        {"candidate_id": c.id, "candidate_name": c.full_name, "current_role": c.current_title, "email": c.email,
         "note": s.note, "match_score": s.match_score, "added_by": name, "added_at": s.added_at}
        for s, c, name in rows]}


class ShortlistIn(BaseModel):
    candidate_id: int
    note: str | None = Field(default=None, max_length=2000)
    match_score: float | None = None


@router.post("/jobs/{job_id}/shortlist")
def add_to_shortlist(job_id: int, body: ShortlistIn, user: Recruiter, db: DB):
    if db.get(Candidate, body.candidate_id) is None:
        raise HTTPException(404, "Candidate not found")
    sl = _shortlist(db, job_id, user.id, create=True)
    entry = db.get(ShortlistCandidate, (sl.id, body.candidate_id))
    if entry is None:
        db.add(ShortlistCandidate(shortlist_id=sl.id, candidate_id=body.candidate_id, note=body.note,
                                  match_score=body.match_score, added_by=user.id))
    else:
        entry.note = body.note if body.note is not None else entry.note
        entry.match_score = body.match_score if body.match_score is not None else entry.match_score
    audit(db, user.id, "shortlist.added", "job", job_id, {"candidate_id": body.candidate_id})
    db.commit()
    return {"ok": True}


@router.delete("/jobs/{job_id}/shortlist/{candidate_id}")
def remove_from_shortlist(job_id: int, candidate_id: int, user: Recruiter, db: DB):
    sl = _shortlist(db, job_id, None, create=False)
    if sl is not None:
        entry = db.get(ShortlistCandidate, (sl.id, candidate_id))
        if entry is not None:
            db.delete(entry)
            audit(db, user.id, "shortlist.removed", "job", job_id, {"candidate_id": candidate_id})
            db.commit()
    return {"ok": True}
