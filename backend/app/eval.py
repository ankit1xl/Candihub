"""Recommendation-quality evaluation harness.

Compares keyword-only, vector-only, hybrid (RRF) and hybrid + fitness ranking against
recruiter-reviewed relevance labels. No AI calls are made.

Labels file (JSON):
    {"jobs": [{"job_id": 12, "relevant_candidate_ids": [3, 17, 42]}, ...]}

Usage:
    python -m app.eval labels.json
"""

from __future__ import annotations

import json
import math
import sys
from statistics import mean

from sqlalchemy import text

from app import tenancy
from app.db import session_scope
from app.matching.engine import MODES, run_match


def precision_at(ranked: list[int], relevant: set[int], k: int) -> float:
    return sum(1 for c in ranked[:k] if c in relevant) / k


def recall(ranked: list[int], relevant: set[int]) -> float:
    return sum(1 for c in set(ranked) if c in relevant) / len(relevant) if relevant else 0.0


def ndcg_at(ranked: list[int], relevant: set[int], k: int) -> float:
    dcg = sum(1 / math.log2(i + 2) for i, c in enumerate(ranked[:k]) if c in relevant)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(k, len(relevant))))
    return dcg / ideal if ideal else 0.0


def evaluate(labels: dict) -> dict[str, dict[str, float]]:
    per_mode: dict[str, list[dict[str, float]]] = {m: [] for m in MODES}
    for item in labels["jobs"]:
        relevant = set(item["relevant_candidate_ids"])
        with tenancy.use(tenancy.SYSTEM), session_scope() as db:  # which company the job belongs to
            company_id = db.execute(text("SELECT company_id FROM job_descriptions WHERE id = :j"),
                                    {"j": item["job_id"]}).scalar()
        if company_id is None:
            sys.exit(f"Job {item['job_id']} does not exist")
        with tenancy.use(tenancy.company(company_id)), session_scope() as db:  # ranks that company's candidates only
            for mode in MODES:
                _, results = run_match(db, item["job_id"], None, mode=mode, persist=False)
                ranked = [r["candidate_id"] for r in results]
                per_mode[mode].append({
                    "P@10": precision_at(ranked, relevant, 10), "P@20": precision_at(ranked, relevant, 20),
                    "Recall": recall(ranked, relevant), "nDCG@10": ndcg_at(ranked, relevant, 10),
                })
            db.rollback()
    return {m: {k: round(mean(r[k] for r in rows), 4) for k in rows[0]} for m, rows in per_mode.items() if rows}


def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    with open(sys.argv[1], encoding="utf-8") as fh:
        report = evaluate(json.load(fh))
    print(f"{'mode':<16}" + "".join(f"{k:>10}" for k in next(iter(report.values()))))
    for mode, metrics in report.items():
        print(f"{mode:<16}" + "".join(f"{v:>10.3f}" for v in metrics.values()))


if __name__ == "__main__":
    main()
