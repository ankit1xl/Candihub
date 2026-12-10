from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app import tenancy
from app.db import SessionLocal
from app.models import AuditLog

PLATFORM = object()  # pass as company_id to record a platform event while working inside a company


def audit(
    db: Session, user_id: int | None, action: str, entity_type: str | None = None, entity_id: Any = None,
    details: dict[str, Any] | None = None, ip: str | None = None, company_id: int | None | object = None,
) -> None:
    """Record an action. It belongs to the company the session works for (the developer's audit log), or to the
    platform (the super admin's) when the session works for no company; ``company_id`` overrides that."""
    if company_id is PLATFORM:
        cid = None
    elif company_id is not None:
        cid = int(company_id)
    else:
        cid = tenancy.company_id(db)
    entry = AuditLog(user_id=user_id, company_id=cid, action=action, entity_type=entity_type,
                     entity_id=None if entity_id is None else str(entity_id), details=details or {}, ip_address=ip)
    if not tenancy.read_only(db):
        db.add(entry)
        return
    # The super admin's read-only company view: its transaction can't write, and what it looks at must still be on
    # record, in that company's log. So the entry is written (and committed) on a session of its own.
    entry.details = {**entry.details, "read_only_view": True}
    s = SessionLocal()
    try:
        tenancy.bind(s, tenancy.company(cid) if cid is not None else tenancy.PLATFORM)
        s.add(entry)
        s.commit()
    finally:
        s.close()
