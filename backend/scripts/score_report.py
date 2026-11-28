"""Diagnostic report: score every candidate against every ready job with the current model.

    python -m scripts.score_report [job_id ...]

Read-only: nothing is persisted.
"""

from __future__ import annotations

import sys

from app.config import get_settings
from app.db import SessionLocal
from app.matching.engine import build_job_spec, compute_features
from app.matching.scoring import group_score, score_candidate
from app.models import Candidate, JobDescription


def main(job_ids: list[int] | None = None, verbose: bool = True) -> dict:
    db = SessionLocal()
    out = {}
    try:
        jobs = db.query(JobDescription).filter(JobDescription.status == "ready").order_by(JobDescription.id).all()
        if job_ids:
            jobs = [j for j in jobs if j.id in job_ids]
        cands = db.query(Candidate).filter(Candidate.status == "active").order_by(Candidate.id).all()
        for job in jobs:
            spec = build_job_spec(db, job)
            feats = compute_features(db, job.id, spec, [c.id for c in cands], get_settings().embedding_model)
            for c in cands:
                s = score_candidate(spec, feats[c.id])
                out[(job.id, c.id)] = s.final_score
                print(f"\n=== {job.title} (job {job.id})  x  {c.full_name} (cand {c.id}):  {s.final_score}  [{s.band_label}]"
                      f"  mandatory={s.mandatory_status}")
                for k, v in s.criteria.items():
                    print(f"   {k:<17} {'%5.1f' % v.score if v.applicable else '  n/a'}")
                if not verbose:
                    continue
                for label, groups in (("required", spec.required_groups), ("preferred", spec.preferred_groups)):
                    for g in groups:
                        gs = group_score(g, feats[c.id].groups.get(str(g.id)))
                        ev = feats[c.id].groups.get(str(g.id))
                        print(f"     [{label[:3]}] {g.name[:34]:<34} {gs.credit * 100:5.0f}  {gs.status:<10} "
                              f"lex={gs.lexical:.2f} sem={gs.semantic:.2f} (cos {ev.semantic_similarity or 0:.3f}) "
                              f"items={gs.matched_items}")
                for p in s.criteria["responsibilities"].detail.get("per_requirement", []):
                    print(f"     [resp] {p['similarity']}  {p['normalized']:5.1f}  {p['requirement'][:70]}")
                for r in feats[c.id].roles:
                    print(f"     [role] {r.title}: cos={r.semantic_similarity and round(r.semantic_similarity, 3)} "
                          f"groups={r.groups_evidenced} months={None if r.start is None or r.end is None else r.end - r.start + 1}")
                for p in s.criteria["education"].detail.get("per_requirement", []):
                    print(f"     [edu ] {p['normalized']:5.1f}  {p['requirement'][:70]}")
    finally:
        db.rollback()
        db.close()
    return out


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]] or None)
