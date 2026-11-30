# featureos:global-header@1.0.0
"""Notification endpoints for the bell in the global header and the /notifications page.

A person reads and marks only their own notifications: another person's id answers 404, never 403, so the
response does not confirm that the id exists.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import func, select, update

from app.models import Notification
from app.security import DB, CurrentUser

router = APIRouter(tags=["notifications"])


def _unread(db, user_id: int) -> int:
    return db.execute(select(func.count()).select_from(Notification)
                      .where(Notification.user_id == user_id, Notification.read_at.is_(None))).scalar_one()


def _out(n: Notification) -> dict:
    return {"id": n.id, "kind": n.kind, "parts": n.parts, "href": n.href, "createdAt": n.created_at, "readAt": n.read_at}


@router.get("/notifications/unread-count")
def unread_count(user: CurrentUser, db: DB):
    return {"count": _unread(db, user.id)}


@router.get("/notifications")
def list_notifications(user: CurrentUser, db: DB, filter: str = Query("all", pattern="^(all|unread)$"),  # noqa: A002
                       cursor: str | None = Query(None, max_length=20), limit: int = Query(20, ge=1, le=50)):
    stmt = select(Notification).where(Notification.user_id == user.id)
    if filter == "unread":
        stmt = stmt.where(Notification.read_at.is_(None))
    if cursor:
        if not cursor.isdigit():
            raise HTTPException(422, "Invalid cursor")
        stmt = stmt.where(Notification.id < int(cursor))
    rows = db.execute(stmt.order_by(Notification.id.desc()).limit(limit + 1)).scalars().all()
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [_out(n) for n in rows], "nextCursor": str(rows[-1].id) if more and rows else None,
            "unread": _unread(db, user.id)}


@router.post("/notifications/read-all")
def read_all(user: CurrentUser, db: DB):
    result = db.execute(update(Notification)
                        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
                        .values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return {"updated": result.rowcount or 0}


@router.post("/notifications/{notification_id}/read", status_code=204)
def read_one(notification_id: str, user: CurrentUser, db: DB):
    n = db.get(Notification, int(notification_id)) if notification_id.isdigit() and len(notification_id) < 19 else None
    if n is None or n.user_id != user.id:
        raise HTTPException(404, "Notification not found")
    if n.read_at is None:
        n.read_at = datetime.now(timezone.utc)
        db.commit()
    return Response(status_code=204)
