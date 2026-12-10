# featureos:export-anywhere@1.0.1 featureos:mail-summary@1.0.0
"""Export anywhere: what can be exported, the rows for a file, the audit entry once it is downloaded, and large
exports kept for 24 hours (app/services/exports.py)."""

from __future__ import annotations

import logging

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.config import get_settings
from app.security import DB, CurrentUser, client_ip
from app.services import exports, mailer, notifications, rate_limit, storage
from app.services.audit import audit
from app.services.exports import ExportError

log = logging.getLogger("ats")
router = APIRouter(tags=["exports"])
RESERVED = {"selected", "tz"}


def _fail(exc: ExportError) -> HTTPException:
    return HTTPException(exc.status, exc.message)


@router.get("/exports/sources/{key}")
def source_meta(key: str, request: Request, user: CurrentUser, db: DB):
    """What the dialog shows for a source: its name, columns (locked ones flagged), scopes and live row counts."""
    params = {k: v for k, v in request.query_params.items() if k not in RESERVED}
    try:
        selected = int(request.query_params.get("selected") or 0)
        src = exports.get_source(key, user)
        counts = exports.counts(db, user, src, params, max(0, selected))
    except ValueError:
        raise HTTPException(422, "selected must be a number") from None
    except ExportError as exc:
        raise _fail(exc) from None
    return {"key": src.key, "itemLabel": src.item_label, "scopes": list(src.scopes()),
            "columns": exports.column_meta(src, user), "groupBy": src.group_by, **counts}


class FilterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(max_length=80)
    value: str = Field(max_length=200)


class RowsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=40)
    scope: str = Field(pattern="^(filtered|all|selected)$")
    params: dict[str, str] = Field(default_factory=dict, max_length=20)
    ids: list[int] = Field(default_factory=list, max_length=exports.MAX_SELECTED)
    columns: list[str] = Field(max_length=60)
    format: str = Field(max_length=10)
    purpose: str = Field(pattern="^(preview|export|background)$")
    filters: list[FilterIn] = Field(default_factory=list, max_length=20)
    tz: str = Field(default="UTC", max_length=64)
    limit: int | None = Field(default=None, ge=1, le=200)  # previews of very large exports read the first rows only


@router.post("/exports/rows")
def export_rows(body: RowsIn, request: Request, user: CurrentUser, db: DB):
    """The rows for one file, re-checked here: the source and scope must exist for this role, every column must be
    visible to it, and the row count must be within the limit."""
    rate_limit.enforce("export", user.id)
    if body.limit is not None and body.purpose != "preview":
        raise HTTPException(422, "Only a preview may read part of the rows")
    try:
        data = exports.dataset(db, user, body.source, body.scope, body.params, body.ids, body.columns, body.format,
                               [f.model_dump() for f in body.filters], body.tz, body.limit)
    except ExportError as exc:
        raise _fail(exc) from None
    audit(db, user.id, "export.prepared", "export", body.source,
          {"scope": body.scope, "format": body.format, "purpose": body.purpose, "rows": data["summary"]["rows"],
           "columns": [c["key"] for c in data["columns"]]}, client_ip(request))
    db.commit()
    return data


class LogIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=40)
    scope: str = Field(pattern="^(filtered|all|selected)$")
    format: str = Field(max_length=10)
    filename: str = Field(max_length=140)
    rows: int = Field(ge=0, le=10_000_000)
    size: int = Field(ge=0)
    columns: list[str] = Field(max_length=60)
    previewed: bool = False


@router.post("/exports/log", status_code=204)
def log_export(body: LogIn, request: Request, user: CurrentUser, db: DB):
    """Every export is logged: who, when, which source, scope, format, columns and how many rows."""
    try:
        exports.get_source(body.source, user)
    except ExportError as exc:
        raise _fail(exc) from None
    if body.format not in exports.FORMATS:
        raise HTTPException(422, "Unknown format")
    audit(db, user.id, "export.downloaded", "export", body.source,
          {"scope": body.scope, "format": body.format, "filename": body.filename, "rows": body.rows, "size": body.size,
           "columns": body.columns, "previewed": body.previewed}, client_ip(request))
    db.commit()


def _artefact_out(a) -> dict:
    return {"id": str(a.id), "filename": a.filename, "size": a.size, "rows": a.rows, "source": a.source,
            "createdAt": a.created_at, "expiresAt": a.expires_at}


@router.post("/exports/artefacts", status_code=201)
async def upload_artefact(request: Request, user: CurrentUser, db: DB, file: UploadFile = File(...),
                          source: str = Form(..., max_length=40), filename: str = Form(..., max_length=140),
                          rows: int = Form(0, ge=0, le=10_000_000)):
    """A large export built in the background: kept for 24 hours; the bell (and e-mail) bring the link."""
    rate_limit.enforce("export_artefact", user.id)
    data = await file.read(exports.MAX_ARTEFACT_BYTES + 1)
    try:
        art = exports.save_artefact(db, user, source, filename, data, rows)
    except ExportError as exc:
        raise _fail(exc) from None
    href = f"/exports/{art.id}"
    notifications.notify(db, [user.id], "export_ready", [
        notifications.part("Your export "), notifications.part(filename, bold=True),
        notifications.part(" is ready. The link works for 24 hours"),
    ], href)
    audit(db, user.id, "export.background_ready", "export", source,
          {"filename": filename, "rows": rows, "size": art.size, "artefact": str(art.id)}, client_ip(request))
    db.commit()
    if mailer.is_configured():
        link = f"{get_settings().public_app_url.rstrip('/')}{href}"
        product = mailer.PRODUCT
        mailer.send_detached(
            user.email, f"Your {product} export is ready: {filename}",
            f"Your export {filename} is ready.\n\nDownload it here (sign in first if asked): {link}\n\n"
            "The link works for 24 hours and only for your account.\n",
            mailer.layout(
                "Your export is ready",
                f"<p style=\"margin:0 0 16px\"><b>{mailer.escape(filename)}</b> has finished. The link works for 24 hours "
                f"and only for your {product} account.</p>"
                f"<p style=\"margin:0 0 8px\"><a href=\"{mailer.escape(link)}\" style=\"display:inline-block;background:#0c8276;"
                "color:#ffffff;text-decoration:none;padding:10px 16px;border-radius:8px;font-weight:600\">Download the export</a></p>",
                f"Sent because you started a large export in {product}.", f"{filename} is ready to download"),
            kind="export.ready",  # important: always sent at once (Email settings)
        )
    return _artefact_out(art)


@router.get("/exports/artefacts/{artefact_id}")
def artefact_meta(artefact_id: str, user: CurrentUser, db: DB):
    try:
        return _artefact_out(exports.get_artefact(db, user, artefact_id))
    except ExportError as exc:
        raise _fail(exc) from None


@router.get("/exports/artefacts/{artefact_id}/file")
def artefact_file(artefact_id: str, request: Request, user: CurrentUser, db: DB):
    try:
        art = exports.get_artefact(db, user, artefact_id)
        path = storage._resolve(art.storage_path)  # noqa: SLF001 - the storage module's own path check
    except ExportError as exc:
        raise _fail(exc) from None
    if not path.is_file():
        raise HTTPException(410, "This export is no longer available. Export it again")
    audit(db, user.id, "export.downloaded", "export", art.source,
          {"filename": art.filename, "rows": art.rows, "size": art.size, "artefact": str(art.id), "background": True},
          client_ip(request))
    db.commit()
    return FileResponse(path, media_type=art.mime_type, filename=art.filename,
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
