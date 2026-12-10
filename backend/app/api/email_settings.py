# featureos:mail-summary@1.0.0
"""Email settings (spec §14): each person's choices for the ordinary kinds of email (Now, Summary or Off), their
summary schedules and time zone, "Send me a test", the preview, their sent emails with Try again, and the top admin's
"Default for everyone". Every route acts on the signed-in person; no route takes another person's id for settings.

Errors are ``{"detail", "code", "fields"?}``. The super admin's read-only company view gets 403 VIEW_READ_ONLY on
every route: the stand-in account of that view is not the real person (writes are refused earlier, by the session).
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import JSONResponse

from app.models import EmailPrefDelivery, User
from app.security import DB, CurrentUser, client_ip, viewing_company
from app.services import email_delivery, email_gate, email_kinds, email_summary, mailer, rate_limit
from app.services import email_settings as svc
from app.services.audit import audit
from app.services.email_settings import SettingsError

router = APIRouter(prefix="/email-settings", tags=["email-settings"])

TEST_LIMIT_TEXT = "You can send 5 tests an hour."
TEST_FAILED_TEXT = "The test could not be sent. Try again."
VIEW_TEXT = "Email settings are not available in a read-only company view. Exit the company view to change your own."


def _run(db: Any, user: User, work: Callable[[], Any], commit: bool = False) -> Any:
    """Check the person, run the work, commit when asked; turn a refusal into its JSON answer."""
    try:
        if viewing_company(user) is not None:
            raise SettingsError(403, "VIEW_READ_ONLY", VIEW_TEXT)
        out = work()
    except SettingsError as exc:
        db.rollback()
        return JSONResponse(exc.body(), status_code=exc.status)
    if commit:
        db.commit()
    return out


def _top_admin(user: User) -> None:
    if not svc.is_top_admin(user):
        raise svc.forbidden()


# ---------------------------------------------------------------- my emails
@router.get("")
def get_settings_(user: CurrentUser, db: DB):
    return _run(db, user, lambda: svc.settings_view(db, user))


@router.put("")
def save_settings(request: Request, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        details = svc.save_own(db, user, body)
        if details["kinds"] or details["timeZoneChanged"]:
            audit(db, user.id, "email_settings.saved", "email_settings", user.id, details, client_ip(request))
        return details

    out = _run(db, user, work, commit=True)
    if isinstance(out, JSONResponse):
        return out
    email_gate.invalidate(user.id)
    return svc.settings_view(db, user)


@router.get("/recommended")
def recommended(user: CurrentUser, db: DB, scope: str = Query("me", max_length=20)):
    def work():
        if scope == "default":
            _top_admin(user)
            return svc.recommended(email_kinds.every_ordinary())
        if scope != "me":
            raise svc.invalid({"scope": "Choose me or default."})
        return svc.recommended(email_kinds.ordinary(user))

    return _run(db, user, work)


# ---------------------------------------------------------------- default for everyone (top admin)
@router.get("/default")
def get_default(user: CurrentUser, db: DB):
    def work():
        _top_admin(user)
        return svc.default_view(db)

    return _run(db, user, work)


@router.put("/default")
def save_default(request: Request, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        _top_admin(user)
        details = svc.save_default(db, user, body)
        audit(db, user.id, "email_settings.default_changed", "email_settings", "default", details, client_ip(request))
        return details

    out = _run(db, user, work, commit=True)
    if isinstance(out, JSONResponse):
        return out
    email_gate.invalidate()
    return svc.default_view(db)


# ---------------------------------------------------------------- test and preview
@router.post("/kinds/{key}/test")
def send_test(key: str, user: CurrentUser, db: DB, body: Any = Body(None)):
    def work():
        kind = svc.test_kind(user, key)
        schedule, _swe, tz = svc.parse_test(body if isinstance(body, dict) else {})
        try:
            rate_limit.take([("email_summary_test", str(user.id), 1)])
        except rate_limit.RateLimited as exc:
            return JSONResponse({"detail": TEST_LIMIT_TEXT, "code": "RATE_LIMITED"}, status_code=429,
                                headers={"Retry-After": str(exc.retry_after)})
        try:
            email_summary.send_test(db, user, kind, schedule, tz)
        except mailer.MailError:
            db.rollback()
            return JSONResponse({"detail": TEST_FAILED_TEXT, "code": "TEST_FAILED"}, status_code=502)
        return {"to": user.email}

    return _run(db, user, work)


@router.get("/kinds/{key}/preview")
def preview(key: str, user: CurrentUser, db: DB,
            frequency: str | None = Query(None, max_length=20), everyHours: str | None = Query(None, max_length=10),
            timeOfDay: str | None = Query(None, max_length=10), weekdays: str | None = Query(None, max_length=40),
            sendWhenEmpty: str | None = Query(None, max_length=10), timeZone: str | None = Query(None, max_length=64)):
    def work():
        kind = svc.test_kind(user, key)
        schedule, _swe, tz = svc.parse_test(svc.preview_query(frequency, everyHours, timeOfDay, weekdays,
                                                              sendWhenEmpty, timeZone))
        out = email_summary.preview(db, user, kind, schedule, tz)
        return {"subject": out["subject"], "html": out["html"], "to": user.email, "example": bool(out.get("example"))}

    return _run(db, user, work)


# ---------------------------------------------------------------- sent emails
@router.get("/sent")
def sent(user: CurrentUser, db: DB, q: str | None = Query(None, max_length=500), type: str | None = Query(None, max_length=20),  # noqa: A002
         status: str | None = Query(None, max_length=20), person: str | None = Query(None, max_length=10),
         page: int = Query(1, ge=1, le=100000)):
    return _run(db, user, lambda: svc.sent_page(db, user, q, type, status, person, page))


@router.get("/sent/{delivery_id}")
def sent_one(delivery_id: int, user: CurrentUser, db: DB, page: int = Query(1, ge=1, le=100000)):
    return _run(db, user, lambda: svc.sent_detail(db, user, delivery_id, page))


@router.post("/sent/{delivery_id}/retry")
def retry(delivery_id: int, user: CurrentUser, db: DB):
    def work():
        d = svc.delivery_for(db, user, delivery_id)
        if d.status != "FAILED":
            raise SettingsError(409, "ALREADY_SENT", svc.ALREADY_SENT_TEXT)
        db.commit()  # end the read before the delivery is sent on its own session
        try:
            email_delivery.retry(d.id)
        except email_delivery.NotFailed:
            raise SettingsError(409, "ALREADY_SENT", svc.ALREADY_SENT_TEXT) from None
        db.expire_all()
        d2 = db.get(EmailPrefDelivery, d.id)
        if d2 is None:
            raise svc.not_found()
        return svc.sent_one(db, user, d2)

    return _run(db, user, work)
