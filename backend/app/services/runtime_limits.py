"""Live processing limits set by the super admin (Settings → AI & processing).

Worker threads and AI concurrency are read from the database, cached for a few seconds, so a change
takes effect without a restart: immediately in the process that saved it, within ``TTL`` elsewhere
(for example a separate worker process).
"""

from __future__ import annotations

import logging
import threading
import time

log = logging.getLogger("ats")
TTL = 10.0
_DEFAULT = (3, 4)
_lock = threading.Lock()
_cache: dict[str, object] = {"at": float("-inf"), "value": _DEFAULT}


def processing_limits() -> tuple[int, int]:
    """(worker_threads, ai_max_concurrency) as currently configured."""
    now = time.monotonic()
    if now - float(_cache["at"]) < TTL:  # type: ignore[arg-type]
        return _cache["value"]  # type: ignore[return-value]
    with _lock:
        if time.monotonic() - float(_cache["at"]) < TTL:  # type: ignore[arg-type]
            return _cache["value"]  # type: ignore[return-value]
        value = _cache["value"]
        try:
            from app.db import session_scope
            from app.services import settings_service

            with session_scope() as db:
                cfg = settings_service.get_section(db, "processing")
            value = (max(1, int(cfg["worker_threads"])), max(1, int(cfg["ai_max_concurrency"])))
        except Exception:  # noqa: BLE001 - keep the last known limits on a database hiccup
            log.warning("could not read processing limits; keeping %s", value, exc_info=True)
        _cache.update(at=time.monotonic(), value=value)
        return value  # type: ignore[return-value]


def worker_threads() -> int:
    return processing_limits()[0]


def ai_max_concurrency() -> int:
    return processing_limits()[1]


def invalidate() -> None:
    """Re-read the limits on next use (called after the super admin saves them)."""
    _cache["at"] = float("-inf")


class AdjustableLimiter:
    """Like a semaphore, but its capacity follows ``ai_max_concurrency()`` while the app runs.

    Lowering the limit never interrupts calls in progress; new calls wait until the number running is
    below the new limit.
    """

    def __init__(self, capacity=ai_max_concurrency):
        self._capacity = capacity
        self._cond = threading.Condition()
        self._active = 0

    @property
    def active(self) -> int:
        return self._active

    def __enter__(self):
        while True:
            cap = max(1, self._capacity())
            with self._cond:
                if self._active < cap:
                    self._active += 1
                    return self
                self._cond.wait(timeout=1.0)  # re-check the configured capacity regularly

    def __exit__(self, *exc):
        with self._cond:
            self._active -= 1
            self._cond.notify_all()
        return False
