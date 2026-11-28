"""Reciprocal Rank Fusion — used only to prioritise the retrieved candidate pool,
never as the final match score."""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def reciprocal_rank_fusion(
    ranked_lists: Mapping[str, Sequence[int]], k: float = 60.0
) -> tuple[dict[int, float], dict[int, dict[str, int]]]:
    """RRF(candidate) = Σ 1 / (k + rank), rank starting at 1.

    A candidate absent from a list receives 0 from that list. Duplicate ids within a
    list keep their best (first) rank.

    Returns (scores, ranks) where ranks[candidate][method] = 1-based rank.
    """
    if k < 0:
        raise ValueError("k must be non-negative")
    scores: dict[int, float] = {}
    ranks: dict[int, dict[str, int]] = {}
    for method, ids in ranked_lists.items():
        seen: set[int] = set()
        rank = 0
        for cid in ids:
            if cid in seen:
                continue
            seen.add(cid)
            rank += 1
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
            ranks.setdefault(cid, {})[method] = rank
    return scores, ranks


def fused_order(scores: Mapping[int, float]) -> list[int]:
    """Candidate ids by RRF score desc, id asc for deterministic ties."""
    return sorted(scores, key=lambda cid: (-scores[cid], cid))
