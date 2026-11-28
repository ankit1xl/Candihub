"""Sensitivity check: perturb each calibrated constant and count calibration misses.

    python -m tests.calibration.robustness

A well-calibrated model should not depend on the exact value of any single constant.
"""

from __future__ import annotations

from app.matching import config as C
from tests.calibration.report import evaluate

PERTURB = {
    "SIM_LOWER": (-0.02, 0.02),
    "SIM_UPPER": (-0.04, 0.04),
    "EDU_SIM_LOWER": (-0.02, 0.02),
    "EDU_SIM_UPPER": (-0.03, 0.03),
    "ROLE_EVIDENCE_RELEVANT": (-0.01, 0.01),
    "LISTED_CREDIT": (-0.1, 0.1),
    "SEMANTIC_SKILL_CAP": (-0.1, 0.1),
    "CORE_GROUP_WEIGHT": (-0.5, 0.5),
    "REQUIRED_COVERAGE_TARGET": (-0.05, 0.05),
    "PREFERRED_COVERAGE_TARGET": (-0.1, 0.1),
}


def main() -> None:
    base = len(evaluate(verbose=False))
    print(f"baseline misses: {base}")
    for name, deltas in PERTURB.items():
        original = getattr(C, name)
        for d in deltas:
            setattr(C, name, round(original + d, 4))
            misses = evaluate(verbose=False)
            detail = ", ".join(f"{j}/{c} {s:.1f} (want {lo}-{hi})" for j, c, s, (lo, hi) in misses)
            print(f"  {name:<26} {original:>5} -> {getattr(C, name):<6} misses={len(misses)}  {detail}")
        setattr(C, name, original)


if __name__ == "__main__":
    main()
