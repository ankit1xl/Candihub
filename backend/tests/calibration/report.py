"""Score the cached calibration features with the current fixed model and compare with expectations.

    python -m tests.calibration.report
"""

from __future__ import annotations

import json
from pathlib import Path

from app.matching.scoring import CandidateFeatures, JobSpec, score_candidate

HERE = Path(__file__).resolve().parent


def load():
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))["expected"]
    cache = json.loads((HERE / "features.json").read_text(encoding="utf-8"))["jobs"]
    return expected, cache


def evaluate(verbose: bool = True) -> list[tuple[str, str, float, tuple[float, float]]]:
    expected, cache = load()
    misses = []
    for jkey, ranges in expected.items():
        spec = JobSpec.from_dict(cache[jkey]["spec"])
        rows = []
        for ckey, (lo, hi) in ranges.items():
            s = score_candidate(spec, CandidateFeatures.from_dict(cache[jkey]["features"][ckey]))
            ok = lo <= s.final_score <= hi
            if not ok:
                misses.append((jkey, ckey, s.final_score, (lo, hi)))
            rows.append((s.final_score, ckey, lo, hi, ok, s))
        if verbose:
            print(f"\n{jkey}")
            for score, ckey, lo, hi, ok, s in sorted(rows, key=lambda r: -r[0]):
                crit = "  ".join(f"{k[:5]}={v.score:5.1f}" if v.applicable else f"{k[:5]}=  n/a"
                                 for k, v in s.criteria.items())
                print(f"  {'ok ' if ok else 'XX '} {score:5.1f}  expect {lo:>3}-{hi:<3} {ckey:<26} {crit}")
    if verbose:
        print(f"\n{len(misses)} outside expected range")
    return misses


if __name__ == "__main__":
    evaluate()
