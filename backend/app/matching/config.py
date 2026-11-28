"""The scoring model's single, fixed configuration.

These values are deliberately NOT user-editable (no UI, no API). One calibrated model is
applied to every job description and every CV so that scores are comparable across jobs
and cannot be tuned to favour individual candidates. Changing them is a code change,
reviewed and re-validated with the calibration suite (tests/calibration).

Similarity calibration
----------------------
Cosine similarities from ``text-embedding-3-small`` are not percentages: unrelated
texts typically score 0.05–0.20, related texts 0.30–0.45 and close paraphrases 0.50+.
``SIM_LOWER``/``SIM_UPPER`` map that range to 0–100 (see ``normalize_similarity``).
"""

from __future__ import annotations

from types import MappingProxyType

MODEL_VERSION = "2026.11-r2"

# ---------------------------------------------------------------- criterion weights (sum = 100)
WEIGHTS = MappingProxyType({
    "required_skills": 35.0,   # coverage of the JD's required skill groups
    "responsibilities": 30.0,  # evidence of having done the JD's duties
    "experience": 20.0,        # months in relevant roles vs. the stated minimum
    "preferred_skills": 10.0,  # coverage of nice-to-have skill groups
    "education": 5.0,          # degree / certification alignment
})

# ---------------------------------------------------------------- semantic similarity (calibrated)
# Measured on the calibration suite (tests/calibration): unrelated CV evidence rarely exceeds
# cosine 0.37 against a JD requirement, relevant evidence has a median of 0.47–0.56.
SIM_LOWER = 0.33   # requirement ↔ CV evidence chunk: at or below = no evidence (0)
SIM_UPPER = 0.60   # at or above = full evidence (100)
EDU_SIM_LOWER = 0.37  # qualification ↔ education/certification entry
EDU_SIM_UPPER = 0.52
# A role counts as relevant experience when the average of its 3 strongest bullet ↔ JD-requirement
# matches reaches ROLE_EVIDENCE_RELEVANT (measured: unrelated roles ≤ 0.46, relevant roles ≥ 0.479) …
ROLE_EVIDENCE_TOP_K = 3
ROLE_EVIDENCE_RELEVANT = 0.47
ROLE_MIN_SKILL_GROUPS = 2      # … or when the role itself names this many required skill groups.
ROLE_TITLE_SIM_RELEVANT = 0.50  # fallback for roles without bullet points (whole-role similarity)
# JDs that state no minimum still value relevant experience; this reference length is then used.
DEFAULT_EXPERIENCE_REFERENCE_MONTHS = 12

# ---------------------------------------------------------------- skill evidence
DOCUMENTED_CREDIT = 1.0   # skill appears in a role or project description
LISTED_CREDIT = 0.8       # skill appears elsewhere in the CV (skills list, summary, certificates)
SEMANTIC_SKILL_CAP = 0.8  # max credit from meaning-only evidence (no exact tool name)
GROUP_BEST_SHARE = 0.75   # group credit = 0.75 × best item + 0.25 × average item
CORE_GROUP_WEIGHT = 2.0   # skill groups central to the role count double
# JD skill lists are wish-lists. Covering this (weighted) share of the groups earns full marks;
# coverage below it scales linearly.
REQUIRED_COVERAGE_TARGET = 0.75
PREFERRED_COVERAGE_TARGET = 0.60

# ---------------------------------------------------------------- responsibilities
# Generic duties ("maintain documentation") are rarely written in CVs. The lowest-scoring
# share of responsibilities is ignored when a JD lists at least RESP_TRIM_MIN_COUNT duties.
RESP_TRIM_SHARE = 0.20
RESP_TRIM_MIN_COUNT = 5

# ---------------------------------------------------------------- retrieval
RRF_K = 60
VECTOR_LIMIT = 300
KEYWORD_LIMIT = 300
STRUCTURED_LIMIT = 300
MAX_POOL = 250          # candidates fully scored per search (after rank fusion)

# ---------------------------------------------------------------- score bands shown to HR
BANDS = (
    (80.0, "strong", "Strong match"),
    (65.0, "good", "Good match"),
    (50.0, "partial", "Partial match"),
    (0.0, "weak", "Weak match"),
)


def band(score: float) -> tuple[str, str]:
    for threshold, key, label in BANDS:
        if score >= threshold:
            return key, label
    return "weak", "Weak match"


def public_model() -> dict:
    """Read-only description of the scoring model for the UI."""
    return {
        "version": MODEL_VERSION,
        "weights": dict(WEIGHTS),
        "bands": [{"min": t, "key": k, "label": label} for t, k, label in BANDS],
        "credits": {"documented": DOCUMENTED_CREDIT, "listed": LISTED_CREDIT, "semantic_cap": SEMANTIC_SKILL_CAP},
        "coverage_targets": {"required": REQUIRED_COVERAGE_TARGET, "preferred": PREFERRED_COVERAGE_TARGET},
    }
