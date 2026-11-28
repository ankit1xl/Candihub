"""Live processing limits: the adjustable AI limiter, worker scaling and the fixed embedding settings.

Pure unit tests: no database (the capacity / thread count are given directly).
"""

import threading
import time

from app.services.runtime_limits import AdjustableLimiter


def _run_parallel(limiter, n, hold=0.15):
    peak = 0
    lock = threading.Lock()

    def job():
        nonlocal peak
        with limiter:
            with lock:
                peak = max(peak, limiter.active)
            time.sleep(hold)

    threads = [threading.Thread(target=job) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    return peak


def test_limiter_never_exceeds_capacity():
    assert _run_parallel(AdjustableLimiter(lambda: 3), 10) == 3
    assert _run_parallel(AdjustableLimiter(lambda: 1), 4) == 1


def test_limiter_follows_capacity_changes_while_running():
    cap = {"n": 1}
    limiter = AdjustableLimiter(lambda: cap["n"])
    assert _run_parallel(limiter, 6, hold=0.1) == 1
    cap["n"] = 5
    assert _run_parallel(limiter, 8, hold=0.15) == 5
    assert limiter.active == 0


def test_limiter_treats_bad_capacity_as_one():
    assert _run_parallel(AdjustableLimiter(lambda: 0), 3, hold=0.05) == 1


def test_limiter_releases_on_error():
    limiter = AdjustableLimiter(lambda: 1)
    for _ in range(3):
        try:
            with limiter:
                raise RuntimeError("AI call failed")
        except RuntimeError:
            pass
    assert limiter.active == 0
    with limiter:
        assert limiter.active == 1


def test_worker_scales_up_and_down(monkeypatch):
    import app.worker.runner as runner

    calls = []
    monkeypatch.setattr(runner, "work_once", lambda wid: calls.append(wid) or False)
    w = runner.Worker()
    w.poll = 0.02
    try:
        assert w.scale(3) == 3 and w.threads == 3
        assert w.scale(5) == 5 and w.threads == 5
        assert w.scale(2) == 2
        deadline = time.time() + 3
        while time.time() < deadline and sum(t.is_alive() for t, _ in w._loops.values()) > 2:
            time.sleep(0.02)
        assert sum(t.is_alive() for t, _ in w._loops.values()) == 2  # surplus threads stopped
        assert w.scale(2) == 2  # no churn when already right
        assert w.scale(4) == 4 and w.threads == 4
        assert len({c.rsplit(":", 1)[1] for c in calls}) >= 4  # every thread actually polled for work
    finally:
        w.stop(2)
    assert all(not t.is_alive() for t, _ in w._loops.values())


def test_fixed_thread_count_ignores_settings(monkeypatch):
    import app.worker.runner as runner

    monkeypatch.setattr(runner, "work_once", lambda wid: False)
    w = runner.Worker(threads=2)
    assert w._desired() == 2
    try:
        assert w.scale() == 2
    finally:
        w.stop(2)


def test_embedding_settings_are_fixed(monkeypatch):
    from app.config import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL, Settings

    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-large")
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", "3072")
    s = Settings()
    assert (s.embedding_model, s.embedding_dimensions) == (EMBEDDING_MODEL, EMBEDDING_DIMENSIONS) == ("text-embedding-3-small", 1536)


def test_worker_env_values_are_only_seeds(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("WORKER_THREADS", "6")
    monkeypatch.setenv("AI_MAX_CONCURRENCY", "9")
    s = Settings()
    assert (s.worker_threads, s.ai_max_concurrency) == (6, 9)
    monkeypatch.delenv("WORKER_THREADS")
    monkeypatch.delenv("AI_MAX_CONCURRENCY")
    s = Settings(_env_file=None)
    assert (s.worker_threads, s.ai_max_concurrency) == (None, None)


def test_blank_worker_env_values_are_unset(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("WORKER_THREADS", "")
    monkeypatch.setenv("AI_MAX_CONCURRENCY", "  ")
    s = Settings()
    assert (s.worker_threads, s.ai_max_concurrency) == (None, None)
