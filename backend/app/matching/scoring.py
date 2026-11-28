"""Deterministic fitness function (pure Python — no database, no AI).

All parameters come from ``app.matching.config`` (one fixed, code-defined model).

Criteria (each 0–100):

* Required skills   — coverage of the JD's required *skill groups*.
    item credit   : documented in a role/project = 1.0 · mentioned elsewhere in the CV = 0.8 · absent = 0
    group lexical : 0.75 × best item + 0.25 × average item   (alternatives: knowing one is enough)
    group semantic: 0.8 × normalized best cosine(group, CV evidence chunk)   (concept evidence)
    group credit  : max(lexical, semantic)
    coverage      : weighted mean of group credits (core groups count double)
    score         : 100 × min(1, coverage / coverage target)
* Responsibilities  — per duty: normalized best cosine(duty, CV evidence chunk);
                      mean after ignoring the lowest 20 % of duties (generic boilerplate).
* Experience        — MIN(relevant months / required months, 1) × 100; overlaps counted once.
* Preferred skills  — as required skills, with its own coverage target.
* Education         — per qualification: normalized best cosine(qualification, education/certification evidence).

Final = Σ(score × weight) / Σ(weights of applicable criteria).

Each criterion also reports an upper bound: unknown information (e.g. undated roles) counts as 0
in the documented score but can raise the upper bound, so it is never treated as a mismatch.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

from app.matching import config as C
from app.matching.similarity import normalize_similarity
from app.processing.experience import Interval, total_months

CRITERIA: tuple[str, ...] = ("required_skills", "responsibilities", "experience", "preferred_skills", "education")


class ScoringConfigError(ValueError):
    pass


def norm(similarity: float | None) -> float:
    """Normalized 0–100 evidence strength for a requirement ↔ CV-chunk cosine similarity."""
    if similarity is None:
        return 0.0
    return normalize_similarity(similarity, C.SIM_LOWER, C.SIM_UPPER)


def norm_edu(similarity: float | None) -> float:
    if similarity is None:
        return 0.0
    return normalize_similarity(similarity, C.EDU_SIM_LOWER, C.EDU_SIM_UPPER)


# ---------------------------------------------------------------- job specification
@dataclass
class SkillItem:
    name: str
    aliases: list[str] = field(default_factory=list)
    skill_id: int | None = None


@dataclass
class SkillGroup:
    id: int
    name: str
    items: list[SkillItem]
    aliases: list[str] = field(default_factory=list)
    mandatory: bool = False
    core: bool = False  # central to the role: counts CORE_GROUP_WEIGHT times


@dataclass
class TextRequirement:
    id: int
    text: str
    mandatory: bool = False


@dataclass
class JobSpec:
    required_experience_months: int | None
    experience_mandatory: bool
    required_groups: list[SkillGroup]
    preferred_groups: list[SkillGroup]
    responsibilities: list[TextRequirement]
    qualifications: list[TextRequirement] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> JobSpec:
        def groups(key):
            return [SkillGroup(id=g["id"], name=g["name"], items=[SkillItem(**i) for i in g["items"]],
                               aliases=g.get("aliases", []), mandatory=g.get("mandatory", False),
                               core=g.get("core", False)) for g in d.get(key, [])]
        return cls(
            required_experience_months=d.get("required_experience_months"),
            experience_mandatory=bool(d.get("experience_mandatory")),
            required_groups=groups("required_groups"),
            preferred_groups=groups("preferred_groups"),
            responsibilities=[TextRequirement(**r) for r in d.get("responsibilities", [])],
            qualifications=[TextRequirement(**r) for r in d.get("qualifications", [])],
        )


# ---------------------------------------------------------------- candidate evidence
@dataclass
class ItemEvidence:
    status: str  # documented | listed | missing
    evidence: str | None = None


@dataclass
class GroupEvidence:
    items: dict[str, ItemEvidence]
    group_alias_status: str = "missing"  # status of the group name itself (e.g. "RAG")
    semantic_similarity: float | None = None
    semantic_evidence: str | None = None
    semantic_section: str | None = None


@dataclass
class RequirementMatch:
    similarity: float | None
    section: str | None = None
    evidence: str | None = None
    label: str | None = None


@dataclass
class RoleFeature:
    ref_id: int | None
    title: str | None
    company: str | None
    start: int | None  # month index
    end: int | None
    semantic_similarity: float | None  # mean of the role's top-k bullet ↔ JD requirement cosines
    groups_evidenced: int = 0  # required skill groups named in this role
    title_similarity: float | None = None  # whole-role cosine vs the JD profile (fallback, no bullets)


@dataclass
class CandidateFeatures:
    candidate_id: int
    roles: list[RoleFeature]
    groups: dict[str, GroupEvidence]                # key = str(group id)
    requirement_matches: dict[str, RequirementMatch]  # responsibilities + qualifications, key = str(id)
    has_sections: bool = True
    has_education: bool = True
    total_experience_months: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CandidateFeatures:
        return cls(
            candidate_id=d["candidate_id"],
            roles=[RoleFeature(**r) for r in d.get("roles", [])],
            groups={k: GroupEvidence(items={n: ItemEvidence(**e) for n, e in g["items"].items()},
                                     group_alias_status=g.get("group_alias_status", "missing"),
                                     semantic_similarity=g.get("semantic_similarity"),
                                     semantic_evidence=g.get("semantic_evidence"),
                                     semantic_section=g.get("semantic_section"))
                    for k, g in d.get("groups", {}).items()},
            requirement_matches={k: RequirementMatch(**m) for k, m in d.get("requirement_matches", {}).items()},
            has_sections=d.get("has_sections", True),
            has_education=d.get("has_education", True),
            total_experience_months=d.get("total_experience_months"),
        )


# ---------------------------------------------------------------- results
@dataclass
class CriterionResult:
    applicable: bool
    score: float
    upper: float
    known: bool
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class MandatoryItem:
    requirement: str
    kind: str  # skill | experience | qualification
    status: str  # met | requires_verification | missing_evidence | not_met


@dataclass
class ScoreResult:
    candidate_id: int
    final_score: float
    upper_bound: float
    evidence_coverage: float
    criteria: dict[str, CriterionResult]
    mandatory_status: str
    mandatory_items: list[MandatoryItem]
    relevant_experience_months: int | None
    band: str = "weak"
    band_label: str = "Weak match"

    def criterion_scores_dict(self) -> dict[str, Any]:
        return {name: asdict(c) for name, c in self.criteria.items()}


# ---------------------------------------------------------------- skill groups
ITEM_CREDIT = {"documented": C.DOCUMENTED_CREDIT, "listed": C.LISTED_CREDIT, "missing": 0.0}


@dataclass
class GroupScore:
    credit: float
    status: str  # documented | listed | semantic | partial | missing
    matched_items: list[str]
    lexical: float
    semantic: float


def group_score(group: SkillGroup, ev: GroupEvidence | None) -> GroupScore:
    if ev is None:
        return GroupScore(0.0, "missing", [], 0.0, 0.0)
    item_credits = [ITEM_CREDIT.get(ev.items.get(i.name, ItemEvidence("missing")).status, 0.0) for i in group.items]
    alias_credit = ITEM_CREDIT.get(ev.group_alias_status, 0.0)
    best = max(item_credits + [alias_credit]) if (item_credits or alias_credit) else 0.0
    mean = sum(item_credits) / len(item_credits) if item_credits else best
    lexical = C.GROUP_BEST_SHARE * best + (1 - C.GROUP_BEST_SHARE) * mean if best > 0 else 0.0
    semantic = C.SEMANTIC_SKILL_CAP * norm(ev.semantic_similarity) / 100.0
    credit = max(lexical, semantic)
    matched = [i.name for i in group.items if ev.items.get(i.name, ItemEvidence("missing")).status != "missing"]
    if lexical >= semantic and best > 0:
        status = "documented" if best >= C.DOCUMENTED_CREDIT else "listed"
    elif semantic >= 0.4:
        status = "semantic"
    elif credit > 0:
        status = "partial"
    else:
        status = "missing"
    return GroupScore(round(credit, 4), status, matched, round(lexical, 4), round(semantic, 4))


def skills_criterion(groups: list[SkillGroup], f: CandidateFeatures, target: float, label: str) -> CriterionResult:
    if not groups:
        return CriterionResult(False, 0.0, 0.0, True, {"reason": f"JD lists no {label}"})
    per = []
    total = 0.0
    total_w = 0.0
    for g in groups:
        gs = group_score(g, f.groups.get(str(g.id)))
        w = C.CORE_GROUP_WEIGHT if g.core else 1.0
        total += w * gs.credit
        total_w += w
        per.append({"id": g.id, "name": g.name, "credit": round(gs.credit * 100, 1), "status": gs.status, "core": g.core,
                    "matched_items": gs.matched_items, "items": [i.name for i in g.items], "mandatory": g.mandatory})
    coverage = total / total_w
    score = 100.0 * min(1.0, coverage / target)
    return CriterionResult(True, score, score, True, {"coverage": round(coverage * 100, 1), "target": target * 100,
                                                       "groups": per})


# ---------------------------------------------------------------- responsibilities & education
def trimmed_mean(values: list[float]) -> float:
    if not values:
        return 0.0
    if len(values) >= C.RESP_TRIM_MIN_COUNT:
        drop = math.floor(len(values) * C.RESP_TRIM_SHARE)
        values = sorted(values)[drop:]
    return sum(values) / len(values)


def responsibilities_criterion(job: JobSpec, f: CandidateFeatures) -> CriterionResult:
    if not job.responsibilities:
        return CriterionResult(False, 0.0, 0.0, True, {"reason": "JD lists no responsibilities"})
    if not f.has_sections:
        return CriterionResult(True, 0.0, 100.0, False, {"reason": "CV has no employment or project descriptions"})
    per = []
    values = []
    for r in job.responsibilities:
        m = f.requirement_matches.get(str(r.id))
        s = norm(m.similarity if m else None)
        values.append(s)
        per.append({"id": r.id, "requirement": r.text, "normalized": round(s, 1),
                    "similarity": None if not m or m.similarity is None else round(m.similarity, 4)})
    score = trimmed_mean(values)
    return CriterionResult(True, score, score, True, {"per_requirement": per})


def education_criterion(job: JobSpec, f: CandidateFeatures) -> CriterionResult:
    if not job.qualifications:
        return CriterionResult(False, 0.0, 0.0, True, {"reason": "JD lists no qualifications"})
    if not f.has_education:
        return CriterionResult(True, 0.0, 100.0, False, {"reason": "CV lists no education or certifications"})
    per = []
    values = []
    for q in job.qualifications:
        m = f.requirement_matches.get(str(q.id))
        s = norm_edu(m.similarity if m else None)
        values.append(s)
        per.append({"id": q.id, "requirement": q.text, "normalized": round(s, 1)})
    # The best-matching qualification decides (JDs often list alternatives such as "degree or portfolio").
    score = max(values)
    return CriterionResult(True, score, score, True, {"per_requirement": per})


# ---------------------------------------------------------------- experience
def role_is_relevant(role: RoleFeature, n_required_groups: int) -> bool:
    if role.semantic_similarity is not None:
        if role.semantic_similarity >= C.ROLE_EVIDENCE_RELEVANT:
            return True
    elif role.title_similarity is not None and role.title_similarity >= C.ROLE_TITLE_SIM_RELEVANT:
        return True
    needed = min(C.ROLE_MIN_SKILL_GROUPS, max(1, n_required_groups))
    return n_required_groups > 0 and role.groups_evidenced >= needed


def relevant_experience(roles: list[RoleFeature], n_required_groups: int) -> tuple[int, bool, list[int]]:
    intervals: list[Interval] = []
    undated = False
    idx: list[int] = []
    for i, role in enumerate(roles):
        if not role_is_relevant(role, n_required_groups):
            continue
        idx.append(i)
        if role.start is None or role.end is None:
            undated = True
        else:
            intervals.append(Interval(role.start, role.end))
    return total_months(intervals), undated, idx


def experience_criterion(job: JobSpec, f: CandidateFeatures) -> tuple[CriterionResult, int | None]:
    n_groups = len(job.required_groups)
    months, undated, idx = relevant_experience(f.roles, n_groups)
    required = job.required_experience_months
    reference = False
    if not required or required <= 0:
        required = C.DEFAULT_EXPERIENCE_REFERENCE_MONTHS
        reference = True
    if not f.roles:
        return CriterionResult(True, 0.0, 100.0, False, {"reason": "No employment history found", "required_months": required}), None
    score = min(months / required, 1.0) * 100.0
    known = score >= 100.0 or not undated
    detail = {
        "required_months": required, "relevant_months": months, "relevant_roles": [f.roles[i].title for i in idx],
        "undated_relevant_roles": undated, "confirmed_shortfall": known and months < required and not reference,
        "reference_only": reference,
    }
    return CriterionResult(True, score, score if known else 100.0, known, detail), months


# ---------------------------------------------------------------- mandatory requirements
def evaluate_mandatory(job: JobSpec, f: CandidateFeatures, exp: CriterionResult) -> tuple[str, list[MandatoryItem]]:
    items: list[MandatoryItem] = []
    for g in job.required_groups:
        if not g.mandatory:
            continue
        gs = group_score(g, f.groups.get(str(g.id)))
        if gs.status == "documented":
            status = "met"
        elif gs.status in ("listed", "semantic") or gs.credit >= 0.5:
            status = "requires_verification"
        else:
            status = "missing_evidence"
        items.append(MandatoryItem(g.name, "skill", status))
    if job.experience_mandatory and job.required_experience_months:
        if exp.score >= 100:
            status = "met"
        else:
            status = "not_met" if exp.known else "requires_verification"
        items.append(MandatoryItem(f"{job.required_experience_months} months relevant experience", "experience", status))
    for q in job.qualifications:
        if not q.mandatory:
            continue
        m = f.requirement_matches.get(str(q.id))
        s = norm_edu(m.similarity if m else None)
        status = "met" if s >= 60 else ("requires_verification" if s >= 30 or not f.has_education else "missing_evidence")
        items.append(MandatoryItem(q.text, "qualification", status))
    if not items:
        return "none", items
    statuses = {i.status for i in items}
    for overall in ("not_met", "missing_evidence", "requires_verification"):
        if overall in statuses:
            return overall, items
    return "met", items


# ---------------------------------------------------------------- final score
def applicable_criteria(job: JobSpec) -> dict[str, bool]:
    return {
        "required_skills": bool(job.required_groups),
        "responsibilities": bool(job.responsibilities),
        "experience": True,  # a JD without a minimum uses the reference length
        "preferred_skills": bool(job.preferred_groups),
        "education": bool(job.qualifications),
    }


def check_scorable(job: JobSpec) -> None:
    if not any(applicable_criteria(job)[c] and C.WEIGHTS[c] > 0 for c in CRITERIA):
        raise ScoringConfigError(
            "This job has nothing to score against. Add skills, responsibilities, an experience minimum or qualifications."
        )


def combine_criteria(criteria: dict[str, CriterionResult]) -> tuple[float, float, float]:
    applicable = [c for c in CRITERIA if c in criteria and criteria[c].applicable and C.WEIGHTS[c] > 0]
    total_w = sum(C.WEIGHTS[c] for c in applicable)
    if total_w <= 0:
        raise ScoringConfigError("No scoring criterion applies to this job description")
    final = sum(criteria[c].score * C.WEIGHTS[c] for c in applicable) / total_w
    upper = sum(criteria[c].upper * C.WEIGHTS[c] for c in applicable) / total_w
    coverage = sum(C.WEIGHTS[c] for c in applicable if criteria[c].known) / total_w
    return final, upper, coverage


def score_candidate(job: JobSpec, f: CandidateFeatures) -> ScoreResult:
    exp, relevant_months = experience_criterion(job, f)
    criteria = {
        "required_skills": skills_criterion(job.required_groups, f, C.REQUIRED_COVERAGE_TARGET, "required skills"),
        "responsibilities": responsibilities_criterion(job, f),
        "experience": exp,
        "preferred_skills": skills_criterion(job.preferred_groups, f, C.PREFERRED_COVERAGE_TARGET, "preferred skills"),
        "education": education_criterion(job, f),
    }
    final, upper, coverage = combine_criteria(criteria)
    mandatory_status, items = evaluate_mandatory(job, f, exp)
    final = round(final, 1)
    key, label = C.band(final)
    return ScoreResult(
        candidate_id=f.candidate_id, final_score=final, upper_bound=round(max(upper, final), 1),
        evidence_coverage=round(coverage, 4), criteria=criteria, mandatory_status=mandatory_status,
        mandatory_items=items, relevant_experience_months=relevant_months, band=key, band_label=label,
    )


def rank_results(results: list[ScoreResult], rrf: dict[int, float] | None = None) -> list[ScoreResult]:
    """Deterministic ordering: final ↓, required skills ↓, responsibilities ↓, RRF ↓, candidate id ↑."""
    rrf = rrf or {}
    return sorted(
        results,
        key=lambda r: (
            -r.final_score,
            -round(r.criteria["required_skills"].score, 6),
            -round(r.criteria["responsibilities"].score, 6),
            -rrf.get(r.candidate_id, 0.0),
            r.candidate_id,
        ),
    )
