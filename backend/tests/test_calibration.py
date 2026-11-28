"""Regression test for the fixed scoring model.

Scores the cached calibration features (built from 2 real and 8 synthetic CVs against 2 real JDs
with the real AI pipeline — see tests/calibration/build.py) and requires every score to stay
inside its recruiter-judged range. Runs offline: no database, no AI.

If this fails after a scoring change, the change altered rankings and must be re-validated.
"""

import json
from pathlib import Path

import pytest

from app.matching.scoring import CandidateFeatures, JobSpec, score_candidate

HERE = Path(__file__).parent / "calibration"
EXPECTED = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))["expected"]
CACHE = json.loads((HERE / "features.json").read_text(encoding="utf-8"))["jobs"]
CASES = [(j, c, lo, hi) for j, ranges in EXPECTED.items() for c, (lo, hi) in ranges.items()]


@pytest.mark.parametrize("job,cv,lo,hi", CASES, ids=[f"{j}-{c}" for j, c, _, _ in CASES])
def test_score_within_expected_range(job, cv, lo, hi):
    spec = JobSpec.from_dict(CACHE[job]["spec"])
    s = score_candidate(spec, CandidateFeatures.from_dict(CACHE[job]["features"][cv]))
    assert lo <= s.final_score <= hi, f"{cv} scored {s.final_score} for {job}, expected {lo}-{hi}"


@pytest.mark.parametrize("job", list(EXPECTED))
def test_ranking_order_matches_expectations(job):
    """Candidates whose expected ranges do not overlap must be ranked in that order."""
    spec = JobSpec.from_dict(CACHE[job]["spec"])
    scores = {c: score_candidate(spec, CandidateFeatures.from_dict(CACHE[job]["features"][c])).final_score
              for c in EXPECTED[job]}
    for a, (alo, _ahi) in EXPECTED[job].items():
        for b, (_blo, bhi) in EXPECTED[job].items():
            if alo > bhi:
                assert scores[a] > scores[b], f"{a} ({scores[a]}) should outrank {b} ({scores[b]}) for {job}"


def test_no_personal_text_in_fixture():
    raw = (HERE / "features.json").read_text(encoding="utf-8").lower()
    for term in ("siddhartha", "sanya", "@gmail", "linkedin"):
        assert term not in raw
