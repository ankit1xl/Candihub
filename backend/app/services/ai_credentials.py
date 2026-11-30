"""The OpenAI API key (and optional OpenAI-compatible endpoint), managed by the super admin in Settings.

* Stored in ``app_settings`` under ``openai_credentials``, the key encrypted (Fernet, like the Gmail secrets). It is
  not one of the editable settings sections, so ``GET /settings`` never returns it; the API only ever shows a hint
  such as ``sk-…abcd``.
* A key is checked with the provider before it is saved, so a typo or a revoked key never reaches the CV pipeline.
* ``OPENAI_API_KEY`` / ``OPENAI_BASE_URL`` in the environment are read once, on the first start after this change, to
  move an existing key into Settings. After that the environment is never used for the key again, also not after
  the key is removed in Settings.
* Workers read the key through :func:`current`, cached for a few seconds, so a new key applies everywhere without a
  restart.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import session_scope
from app.models import AppSetting
from app.services import crypto, rate_limit

log = logging.getLogger(__name__)

ROW = "openai_credentials"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
CACHE_SECONDS = 5.0
TIMEOUT = httpx.Timeout(20.0, connect=8.0)

_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Tests replace the provider's endpoint with an ``httpx.MockTransport``."""
    global _transport
    _transport = transport


class CredentialsError(ValueError):
    """The key or endpoint cannot be used; the message is shown to the super admin."""


@dataclass(frozen=True)
class Credentials:
    api_key: str | None
    base_url: str | None  # None = OpenAI


# ---------------------------------------------------------------- validation
_KEY = re.compile(r"^\S{20,300}$")


def clean_key(raw: str) -> str:
    key = (raw or "").strip()
    if not _KEY.fullmatch(key):
        raise CredentialsError("This does not look like an API key (20 to 300 characters, no spaces)")
    return key


def clean_base_url(raw: str | None) -> str | None:
    url = (raw or "").strip().rstrip("/")
    if not url or url == DEFAULT_BASE_URL:
        return None
    if len(url) > 300:
        raise CredentialsError("The endpoint address is too long")
    p = urlparse(url)
    local = p.hostname in ("localhost", "127.0.0.1", "::1")
    if p.scheme not in ("https", "http") or not p.hostname or (p.scheme == "http" and not local):
        raise CredentialsError("The endpoint must be an https:// address (http:// only for localhost)")
    return url


def key_hint(key: str) -> str:
    return f"{key[:3]}…{key[-4:]}" if len(key) > 12 else "…"


def check(creds: Credentials) -> dict[str, Any]:
    """Ask the provider to list its models with this key. Raises CredentialsError when the key is not usable."""
    base = creds.base_url or DEFAULT_BASE_URL
    try:
        with httpx.Client(timeout=TIMEOUT, transport=_transport, follow_redirects=False) as c:
            r = c.get(f"{base}/models", headers={"Authorization": f"Bearer {creds.api_key}", "Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise CredentialsError(f"Could not reach {base} ({exc.__class__.__name__}). Check the endpoint address") from exc
    if r.status_code in (401, 403):
        raise CredentialsError("The provider rejected this API key. Check that it is complete and still active")
    if r.status_code == 404:
        raise CredentialsError(f"{base} is not an OpenAI-compatible endpoint (no /models)")
    if r.status_code == 429:
        raise CredentialsError("The provider is rate limiting this key right now, or its quota is used up. Try again later")
    if r.status_code >= 400:
        raise CredentialsError(f"The provider answered with an error ({r.status_code}). Try again later")
    try:
        models = r.json().get("data", [])
    except ValueError:
        models = []
    return {"ok": True, "models": len(models) if isinstance(models, list) else 0}


# ---------------------------------------------------------------- storage
def _row(db: Session) -> dict[str, Any]:
    row = db.get(AppSetting, ROW)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def _write(db: Session, value: dict[str, Any], user_id: int | None) -> None:
    stmt = insert(AppSetting).values(key=ROW, value=value, updated_by=user_id)
    db.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_by": user_id}))
    invalidate()


def load(db: Session) -> Credentials:
    v = _row(db)
    key = None
    if v.get("api_key_enc"):
        try:
            key = crypto.decrypt(v["api_key_enc"])
        except crypto.DecryptionError:
            key = None  # the server key changed: reported by status(), the super admin enters the key again
    return Credentials(api_key=key, base_url=v.get("base_url") or None)


def status(db: Session) -> dict[str, Any]:
    """What the super admin sees: never the key itself."""
    v = _row(db)
    creds = load(db)
    unreadable = bool(v.get("api_key_enc")) and creds.api_key is None
    return {
        "configured": creds.api_key is not None,
        "key_hint": v.get("key_hint") if creds.api_key else None,
        "base_url": creds.base_url or DEFAULT_BASE_URL,
        "custom_endpoint": creds.base_url is not None,
        "updated_at": v.get("updated_at"),
        "checked_at": v.get("checked_at"),
        "problem": ("The stored API key can no longer be decrypted because the server's secret key changed. "
                    "Enter the API key again.") if unreadable else None,
    }


def _count_check(user_id: int | None) -> None:
    """Only checks that reach the provider count against the super admin's limit; a key rejected for its format
    does not. Raises rate_limit.RateLimited."""
    if user_id is not None:
        rate_limit.take([("ai_key", str(user_id), 1)])


def save(db: Session, api_key: str | None, base_url: str | None, user_id: int | None) -> dict[str, Any]:
    """Check and store a new key and/or endpoint. ``api_key=None`` keeps the stored key."""
    v = _row(db)
    key = clean_key(api_key) if api_key is not None else load(db).api_key
    if key is None:
        raise CredentialsError("Enter the API key")
    creds = Credentials(api_key=key, base_url=clean_base_url(base_url))
    _count_check(user_id)
    check(creds)
    now = datetime.now(timezone.utc).isoformat()
    _write(db, {**v, "api_key_enc": crypto.encrypt(key), "key_hint": key_hint(key), "base_url": creds.base_url,
                "updated_at": now, "checked_at": now}, user_id)
    return status(db)


def test_saved(db: Session, user_id: int | None) -> dict[str, Any]:
    creds = load(db)
    if creds.api_key is None:
        raise CredentialsError("No API key is saved")
    _count_check(user_id)
    result = check(creds)
    _write(db, {**_row(db), "checked_at": datetime.now(timezone.utc).isoformat()}, user_id)
    return result


def remove(db: Session, user_id: int | None) -> dict[str, Any]:
    v = _row(db)
    _write(db, {"env_adopted": v.get("env_adopted", False), "base_url": v.get("base_url"),
                "updated_at": datetime.now(timezone.utc).isoformat()}, user_id)
    return status(db)


def adopt_from_environment(db: Session, api_key: str | None, base_url: str | None) -> bool:
    """Once only: move a key that is still in the environment (.env) into Settings. Returns True when adopted."""
    v = _row(db)
    if v.get("env_adopted"):
        return False
    key = (api_key or "").strip()
    value = {**v, "env_adopted": True}
    adopted = False
    if key and not v.get("api_key_enc"):
        try:
            url = clean_base_url(base_url)
        except CredentialsError:
            url = None
        value |= {"api_key_enc": crypto.encrypt(key), "key_hint": key_hint(key), "base_url": url,
                  "updated_at": datetime.now(timezone.utc).isoformat()}
        adopted = True
    _write(db, value, None)
    return adopted


# ---------------------------------------------------------------- used by the AI provider
_cache: tuple[float, Credentials] | None = None
_lock = threading.Lock()


def current() -> Credentials:
    """The key and endpoint in use, read from the database at most every few seconds."""
    global _cache
    with _lock:
        if _cache is not None and time.monotonic() - _cache[0] < CACHE_SECONDS:
            return _cache[1]
    with session_scope() as db:
        creds = load(db)
    with _lock:
        _cache = (time.monotonic(), creds)
    return creds


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def is_configured(db: Session) -> bool:
    return load(db).api_key is not None
