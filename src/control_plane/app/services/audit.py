import json
import logging
from sqlalchemy.orm import Session

from src.control_plane.app.models.entities import AuditEvent

logger = logging.getLogger("audit")


def record_audit_event(
    db: Session,
    *,
    action: str,
    target_type: str,
    target_id: str | int,
    actor_user_id: int | None = None,
    tenant_id: int | None = None,
    payload: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        payload_json=json.dumps(payload or {}),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    logger.info("audit_event", extra={"action": action, "target_type": target_type, "target_id": str(target_id), "tenant_id": tenant_id})
    return event
