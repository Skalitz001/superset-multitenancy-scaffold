import json
import logging
from sqlalchemy import event
from sqlalchemy.orm import Session

from src.control_plane.app.core.request_context import request_context_payload
from src.control_plane.app.models.entities import AuditEvent
from src.control_plane.app.security.redaction import redact_payload

logger = logging.getLogger("audit")


class AuditEventImmutableError(RuntimeError):
    """Raised when application code attempts to mutate an audit event."""


@event.listens_for(Session, "before_flush")
def prevent_audit_event_mutation(session: Session, _flush_context, _instances) -> None:
    updated_events = (
        audit_event
        for audit_event in session.dirty
        if isinstance(audit_event, AuditEvent)
        and audit_event not in session.new
        and session.is_modified(audit_event, include_collections=False)
    )
    if next(updated_events, None) is not None:
        raise AuditEventImmutableError("AuditEvent records cannot be updated")

    if any(isinstance(audit_event, AuditEvent) for audit_event in session.deleted):
        raise AuditEventImmutableError("AuditEvent records cannot be deleted")


@event.listens_for(Session, "do_orm_execute")
def prevent_bulk_audit_event_mutation(orm_execute_state) -> None:
    if not (orm_execute_state.is_update or orm_execute_state.is_delete):
        return

    mapper = orm_execute_state.bind_mapper
    statement_table = getattr(orm_execute_state.statement, "table", None)
    targets_audit_events = (
        mapper is not None and mapper.class_ is AuditEvent
    ) or (
        getattr(statement_table, "name", None) == AuditEvent.__table__.name
        and getattr(statement_table, "schema", None) == AuditEvent.__table__.schema
    )
    if targets_audit_events:
        operation = "updated" if orm_execute_state.is_update else "deleted"
        raise AuditEventImmutableError(f"AuditEvent records cannot be {operation}")


def record_audit_event(
    db: Session,
    *,
    action: str,
    target_type: str,
    target_id: str | int,
    actor_user_id: int | None = None,
    tenant_id: int | None = None,
    payload: dict | None = None,
    commit: bool = True,
) -> AuditEvent:
    audit_payload = redact_payload({**request_context_payload(), **(payload or {})})
    event = AuditEvent(
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        payload_json=json.dumps(audit_payload),
    )
    db.add(event)
    if commit:
        db.commit()
        db.refresh(event)
    else:
        db.flush()
    logger.info(
        "audit_event",
        extra={
            "action": action,
            "target_type": target_type,
            "target_id": str(target_id),
            "tenant_id": tenant_id,
            **request_context_payload(),
        },
    )
    return event
