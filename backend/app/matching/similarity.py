"""Similarity helpers. Production searches compute cosine similarity inside PostgreSQL
(pgvector ``<=>`` = cosine distance); these pure implementations document the formula
and are used by tests and the evaluation harness."""

from __future__ import annotations

import math
from collections.abc import Sequence


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """CosineSimilarity(A, B) = Σ(Ai × Bi) / (√Σ(Ai²) × √Σ(Bi²)). Range −1 … +1."""
    if len(a) != len(b):
        raise ValueError(f"Vector dimensions differ: {len(a)} != {len(b)}")
    if not a:
        raise ValueError("Vectors must not be empty")
    dot = math.fsum(x * y for x, y in zip(a, b, strict=True))
    mag_a = math.sqrt(math.fsum(x * x for x in a))
    mag_b = math.sqrt(math.fsum(y * y for y in b))
    if mag_a == 0 or mag_b == 0:
        raise ValueError("Cosine similarity is undefined for zero vectors")
    return dot / (mag_a * mag_b)


def clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def normalize_similarity(similarity: float, lower: float, upper: float) -> float:
    """NormalizedScore = 100 × CLAMP((Similarity − L) / (U − L), 0, 1)."""
    if not upper > lower:
        raise ValueError("Upper similarity threshold must be greater than the lower threshold")
    return 100.0 * clamp((similarity - lower) / (upper - lower), 0.0, 1.0)
