# featureos:page-performance@1.2.0
"""The super admin's thresholds, detection rules and alert recipients (stored in ``app_settings`` under
``page_performance``), validated the same way the screen validates them.

Limits are typed in **seconds** (error rate and degradation in percent) and the figures arrive in milliseconds:
everything that compares the two goes through :func:`limit_ms`, never a raw comparison.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AppSetting

KEY = "page_performance"
LEVELS = ("warning", "slow", "critical")
METRICS = ("pageLoad", "ttfb", "lcp", "api", "db", "errorRate", "degradation")
SECONDS = ("pageLoad", "ttfb", "lcp", "api", "db")  # the rest are percentages
RULES = ("windowMinutes", "consecutiveMinutes", "warningMinutes", "minLoads", "resolveMinutes", "cooldownMinutes",
         "escalationMinutes")
METRIC_LABEL = {"pageLoad": "Page load time", "ttfb": "Time to first byte (TTFB)", "lcp": "Largest contentful paint (LCP)",
                "api": "API response", "db": "Database query", "errorRate": "Error rate",
                "degradation": "Degradation from baseline"}
RULE_LABEL = {"windowMinutes": "Evaluation window", "consecutiveMinutes": "Consecutive minutes over Critical / Slow",
              "warningMinutes": "Consecutive minutes over Warning", "minLoads": "Minimum page loads in the window",
              "resolveMinutes": "Minutes back under Warning to resolve", "cooldownMinutes": "Notification cooldown",
              "escalationMinutes": "Escalation after"}
COPY_MODES = ("all", "critical", "escalation")
EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
MAX_RECIPIENTS = 50
MAX_EMAIL = 120
MAX_NUMBER = 1_000_000
MAX_RULE = 10_080  # a week, in minutes

DEFAULT_THRESHOLDS: dict[str, dict[str, float]] = {
    "pageLoad": {"warning": 2, "slow": 3, "critical": 4},
    "ttfb": {"warning": 0.8, "slow": 1.2, "critical": 1.5},
    "lcp": {"warning": 2.5, "slow": 3.2, "critical": 4},
    "api": {"warning": 1, "slow": 2, "critical": 3},
    "db": {"warning": 0.5, "slow": 1, "critical": 2},
    "errorRate": {"warning": 2, "slow": 3.5, "critical": 5},
    "degradation": {"warning": 50, "slow": 100, "critical": 150},
}
DEFAULT_RULES: dict[str, Any] = {"windowMinutes": 5, "consecutiveMinutes": 5, "warningMinutes": 10, "minLoads": 5,
                                 "resolveMinutes": 15, "cooldownMinutes": 30, "escalationMinutes": 60,
                                 "recoveryEmail": True}
DEFAULT_RECIPIENTS: dict[str, Any] = {"adminRecipients": [], "copyAdmins": "all", "copySuperAdmins": False}
DEFAULTS = {"thresholds": DEFAULT_THRESHOLDS, "rules": DEFAULT_RULES, "recipients": DEFAULT_RECIPIENTS}


class ConfigError(ValueError):
    pass


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ConfigError(f"{what} must be a number")
    if isinstance(value, str):
        text = value.strip()
        if not text or len(text) > 8:
            raise ConfigError(f"{what} must be a positive number of at most 8 characters")
        try:
            value = float(text)
        except ValueError:
            raise ConfigError(f"{what} must be a number") from None
    n = float(value)
    if not math.isfinite(n) or n <= 0 or n > MAX_NUMBER:
        raise ConfigError(f"{what} must be a positive number")
    return round(n, 3)


def clean_thresholds(raw: Any, partial: bool = False) -> dict[str, dict[str, float]]:
    """All 21 values (or, with ``partial``, any subset: an override), each positive, Warning ≤ Slow ≤ Critical."""
    if not isinstance(raw, dict):
        raise ConfigError("Thresholds must be an object")
    out: dict[str, dict[str, float]] = {}
    for metric, levels in raw.items():
        if metric not in METRICS:
            raise ConfigError(f"Unknown metric {str(metric)[:40]}")
        if not isinstance(levels, dict):
            raise ConfigError(f"{METRIC_LABEL[metric]} must be an object")
        row: dict[str, float] = {}
        for level, value in levels.items():
            if level not in LEVELS:
                raise ConfigError(f"Unknown level {str(level)[:20]}")
            if value is None and partial:
                continue
            row[level] = _number(value, f"{METRIC_LABEL[metric]} {level}")
        if row:
            out[metric] = row
    if not partial:
        for metric in METRICS:
            if metric not in out or any(level not in out[metric] for level in LEVELS):
                raise ConfigError(f"{METRIC_LABEL[metric]} needs a Warning, Slow and Critical value")
        for metric in METRICS:
            r = out[metric]
            if not r["warning"] <= r["slow"] <= r["critical"]:
                raise ConfigError(f"{METRIC_LABEL[metric]}: Warning ≤ Slow ≤ Critical.")
    return out


def clean_rules(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("Rules must be an object")
    out: dict[str, Any] = {}
    for key in RULES:
        v = raw.get(key)
        if isinstance(v, str) and re.fullmatch(r"\s*\d{1,5}\s*", v):
            v = int(v)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_RULE:
            raise ConfigError(f"{RULE_LABEL[key]} must be a whole number of at least 1.")
        out[key] = v
    out["recoveryEmail"] = bool(raw.get("recoveryEmail", True))
    return out


def clean_email(value: Any) -> str:
    if not isinstance(value, str):
        raise ConfigError("Invalid Email ID")
    e = value.strip().lower()
    if len(e) > MAX_EMAIL or not EMAIL.match(e):
        raise ConfigError(f"Invalid Email ID: {value.strip()[:MAX_EMAIL]}. Fix or remove it to save.")
    return e


def clean_emails(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise ConfigError("Recipients must be a list of Email IDs")
    out: list[str] = []
    for value in raw:
        e = clean_email(value)
        if e not in out:
            out.append(e)
    if len(out) > MAX_RECIPIENTS:
        raise ConfigError(f"At most {MAX_RECIPIENTS} Email IDs")
    return out


def clean_recipients(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("Recipients must be an object")
    mode = raw.get("copyAdmins", "all")
    if mode not in COPY_MODES:
        raise ConfigError("copyAdmins must be one of all, critical, escalation")
    return {"adminRecipients": clean_emails(raw.get("adminRecipients", [])), "copyAdmins": mode,
            "copySuperAdmins": bool(raw.get("copySuperAdmins", False))}


def load(db: Session) -> dict[str, Any]:
    """The saved settings over the defaults (a section that does not validate any more falls back to its default)."""
    out = copy.deepcopy(DEFAULTS)
    row = db.get(AppSetting, KEY)
    stored = row.value if row is not None and isinstance(row.value, dict) else {}
    for section, cleaner in (("thresholds", clean_thresholds), ("rules", clean_rules), ("recipients", clean_recipients)):
        if section in stored:
            try:
                out[section] = cleaner(stored[section])
            except ConfigError:
                pass
    return out


def save(db: Session, value: dict[str, Any], user_id: int | None) -> dict[str, Any]:
    stmt = insert(AppSetting).values(key=KEY, value=value, updated_by=user_id)
    db.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_by": user_id}))
    return value


def merge(base: dict[str, dict[str, float]], *overrides: dict | None) -> dict[str, dict[str, float]]:
    """Global limits, then the company's overrides, then the page's: any single value can be overridden."""
    out = copy.deepcopy(base)
    for ov in overrides:
        for metric, levels in (ov or {}).items():
            if metric in out and isinstance(levels, dict):
                for level, v in levels.items():
                    if level in LEVELS and isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                        out[metric][level] = float(v)
    return out


def limit_ms(thresholds: dict[str, dict[str, float]], metric: str, level: str) -> float:
    """A time limit in milliseconds (the screen types seconds). Percent metrics come back unchanged."""
    v = float(thresholds[metric][level])
    return v * 1000 if metric in SECONDS else v


def level_of(value: float | None, thresholds: dict[str, dict[str, float]], metric: str) -> str:
    """healthy / warning / slow / critical: every level starts above its value ("greater than")."""
    if value is None:
        return "healthy"
    for level in ("critical", "slow", "warning"):
        if value > limit_ms(thresholds, metric, level):
            return level
    return "healthy"


RANK = {"healthy": 0, "warning": 1, "slow": 2, "critical": 3}


def worst(*levels: str) -> str:
    return max(levels, key=lambda lv: RANK.get(lv, 0)) if levels else "healthy"
