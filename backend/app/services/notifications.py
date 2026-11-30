# featureos:global-header@1.0.0 featureos:export-anywhere@1.0.1
"""Notifications for the bell in the global header.

Modules call :func:`notify` inside the transaction that makes the change, so a rolled-back write never notifies
anybody. It writes one row per recipient and never notifies the person who caused the event (``actor_id``).
``parts`` is structured text, never HTML: the browser renders bold parts as ``<b>`` and escapes everything.

Kinds in Candihub (the recipients are worked out by the caller, with :func:`staff_ids` / :func:`admin_ids`):

* ``cvs_received``        new CVs arrived from a connected Gmail inbox (recruiters and the super admin)
* ``cv_failed``           a CV could not be processed (whoever uploaded it; the super admin for e-mailed CVs)
* ``possible_duplicate``  a new CV looks like a candidate already on file (recruiters and the super admin)
* ``inbox_attention``     a Gmail inbox was disconnected and needs signing in again (the super admin)
* ``export_ready``        a large export finished in the background (the person who started it)
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Notification, User

KINDS = ("cvs_received", "cv_failed", "possible_duplicate", "inbox_attention", "export_ready")
MAX_TEXT = 300


def part(text: str, bold: bool = False) -> dict:
    return {"text": text, "bold": True} if bold else {"text": text}


def _clean_parts(parts: Iterable[dict]) -> list[dict]:
    out: list[dict] = []
    for p in parts:
        text = str(p.get("text") or "")[:MAX_TEXT]
        if text:
            out.append(part(text, bool(p.get("bold"))))
    if not out:
        raise ValueError("A notification needs some text")
    return out


def notify(db: Session, user_ids: Iterable[int], kind: str, parts: Iterable[dict], href: str,
           actor_id: int | None = None) -> int:
    """Add one notification per recipient (duplicates and the actor removed). Returns how many were written."""
    if kind not in KINDS:
        raise ValueError(f"Unknown notification kind {kind!r}")
    if not href.startswith("/") or href.startswith("//"):
        raise ValueError("Notification links stay inside the app")
    clean = _clean_parts(parts)
    recipients = [u for u in dict.fromkeys(int(i) for i in user_ids if i is not None) if u != actor_id]
    for uid in recipients:
        db.add(Notification(user_id=uid, kind=kind, parts=clean, href=href))
    return len(recipients)


def staff_ids(db: Session) -> list[int]:
    """Active recruiters and the super admin: the people who work with CVs."""
    return list(db.execute(select(User.id).where(User.is_active.is_(True),
                                                 User.role.in_(("recruiter", "super_admin")))).scalars())


def admin_ids(db: Session) -> list[int]:
    return list(db.execute(select(User.id).where(User.is_active.is_(True), User.role == "super_admin")).scalars())
