"""Pipeline C, step 1 — hybrid retrieval. Three independent searches, all in PostgreSQL.

* Vector: HNSW approximate nearest-neighbour search on section pairs
  (JD summary ↔ CV profile, JD required skills ↔ CV skills, JD experience ↔ CV experience).
* Keyword: PostgreSQL full-text search over skill lexemes, titles and CV text.
* Structured: normalized skill matches (documented first) and experience.
"""

from __future__ import annotations

import re

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.processing.skills import skill_slug

VECTOR_PAIRS = (("summary", "profile"), ("required_skills", "skills"), ("experience", "experience"))
_SAFE_LEXEME = re.compile(r"^[a-z0-9]+$")


def _vec_param(name: str):
    return bindparam(name, type_=Vector(get_settings().embedding_dimensions))


def job_vectors(db: Session, job_id: int, model: str) -> dict[str, list]:
    """JD section vectors. Selected through the ORM column so pgvector decodes them to arrays
    (a raw text() query would return the vector's string form)."""
    from sqlalchemy import select

    from app.models import JobEmbedding

    rows = db.execute(
        select(JobEmbedding.kind, JobEmbedding.embedding).where(
            JobEmbedding.job_id == job_id, JobEmbedding.model == model, JobEmbedding.requirement_id.is_(None)
        )
    ).all()
    return {k: e for k, e in rows}


def vector_search(db: Session, job_id: int, model: str, limit: int) -> list[tuple[int, float]]:
    """Union of ANN results for each section pair; candidate score = mean similarity of available pairs."""
    jv = job_vectors(db, job_id, model)
    ef = int(max(100, min(1000, limit + 100)))
    db.execute(text(f"SET LOCAL hnsw.ef_search = {ef}"))
    db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    pool: set[int] = set()
    for jd_kind, cv_kind in VECTOR_PAIRS:
        if jd_kind not in jv:
            continue
        stmt = text(
            f"""
            SELECT ce.candidate_id FROM candidate_embeddings ce
            WHERE ce.kind = '{cv_kind}' AND ce.model = :m
            ORDER BY ce.embedding <=> :q
            LIMIT :k
            """
        ).bindparams(_vec_param("q"))
        pool.update(r[0] for r in db.execute(stmt, {"q": jv[jd_kind], "m": model, "k": limit}))
    if not pool:
        return []
    # Exact similarities for every pair across the pooled candidates.
    parts, params = [], {"pool": list(pool), "m": model}
    for i, (jd_kind, cv_kind) in enumerate(VECTOR_PAIRS):
        if jd_kind not in jv:
            continue
        params[f"q{i}"] = jv[jd_kind]
        parts.append(
            f"SELECT candidate_id, 1 - (embedding <=> :q{i}) AS sim FROM candidate_embeddings "
            f"WHERE kind = '{cv_kind}' AND model = :m AND candidate_id = ANY(:pool)"
        )
    stmt = text(
        "SELECT x.candidate_id, AVG(x.sim) AS score FROM (" + " UNION ALL ".join(parts) + ") x "
        "JOIN candidates c ON c.id = x.candidate_id AND c.status = 'active' "
        "GROUP BY x.candidate_id ORDER BY score DESC, x.candidate_id LIMIT :k"
    ).bindparams(*[_vec_param(f"q{i}") for i, (jd_kind, _c) in enumerate(VECTOR_PAIRS) if jd_kind in jv])
    params["k"] = limit
    return [(cid, float(score)) for cid, score in db.execute(stmt, params)]


def build_keyword_queries(skill_names: list[str], title: str | None) -> tuple[str, str]:
    """Return (to_tsquery 'simple' string of skill lexemes, websearch_to_tsquery string)."""
    lexemes = sorted({skill_slug(s) for s in skill_names if _SAFE_LEXEME.match(skill_slug(s))})
    phrases = [s for s in skill_names if s]
    if title:
        phrases.append(title)
    ws = " or ".join('"' + re.sub(r'["\\]', " ", p) + '"' for p in phrases)
    return " | ".join(lexemes), ws


def keyword_search(db: Session, skill_names: list[str], title: str | None, limit: int) -> list[tuple[int, float]]:
    lex, ws = build_keyword_queries(skill_names, title)
    if not lex and not ws:
        return []
    q = "websearch_to_tsquery('english', :ws)"
    if lex:
        q = f"(to_tsquery('simple', :lex) || {q})"
    rows = db.execute(
        text(
            f"""
            SELECT c.id, ts_rank_cd(c.search_tsv, q.query, 32) AS rank
            FROM candidates c, (SELECT {q} AS query) q
            WHERE c.status = 'active' AND c.search_tsv @@ q.query
            ORDER BY rank DESC, c.id
            LIMIT :k
            """
        ),
        {"lex": lex, "ws": ws, "k": limit},
    ).all()
    return [(cid, float(r)) for cid, r in rows]


def structured_search(
    db: Session, required_ids: list[int], preferred_ids: list[int], min_months: int | None, limit: int
) -> list[tuple[int, float]]:
    """Rank by documented required-skill matches, any required matches, preferred matches, experience."""
    all_ids = list({*required_ids, *preferred_ids})
    if all_ids:
        rows = db.execute(
            text(
                """
                SELECT c.id,
                       SUM(CASE WHEN cs.skill_id = ANY(:req) AND cs.evidence_status = 'documented' THEN 1 ELSE 0 END) AS req_doc,
                       SUM(CASE WHEN cs.skill_id = ANY(:req) THEN 1 ELSE 0 END) AS req_any,
                       SUM(CASE WHEN cs.skill_id = ANY(:pref) THEN 1 ELSE 0 END) AS pref_any,
                       CASE WHEN CAST(:min AS integer) IS NULL THEN 0
                            WHEN c.total_experience_months >= CAST(:min AS integer) THEN 1 ELSE 0 END AS exp_ok,
                       COALESCE(c.total_experience_months, 0) AS months
                FROM candidate_skills cs
                JOIN candidates c ON c.id = cs.candidate_id AND c.status = 'active'
                WHERE cs.skill_id = ANY(:all)
                GROUP BY c.id
                ORDER BY req_doc DESC, req_any DESC, pref_any DESC, exp_ok DESC, months DESC, c.id
                LIMIT :k
                """
            ),
            {"req": required_ids or [0], "pref": preferred_ids or [0], "all": all_ids, "min": min_months, "k": limit},
        ).all()
        return [(r[0], float(r[1] * 100 + r[2] * 10 + r[3] + r[4] * 0.5)) for r in rows]
    if min_months:
        rows = db.execute(
            text(
                "SELECT id, total_experience_months FROM candidates WHERE status = 'active' "
                "AND total_experience_months >= :min ORDER BY total_experience_months DESC, id LIMIT :k"
            ),
            {"min": min_months, "k": limit},
        ).all()
        return [(cid, float(m)) for cid, m in rows]
    return []
