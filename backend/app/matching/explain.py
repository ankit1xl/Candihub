"""Explainable recommendations, generated from stored features and scores (no AI calls)."""

from __future__ import annotations

from typing import Any

from app.matching import config as C
from app.matching.scoring import CandidateFeatures, JobSpec, ScoreResult, group_score

CRITERION_LABELS = {
    "required_skills": "Required skills",
    "responsibilities": "Responsibilities",
    "experience": "Relevant experience",
    "preferred_skills": "Preferred skills",
    "education": "Education",
}


def _months(m: int | None) -> str:
    if m is None:
        return "unknown"
    y, mo = divmod(m, 12)
    parts = []
    if y:
        parts.append(f"{y} yr" + ("s" if y != 1 else ""))
    if mo or not parts:
        parts.append(f"{mo} mo")
    return " ".join(parts)


def _groups(spec_groups, f: CandidateFeatures) -> list[dict[str, Any]]:
    out = []
    for g in spec_groups:
        ev = f.groups.get(str(g.id))
        gs = group_score(g, ev)
        evidence = None
        if ev:
            for name in gs.matched_items:
                ie = ev.items.get(name)
                if ie and ie.evidence:
                    evidence = ie.evidence
                    break
            if evidence is None and gs.status in ("semantic", "partial") and ev.semantic_evidence:
                evidence = ev.semantic_evidence
        out.append({
            "id": g.id, "name": g.name, "status": gs.status, "credit": round(gs.credit * 100),
            "matched_items": gs.matched_items, "items": [i.name for i in g.items], "mandatory": g.mandatory,
            "evidence": evidence,
            "listed_only": [n for n in gs.matched_items if ev and ev.items[n].status == "listed"],
        })
    return out


def explain(score: ScoreResult, f: CandidateFeatures, spec: JobSpec) -> dict[str, Any]:
    required = _groups(spec.required_groups, f)
    preferred = _groups(spec.preferred_groups, f)
    strong = [g["name"] for g in required if g["credit"] >= 75]
    partial = [g["name"] for g in required if 25 <= g["credit"] < 75]
    missing = [g["name"] for g in required if g["credit"] < 25]

    evidence: list[dict[str, Any]] = []
    for g in required + preferred:
        if g["evidence"] and g["credit"] >= 25:
            evidence.append({"requirement": g["name"], "kind": "skill", "status": g["status"], "cv_text": g["evidence"],
                             "matched_items": g["matched_items"], "credit": g["credit"]})
    for item in score.criteria["responsibilities"].detail.get("per_requirement", []):
        m = f.requirement_matches.get(str(item["id"]))
        if m and m.evidence and item["normalized"] >= 25:
            evidence.append({"requirement": item["requirement"], "kind": "responsibility", "normalized_score": item["normalized"],
                             "similarity": item["similarity"], "section": m.section, "cv_text": m.evidence})

    lines: list[str] = []
    rs = score.criteria["required_skills"]
    if rs.applicable:
        lines.append(f"Covers {len(strong)} of {len(required)} required skill areas fully"
                     + (f" and {len(partial)} partly" if partial else "") + f" (coverage {rs.detail['coverage']:.0f}%).")
    exp = score.criteria["experience"]
    if exp.applicable:
        if exp.detail.get("reason"):
            lines.append(f"Experience: {exp.detail['reason'].lower()}.")
        else:
            lines.append(f"{_months(exp.detail.get('relevant_months'))} of relevant experience against "
                         f"{_months(exp.detail.get('required_months'))} required"
                         + (" — some relevant roles have no dates." if exp.detail.get("undated_relevant_roles") else "."))
    resp = score.criteria["responsibilities"]
    if resp.applicable and resp.detail.get("per_requirement"):
        well = sum(1 for p in resp.detail["per_requirement"] if p["normalized"] >= 60)
        lines.append(f"Has done work closely matching {well} of {len(resp.detail['per_requirement'])} listed responsibilities.")
    if missing:
        lines.append("No evidence found for: " + ", ".join(missing[:6]) + ("…" if len(missing) > 6 else "") + ".")
    listed = [n for g in required for n in g["listed_only"]]
    if listed:
        lines.append("Listed without work detail (verify in interview): " + ", ".join(listed[:6]) + ".")
    if score.evidence_coverage < 1:
        lines.append(f"Some information is missing from the CV; the score could reach {score.upper_bound:.0f} if confirmed.")

    return {
        "required_groups": required,
        "preferred_groups": preferred,
        "matched_skills": strong,
        "partial_skills": partial,
        "missing_skills": missing,
        "matched_preferred_skills": [g["name"] for g in preferred if g["credit"] >= 50],
        "skills_requiring_verification": listed,
        "supporting_evidence": evidence,
        "summary": lines,
    }


def criteria_payload(score: ScoreResult) -> dict[str, Any]:
    return {
        name: {"label": CRITERION_LABELS[name], "applicable": c.applicable, "score": round(c.score, 1),
               "upper": round(c.upper, 1), "known": c.known, "weight": C.WEIGHTS[name], "detail": c.detail}
        for name, c in score.criteria.items()
    }
