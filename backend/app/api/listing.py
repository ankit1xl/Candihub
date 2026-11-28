"""Small helpers shared by the list endpoints (search text, comma-separated filters)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

# ILIKE treats % and _ as wildcards; a search for "50%" or "first_name" must match them literally.
LIKE_ESCAPE = "\\"

# Periods offered by time filters, e.g. the audit log.
PERIODS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "90d": timedelta(days=90)}


def like(q: str) -> str:
    """An ILIKE pattern that matches ``q`` anywhere, with wildcards in ``q`` taken literally."""
    escaped = q.strip().replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", r"\%").replace("_", r"\_")
    return f"%{escaped}%"


def search_text(q: str | None) -> str | None:
    """The trimmed search text, or None when nothing useful was typed."""
    q = (q or "").strip()
    return q or None


def csv_values(raw: str | None, allowed: set[str] | frozenset[str] | tuple[str, ...], name: str) -> list[str]:
    """Parse a comma-separated filter; unknown values are a 400 (a typo should not silently match nothing)."""
    values = [v.strip() for v in (raw or "").split(",") if v.strip()]
    bad = [v for v in values if v not in allowed]
    if bad:
        raise HTTPException(400, f"Unknown {name}: {', '.join(bad)}. Allowed: {', '.join(sorted(allowed))}")
    return list(dict.fromkeys(values))


def period_start(period: str | None) -> datetime | None:
    if not period or period == "all":
        return None
    if period not in PERIODS:
        raise HTTPException(400, f"Unknown period: {period}. Allowed: all, {', '.join(PERIODS)}")
    return datetime.now(timezone.utc) - PERIODS[period]
