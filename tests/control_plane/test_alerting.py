import json
import logging

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.core.alerting import AUTH_FAILURE_ALERT_THRESHOLD, record_auth_failure
from src.control_plane.app.core.metrics import metrics_registry
from src.control_plane.app.core.request_context import reset_request_metadata, set_request_metadata
from src.control_plane.app.db.session import Base
from src.control_plane.app.models.entities import AuditEvent, Status, SupersetInstance
from src.control_plane.app.services.secrets import load_superset_admin_secret, store_superset_admin_secret


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)()


def test_repeated_auth_failures_emit_alert_with_metric(caplog):
    token = set_request_metadata(source_ip="198.51.100.20")
    try:
        with caplog.at_level(logging.WARNING, logger="control_plane.alerts"):
            for _ in range(AUTH_FAILURE_ALERT_THRESHOLD):
                count = record_auth_failure("invalid_api_key")
    finally:
        reset_request_metadata(token)

    assert count >= AUTH_FAILURE_ALERT_THRESHOLD
    metrics_text = metrics_registry.render()
    assert 'repeated_auth_failures' in metrics_text
    assert 'critical' in metrics_text


def test_secret_scope_mismatch_emits_alert(caplog):
    db = _session()
    try:
        instance = SupersetInstance(tenant_id=1, owner_user_id=1, deployment_type="docker", url="http://localhost:8089", status=Status.active)
        other_instance = SupersetInstance(tenant_id=1, owner_user_id=1, deployment_type="docker", url="http://localhost:8090", status=Status.active)
        db.add_all([instance, other_instance])
        db.commit()
        db.refresh(instance)
        db.refresh(other_instance)
        secret = store_superset_admin_secret(
            db,
            instance=other_instance,
            username="admin",
            password="secret",
            provider="db",
            actor_user_id=1,
        )

        with caplog.at_level(logging.WARNING, logger="control_plane.alerts"):
            with pytest.raises(ValueError, match="not scoped"):
                load_superset_admin_secret(db, secret_id=secret.id, instance=instance)
    finally:
        db.close()

    metrics_text = metrics_registry.render()
    assert 'secret_access_anomaly' in metrics_text


def test_secret_access_records_actor_tenant_target_and_purpose_without_plaintext():
    db = _session()
    try:
        instance = SupersetInstance(
            tenant_id=7,
            owner_user_id=1,
            deployment_type="docker",
            url="http://localhost:8089",
            status=Status.active,
        )
        db.add(instance)
        db.commit()
        db.refresh(instance)
        secret = store_superset_admin_secret(
            db,
            instance=instance,
            username="admin",
            password="secret-password",
            provider="db",
            actor_user_id=1,
        )

        loaded = load_superset_admin_secret(
            db,
            secret_id=secret.id,
            instance=instance,
            actor_user_id=42,
            purpose="create_database",
        )
        event = db.query(AuditEvent).filter_by(action="secret.accessed").one()
        payload = json.loads(event.payload_json)

        assert loaded.password == "secret-password"
        assert event.actor_user_id == 42
        assert event.tenant_id == 7
        assert event.target_id == str(secret.id)
        assert payload == {"instance_id": instance.id, "purpose": "create_database"}
        assert "secret-password" not in event.payload_json
        assert "ciphertext" not in event.payload_json
    finally:
        db.close()
