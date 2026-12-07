import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.models.platform import AuditLog


def record_audit(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: str | uuid.UUID,
    actor_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str = "",
) -> AuditLog:
    entry = AuditLog(
        organization_id=organization_id,
        project_id=project_id,
        actor_id=actor_id,
        action=action,
        resource_type=resource_type,
        resource_id=str(resource_id),
        details=details or {},
        ip_address=ip_address,
    )
    db.add(entry)
    return entry
