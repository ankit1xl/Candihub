"""Pipeline C — candidate matching orchestration (database operations + math, no AI).

retrieval (vector / keyword / structured) → RRF pool → evidence features → fitness function
→ deterministic ranking → persisted run (search history).
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.matching import config as C
from app.matching import retrieval
from app.matching.rrf import fused_order, reciprocal_rank_fusion
from app.matching.scoring import (
    CandidateFeatures,
    GroupEvidence,
    ItemEvidence,
    JobSpec,
    RequirementMatch,
    RoleFeature,
    ScoreResult,
    ScoringConfigError,
    SkillGroup,
    SkillItem,
    TextRequirement,
    check_scorable,
    rank_results,
    score_candidate,
)
from app.models import JobDescription, JobRequirement, MatchResult, MatchRun
from app.processing.experience import month_index

MODES = ("hybrid_fitness", "hybrid", "vector_only", "keyword_only")
_URL_EMAIL = re.compile(r"(https?://\S+|www\.\S+|\S+@\S+\.\S+|\b[\w.-]+\.(?:com|io|org|net|dev|ai)/\S*)", re.I)


class MatchError(Exception):
    pass


# ---------------------------------------------------------------- job spec
def build_job_spec(db: Session, job: JobDescription) -> JobSpec:
    reqs = db.execute(
        select(JobRequirement).where(JobRequirement.job_id == job.id).order_by(JobRequirement.kind, JobRequirement.position)
    ).scalars().all()

    def group(r: JobRequirement) -> SkillGroup:
        items = [SkillItem(name=i["name"], aliases=list(i.get("aliases") or []), skill_id=i.get("skill_id"))
                 for i in (r.items or [])] or [SkillItem(name=r.text, skill_id=r.skill_id)]
        return SkillGroup(id=r.id, name=r.text, items=items, aliases=list(r.aliases or []), mandatory=r.is_mandatory,
                          core=(r.weight or 1.0) >= 2.0)

    return JobSpec(
        required_experience_months=job.min_experience_months,
        experience_mandatory=job.experience_mandatory,
        required_groups=[group(r) for r in reqs if r.kind == "required_skill"],
        preferred_groups=[group(r) for r in reqs if r.kind == "preferred_skill"],
        responsibilities=[TextRequirement(r.id, r.text) for r in reqs if r.kind == "responsibility"],
        qualifications=[TextRequirement(r.id, r.text, r.is_mandatory) for r in reqs if r.kind in ("qualification", "certification")],
    )


# ---------------------------------------------------------------- lexical evidence
def term_pattern(terms: list[str]) -> re.Pattern | None:
    """One regex matching any of the terms with technology-aware word boundaries."""
    parts = []
    seen: set[str] = set()
    for t in sorted({t.strip() for t in terms if t and t.strip()}, key=len, reverse=True):
        if t.lower() in seen:
            continue
        seen.add(t.lower())
        # Spaces, hyphens and underscores are interchangeable: "fine-tuning" = "fine tuning" = "finetuning".
        esc = re.escape(t).replace(r"\-", "-").replace(" ", "-").replace("_", "-").replace("-", r"[\s\-_]*")
        # Very short names ("Go", "R", "C") are matched case-sensitively to avoid ordinary words.
        parts.append(f"(?-i:{esc})" if len(t) <= 2 else esc)
    if not parts:
        return None
    return re.compile(r"(?<![\w+#])(?:" + "|".join(parts) + r")(?![\w+#])", re.I)


def find_snippet(pattern: re.Pattern, text_: str, width: int = 110) -> str | None:
    m = pattern.search(text_)
    if not m:
        return None
    start = max(0, m.start() - width // 2)
    end = min(len(text_), m.end() + width // 2)
    return ("…" if start else "") + text_[start:end].strip() + ("…" if end < len(text_) else "")


@dataclass
class CandidateTexts:
    documented: str          # roles + projects (structured data)
    full: str                # whole CV text without links / e-mail addresses
    roles: dict[int, str]    # role id -> role text


def load_texts(db: Session, pool: list[int]) -> dict[int, CandidateTexts]:
    docs = dict(db.execute(text(
        "SELECT c.id, d.extracted_text FROM candidates c JOIN candidate_documents d ON d.id = c.active_document_id "
        "WHERE c.id = ANY(:pool)"), {"pool": pool}).all())
    role_txt: dict[int, dict[int, str]] = defaultdict(dict)
    for rid, cid, title, resp, ach, used in db.execute(text(
        "SELECT id, candidate_id, title, responsibilities, achievements, skills_used FROM candidate_experiences "
        "WHERE candidate_id = ANY(:pool)"), {"pool": pool}):
        role_txt[cid][rid] = " ".join([title or "", *(resp or []), *(ach or []), " ".join(used or [])])
    proj_txt: dict[int, list[str]] = defaultdict(list)
    for cid, name, desc, tech, ach in db.execute(text(
        "SELECT candidate_id, name, description, technologies, achievements FROM candidate_projects "
        "WHERE candidate_id = ANY(:pool)"), {"pool": pool}):
        proj_txt[cid].append(" ".join([name or "", desc or "", " ".join(tech or []), *(ach or [])]))
    out = {}
    for cid in pool:
        documented = " \n ".join([*role_txt[cid].values(), *proj_txt[cid]])
        full = _URL_EMAIL.sub(" ", docs.get(cid) or "")
        out[cid] = CandidateTexts(documented, full + " \n " + documented, role_txt[cid])
    return out


def lexical_status(pattern: re.Pattern | None, t: CandidateTexts) -> tuple[str, str | None]:
    if pattern is None:
        return "missing", None
    snip = find_snippet(pattern, t.documented)
    if snip:
        return "documented", snip
    snip = find_snippet(pattern, t.full)
    if snip:
        return "listed", snip
    return "missing", None


# ---------------------------------------------------------------- features
def compute_features(db: Session, job_id: int, spec: JobSpec, pool: list[int], model: str) -> dict[int, CandidateFeatures]:
    if not pool:
        return {}
    texts = load_texts(db, pool)
    groups = spec.required_groups + spec.preferred_groups
    item_patterns = {(g.id, i.name): term_pattern([i.name, *i.aliases]) for g in groups for i in g.items}
    # A group with aliases is itself a named skill ("RAG"), so its name is evidence too.
    alias_patterns = {g.id: term_pattern([*g.aliases, g.name] if g.aliases else []) for g in groups}
    required_group_patterns = {
        g.id: term_pattern([t for i in g.items for t in (i.name, *i.aliases)] + list(g.aliases)) for g in spec.required_groups
    }

    # Semantic evidence: best CV chunk per (candidate, requirement).
    best: dict[int, dict[int, tuple[float, str | None, str | None]]] = defaultdict(dict)
    req_ids = [g.id for g in groups] + [r.id for r in spec.responsibilities]
    qual_ids = [q.id for q in spec.qualifications]
    queries = []
    if req_ids:
        queries.append((req_ids, "TRUE"))
    if qual_ids:
        queries.append((qual_ids, "ce.section IN ('education', 'certification', 'summary')"))
    for ids, section_filter in queries:
        for cid, rid, section, content, sim in db.execute(text(
            f"""
            SELECT DISTINCT ON (ce.candidate_id, je.requirement_id)
                   ce.candidate_id, je.requirement_id, ce.section, left(ce.content, 320),
                   1 - (ce.embedding <=> je.embedding) AS sim
            FROM job_embeddings je
            JOIN candidate_embeddings ce
              ON ce.candidate_id = ANY(:pool) AND ce.kind = 'chunk' AND ce.model = je.model AND {section_filter}
            WHERE je.job_id = :j AND je.kind = 'requirement' AND je.model = :m AND je.requirement_id = ANY(:ids)
            ORDER BY ce.candidate_id, je.requirement_id, ce.embedding <=> je.embedding
            """), {"pool": pool, "j": job_id, "m": model, "ids": ids}):
            best[cid][rid] = (float(sim), section, content)

    sections = defaultdict(set)
    for cid, section in db.execute(text(
        "SELECT DISTINCT candidate_id, section FROM candidate_embeddings WHERE candidate_id = ANY(:pool) AND kind = 'chunk'"),
            {"pool": pool}):
        sections[cid].add(section)
    has_edu_rows = {cid for (cid,) in db.execute(text(
        "SELECT candidate_id FROM candidate_education WHERE candidate_id = ANY(:pool) UNION "
        "SELECT candidate_id FROM candidate_certifications WHERE candidate_id = ANY(:pool)"), {"pool": pool})}

    # Roles and their semantic relevance to the JD's experience profile.
    roles_by_cand: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in db.execute(text(
        "SELECT id, candidate_id, title, company, start_date, end_date, is_current FROM candidate_experiences "
        "WHERE candidate_id = ANY(:pool) ORDER BY candidate_id, position"), {"pool": pool}).mappings():
        roles_by_cand[row["candidate_id"]].append(dict(row))
    # Role relevance evidence: mean of each role's top-k bullet ↔ requirement matches.
    role_evidence: dict[int, float] = {}
    evidence_ids = [g.id for g in spec.required_groups] + [r.id for r in spec.responsibilities]
    if evidence_ids:
        for ref_id, sim in db.execute(text(
            """
            WITH best AS (
                SELECT ce.ref_id, je.requirement_id, MAX(1 - (ce.embedding <=> je.embedding)) AS sim
                FROM candidate_embeddings ce
                JOIN job_embeddings je ON je.job_id = :j AND je.kind = 'requirement' AND je.model = ce.model
                                      AND je.requirement_id = ANY(:ids)
                WHERE ce.candidate_id = ANY(:pool) AND ce.kind = 'chunk' AND ce.section = 'experience'
                  AND ce.model = :m AND ce.ref_id IS NOT NULL
                GROUP BY ce.ref_id, je.requirement_id
            ), ranked AS (
                SELECT ref_id, sim, ROW_NUMBER() OVER (PARTITION BY ref_id ORDER BY sim DESC) AS rn FROM best
            )
            SELECT ref_id, AVG(sim) FROM ranked WHERE rn <= :k GROUP BY ref_id
            """), {"j": job_id, "ids": evidence_ids, "pool": pool, "m": model, "k": C.ROLE_EVIDENCE_TOP_K}):
            role_evidence[ref_id] = float(sim)
    role_title_sim: dict[int, float] = {}
    for ref_id, sim in db.execute(text(
        "SELECT ce.ref_id, 1 - (ce.embedding <=> je.embedding) FROM candidate_embeddings ce "
        "JOIN job_embeddings je ON je.job_id = :j AND je.kind = 'experience' AND je.model = ce.model "
        "WHERE ce.candidate_id = ANY(:pool) AND ce.kind = 'role' AND ce.model = :m AND ce.ref_id IS NOT NULL"),
            {"j": job_id, "pool": pool, "m": model}):
        role_title_sim[ref_id] = float(sim)
    totals = dict(db.execute(text("SELECT id, total_experience_months FROM candidates WHERE id = ANY(:pool)"), {"pool": pool}).all())

    today_idx = month_index(date.today())
    out: dict[int, CandidateFeatures] = {}
    for cid in pool:
        t = texts[cid]
        gev: dict[str, GroupEvidence] = {}
        for g in groups:
            items = {}
            for i in g.items:
                status, snip = lexical_status(item_patterns[(g.id, i.name)], t)
                items[i.name] = ItemEvidence(status, snip)
            alias_status, _ = lexical_status(alias_patterns[g.id], t)
            sem = best[cid].get(g.id)
            gev[str(g.id)] = GroupEvidence(items, alias_status, sem[0] if sem else None,
                                           sem[2] if sem else None, sem[1] if sem else None)
        matches: dict[str, RequirementMatch] = {}
        for r in [*spec.responsibilities, *spec.qualifications]:
            sem = best[cid].get(r.id)
            matches[str(r.id)] = RequirementMatch(sem[0] if sem else None, sem[1] if sem else None, sem[2] if sem else None)

        roles: list[RoleFeature] = []
        for r in roles_by_cand.get(cid, []):
            start = month_index(r["start_date"]) if r["start_date"] else None
            end = None
            if start is not None:
                if r["is_current"]:
                    end = today_idx
                elif r["end_date"]:
                    end = min(month_index(r["end_date"]), today_idx)
                if end is not None and end < start:
                    start = end = None
            rtext = t.roles.get(r["id"], "")
            evidenced = sum(1 for p in required_group_patterns.values() if p is not None and p.search(rtext))
            roles.append(RoleFeature(r["id"], r["title"], r["company"], start, end, role_evidence.get(r["id"]),
                                     evidenced, role_title_sim.get(r["id"])))

        out[cid] = CandidateFeatures(
            candidate_id=cid, roles=roles, groups=gev, requirement_matches=matches,
            has_sections=bool(sections[cid] & {"experience", "project"}),
            has_education=bool(sections[cid] & {"education", "certification"}) or cid in has_edu_rows,
            total_experience_months=totals.get(cid),
        )
    return out


# ---------------------------------------------------------------- retrieval + ranking
@dataclass
class RetrievalOutput:
    lists: dict[str, list[int]]
    rrf: dict[int, float]
    ranks: dict[int, dict[str, int]]
    pool: list[int]


def retrieve(db: Session, job: JobDescription, spec: JobSpec, model: str) -> RetrievalOutput:
    groups = spec.required_groups + spec.preferred_groups
    terms = []
    for g in groups:
        for i in g.items:
            terms.append(i.name)
            terms.extend(i.aliases[:3])
        terms.extend(g.aliases[:2])
    vec = retrieval.vector_search(db, job.id, model, C.VECTOR_LIMIT)
    kw = retrieval.keyword_search(db, terms[:120], job.title, C.KEYWORD_LIMIT)
    st = retrieval.structured_search(
        db,
        [i.skill_id for g in spec.required_groups for i in g.items if i.skill_id],
        [i.skill_id for g in spec.preferred_groups for i in g.items if i.skill_id],
        spec.required_experience_months, C.STRUCTURED_LIMIT,
    )
    lists = {"vector": [c for c, _ in vec], "keyword": [c for c, _ in kw], "structured": [c for c, _ in st]}
    rrf, ranks = reciprocal_rank_fusion(lists, k=C.RRF_K)
    return RetrievalOutput(lists, rrf, ranks, fused_order(rrf)[: C.MAX_POOL])


def run_match(
    db: Session, job_id: int, user_id: int | None, mode: str = "hybrid_fitness", persist: bool = True,
) -> tuple[MatchRun | None, list[dict[str, Any]]]:
    if mode not in MODES:
        raise MatchError(f"Unknown mode {mode}")
    started = time.perf_counter()
    job = db.get(JobDescription, job_id)
    if job is None:
        raise MatchError("Job description not found")
    if job.status != "ready":
        raise MatchError("Confirm the job requirements first — the job description has not been prepared for search yet")
    spec = build_job_spec(db, job)
    check_scorable(spec)
    model = get_settings().embedding_model
    r = retrieve(db, job, spec, model)

    feats: dict[int, CandidateFeatures] = {}
    if mode == "hybrid_fitness":
        feats = compute_features(db, job.id, spec, r.pool, model)
        scored = rank_results([score_candidate(spec, f) for f in feats.values()], r.rrf)
        ordered: list[tuple[int, ScoreResult | None]] = [(s.candidate_id, s) for s in scored]
    else:
        key = {"hybrid": None, "vector_only": "vector", "keyword_only": "keyword"}[mode]
        ordered = [(cid, None) for cid in (r.pool if key is None else r.lists[key])]

    elapsed = int((time.perf_counter() - started) * 1000)
    run = None
    if persist:
        run = MatchRun(
            job_id=job.id, mode=mode, pool_size=len(r.pool),
            retrieval_stats={k: len(v) for k, v in r.lists.items()} | {"pool": len(r.pool)},
            duration_ms=elapsed, created_by=user_id,
            config_snapshot={"model_version": C.MODEL_VERSION, "weights": dict(C.WEIGHTS), "job_spec": spec.to_dict(),
                             "embedding_model": model},
        )
        db.add(run)
        db.flush()
        rows = []
        for rank, (cid, s) in enumerate(ordered, start=1):
            if s is None:
                continue
            rows.append(MatchResult(
                run_id=run.id, candidate_id=cid, rank=rank, final_score=s.final_score, score_upper_bound=s.upper_bound,
                evidence_coverage=s.evidence_coverage, mandatory_status=s.mandatory_status,
                criterion_scores=s.criterion_scores_dict() | {
                    "_mandatory_items": [vars(i) for i in s.mandatory_items],
                    "_relevant_experience_months": s.relevant_experience_months,
                    "_band": [s.band, s.band_label],
                },
                features=feats[cid].to_dict(), rrf_score=r.rrf.get(cid, 0.0), retrieval_ranks=r.ranks.get(cid, {}),
            ))
        db.add_all(rows)
        db.flush()
    return run, [{"candidate_id": cid, "rank": i, "score": s} for i, (cid, s) in enumerate(ordered, start=1)]


__all__ = ["run_match", "MatchError", "ScoringConfigError", "build_job_spec", "compute_features", "retrieve"]
