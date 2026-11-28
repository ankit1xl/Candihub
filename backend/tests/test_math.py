"""Unit tests for the mathematical building blocks (cosine, normalization, RRF)."""

import math

import pytest

from app.matching.rrf import fused_order, reciprocal_rank_fusion
from app.matching.similarity import cosine_similarity, normalize_similarity


def test_cosine_documented_example():
    # JD = [1, 2], CV = [2, 1] -> 4 / 5 = 0.8
    assert cosine_similarity([1, 2], [2, 1]) == pytest.approx(0.8)


def test_cosine_range_and_identity():
    assert cosine_similarity([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine_similarity([1, 0], [-1, 0]) == pytest.approx(-1.0)
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine_similarity([3, 4], [6, 8]) == pytest.approx(1.0)  # magnitude-invariant


def test_cosine_rejects_bad_input():
    with pytest.raises(ValueError):
        cosine_similarity([1, 2], [1, 2, 3])
    with pytest.raises(ValueError):
        cosine_similarity([0, 0], [1, 1])


def test_normalize_similarity_clamps():
    assert normalize_similarity(0.10, 0.2, 0.6) == 0
    assert normalize_similarity(0.40, 0.2, 0.6) == pytest.approx(50)
    assert normalize_similarity(0.90, 0.2, 0.6) == 100
    with pytest.raises(ValueError):
        normalize_similarity(0.5, 0.6, 0.6)


def test_rrf_documented_example():
    # A: vector 1, keyword 5, structured 2 -> 1/61 + 1/65 + 1/62
    lists = {
        "vector": ["A", "C", "B"],
        "keyword": ["B", "x1", "x2", "x3", "A", "x5", "x6", "x7", "x8", "C"],
        "structured": ["y0", "A", "y2", "y3", "y4", "y5", "y6", "B"] + [f"z{i}" for i in range(6)] + ["C"],
    }
    scores, ranks = reciprocal_rank_fusion(lists, k=60)
    assert ranks["A"] == {"vector": 1, "keyword": 5, "structured": 2}
    assert scores["A"] == pytest.approx(1 / 61 + 1 / 65 + 1 / 62)
    assert ranks["B"] == {"vector": 3, "keyword": 1, "structured": 8}
    assert ranks["C"] == {"vector": 2, "keyword": 10, "structured": 15}
    assert fused_order({k: scores[k] for k in ("A", "B", "C")})[0] == "A"


def test_rrf_absent_contributes_zero_and_dedupes():
    scores, ranks = reciprocal_rank_fusion({"a": [1, 1, 2], "b": [2]}, k=60)
    assert scores[1] == pytest.approx(1 / 61)
    assert ranks[2] == {"a": 2, "b": 1}
    assert scores[2] == pytest.approx(1 / 62 + 1 / 61)


def test_eval_metrics():
    from app.eval import ndcg_at, precision_at, recall

    ranked = [1, 2, 3, 4]
    assert precision_at(ranked, {1, 3}, 2) == 0.5
    assert recall(ranked, {1, 9}) == 0.5
    assert ndcg_at([1, 2], {1, 2}, 10) == pytest.approx(1.0)
    assert ndcg_at([2, 1], {1}, 10) < 1.0


def test_fused_order_is_deterministic():
    assert fused_order({5: 0.1, 2: 0.1, 9: 0.2}) == [9, 2, 5]
    assert math.isclose(sum(reciprocal_rank_fusion({"m": []})[0].values()), 0)
