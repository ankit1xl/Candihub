"""Unit tests for the fixed fitness function (app.matching.scoring + app.matching.config)."""

from datetime import date

import pytest

from app.matching import config as C
from app.matching.scoring import (
    CandidateFeatures,
    CriterionResult,
    GroupEvidence,
    ItemEvidence,
    JobSpec,
    RequirementMatch,
    RoleFeature,
    ScoringConfigError,
    SkillGroup,
    SkillItem,
    TextRequirement,
    check_scorable,
    combine_criteria,
    group_score,
    norm,
    rank_results,
    score_candidate,
    trimmed_mean,
)
from app.processing.experience import month_index


def test_weights_are_fixed_and_sum_to_100():
    assert sum(C.WEIGHTS.values()) == pytest.approx(100)
    with pytest.raises(TypeError):
        C.WEIGHTS["experience"] = 99  # read-only mapping


def crit(score, applicable=True, upper=None, known=True):
    return CriterionResult(applicable, score, score if upper is None else upper, known)


def test_final_score_formula_and_renormalization():
    all_crit = {c: crit(s) for c, s in zip(C.WEIGHTS, (80, 70, 100, 50, 90))}
    final, upper, coverage = combine_criteria(all_crit)
    expected = sum(s * C.WEIGHTS[c] for c, s in zip(C.WEIGHTS, (80, 70, 100, 50, 90))) / 100
    assert final == pytest.approx(expected) and upper == pytest.approx(expected) and coverage == 1
    all_crit["preferred_skills"] = crit(0, applicable=False)
    final2, _, _ = combine_criteria(all_crit)
    w = {k: v for k, v in C.WEIGHTS.items() if k != "preferred_skills"}
    assert final2 == pytest.approx((80 * w["required_skills"] + 70 * w["responsibilities"] + 100 * w["experience"]
                                    + 90 * w["education"]) / sum(w.values()))


def test_nothing_to_score_rejected():
    with pytest.raises(ScoringConfigError):
        combine_criteria({c: crit(0, applicable=False) for c in C.WEIGHTS})


def test_similarity_normalization_uses_calibration():
    assert norm(C.SIM_LOWER) == 0
    assert norm(C.SIM_UPPER) == 100
    assert norm((C.SIM_LOWER + C.SIM_UPPER) / 2) == pytest.approx(50)
    assert norm(None) == 0


def test_trimmed_mean_ignores_lowest_share():
    assert trimmed_mean([100, 100, 100, 100, 0]) == pytest.approx(100)  # 5 duties: lowest 1 ignored
    assert trimmed_mean([100, 0, 50]) == pytest.approx(50)  # too few to trim


# ---------------------------------------------------------------- skill groups
VEC_DB = SkillGroup(1, "Vector databases", [SkillItem("Pinecone"), SkillItem("Qdrant"), SkillItem("ChromaDB")])


def ev(statuses, sim=None, alias="missing"):
    return GroupEvidence({n: ItemEvidence(s) for n, s in statuses.items()}, alias, sim)


def test_alternatives_one_is_enough():
    g = group_score(VEC_DB, ev({"Pinecone": "documented", "Qdrant": "missing", "ChromaDB": "missing"}))
    # 0.75 × best + 0.25 × mean = 0.75 + 0.25/3
    assert g.credit == pytest.approx(0.75 + 0.25 / 3, abs=1e-3)
    assert g.status == "documented"


def test_listed_skill_gets_partial_credit():
    g = group_score(VEC_DB, ev({"Pinecone": "listed", "Qdrant": "missing", "ChromaDB": "missing"}))
    assert g.credit == pytest.approx(C.GROUP_BEST_SHARE * C.LISTED_CREDIT + (1 - C.GROUP_BEST_SHARE) * C.LISTED_CREDIT / 3, abs=1e-3)
    assert g.status == "listed"


def test_semantic_evidence_is_capped():
    g = group_score(VEC_DB, ev({"Pinecone": "missing", "Qdrant": "missing", "ChromaDB": "missing"}, sim=0.95))
    assert g.credit == pytest.approx(C.SEMANTIC_SKILL_CAP)
    assert g.status == "semantic"
    none = group_score(VEC_DB, ev({"Pinecone": "missing", "Qdrant": "missing", "ChromaDB": "missing"}, sim=0.2))
    assert none.credit == 0 and none.status == "missing"


def test_group_name_alias_counts_as_evidence():
    rag = SkillGroup(2, "RAG", [SkillItem("Reranking"), SkillItem("Hybrid search")], aliases=["retrieval-augmented generation"])
    g = group_score(rag, ev({"Reranking": "missing", "Hybrid search": "missing"}, alias="listed"))
    assert g.credit == pytest.approx(C.GROUP_BEST_SHARE * C.LISTED_CREDIT)


# ---------------------------------------------------------------- full candidate scoring
def _role(start, end, evidence=0.6, groups=0, title_sim=None):
    return RoleFeature(None, "Engineer", None, month_index(start), month_index(end), evidence, groups, title_sim)


def _job(**kw):
    base = dict(
        required_experience_months=12,
        experience_mandatory=True,
        required_groups=[
            SkillGroup(1, "Programming", [SkillItem("Python"), SkillItem("TypeScript")], core=True),
            VEC_DB,
        ],
        preferred_groups=[SkillGroup(3, "Frontend", [SkillItem("React")])],
        responsibilities=[TextRequirement(10, "Build RAG pipelines"), TextRequirement(11, "Write documentation")],
        qualifications=[TextRequirement(20, "Bachelor's degree in Computer Science")],
    )
    base.update(kw)
    return JobSpec(**base)


def _features(**kw):
    base = dict(
        candidate_id=1,
        roles=[_role(date(2024, 1, 1), date(2025, 12, 1))],
        groups={
            "1": ev({"Python": "documented", "TypeScript": "listed"}),
            "2": ev({"Pinecone": "missing", "Qdrant": "missing", "ChromaDB": "missing"}),
            "3": ev({"React": "listed"}),
        },
        requirement_matches={"10": RequirementMatch(0.60), "11": RequirementMatch(0.30), "20": RequirementMatch(0.60)},
    )
    base.update(kw)
    return CandidateFeatures(**base)


def test_core_groups_count_double():
    s = score_candidate(_job(), _features())
    prog = group_score(_job().required_groups[0], _features().groups["1"]).credit
    coverage = (C.CORE_GROUP_WEIGHT * prog + 0) / (C.CORE_GROUP_WEIGHT + 1)
    assert s.criteria["required_skills"].score == pytest.approx(100 * min(1, coverage / C.REQUIRED_COVERAGE_TARGET), abs=0.1)


def test_experience_counts_relevant_roles_once():
    roles = [_role(date(2024, 1, 1), date(2024, 12, 1)), _role(date(2024, 6, 1), date(2025, 5, 1))]
    s = score_candidate(_job(required_experience_months=24), _features(roles=roles))
    assert s.relevant_experience_months == 17  # Jan 2024 – May 2025, overlap counted once


def test_irrelevant_roles_do_not_count():
    roles = [_role(date(2020, 1, 1), date(2023, 12, 1), evidence=0.30), _role(date(2024, 1, 1), date(2024, 6, 1))]
    s = score_candidate(_job(), _features(roles=roles))
    assert s.relevant_experience_months == 6
    assert s.criteria["experience"].score == pytest.approx(50)
    assert s.mandatory_status == "not_met"  # known shortfall against a mandatory minimum


def test_role_relevant_by_named_skill_groups():
    roles = [_role(date(2024, 1, 1), date(2024, 12, 1), evidence=0.2, groups=2)]
    s = score_candidate(_job(), _features(roles=roles))
    assert s.relevant_experience_months == 12


def test_role_without_bullets_uses_title_fallback():
    roles = [RoleFeature(None, "AI Engineer", None, month_index(date(2024, 1, 1)), month_index(date(2024, 12, 1)), None, 0, 0.55)]
    assert score_candidate(_job(), _features(roles=roles)).relevant_experience_months == 12


def test_no_minimum_uses_reference_length():
    s = score_candidate(_job(required_experience_months=None, experience_mandatory=False), _features())
    assert s.criteria["experience"].applicable
    assert s.criteria["experience"].detail["required_months"] == C.DEFAULT_EXPERIENCE_REFERENCE_MONTHS
    assert s.criteria["experience"].detail["confirmed_shortfall"] is False


def test_unknown_is_not_a_mismatch():
    s = score_candidate(_job(), _features(roles=[]))
    exp = s.criteria["experience"]
    assert exp.known is False and exp.score == 0 and exp.upper == 100
    assert s.upper_bound > s.final_score and s.evidence_coverage < 1
    undated = [RoleFeature(None, "Dev", None, None, None, 0.7)]
    assert score_candidate(_job(), _features(roles=undated)).criteria["experience"].known is False


def test_responsibilities_and_education():
    s = score_candidate(_job(), _features())
    # 0.60 -> 100, 0.30 -> 0 ; only 2 duties so nothing is trimmed
    assert s.criteria["responsibilities"].score == pytest.approx(50)
    assert s.criteria["education"].score == 100
    no_edu = score_candidate(_job(), _features(has_education=False))
    assert no_edu.criteria["education"].known is False


def test_mandatory_skill_group_statuses():
    job = _job(experience_mandatory=False, required_groups=[
        SkillGroup(1, "Programming", [SkillItem("Python")], mandatory=True)])
    doc = score_candidate(job, _features(groups={"1": ev({"Python": "documented"})}))
    listed = score_candidate(job, _features(groups={"1": ev({"Python": "listed"})}))
    missing = score_candidate(job, _features(groups={"1": ev({"Python": "missing"})}))
    assert (doc.mandatory_status, listed.mandatory_status, missing.mandatory_status) == (
        "met", "requires_verification", "missing_evidence")


def test_bands():
    assert C.band(85) == ("strong", "Strong match")
    assert C.band(70)[0] == "good" and C.band(55)[0] == "partial" and C.band(10)[0] == "weak"


def test_check_scorable():
    empty = JobSpec(None, False, [], [], [], [])
    check_scorable(empty)  # experience (reference length) always applies


def test_ranking_is_deterministic():
    a = score_candidate(_job(), _features(candidate_id=5))
    b = score_candidate(_job(), _features(candidate_id=3))
    assert [r.candidate_id for r in rank_results([a, b])] == [3, 5]
    assert [r.candidate_id for r in rank_results([a, b], {5: 0.05, 3: 0.01})] == [5, 3]


def test_serialization_roundtrip():
    f = _features()
    assert CandidateFeatures.from_dict(f.to_dict()) == f
    j = _job()
    assert JobSpec.from_dict(j.to_dict()) == j
