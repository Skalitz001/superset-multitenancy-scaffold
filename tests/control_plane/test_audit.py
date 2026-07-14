import pytest
from sqlalchemy import create_engine, delete, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base
from src.control_plane.app.models.entities import AuditEvent
from src.control_plane.app.services.audit import AuditEventImmutableError, record_audit_event


def _session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)()


def test_audit_event_insert_is_allowed():
    db = _session()
    try:
        audit_event = record_audit_event(
            db,
            action="tenant.created",
            target_type="tenant",
            target_id="42",
            tenant_id=None,
        )

        stored_event = db.scalar(select(AuditEvent).where(AuditEvent.id == audit_event.id))
        assert stored_event is audit_event
        assert stored_event.action == "tenant.created"
    finally:
        db.close()


def test_audit_event_update_is_rejected():
    db = _session()
    try:
        audit_event = record_audit_event(
            db,
            action="tenant.created",
            target_type="tenant",
            target_id="42",
        )
        audit_event.action = "tenant.deleted"

        with pytest.raises(AuditEventImmutableError, match="cannot be updated"):
            db.commit()
        db.rollback()

        assert db.get(AuditEvent, audit_event.id).action == "tenant.created"
    finally:
        db.close()


def test_audit_event_delete_is_rejected():
    db = _session()
    try:
        audit_event = record_audit_event(
            db,
            action="tenant.created",
            target_type="tenant",
            target_id="42",
        )
        event_id = audit_event.id
        db.delete(audit_event)

        with pytest.raises(AuditEventImmutableError, match="cannot be deleted"):
            db.commit()
        db.rollback()

        assert db.get(AuditEvent, event_id) is not None
    finally:
        db.close()


@pytest.mark.parametrize(
    "bulk_update",
    [
        pytest.param(
            lambda db: db.query(AuditEvent).update({AuditEvent.action: "tenant.deleted"}),
            id="query-update",
        ),
        pytest.param(
            lambda db: db.execute(update(AuditEvent).values(action="tenant.deleted")),
            id="session-execute-update",
        ),
    ],
)
def test_audit_event_bulk_update_is_rejected(bulk_update):
    db = _session()
    try:
        audit_event = record_audit_event(
            db,
            action="tenant.created",
            target_type="tenant",
            target_id="42",
        )

        with pytest.raises(AuditEventImmutableError, match="cannot be updated"):
            bulk_update(db)
        db.rollback()

        assert db.get(AuditEvent, audit_event.id).action == "tenant.created"
    finally:
        db.close()


@pytest.mark.parametrize(
    "bulk_delete",
    [
        pytest.param(
            lambda db: db.query(AuditEvent).delete(),
            id="query-delete",
        ),
        pytest.param(
            lambda db: db.execute(delete(AuditEvent)),
            id="session-execute-delete",
        ),
    ],
)
def test_audit_event_bulk_delete_is_rejected(bulk_delete):
    db = _session()
    try:
        audit_event = record_audit_event(
            db,
            action="tenant.created",
            target_type="tenant",
            target_id="42",
        )

        with pytest.raises(AuditEventImmutableError, match="cannot be deleted"):
            bulk_delete(db)
        db.rollback()

        assert db.get(AuditEvent, audit_event.id) is not None
    finally:
        db.close()


def test_audit_event_can_join_caller_transaction():
    db = _session()
    try:
        event = record_audit_event(
            db,
            action="tenant.created",
            target_type="tenant",
            target_id="42",
            commit=False,
        )
        assert event.id is not None

        db.rollback()

        assert db.scalar(select(AuditEvent).where(AuditEvent.id == event.id)) is None
    finally:
        db.close()
