# featureos:multi-smtp@1.0.0
"""Settings → Outgoing email: the mail servers, their sending order, checks, test emails, the failover simulator
and the activity history. Super admin only (every route answers 403 to anyone else).

The single-server routes (/settings/email, /settings/email/test) in app/api/admin.py keep working, on the Primary.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.security import DB, SuperAdmin
from app.services import mail_servers as svc
from app.services import mailer, rate_limit

router = APIRouter(prefix="/settings/email", tags=["outgoing-email"])


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ServerIn(_Strict):
    name: str | None = Field(default=None, max_length=1000)
    provider: str | None = Field(default=None, max_length=40)
    host: str | None = Field(default=None, max_length=1000)
    port: int | str | None = None
    encryption: str | None = Field(default=None, max_length=20)
    username: str | None = Field(default=None, max_length=1000)
    password: str | None = Field(default=None, max_length=1000)
    fromName: str | None = Field(default=None, max_length=1000)
    fromEmail: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    priority: int | None = None


class ConfigTestIn(ServerIn):
    to: str | None = Field(default=None, max_length=1000)
    subject: str | None = Field(default=None, max_length=1000)
    message: str | None = Field(default=None, max_length=5000)


class TestIn(_Strict):
    to: str | None = Field(default=None, max_length=1000)
    subject: str | None = Field(default=None, max_length=1000)
    message: str | None = Field(default=None, max_length=5000)


class OrderIn(_Strict):
    ids: list[int] = Field(max_length=100)
    disableId: int | None = None


class SimulateIn(_Strict):
    to: str | None = Field(default=None, max_length=1000)
    outcomes: dict[str, str] = Field(default_factory=dict, max_length=100)


def _run(db: Any, work: Callable[[], Any], status: int = 200) -> Any:
    """Run a change, commit it, and drop the senders' cached server list; turn a refusal into a JSON answer."""
    try:
        out = work()
    except svc.ServerError as exc:
        db.rollback()
        return JSONResponse(exc.body(), status_code=exc.status)
    except rate_limit.RateLimited as exc:
        db.rollback()
        return JSONResponse({"detail": str(exc), "code": "RATE_LIMITED"}, status_code=429,
                            headers={"Retry-After": str(exc.retry_after)})
    db.commit()
    mailer.invalidate()
    if status == 204:
        return Response(status_code=204)
    if status != 200:
        return JSONResponse(out, status_code=status)
    return out


def _sent(out: dict[str, Any]) -> Any:
    """A test email that did not go out is a 502 that still carries the details (and was recorded)."""
    if out.get("ok"):
        return out
    return JSONResponse({**out, "detail": out.get("reason") or "The email could not be sent", "code": "EMAIL_SEND_FAILED"},
                        status_code=502)


@router.get("/servers")
def list_servers(_: SuperAdmin, db: DB):
    return svc.list_views(db)


@router.get("/providers")
def providers(_: SuperAdmin):
    return svc.PRESETS


@router.get("/capabilities")
def capabilities(_: SuperAdmin):
    # The key is always there: CREDENTIALS_KEY, or one derived from JWT_SECRET (app/services/crypto.py).
    return {"encryptionAvailable": True, "development": mailer.development()}


@router.post("/servers")
def create_server(body: ServerIn, admin: SuperAdmin, db: DB):
    return _run(db, lambda: svc.create(db, body.model_dump(exclude_unset=True), admin.id), status=201)


# Declared before /servers/{server_id}/test, so "test" is never read as an id.
@router.post("/servers/test")
def test_settings(body: ConfigTestIn, admin: SuperAdmin, db: DB):
    out = _run(db, lambda: svc.send_config_test(db, body.model_dump(exclude_unset=True), admin.id))
    return _sent(out) if isinstance(out, dict) else out


@router.put("/servers/order")
def save_order(body: OrderIn, admin: SuperAdmin, db: DB):
    return _run(db, lambda: svc.reorder(db, body.ids, body.disableId, admin.id))


@router.patch("/servers/{server_id}")
def update_server(server_id: int, body: ServerIn, admin: SuperAdmin, db: DB):
    return _run(db, lambda: svc.update(db, server_id, body.model_dump(exclude_unset=True), admin.id))


@router.delete("/servers/{server_id}")
def delete_server(server_id: int, admin: SuperAdmin, db: DB):
    return _run(db, lambda: svc.delete(db, server_id, admin.id), status=204)


@router.post("/servers/{server_id}/check")
def check_server(server_id: int, admin: SuperAdmin, db: DB):
    return _run(db, lambda: svc.check(db, server_id, admin.id))


@router.post("/servers/{server_id}/test")
def test_server(server_id: int, body: TestIn, admin: SuperAdmin, db: DB):
    out = _run(db, lambda: svc.send_server_test(db, server_id, body.model_dump(exclude_unset=True), admin.id))
    return _sent(out) if isinstance(out, dict) else out


@router.post("/simulate")
def simulate(body: SimulateIn, admin: SuperAdmin, db: DB):
    return _run(db, lambda: svc.simulate(db, body.model_dump(), admin.id))


@router.get("/events")
def list_events(_: SuperAdmin, db: DB, filter: str = Query("all", max_length=20),  # noqa: A002
                cursor: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=100)):
    try:
        return svc.events(db, filter, cursor, limit)
    except svc.ServerError as exc:
        return JSONResponse(exc.body(), status_code=exc.status)
