# featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0 featureos:mail-summary@1.0.0 featureos:scheduled-reports-module@1.0.10
"""FastAPI application entry point: ``uvicorn app.main:app``."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg.errors import ReadOnlySqlTransaction
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from app.api import admin, auth, candidates, companies, documents, exports, jobs, matching, notifications, performance, pipeline, rejections
from app.api import outgoing_mail
from app.api import email_settings as email_settings_api
from app.api import reports as reports_api
from app.api import search as search_api
from app.config import get_settings
from app import tenancy
from app.db import engine, session_scope, verify_row_level_security
from app.migrate import run_migrations
from app.models import User
from app.perf import monitor as perf_monitor
from app.perf import timing as perf_timing
from app.services import ai_credentials, search, settings_service
from app.services.super_admin import sync_super_admin

log = logging.getLogger("ats")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def check_production_settings(s) -> None:
    """Refuse to start with settings that are unsafe in production (the default environment)."""
    if s.environment == "development":
        return
    if s.jwt_secret == "change-me-in-production" or len(s.jwt_secret) < 32:
        raise RuntimeError("Set JWT_SECRET to a long random value (at least 32 characters), e.g. "
                           "python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
    host = urlparse(s.public_app_url).hostname or ""
    if s.cookie_secure and s.public_app_url.startswith("http://") and host not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError(f"COOKIE_SECURE=true needs HTTPS, but PUBLIC_APP_URL is {s.public_app_url}: browsers would "
                           "drop the sign-in cookie. Serve the app over https:// and set PUBLIC_APP_URL to that address.")


def bootstrap() -> None:
    s = get_settings()
    check_production_settings(s)
    run_migrations()
    verify_row_level_security()  # fail closed: never serve requests unless companies are kept apart
    with session_scope() as db:
        # The super admin follows SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD from the environment (.env).
        for change in sync_super_admin(db, s):
            log.info("Super admin from environment: %s", change)
        if ai_credentials.adopt_from_environment(db, s.openai_api_key, s.openai_base_url):
            log.info("Moved OPENAI_API_KEY from the environment into Settings → AI & processing (stored encrypted). "
                     "It is no longer read from the environment: remove OPENAI_API_KEY / OPENAI_BASE_URL from backend/.env")
        adopted = settings_service.seed_processing_from_environment(db, s.worker_threads, s.ai_max_concurrency)
        if adopted:
            log.info("Adopted %s from the environment into Settings → AI & processing; "
                     "remove WORKER_THREADS / AI_MAX_CONCURRENCY from .env", adopted)
        # Global search: fill the index for modules that are empty or whose provider changed (search-backfill).
        with tenancy.scoped(db, tenancy.SYSTEM):
            filled = search.backfill_if_needed(db)
        if filled:
            log.info("Search index filled: %s", ", ".join(f"{m} {n}" for m, n in filled.items()))
        if db.execute(select(func.count(User.id))).scalar_one() == 0:
            log.warning("No users exist. Set SUPER_ADMIN_EMAIL / SUPER_ADMIN_PASSWORD in backend/.env "
                        "or run: python -m app.cli create-super-admin")
    perf_monitor.record_restart()  # page performance draws restarts on its charts


@asynccontextmanager
async def lifespan(app: FastAPI):
    bootstrap()
    worker = None
    if get_settings().run_worker_in_api:
        from app.worker.runner import Worker

        worker = Worker()
        worker.start()
    yield
    if worker:
        worker.stop()


settings = get_settings()
app = FastAPI(title="Candihub: ATS & candidate matching", version="1.0.0", lifespan=lifespan,
              docs_url="/api/docs", openapi_url="/api/openapi.json")
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Content-Type", "X-Requested-With"],
    expose_headers=["Server-Timing", "X-Perf-DB"],
)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    # CSRF defence for cookie auth: browsers cannot send this header cross-site without a CORS preflight.
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
        if request.headers.get("x-requested-with") != "XMLHttpRequest":
            return JSONResponse({"detail": "Missing X-Requested-With header"}, status_code=403)
    timed = request.url.path.startswith("/api/")
    if timed:
        # Page performance: the request's time in the API and in PostgreSQL, for the browser to report with the page
        timing, token = perf_timing.start()
        t0 = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        if timed:
            perf_timing.stop(token)
    if timed:
        for k, v in perf_timing.headers(timing, (time.perf_counter() - t0) * 1000).items():
            response.headers[k] = v
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(DBAPIError)
async def read_only_view_refused(request: Request, exc: DBAPIError):
    """A write that reached the database during the super admin's read-only company view (the request checks refuse
    those first; this is the backstop): say so instead of failing with a server error."""
    if isinstance(exc.orig, ReadOnlySqlTransaction):
        return JSONResponse({"detail": "This is a read-only company view: nothing can be changed"}, status_code=403)
    raise exc


# Keep the global search index in step with every write made through the ORM in this process.
search.install_index_hooks()
perf_timing.install(engine)


for r in (auth.router, companies.router, documents.router, candidates.router, jobs.router, matching.router, outgoing_mail.router, admin.router, pipeline.router,
          search_api.router, notifications.router, exports.router, rejections.router, performance.router, email_settings_api.router,
          reports_api.router, reports_api.public_api_router):
    app.include_router(r, prefix="/api")
# Scheduled reports: the shared report page and the stop page live at /r/... on the app's own address (no sign-in,
# server-rendered HTML). Registered before the catch-all below, so they are never the single-page app.
app.include_router(reports_api.public_router)


@app.get("/api/health")
def health():
    return {"status": "ok"}


# Production: serve the built React app (frontend/dist) from the same origin.
_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=_DIST / "assets"), name="assets")

    _DIST_ROOT = _DIST.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        # Files at the top of the build (favicon.ico, icons, site.webmanifest) are served as themselves;
        # every other path is a page of the app.
        if path and "/" not in path:
            candidate = (_DIST_ROOT / path).resolve()
            if candidate.parent == _DIST_ROOT and candidate.is_file() and candidate.name != "index.html":
                return FileResponse(candidate)
        return FileResponse(_DIST / "index.html")
