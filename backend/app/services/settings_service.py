"""Operational runtime settings stored in ``app_settings``.

Scoring is intentionally NOT configurable here: the scoring model is fixed in
``app/matching/config.py``.
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AppSetting

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "ai": {"extraction_model": "gpt-4.1-mini", "ocr_mode": "auto", "ocr_model": "gpt-4.1-mini"},
    "uploads": {"max_file_mb": 10, "max_files_per_batch": 200, "allow_images": True},
    "processing": {"max_attempts": 3, "worker_threads": 3, "ai_max_concurrency": 4},
    "retention": {"enabled": False, "candidate_retention_days": 730},
}

OCR_MODES = {"auto", "tesseract", "vision", "off"}
WORKER_THREADS_RANGE = (1, 16)
AI_CONCURRENCY_RANGE = (1, 32)


def _int_in(value: Any, name: str, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number between {lo} and {hi}") from None
    if isinstance(value, float) and not value.is_integer() or not lo <= n <= hi:
        raise ValueError(f"{name} must be a whole number between {lo} and {hi}")
    return n


def get_section(db: Session, key: str) -> dict[str, Any]:
    base = copy.deepcopy(DEFAULT_SETTINGS.get(key, {}))
    row = db.get(AppSetting, key)
    if row and isinstance(row.value, dict):
        base.update({k: v for k, v in row.value.items() if k in base})
    return base


def get_all(db: Session) -> dict[str, dict[str, Any]]:
    return {k: get_section(db, k) for k in DEFAULT_SETTINGS}


def validate_section(key: str, value: dict[str, Any]) -> dict[str, Any]:
    if key not in DEFAULT_SETTINGS:
        raise ValueError(f"Unknown settings section '{key}'")
    merged = {**DEFAULT_SETTINGS[key], **{k: v for k, v in value.items() if k in DEFAULT_SETTINGS[key]}}
    if key == "ai":
        for m in ("extraction_model", "ocr_model"):
            if not isinstance(merged[m], str) or not 1 <= len(merged[m].strip()) <= 100:
                raise ValueError(f"'{m}' must be a model name")
            merged[m] = merged[m].strip()
        if merged["ocr_mode"] not in OCR_MODES:
            raise ValueError(f"ocr_mode must be one of {sorted(OCR_MODES)}")
    elif key == "uploads":
        if not 1 <= int(merged["max_file_mb"]) <= 50:
            raise ValueError("max_file_mb must be between 1 and 50")
        if not 1 <= int(merged["max_files_per_batch"]) <= 1000:
            raise ValueError("max_files_per_batch must be between 1 and 1000")
        merged["max_file_mb"] = int(merged["max_file_mb"])
        merged["max_files_per_batch"] = int(merged["max_files_per_batch"])
        merged["allow_images"] = bool(merged["allow_images"])
    elif key == "processing":
        merged["max_attempts"] = _int_in(merged["max_attempts"], "max_attempts", 1, 10)
        merged["worker_threads"] = _int_in(merged["worker_threads"], "worker_threads", *WORKER_THREADS_RANGE)
        merged["ai_max_concurrency"] = _int_in(merged["ai_max_concurrency"], "ai_max_concurrency", *AI_CONCURRENCY_RANGE)
    elif key == "retention":
        merged["enabled"] = bool(merged["enabled"])
        if not 30 <= int(merged["candidate_retention_days"]) <= 3650:
            raise ValueError("candidate_retention_days must be between 30 and 3650")
        merged["candidate_retention_days"] = int(merged["candidate_retention_days"])
    return merged


def put_section(db: Session, key: str, value: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    """Save a section. Keys not sent keep their stored value (partial updates never reset other keys)."""
    if key not in DEFAULT_SETTINGS:
        raise ValueError(f"Unknown settings section '{key}'")
    if not isinstance(value, dict):
        raise ValueError("Settings must be an object")
    merged = validate_section(key, {**get_section(db, key), **value})
    stmt = insert(AppSetting).values(key=key, value=merged, updated_by=user_id)
    stmt = stmt.on_conflict_do_update(index_elements=["key"], set_={"value": merged, "updated_by": user_id})
    db.execute(stmt)
    return merged


def seed_processing_from_environment(db: Session, worker_threads: int | None, ai_max_concurrency: int | None) -> dict[str, int]:
    """One-time adoption of WORKER_THREADS / AI_MAX_CONCURRENCY from the environment.

    Only keys the database does not have yet are written, so values the super admin saved later are never
    overwritten. Out-of-range values are clamped. Returns what was adopted.
    """
    row = db.get(AppSetting, "processing")
    stored = dict(row.value) if row and isinstance(row.value, dict) else {}
    adopt: dict[str, int] = {}
    for key, value, (lo, hi) in (("worker_threads", worker_threads, WORKER_THREADS_RANGE),
                                 ("ai_max_concurrency", ai_max_concurrency, AI_CONCURRENCY_RANGE)):
        if value is not None and key not in stored:
            adopt[key] = min(hi, max(lo, int(value)))
    if adopt:
        put_section(db, "processing", {**get_section(db, "processing"), **adopt}, None)
    return adopt
