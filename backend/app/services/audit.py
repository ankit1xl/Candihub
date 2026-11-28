from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditLog


def audit(
    db: Session, user_id: int | None, action: str, entity_type: str | None = None, entity_id: Any = None,
    details: dict[str, Any] | None = None, ip: str | None = None,
) -> None:
    db.add(AuditLog(user_id=user_id, action=action, entity_type=entity_type,
                    entity_id=None if entity_id is None else str(entity_id), details=details or {}, ip_address=ip))
