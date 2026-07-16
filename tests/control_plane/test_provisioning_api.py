import json
import socket
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock
import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.core.config import Settings
from src.control_plane.app.schemas.entities import InstanceProvisionRequest
from src.control_plane.app.core.request_context import get_request_id
from src.control_plane.app.api import routes
from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import AuditEvent, OutboxEvent, PlatformRole, ProvisioningIdempotencyKey, ProvisioningJob, Secret, SupersetInstance, Tenant, User, UserTenantRole, Status
from src.control_plane.app.security.auth import Actor
from src.control_plane.app.services.secrets import decrypt_secret_value, store_superset_admin_secret

API_KEY = "dev-control-plane-key"


def build_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSessionLocal()
    
    super_role = PlatformRole(name="Super Admin", description="", level_rank=100)
    actor = User(email="super@example.local", display_name="Super")
    tenant = Tenant(name="Tenant A", slug="tenant-a")
    db.add_all([super_role, actor, tenant])
    db.commit()
    db.add(UserTenantRole(user_id=actor.id, tenant_id=tenant.id, role_id=super_role.id))
    db.commit()

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    return client, db, actor.id, tenant.id


def auth_headers(actor_id: int):
    return {"X-Control-Plane-API-Key": API_KEY, "X-Actor-User-Id": str(actor_id)}


def test_provisioning_requires_idempotency_key_in_production(monkeypatch):
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(app_env="production"))

    with pytest.raises(HTTPException) as exc_info:
        routes._validate_idempotency_key(None)

    assert exc_info.value.status_code == 400


def test_postgresql_provisioning_allocator_uses_transaction_lock():
    db = mock.Mock()
    db.get_bind.return_value.dialect.name = "postgresql"

    routes._lock_provisioning_allocator(db)

    db.execute.assert_called_once()
    assert "pg_advisory_xact_lock" in str(db.execute.call_args.args[0])


def test_provision_instance_fails_closed_when_tenant_capacity_is_exhausted(monkeypatch):
    client, db, actor_id, tenant_id = build_client()
    db.add(
        SupersetInstance(
            tenant_id=tenant_id,
            url="http://localhost:8089",
            status=Status.active,
            allocated_port=8089,
            allocated_redis_db=1,
        )
    )
    db.commit()
    monkeypatch.setattr(
        routes,
        "get_settings",
        lambda: SimpleNamespace(app_env="development", max_tenant_instances=1),
    )

    response = client.post(
        "/api/v1/instances/provision",
        headers=auth_headers(actor_id),
        json={"tenant_id": tenant_id},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Tenant capacity is exhausted"
    assert db.query(SupersetInstance).count() == 1


def test_redis_namespace_allocator_fails_closed_when_all_namespaces_are_occupied():
    _client, db, _actor_id, tenant_id = build_client()
    db.add_all(
        [
            SupersetInstance(
                tenant_id=tenant_id,
                url=f"http://localhost:{9000 + redis_db}",
                status=Status.active,
                allocated_port=9000 + redis_db,
                allocated_redis_db=redis_db,
            )
            for redis_db in range(routes.TENANT_REDIS_DB_MIN, routes.TENANT_REDIS_DB_MAX + 1)
        ]
    )
    db.commit()

    with pytest.raises(HTTPException) as exc_info:
        routes._allocate_redis_db(db)

    assert exc_info.value.status_code == 503
    assert exc_info.value.detail == "Redis namespace capacity is exhausted"


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
@mock.patch("src.control_plane.app.api.routes.store_superset_admin_secret")
def test_provision_instance_success(mock_store_secret, mock_docker_provisioner_class, tmp_path):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    def provision_side_effect(**kwargs):
        assert get_request_id() == "req-provision-123"
        return {
            "compose_file": "mock_compose",
            "config_file": "mock_config",
            "metadata_db": "superset_tenant_a",
            "superset_secret_key": "secret",
            "admin_password": "provided-admin-pw",
            "url": "http://localhost:8089",
        }

    mock_provisioner.provision.side_effect = provision_side_effect
    mock_provisioner.get_containers_status.return_value = {"status": "active", "containers": {}}

    client, db, actor_id, tenant_id = build_client()
    
    # We patch SessionLocal inside routes to return our in-memory SQLite session
    # so the background task uses the exact same database.
    # We also mock time.sleep so the test runs instantly.
    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
         mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login"), \
         mock.patch("time.sleep", return_value=None):
         
        response = client.post(
            "/api/v1/instances/provision",
            headers={
                **auth_headers(actor_id),
                "X-Request-ID": "req-provision-123",
                "X-Forwarded-For": "203.0.113.10",
                "User-Agent": "control-plane-test",
            },
            json={"tenant_id": tenant_id, "deployment_type": "docker", "port": 8089, "redis_db": 1, "superset_admin_password": "provided-admin-pw"}
        )
        assert response.status_code == 201
        data = response.json()
        assert data["tenant_id"] == tenant_id
        assert data["url"] == "http://localhost:8089"
        assert data["status"] == "provisioning"

        # Check background task execution succeeded in updating status
        db.commit() # ensure session updates are saved/synced
        instance = db.query(SupersetInstance).filter(SupersetInstance.tenant_id == tenant_id).first()
        assert instance is not None
        assert instance.status == Status.active
        assert instance.deployment_type == "docker"
        assert instance.allocated_port == 8089
        assert instance.allocated_redis_db == 1
        job = db.query(ProvisioningJob).filter_by(instance_id=instance.id).one()
        assert job.status == "succeeded"
        assert job.current_step == "complete"
        assert job.attempt_count == 1
        outbox_event = db.query(OutboxEvent).filter_by(aggregate_id=str(job.id)).one()
        assert outbox_event.status == "processed"
        assert outbox_event.processed_at is not None
        outbox_payload = json.loads(outbox_event.payload_json)
        assert outbox_payload["admin_password_supplied"] is True
        assert outbox_payload["job_id"] == job.id
        assert "provided-admin-pw" not in outbox_event.payload_json
        assert db.query(Secret).filter(Secret.target_type == "provisioning_job").count() == 0


        job_response = client.get(
            f"/api/v1/instances/{instance.id}/provisioning-job",
            headers=auth_headers(actor_id),
        )
        assert job_response.status_code == 200
        assert job_response.json()["status"] == "succeeded"

        mock_provisioner.provision.assert_called_once_with(
            tenant_slug="tenant-a",
            port=8089,
            redis_db=1,
            instance_id=instance.id,
            admin_password="provided-admin-pw",
        )
        mock_store_secret.assert_called_once()
        _, kwargs = mock_store_secret.call_args
        assert kwargs["username"] == "admin"
        assert kwargs["password"] == "provided-admin-pw"

        event = db.query(AuditEvent).filter(AuditEvent.action == "instance.provisioning_started").one()
        audit_payload = json.loads(event.payload_json)
        assert audit_payload["correlation_id"] == "req-provision-123"
        assert audit_payload["source_ip"] == "testclient"
        assert audit_payload["user_agent"] == "control-plane-test"

        from src.control_plane.app.core.metrics import metrics_registry

        metrics_text = metrics_registry.render()
        assert "control_plane_provisioning_duration_seconds_count{status=\"active\"}" in metrics_text


@mock.patch("src.control_plane.app.api.routes.store_superset_admin_secret")
@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_provision_instance_is_idempotent_for_the_same_actor_and_key(mock_docker_provisioner_class, mock_store_secret):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a",
        "superset_secret_key": "secret",
        "admin_password": "provided-admin-pw",
        "url": "http://localhost:8089",
    }
    mock_provisioner.get_containers_status.return_value = {"status": "active", "containers": {}}

    client, db, actor_id, tenant_id = build_client()
    payload = {
        "tenant_id": tenant_id,
        "deployment_type": "docker",
        "port": 8089,
        "redis_db": 1,
        "superset_admin_password": "provided-admin-pw",
    }
    headers = {**auth_headers(actor_id), "Idempotency-Key": "provision-request-001"}

    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
         mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login"), \
         mock.patch("time.sleep", return_value=None):
        first = client.post("/api/v1/instances/provision", headers=headers, json=payload)
        second = client.post("/api/v1/instances/provision", headers=headers, json=payload)

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert db.query(SupersetInstance).count() == 1
    assert db.query(ProvisioningIdempotencyKey).count() == 1
    assert db.query(ProvisioningJob).count() == 1
    mock_provisioner.provision.assert_called_once()


@mock.patch("src.control_plane.app.api.routes.store_superset_admin_secret")
@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_provision_instance_rejects_reuse_of_key_with_different_payload(mock_docker_provisioner_class, mock_store_secret):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a",
        "superset_secret_key": "secret",
        "admin_password": "provided-admin-pw",
        "url": "http://localhost:8089",
    }
    mock_provisioner.get_containers_status.return_value = {"status": "active", "containers": {}}

    client, db, actor_id, tenant_id = build_client()
    headers = {**auth_headers(actor_id), "Idempotency-Key": "provision-request-002"}
    payload = {"tenant_id": tenant_id, "port": 8089, "redis_db": 1, "superset_admin_password": "provided-admin-pw"}

    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
         mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login"), \
         mock.patch("time.sleep", return_value=None):
        first = client.post("/api/v1/instances/provision", headers=headers, json=payload)
        conflict = client.post(
            "/api/v1/instances/provision",
            headers=headers,
            json={**payload, "port": 8090},
        )

    assert first.status_code == 201
    assert conflict.status_code == 409
    assert "different request" in conflict.json()["detail"]
    assert db.query(SupersetInstance).count() == 1


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_provision_instance_port_and_redis_auto_allocation(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a",
        "superset_secret_key": "secret",
        "admin_password": "mypassword",
        "url": "http://localhost:8089"
    }
    mock_provisioner.get_containers_status.return_value = {"status": "active", "containers": {}}

    client, db, actor_id, tenant_id = build_client()
    
    # Pre-populate an existing instance on port 8089
    existing_inst = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.active,
        allocated_port=8089,
        allocated_redis_db=1,
    )
    db.add(existing_inst)
    db.commit()
    
    # Create another tenant
    new_tenant = Tenant(name="Tenant B", slug="tenant-b")
    db.add(new_tenant)
    db.commit()
    new_tenant_id = new_tenant.id
    
    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
         mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login"), \
         mock.patch("time.sleep", return_value=None):
         
        response = client.post(
            "/api/v1/instances/provision",
            headers=auth_headers(actor_id),
            json={"tenant_id": new_tenant_id}
        )
        assert response.status_code == 201
        data = response.json()
        # Next unused port starting from 8089 should be 8090
        assert data["url"] == "http://localhost:8090"
        
        instance = db.query(SupersetInstance).filter(SupersetInstance.tenant_id == new_tenant_id).first()
        assert instance is not None
        assert instance.url == "http://localhost:8090"
        assert instance.allocated_port == 8090
        assert instance.allocated_redis_db == 2


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_provision_instance_allows_second_instance_for_same_tenant(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a_2",
        "superset_secret_key": "secret",
        "admin_password": "mypassword",
        "url": "http://localhost:8090"
    }
    mock_provisioner.get_containers_status.return_value = {"status": "active", "containers": {}}

    client, db, actor_id, tenant_id = build_client()
    existing_inst = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        metadata_db_ref="superset_tenant_a",
        status=Status.active
    )
    db.add(existing_inst)
    db.commit()

    with mock.patch('src.control_plane.app.api.routes.SessionLocal', return_value=db), \
         mock.patch('src.control_plane.app.api.routes.wait_for_superset_admin_login'), \
         mock.patch('time.sleep', return_value=None):
        response = client.post(
            "/api/v1/instances/provision",
            headers=auth_headers(actor_id),
            json={"tenant_id": tenant_id, "port": 8090, "redis_db": 2}
        )

    assert response.status_code == 201
    data = response.json()
    assert data["tenant_id"] == tenant_id
    assert data["url"] == "http://localhost:8090"
    assert data["metadata_db_ref"] == f"superset_tenant_a_{data['id']}"
    mock_provisioner.provision.assert_called_once_with(
        tenant_slug="tenant-a",
        port=8090,
        redis_db=2,
        instance_id=data['id'],
        instance_slug=f"tenant-a-{data['id']}",
    )


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_deprovision_instance(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner

    client, db, actor_id, tenant_id = build_client()

    # Pre-populate an instance to deprovision
    inst = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.active,
        allocated_port=8089,
        allocated_redis_db=1,
    )
    db.add(inst)
    db.commit()

    response = client.post(
        f"/api/v1/instances/{inst.id}/deprovision",
        headers=auth_headers(actor_id)
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "deleted"

    mock_provisioner.deprovision.assert_called_once_with("tenant-a")


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_get_containers_status(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.get_containers_status.return_value = {
        "status": "active",
        "containers": {
            "superset-tenant-a": {
                "name": "superset-tenant-a",
                "state": "running",
                "health": "healthy"
            }
        }
    }

    client, db, actor_id, tenant_id = build_client()

    inst = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.active
    )
    db.add(inst)
    db.commit()

    response = client.get(
        f"/api/v1/instances/{inst.id}/containers",
        headers=auth_headers(actor_id)
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "active"
    assert "superset-tenant-a" in data["containers"]
    assert data["containers"]["superset-tenant-a"]["health"] == "healthy"

@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
def test_issue_superset_credentials_generates_binds_and_stores_secret(mock_sync):
    mock_sync.return_value = {
        "superset_user_id": 42,
        "superset_role_id": 7,
        "superset_role_name": "TenantAUser",
        "created_user": True,
        "created_role": False,
    }
    client, db, actor_id, tenant_id = build_client()

    role = PlatformRole(name="User", description="", level_rank=10)
    junior = User(email="junior@example.local", display_name="Junior Person")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([role, junior, instance])
    db.commit()
    db.refresh(role)
    db.refresh(junior)
    db.refresh(instance)
    admin_secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="adminpw",
        provider="db",
        actor_user_id=actor_id,
    )

    response = client.post(
        "/api/v1/superset/issue-credentials",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "user_id": junior.id,
            "platform_role_id": role.id,
            "superset_username": "junior.login",
            "superset_password": "JuniorPass123!",
            "superset_admin_secret_id": admin_secret.id,
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["login_url"] == "http://localhost:8089/login/"
    assert data["superset_username"] == "junior.login"
    assert data["superset_password"] == "JuniorPass123!"
    assert data["credential_secret_id"]

    assignment = db.query(UserTenantRole).filter_by(user_id=junior.id, tenant_id=tenant_id, role_id=role.id).first()
    assert assignment is not None
    assert assignment.assigned_by == actor_id

    secret = db.get(Secret, data["credential_secret_id"])
    assert secret.name == "superset_user_credentials"
    assert secret.target_type == "superset_instance_user"
    plaintext = decrypt_secret_value(secret.ciphertext)
    assert "junior.login\ndb\nJuniorPass123!\nhttp://localhost:8089" == plaintext

    _, kwargs = mock_sync.call_args
    assert kwargs["admin_username"] == "admin"
    assert kwargs["admin_password"] == "adminpw"
    assert kwargs["superset_username"] == "junior.login"
    assert kwargs["superset_password"] == "JuniorPass123!"
    assert kwargs["fail_if_user_exists"] is False


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
def test_issue_superset_credentials_rejects_equal_role_for_non_super_admin(mock_sync):
    client, db, actor_id, tenant_id = build_client()
    admin_role = PlatformRole(name="Admin", description="", level_rank=80)
    actor = db.get(User, actor_id)
    junior = User(email="junior2@example.local", display_name="Junior Two")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([admin_role, junior, instance])
    db.commit()
    # Remove super-admin assignment and make actor a manager in this tenant.
    db.query(UserTenantRole).filter(UserTenantRole.user_id == actor.id).delete()
    db.add(UserTenantRole(user_id=actor.id, tenant_id=tenant_id, role_id=admin_role.id))
    db.commit()

    response = client.post(
        "/api/v1/superset/issue-credentials",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "user_id": junior.id,
            "platform_role_id": admin_role.id,
            "superset_admin_password": "adminpw",
        },
    )

    assert response.status_code == 403
    assert "equal or higher" in response.text
    mock_sync.assert_not_called()



@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
def test_launch_access_uses_active_tenant_instance_and_returns_login(mock_sync):
    mock_sync.return_value = {
        "superset_user_id": 55,
        "superset_role_id": 9,
        "superset_role_name": "TenantAUser",
        "created_user": True,
        "created_role": True,
    }
    client, db, actor_id, tenant_id = build_client()

    role = PlatformRole(name="User", description="", level_rank=10)
    junior = User(email="launch@example.local", display_name="Launch User")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([role, junior, instance])
    db.commit()
    admin_secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="adminpw",
        provider="db",
        actor_user_id=actor_id,
    )

    response = client.post(
        "/api/v1/superset/launch-access",
        headers=auth_headers(actor_id),
        json={
            "tenant_id": tenant_id,
            "user_id": junior.id,
            "platform_role_id": role.id,
            "superset_username": "launch.user",
            "superset_password": "LaunchPass123!",
            "superset_admin_secret_id": admin_secret.id,
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["instance_id"] == instance.id
    assert data["login_url"] == "http://localhost:8089/login/"
    assert data["superset_username"] == "launch.user"
    assert data["superset_password"] == "LaunchPass123!"
    mock_sync.assert_called_once()


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
def test_launch_access_starts_existing_docker_instance(mock_sync, mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_sync.return_value = {
        "superset_user_id": 56,
        "superset_role_id": 9,
        "superset_role_name": "TenantAUser",
        "created_user": True,
        "created_role": True,
    }
    client, db, actor_id, tenant_id = build_client()

    role = PlatformRole(name="User", description="", level_rank=10)
    junior = User(email="docker-launch@example.local", display_name="Docker Launch User")
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        deployment_type="docker",
        metadata_db_ref="superset_tenant_a",
        status=Status.active,
    )
    db.add_all([role, junior, instance])
    db.commit()
    admin_secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="adminpw",
        provider="db",
        actor_user_id=actor_id,
    )

    response = client.post(
        "/api/v1/superset/launch-access",
        headers=auth_headers(actor_id),
        json={
            "tenant_id": tenant_id,
            "user_id": junior.id,
            "platform_role_id": role.id,
            "superset_admin_secret_id": admin_secret.id,
        },
    )

    assert response.status_code == 201
    mock_provisioner.start.assert_called_once_with("tenant-a")
    mock_sync.assert_called_once()


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
@mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login")
@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_launch_access_can_force_new_instance_for_existing_tenant(mock_docker_provisioner_class, mock_wait_for_admin_login, mock_sync):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a_99",
        "superset_secret_key": "secret",
        "admin_password": "NewAdmin123!",
        "url": "http://localhost:8090",
    }
    mock_sync.return_value = {
        "superset_user_id": 66,
        "superset_role_id": 10,
        "superset_role_name": "TenantAManager",
        "created_user": True,
        "created_role": True,
    }
    client, db, actor_id, tenant_id = build_client()
    role = PlatformRole(name="Manager", description="", level_rank=50)
    junior = User(email="manager@example.local", display_name="Manager User")
    existing = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active, deployment_type="docker")
    db.add_all([role, junior, existing])
    db.commit()

    response = client.post(
        "/api/v1/superset/launch-access",
        headers=auth_headers(actor_id),
        json={
            "tenant_id": tenant_id,
            "user_id": junior.id,
            "platform_role_id": role.id,
            "superset_username": "manager.user",
            "superset_password": "ManagerPass123!",
            "superset_admin_password": "NewAdmin123!",
            "force_new_instance": True,
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["instance_id"] != existing.id
    assert data["login_url"] == "http://localhost:8090/login/"
    instances = db.query(SupersetInstance).filter(SupersetInstance.tenant_id == tenant_id).all()
    assert len(instances) == 2
    created = db.get(SupersetInstance, data["instance_id"])
    assert created.status == Status.active
    _, provision_kwargs = mock_provisioner.provision.call_args
    assert provision_kwargs["tenant_slug"] == "tenant-a"
    assert provision_kwargs["instance_slug"] == f"tenant-a-{created.id}"
    assert provision_kwargs["admin_password"] == "NewAdmin123!"


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_launch_access_rejects_existing_inactive_instance(mock_docker_provisioner_class):
    client, db, actor_id, tenant_id = build_client()
    role = PlatformRole(name="User", description="", level_rank=10)
    junior = User(email="noinstance@example.local", display_name="No Instance")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.suspended)
    db.add_all([role, junior, instance])
    db.commit()

    response = client.post(
        "/api/v1/superset/launch-access",
        headers=auth_headers(actor_id),
        json={
            "tenant_id": tenant_id,
            "user_id": junior.id,
            "platform_role_id": role.id,
            "superset_admin_password": "adminpw",
        },
    )

    assert response.status_code == 409
    assert "does not have an active" in response.text
    mock_docker_provisioner_class.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
@mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login")
@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_launch_access_provisions_missing_instance_before_issuing_login(mock_docker_provisioner_class, mock_wait_for_admin_login, mock_sync):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a",
        "superset_secret_key": "secret",
        "admin_password": "ProvidedAdmin123!",
        "url": "http://localhost:8089",
    }
    mock_sync.return_value = {
        "superset_user_id": 77,
        "superset_role_id": 11,
        "superset_role_name": "TenantAUser",
        "created_user": True,
        "created_role": True,
    }
    client, db, actor_id, tenant_id = build_client()
    role = PlatformRole(name="User", description="", level_rank=10)
    junior = User(email="fresh@example.local", display_name="Fresh User")
    db.add_all([role, junior])
    db.commit()

    response = client.post(
        "/api/v1/superset/launch-access",
        headers=auth_headers(actor_id),
        json={
            "tenant_id": tenant_id,
            "user_id": junior.id,
            "platform_role_id": role.id,
            "superset_username": "fresh.user",
            "superset_password": "FreshPass123!",
            "superset_admin_password": "ProvidedAdmin123!",
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["login_url"] == "http://localhost:8089/login/"
    instance = db.query(SupersetInstance).filter(SupersetInstance.tenant_id == tenant_id).one()
    assert instance.status == Status.active
    assert instance.deployment_type == "docker"
    mock_provisioner.provision.assert_called_once_with(tenant_slug="tenant-a", port=8089, redis_db=1, instance_id=instance.id, admin_password="ProvidedAdmin123!")
    _, kwargs = mock_sync.call_args
    assert kwargs["admin_password"] == "ProvidedAdmin123!"


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
def test_launch_access_recovers_generated_docker_admin_secret(mock_sync, tmp_path):
    mock_sync.return_value = {
        "superset_user_id": 88,
        "superset_role_id": 12,
        "superset_role_name": "TenantAUser",
        "created_user": True,
        "created_role": False,
    }
    client, db, actor_id, tenant_id = build_client()
    role = PlatformRole(name="User", description="", level_rank=10)
    junior = User(email="recover@example.local", display_name="Recover User")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active, deployment_type="docker")
    db.add_all([role, junior, instance])
    db.commit()

    tenant_dir = tmp_path / "tenants" / "tenant-a"
    tenant_dir.mkdir(parents=True)
    (tenant_dir / "docker-compose.yml").write_text("superset fab create-admin --username admin --password recovered-admin-pw || true")

    with mock.patch("src.control_plane.app.api.routes.DockerProvisioner") as provisioner_class:
        provisioner_class.return_value.template_dir = tmp_path
        response = client.post(
            "/api/v1/superset/launch-access",
            headers=auth_headers(actor_id),
            json={
                "tenant_id": tenant_id,
                "user_id": junior.id,
                "platform_role_id": role.id,
                "superset_username": "recover.user",
                "superset_password": "RecoverPass123!",
            },
        )

    assert response.status_code == 201
    _, kwargs = mock_sync.call_args
    assert kwargs["admin_password"] == "recovered-admin-pw"
    secret = db.query(Secret).filter_by(target_type="superset_instance", target_id=str(instance.id), name="superset_admin_credentials").one()
    assert secret.tenant_id == tenant_id


def test_final_role_deletion_removes_only_tenant_user_credentials():
    client, db, actor_id, tenant_id = build_client()
    user = User(email="revoke@example.local", display_name="Revoke User")
    first_role = PlatformRole(name="Revoke User", description="", level_rank=10)
    second_role = PlatformRole(name="Revoke Manager", description="", level_rank=50)
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([user, first_role, second_role, instance])
    db.commit()
    admin_secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="admin-password",
        provider="db",
        actor_user_id=actor_id,
    )
    first_assignment = UserTenantRole(
        user_id=user.id, tenant_id=tenant_id, role_id=first_role.id, assigned_by=actor_id
    )
    second_assignment = UserTenantRole(
        user_id=user.id, tenant_id=tenant_id, role_id=second_role.id, assigned_by=actor_id
    )
    credential = Secret(
        tenant_id=tenant_id,
        target_type="superset_instance_user",
        target_id=f"{instance.id}:{user.id}:revoke",
        name="superset_user_credentials",
        ciphertext="credential-ciphertext",
    )
    db.add_all([first_assignment, second_assignment, credential])
    db.commit()

    first_response = client.delete(
        f"/api/v1/role-assignments/{first_assignment.id}",
        headers=auth_headers(actor_id),
    )
    assert first_response.status_code == 200
    assert db.get(Secret, credential.id) is not None

    second_response = client.delete(
        f"/api/v1/role-assignments/{second_assignment.id}",
        headers=auth_headers(actor_id),
    )
    assert second_response.status_code == 200
    assert db.get(Secret, credential.id) is None
    events = db.query(OutboxEvent).filter_by(event_type=routes.SUPERSET_ACCESS_REVOCATION_EVENT_TYPE).all()
    assert len(events) == 1
    event_payload = json.loads(events[0].payload_json)
    assert event_payload["admin_secret_id"] == admin_secret.id
    assert "admin-password" not in events[0].payload_json


def _create_status_revocation_fixture():
    client, db, actor_id, tenant_id = build_client()
    user = User(email="status-revoke@example.local", display_name="Status Revoke User")
    role = PlatformRole(name="Status Revoke User", description="", level_rank=10)
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([user, role, instance])
    db.commit()
    admin_secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="admin-password",
        provider="db",
        actor_user_id=actor_id,
    )
    assignment = UserTenantRole(
        user_id=user.id,
        tenant_id=tenant_id,
        role_id=role.id,
        assigned_by=actor_id,
    )
    credential = Secret(
        tenant_id=tenant_id,
        target_type="superset_instance_user",
        target_id=f"{instance.id}:{user.id}:status",
        name="superset_user_credentials",
        ciphertext="credential-ciphertext",
    )
    db.add_all([assignment, credential])
    db.commit()
    return client, db, actor_id, tenant_id, user, instance, assignment, credential, admin_secret


def test_user_status_disable_queues_revocation_and_removes_credentials():
    client, db, actor_id, tenant_id, user, _instance, assignment, credential, admin_secret = _create_status_revocation_fixture()

    response = client.patch(
        f"/api/v1/users/{user.id}/status",
        headers=auth_headers(actor_id),
        json={"status": "disabled"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "disabled"
    assert db.get(UserTenantRole, assignment.id) is not None
    assert db.get(Secret, credential.id) is None
    event = db.query(OutboxEvent).filter_by(
        event_type=routes.SUPERSET_ACCESS_REVOCATION_EVENT_TYPE,
    ).one()
    assert json.loads(event.payload_json)["admin_secret_id"] == admin_secret.id
    assert "admin-password" not in event.payload_json


def test_tenant_status_suspend_queues_revocation_and_removes_credentials():
    client, db, actor_id, tenant_id, user, _instance, assignment, credential, admin_secret = _create_status_revocation_fixture()

    response = client.patch(
        f"/api/v1/tenants/{tenant_id}/status",
        headers=auth_headers(actor_id),
        json={"status": "suspended"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "suspended"
    assert db.get(UserTenantRole, assignment.id) is not None
    assert db.get(Secret, credential.id) is None
    events = db.query(OutboxEvent).filter_by(
        event_type=routes.SUPERSET_ACCESS_REVOCATION_EVENT_TYPE,
    ).all()
    target_events = [
        event
        for event in events
        if json.loads(event.payload_json)["user_id"] == user.id
    ]
    assert len(target_events) == 1
    assert json.loads(target_events[0].payload_json)["admin_secret_id"] == admin_secret.id


@mock.patch("src.control_plane.app.api.routes.revoke_superset_user_access")
def test_user_status_revocation_worker_revokes_even_when_role_remains(mock_revoke):
    client, db, actor_id, _tenant_id, user, _instance, _assignment, _credential, _admin_secret = _create_status_revocation_fixture()
    mock_revoke.return_value = {
        "superset_user_id": 44,
        "disabled": True,
        "revoked_role_ids": [2, 9],
    }

    response = client.patch(
        f"/api/v1/users/{user.id}/status",
        headers=auth_headers(actor_id),
        json={"status": "disabled"},
    )
    assert response.status_code == 200
    event = db.query(OutboxEvent).filter_by(
        event_type=routes.SUPERSET_ACCESS_REVOCATION_EVENT_TYPE,
    ).one()

    event_id = event.id
    with mock.patch.object(routes, "SessionLocal", return_value=db):
        assert routes.dispatch_pending_provisioning_outbox_events(db) == 1

    assert db.get(OutboxEvent, event_id).status == "processed"
    mock_revoke.assert_called_once()
    assert db.query(AuditEvent).filter_by(action="superset.user_revoked_automatically").one()


def test_delete_role_assignment_removes_assignment_and_audits():
    client, db, actor_id, tenant_id = build_client()
    user = User(email="analyst@example.local", display_name="Analyst")
    role = PlatformRole(name="User", description="", level_rank=10)
    db.add_all([user, role])
    db.commit()
    assignment = UserTenantRole(user_id=user.id, tenant_id=tenant_id, role_id=role.id, assigned_by=actor_id)
    db.add(assignment)
    db.commit()
    assignment_id = assignment.id

    response = client.delete(
        f"/api/v1/role-assignments/{assignment_id}",
        headers=auth_headers(actor_id),
    )

    assert response.status_code == 200
    assert response.json() == {"id": assignment_id, "deleted": True}
    assert db.get(UserTenantRole, assignment_id) is None



def _create_final_role_revocation_event(*, with_admin_secret: bool = True):
    client, db, actor_id, tenant_id = build_client()
    user = User(email="queued-revoke@example.local", display_name="Queued Revoke")
    role = PlatformRole(name="Queued Revoke User", description="", level_rank=10)
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([user, role, instance])
    db.commit()
    if with_admin_secret:
        store_superset_admin_secret(
            db,
            instance=instance,
            username="admin",
            password="admin-password",
            provider="db",
            actor_user_id=actor_id,
        )
    assignment = UserTenantRole(
        user_id=user.id, tenant_id=tenant_id, role_id=role.id, assigned_by=actor_id
    )
    db.add(assignment)
    db.commit()
    response = client.delete(
        f"/api/v1/role-assignments/{assignment.id}",
        headers=auth_headers(actor_id),
    )
    assert response.status_code == 200
    event = db.query(OutboxEvent).filter_by(
        event_type=routes.SUPERSET_ACCESS_REVOCATION_EVENT_TYPE,
    ).one()
    return db, event, instance, user, role, actor_id


@mock.patch("src.control_plane.app.api.routes.revoke_superset_user_access")
def test_superset_access_revocation_outbox_disables_user(mock_revoke):
    db, event, instance, user, _role, _actor_id = _create_final_role_revocation_event()
    event_id = event.id
    user_email = user.email
    mock_revoke.return_value = {
        "superset_user_id": 44,
        "disabled": True,
        "revoked_role_ids": [2, 9],
    }

    with mock.patch.object(routes, "SessionLocal", return_value=db):
        assert routes.dispatch_pending_provisioning_outbox_events(db) == 1

    assert db.get(OutboxEvent, event_id).status == "processed"
    call = mock_revoke.call_args.kwargs
    assert call["instance"] is not None
    assert call["user_email"] == user_email
    assert call["admin_username"] == "admin"
    assert call["admin_password"] == "admin-password"
    audit = db.query(AuditEvent).filter_by(action="superset.user_revoked_automatically").one()
    assert json.loads(audit.payload_json)["outbox_event_id"] == event_id


@mock.patch("src.control_plane.app.api.routes.revoke_superset_user_access")
def test_superset_access_revocation_skips_regranted_user(mock_revoke):
    db, event, _instance, user, role, actor_id = _create_final_role_revocation_event()
    event_id = event.id
    db.add(UserTenantRole(user_id=user.id, tenant_id=event.tenant_id, role_id=role.id, assigned_by=actor_id))
    db.commit()

    with mock.patch.object(routes, "SessionLocal", return_value=db):
        assert routes.dispatch_pending_provisioning_outbox_events(db) == 1

    mock_revoke.assert_not_called()
    assert db.get(OutboxEvent, event_id).status == "processed"


def test_superset_access_revocation_without_admin_secret_requires_manual_retry():
    db, event, _instance, _user, _role, _actor_id = _create_final_role_revocation_event(with_admin_secret=False)
    event_id = event.id

    with mock.patch.object(routes, "SessionLocal", return_value=db):
        assert routes.dispatch_pending_provisioning_outbox_events(db) == 1

    persisted = db.get(OutboxEvent, event_id)
    assert persisted.status == "manual_retry_required"
    assert "no saved instance-admin credential" in persisted.last_error


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_instance_lifecycle_starts_and_stops_docker_stack(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        deployment_type="docker",
        metadata_db_ref="superset_tenant_a",
        status=Status.suspended,
    )
    db.add(instance)
    db.commit()

    activate = client.post(
        f"/api/v1/instances/{instance.id}/lifecycle",
        headers=auth_headers(actor_id),
        json={"status": "active"},
    )

    assert activate.status_code == 200
    assert activate.json()["status"] == "active"
    mock_provisioner.start.assert_called_once_with("tenant-a")

    suspend = client.post(
        f"/api/v1/instances/{instance.id}/lifecycle",
        headers=auth_headers(actor_id),
        json={"status": "suspended"},
    )

    assert suspend.status_code == 200
    assert suspend.json()["status"] == "suspended"
    mock_provisioner.stop.assert_called_once_with("tenant-a")

    repeated = client.post(
        f"/api/v1/instances/{instance.id}/lifecycle",
        headers=auth_headers(actor_id),
        json={"status": "suspended"},
    )

    assert repeated.status_code == 200
    assert repeated.json()["row_version"] == suspend.json()["row_version"]
    mock_provisioner.stop.assert_called_once_with("tenant-a")


def test_instance_lifecycle_rejects_invalid_transition_without_side_effects():
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()

    response = client.post(
        f"/api/v1/instances/{instance.id}/lifecycle",
        headers=auth_headers(actor_id),
        json={"status": "provisioning"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "message": "Invalid instance lifecycle transition",
        "current_status": "active",
        "requested_status": "provisioning",
        "allowed": ["deleted", "disabled", "suspended"],
    }
    db.refresh(instance)
    assert instance.status == Status.active


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_instance_lifecycle_deleted_deprovisions_and_removes_secrets(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        deployment_type="docker",
        metadata_db_ref="superset_tenant_a",
        status=Status.active,
    )
    db.add(instance)
    db.commit()
    secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="secret-password",
        provider="db",
        actor_user_id=actor_id,
    )
    secret_id = secret.id

    response = client.post(
        f"/api/v1/instances/{instance.id}/lifecycle",
        headers=auth_headers(actor_id),
        json={"status": "deleted"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "deleted"
    db.refresh(instance)
    assert instance.status == Status.deleted
    assert db.get(Secret, secret_id) is None
    mock_provisioner.deprovision.assert_called_once_with("tenant-a")


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_delete_instance_marks_deleted_removes_secrets_and_deprovisions(mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        deployment_type="docker",
        metadata_db_ref="superset_tenant_a",
        status=Status.active,
        allocated_port=8089,
        allocated_redis_db=1,
    )
    db.add(instance)
    db.commit()
    secret = store_superset_admin_secret(
        db,
        instance=instance,
        username="admin",
        password="secret-password",
        provider="db",
        actor_user_id=actor_id,
    )
    secret_id = secret.id

    response = client.delete(
        f"/api/v1/instances/{instance.id}",
        headers=auth_headers(actor_id),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "deleted"
    db.refresh(instance)
    assert instance.status == Status.deleted
    assert instance.allocated_port is None
    assert instance.allocated_redis_db is None
    assert db.get(Secret, secret_id) is None
    mock_provisioner.deprovision.assert_called_once_with("tenant-a")


def test_delete_tenant_requires_deleted_instances_first():
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.active,
    )
    db.add(instance)
    db.commit()

    blocked = client.delete(
        f"/api/v1/tenants/{tenant_id}",
        headers=auth_headers(actor_id),
    )
    assert blocked.status_code == 409

    instance.status = Status.deleted
    db.commit()
    deleted = client.delete(
        f"/api/v1/tenants/{tenant_id}",
        headers=auth_headers(actor_id),
    )
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert db.get(Tenant, tenant_id).status == Status.deleted

def test_list_endpoints_hide_deleted_tenants_and_instances():
    client, db, actor_id, tenant_id = build_client()
    deleted_tenant = Tenant(name="Deleted", slug="deleted", status=Status.deleted)
    live_instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    deleted_instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8090", status=Status.deleted)
    db.add_all([deleted_tenant, live_instance, deleted_instance])
    db.commit()

    tenants = client.get("/api/v1/tenants", headers=auth_headers(actor_id))
    assert tenants.status_code == 200
    assert "deleted" not in {row["slug"] for row in tenants.json()}

    instances = client.get("/api/v1/instances", headers=auth_headers(actor_id))
    assert instances.status_code == 200
    urls = {row["url"] for row in instances.json()}
    assert "http://localhost:8089" in urls
    assert "http://localhost:8090" not in urls

def test_delete_tenant_releases_slug_for_reuse():
    client, db, actor_id, tenant_id = build_client()
    tenant = db.get(Tenant, tenant_id)
    original_slug = tenant.slug
    super_role = db.query(PlatformRole).filter_by(name="Super Admin").one()
    admin_scope = Tenant(name="Admin Scope", slug="admin-scope")
    db.add(admin_scope)
    db.commit()
    db.add(UserTenantRole(user_id=actor_id, tenant_id=admin_scope.id, role_id=super_role.id))
    db.commit()

    response = client.delete(
        f"/api/v1/tenants/{tenant_id}",
        headers=auth_headers(actor_id),
    )
    assert response.status_code == 200
    assert response.json()["slug"].startswith(f"deleted-{tenant_id}-{original_slug}")

    recreated = client.post(
        "/api/v1/tenants",
        headers=auth_headers(actor_id),
        json={"name": "Tenant A Recreated", "slug": original_slug},
    )
    assert recreated.status_code == 201
    assert recreated.json()["slug"] == original_slug

@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
@pytest.mark.parametrize(
    "sqlalchemy_uri",
    [
        "sqlite:////tmp/tenant.db",
        "postgresql+psycopg2:///missing_host",
        "postgresql+psycopg2://user:pass@localhost:5432/app",
        "postgresql+psycopg2://user:pass@127.0.0.1:5432/app",
        "postgresql+psycopg2://user:pass@[::1]:5432/app",
        "postgresql+psycopg2://user:pass@169.254.169.254:5432/app",
        "postgresql+psycopg2://user:pass@metadata.google.internal:5432/app",
    ],
)
def test_create_superset_database_rejects_unsafe_sqlalchemy_uri(mock_login, sqlalchemy_uri):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()

    response = client.post(
        "/api/v1/superset/databases",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_name": "Unsafe Source",
            "sqlalchemy_uri": sqlalchemy_uri,
            "expose_in_sqllab": True,
        },
    )

    assert response.status_code == 422
    mock_login.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.get_settings")
@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
def test_create_superset_database_rejects_configured_internal_control_plane_host(mock_login, mock_get_settings):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()
    mock_get_settings.return_value = Settings(
        database_url="postgresql+psycopg://control:secret@control-plane-db:5432/control",
    )

    response = client.post(
        "/api/v1/superset/databases",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_name": "Control Plane DB",
            "sqlalchemy_uri": "postgresql+psycopg2://user:pass@control-plane-db:5432/control",
            "expose_in_sqllab": True,
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Data source host targets an internal control-plane service"
    mock_login.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.get_settings")
@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
def test_create_superset_database_allows_internal_host_when_explicitly_allowlisted(mock_login, mock_get_settings):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()
    db.refresh(instance)
    mock_get_settings.return_value = Settings(
        database_url="postgresql+psycopg://control:secret@control-plane-db:5432/control",
        allowed_data_source_hosts="control-plane-db",
    )
    superset_client = mock.Mock()
    superset_client.create_database.return_value = {"id": 8, "database_name": "Allowed Internal"}
    mock_login.return_value = (superset_client, "access-token", "csrf-token")

    response = client.post(
        "/api/v1/superset/databases",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_name": "Allowed Internal",
            "sqlalchemy_uri": "postgresql+psycopg2://user:pass@control-plane-db:5432/reporting",
            "expose_in_sqllab": True,
        },
    )

    assert response.status_code == 201
    superset_client.create_database.assert_called_once()


def test_production_data_source_rejects_metadata_dns_resolution(monkeypatch):
    settings = SimpleNamespace(
        app_env="production",
        allowed_data_source_hosts="warehouse.example.com",
        blocked_data_source_hosts="",
        database_url="postgresql+psycopg://control:secret@control-plane-db:5432/control",
    )
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(
        routes.socket,
        "getaddrinfo",
        mock.Mock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", 0))]),
    )

    with pytest.raises(HTTPException, match="metadata service"):
        routes._validate_data_source_uri("postgresql+psycopg://user:pass@warehouse.example.com:5432/app")


def test_production_data_source_fails_closed_when_dns_resolution_fails(monkeypatch):
    settings = SimpleNamespace(
        app_env="production",
        allowed_data_source_hosts="warehouse.example.com",
        blocked_data_source_hosts="",
        database_url="postgresql+psycopg://control:secret@control-plane-db:5432/control",
    )
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(routes.socket, "getaddrinfo", mock.Mock(side_effect=socket.gaierror("resolver unavailable")))

    with pytest.raises(HTTPException, match="could not be resolved"):
        routes._validate_data_source_uri("postgresql+psycopg://user:pass@warehouse.example.com:5432/app")


def test_production_data_source_allows_explicitly_allowlisted_private_resolution(monkeypatch):
    settings = SimpleNamespace(
        app_env="production",
        allowed_data_source_hosts="warehouse.internal.example",
        blocked_data_source_hosts="",
        database_url="postgresql+psycopg://control:secret@control-plane-db:5432/control",
    )
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(
        routes.socket,
        "getaddrinfo",
        mock.Mock(return_value=[(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.20.30.40", 0))]),
    )

    routes._validate_data_source_uri("postgresql+psycopg://user:pass@warehouse.internal.example:5432/app")


@mock.patch("src.control_plane.app.api.routes.get_settings")
@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
def test_create_superset_database_enforces_configured_host_allowlist(mock_login, mock_get_settings):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()
    mock_get_settings.return_value = Settings(allowed_data_source_hosts="warehouse.internal.example")

    response = client.post(
        "/api/v1/superset/databases",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_name": "Unlisted Source",
            "sqlalchemy_uri": "postgresql+psycopg2://user:pass@reports.internal.example:5432/app",
            "expose_in_sqllab": True,
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Data source host is not in the allowlist"
    mock_login.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
@pytest.mark.parametrize(
    ("path", "payload"),
    [
        (
            "/api/v1/superset/databases",
            {
                "database_name": "Tenant A Source",
                "sqlalchemy_uri": "postgresql+psycopg2://user:pass@warehouse.example.com:5432/app",
                "expose_in_sqllab": True,
            },
        ),
        ("/api/v1/superset/datasets", {"database_id": 7, "table_name": "orders"}),
        ("/api/v1/superset/charts", {"slice_name": "Orders", "datasource_id": 11}),
    ],
)
def test_create_superset_assets_rejects_cross_tenant_actor(mock_login, path, payload):
    client, db, _actor_id, tenant_id = build_client()
    admin_role = PlatformRole(name="Admin", description="", level_rank=80)
    sibling_actor = User(email="sibling-admin@example.local", display_name="Sibling Admin")
    sibling_tenant = Tenant(name="Sibling", slug="sibling")
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add_all([admin_role, sibling_actor, sibling_tenant, instance])
    db.commit()
    db.add(UserTenantRole(user_id=sibling_actor.id, tenant_id=sibling_tenant.id, role_id=admin_role.id))
    db.commit()

    response = client.post(
        path,
        headers=auth_headers(sibling_actor.id),
        json={"instance_id": instance.id, "superset_admin_password": "adminpw", **payload},
    )

    assert response.status_code == 404
    mock_login.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
def test_create_superset_assets_record_structured_audit_payloads(mock_login):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()
    db.refresh(instance)

    superset_client = mock.Mock()
    superset_client.create_database.return_value = {"id": 7, "database_name": "Warehouse"}
    superset_client.create_dataset.return_value = {"id": 11, "table_name": "orders"}
    superset_client.create_chart.return_value = {"id": 13, "slice_name": "Orders"}
    mock_login.return_value = (superset_client, "access-token", "csrf-token")

    database_response = client.post(
        "/api/v1/superset/databases",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_name": "Warehouse",
            "sqlalchemy_uri": "postgresql+psycopg2://user:pass@warehouse.example.com:5432/app",
            "expose_in_sqllab": False,
        },
    )
    dataset_response = client.post(
        "/api/v1/superset/datasets",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_id": 7,
            "table_name": "orders",
            "schema_name": "mart",
            "sql": "select * from mart.orders",
        },
    )
    chart_response = client.post(
        "/api/v1/superset/charts",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "slice_name": "Orders",
            "datasource_id": 11,
            "datasource_type": "table",
            "viz_type": "table",
            "dashboards": [3],
        },
    )

    assert database_response.status_code == 201
    assert dataset_response.status_code == 201
    assert chart_response.status_code == 201

    events = {event.action: event for event in db.query(AuditEvent).all()}
    database_payload = json.loads(events["superset.database_created"].payload_json)
    dataset_payload = json.loads(events["superset.dataset_created"].payload_json)
    chart_payload = json.loads(events["superset.chart_created"].payload_json)

    assert database_payload["instance_id"] == instance.id
    assert database_payload["superset_database_id"] == 7
    assert database_payload["database_name"] == "Warehouse"
    assert database_payload["redacted_sqlalchemy_uri"] == "postgresql+psycopg2://***:***@warehouse.example.com:5432/app"
    assert database_payload["credential_storage"] == "superset_encrypted_metadata"
    assert database_payload["expose_in_sqllab"] is False
    assert "pass" not in events["superset.database_created"].payload_json
    assert database_payload["result"] == {"id": 7, "database_name": "Warehouse"}

    assert dataset_payload["instance_id"] == instance.id
    assert dataset_payload["superset_dataset_id"] == 11
    assert dataset_payload["database_id"] == 7
    assert dataset_payload["table_name"] == "orders"
    assert dataset_payload["schema_name"] == "mart"
    assert dataset_payload["uses_virtual_sql"] is True

    assert chart_payload["instance_id"] == instance.id
    assert chart_payload["superset_chart_id"] == 13
    assert chart_payload["slice_name"] == "Orders"
    assert chart_payload["datasource_id"] == 11
    assert chart_payload["dashboard_ids"] == [3]


@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
def test_create_superset_database_passes_sqlalchemy_uri_to_superset(mock_login):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8093",
        deployment_type="docker",
        status=Status.active,
    )
    db.add(instance)
    db.commit()
    db.refresh(instance)

    superset_client = mock.Mock()
    superset_client.create_database.return_value = {"id": 7, "database_name": "Mock Pagila Local"}
    mock_login.return_value = (superset_client, "access-token", "csrf-token")
    sqlalchemy_uri = "postgresql+psycopg2://superset:superset@superset-db-1:5432/mock_pagila"

    response = client.post(
        "/api/v1/superset/databases",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "superset_admin_password": "adminpw",
            "database_name": "Mock Pagila Local",
            "sqlalchemy_uri": sqlalchemy_uri,
            "expose_in_sqllab": True,
        },
    )

    assert response.status_code == 201
    assert response.json() == {
        "instance_id": instance.id,
        "result": {"id": 7, "database_name": "Mock Pagila Local"},
    }
    superset_client.create_database.assert_called_once_with(
        "access-token",
        "csrf-token",
        database_name="Mock Pagila Local",
        sqlalchemy_uri=sqlalchemy_uri,
        expose_in_sqllab=True,
    )



@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_delete_instance_removes_all_instance_scoped_secrets(mock_docker_provisioner_class):
    mock_docker_provisioner_class.return_value = mock.Mock()
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        deployment_type="docker",
        status=Status.active,
    )
    other_instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8090",
        deployment_type="docker",
        status=Status.active,
    )
    db.add_all([instance, other_instance])
    db.commit()
    secrets = [
        Secret(tenant_id=tenant_id, target_type="superset_instance", target_id=str(instance.id), name="admin", ciphertext="admin"),
        Secret(tenant_id=tenant_id, target_type="superset_instance_user", target_id=f"{instance.id}:10", name="user-10", ciphertext="user-10"),
        Secret(tenant_id=tenant_id, target_type="superset_instance_user", target_id=f"{instance.id}:20", name="user-20", ciphertext="user-20"),
        Secret(tenant_id=tenant_id, target_type="superset_instance_user", target_id=f"{other_instance.id}:10", name="other-user", ciphertext="other-user"),
    ]
    db.add_all(secrets)
    db.commit()
    removed_ids = [secret.id for secret in secrets[:3]]
    retained_id = secrets[3].id

    response = client.delete(f"/api/v1/instances/{instance.id}", headers=auth_headers(actor_id))

    assert response.status_code == 200
    assert all(db.get(Secret, secret_id) is None for secret_id in removed_ids)
    assert db.get(Secret, retained_id) is not None


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
@pytest.mark.parametrize("endpoint", ["sync-user", "issue-credentials"])
@pytest.mark.parametrize("inactive_resource", ["instance", "tenant", "user"])
def test_superset_user_operations_require_active_resources(mock_sync, endpoint, inactive_resource):
    client, db, actor_id, tenant_id = build_client()
    tenant = db.get(Tenant, tenant_id)
    role = PlatformRole(name=f"User {endpoint} {inactive_resource}", description="", level_rank=10)
    user = User(email=f"{endpoint}-{inactive_resource}@example.local", display_name="Target User")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([role, user, instance])
    db.commit()
    if inactive_resource == "instance":
        instance.status = Status.suspended
    elif inactive_resource == "tenant":
        tenant.status = Status.disabled
    else:
        user.status = Status.disabled
    db.commit()
    payload = {
        "instance_id": instance.id,
        "user_id": user.id,
        "platform_role_id": role.id,
        "superset_admin_password": "adminpw",
    }
    if endpoint == "sync-user":
        payload["superset_password"] = "TargetPass123!"

    response = client.post(
        f"/api/v1/superset/{endpoint}",
        headers=auth_headers(actor_id),
        json=payload,
    )

    assert response.status_code == 409
    assert "not active" in response.json()["detail"]
    mock_sync.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
def test_sync_user_requires_control_plane_role_assignment(mock_sync):
    client, db, actor_id, tenant_id = build_client()
    role = PlatformRole(name="Assigned User", description="", level_rank=10)
    user = User(email="unassigned-sync@example.local", display_name="Unassigned Sync")
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add_all([role, user, instance])
    db.commit()

    response = client.post(
        "/api/v1/superset/sync-user",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "user_id": user.id,
            "platform_role_id": role.id,
            "superset_admin_password": "adminpw",
            "superset_password": "TargetPass123!",
        },
    )

    assert response.status_code == 403
    assert "role assignment" in response.json()["detail"]
    mock_sync.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.login_to_superset_admin")
@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/v1/superset/assets", {}),
        (
            "/api/v1/superset/databases",
            {"database_name": "Warehouse", "sqlalchemy_uri": "postgresql://user:pass@warehouse.example.com/app"},
        ),
        ("/api/v1/superset/datasets", {"database_id": 1, "table_name": "orders"}),
        ("/api/v1/superset/charts", {"slice_name": "Orders", "datasource_id": 1}),
    ],
)
@pytest.mark.parametrize("inactive_resource", ["instance", "tenant"])
def test_superset_asset_operations_require_active_context(mock_login, path, payload, inactive_resource):
    client, db, actor_id, tenant_id = build_client()
    tenant = db.get(Tenant, tenant_id)
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
    db.add(instance)
    db.commit()
    if inactive_resource == "instance":
        instance.status = Status.suspended
    else:
        tenant.status = Status.disabled
    db.commit()

    response = client.post(
        path,
        headers=auth_headers(actor_id),
        json={"instance_id": instance.id, "superset_admin_password": "adminpw", **payload},
    )

    assert response.status_code == 409
    assert "not active" in response.json()["detail"]
    mock_login.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
@pytest.mark.parametrize("inactive_resource", ["tenant", "user"])
def test_launch_access_requires_active_tenant_and_user(mock_docker_provisioner_class, mock_sync, inactive_resource):
    client, db, actor_id, tenant_id = build_client()
    tenant = db.get(Tenant, tenant_id)
    role = PlatformRole(name=f"Launch {inactive_resource}", description="", level_rank=10)
    user = User(email=f"launch-{inactive_resource}@example.local", display_name="Launch User")
    db.add_all([role, user])
    db.commit()
    if inactive_resource == "tenant":
        tenant.status = Status.disabled
    else:
        user.status = Status.disabled
    db.commit()

    response = client.post(
        "/api/v1/superset/launch-access",
        headers=auth_headers(actor_id),
        json={
            "tenant_id": tenant_id,
            "user_id": user.id,
            "platform_role_id": role.id,
            "superset_admin_password": "adminpw",
        },
    )

    assert response.status_code == 409
    assert "not active" in response.json()["detail"]
    mock_docker_provisioner_class.assert_not_called()
    mock_sync.assert_not_called()
@mock.patch("src.control_plane.app.api.routes.SupersetClient")
def test_admin_secret_storage_requires_active_instance_context(mock_client_class):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.suspended,
    )
    db.add(instance)
    db.commit()

    response = client.post(
        "/api/v1/secrets/superset-admin",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "username": "admin",
            "password": "AdminPass123!",
        },
    )

    assert response.status_code == 409
    assert "not active" in response.json()["detail"]
    mock_client_class.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.copy_superset_role_permissions_local")
def test_local_role_permission_sync_requires_active_instance_context(mock_copy_permissions):
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.disabled,
    )
    db.add(instance)
    db.commit()

    response = client.post(
        "/api/v1/superset/sync-role-permissions-local",
        headers=auth_headers(actor_id),
        json={
            "instance_id": instance.id,
            "source_role_name": "Gamma",
            "target_role_name": "TenantAUser",
        },
    )

    assert response.status_code == 409
    assert "not active" in response.json()["detail"]
    mock_copy_permissions.assert_not_called()


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
@mock.patch("src.control_plane.app.api.routes.time.sleep", return_value=None)
def test_provisioning_job_records_redacted_failure(_mock_sleep, mock_docker_provisioner_class):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.side_effect = RuntimeError("password=super-secret")

    client, db, actor_id, tenant_id = build_client()
    payload = {
        "tenant_id": tenant_id,
        "deployment_type": "docker",
        "port": 8089,
        "redis_db": 1,
        "superset_admin_password": "provided-admin-pw",
    }

    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db):
        response = client.post(
            "/api/v1/instances/provision",
            headers=auth_headers(actor_id),
            json=payload,
        )

    assert response.status_code == 201
    instance = db.query(SupersetInstance).filter_by(tenant_id=tenant_id).one()
    job = db.query(ProvisioningJob).filter_by(instance_id=instance.id).one()
    assert instance.status == Status.suspended
    assert job.status == "failed"
    assert job.current_step == "error"
    assert job.attempt_count == 3
    assert job.lease_expires_at is None
    assert job.last_error == "password=[REDACTED]"
    mock_provisioner.deprovision.assert_called_once_with("tenant-a")


def test_cancel_queued_provisioning_job_records_cancellation():
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.provisioning)
    db.add(instance)
    db.flush()
    db.add(ProvisioningJob(instance_id=instance.id, tenant_id=tenant_id, actor_user_id=actor_id))
    db.commit()

    response = client.post(
        f"/api/v1/instances/{instance.id}/provisioning-job/cancel",
        headers=auth_headers(actor_id),
    )

    assert response.status_code == 200
    db.refresh(instance)
    job = db.query(ProvisioningJob).filter_by(instance_id=instance.id).one()
    assert response.json()["status"] == "cancelled"
    assert instance.status == Status.suspended
    assert job.status == "cancelled"
    assert job.current_step == "cancelled"
    assert job.completed_at is not None
    assert job.lease_expires_at is None
    assert db.query(AuditEvent).filter_by(action="instance.provisioning_cancel_requested").count() == 1


def test_reconcile_expired_provisioning_job_marks_instance_failed():
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.provisioning)
    db.add(instance)
    db.flush()
    job = ProvisioningJob(
        instance_id=instance.id,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        status="running",
        current_step="health_check",
        attempt_count=1,
        lease_expires_at=routes.utc_now() - timedelta(minutes=1),
    )
    db.add(job)
    db.commit()

    reconciled = routes.reconcile_provisioning_jobs(db, now=routes.utc_now())

    assert reconciled == 1
    db.refresh(instance)
    db.refresh(job)
    assert instance.status == Status.suspended
    assert job.status == "failed"
    assert job.current_step == "lease_expired"
    assert job.last_error == "Provisioning worker lease expired"
    assert job.completed_at is not None
    assert job.lease_expires_at is None


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_provisioning_worker_honors_cancellation_before_docker(mock_docker_provisioner_class):
    mock_provisioner = mock_docker_provisioner_class.return_value
    client, db, actor_id, tenant_id = build_client()
    instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.provisioning)
    db.add(instance)
    db.flush()
    job = ProvisioningJob(
        instance_id=instance.id,
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        status="cancel_requested",
        current_step="cancellation_requested",
    )
    db.add(job)
    db.commit()
    instance_id = instance.id
    job_id = job.id

    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db):
        routes._async_provision_task(
            instance_id=instance_id,
            tenant_slug="tenant-a",
            instance_slug="tenant-a-1",
            port=8089,
            redis_db=1,
            actor_user_id=actor_id,
            job_id=job_id,
        )

    mock_provisioner.provision.assert_not_called()
    verify_db = sessionmaker(bind=db.get_bind())()
    try:
        verified_instance = verify_db.get(SupersetInstance, instance_id)
        verified_job = verify_db.get(ProvisioningJob, job_id)
        assert verified_instance.status == Status.suspended
        assert verified_job.status == "cancelled"
        assert verified_job.current_step == "cancelled"
    finally:
        verify_db.close()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
def test_provisioning_rolls_back_when_audit_insert_fails(mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    payload = {
        "tenant_id": tenant_id,
        "deployment_type": "docker",
        "port": 8089,
        "redis_db": 1,
        "superset_admin_password": "provided-admin-pw",
    }

    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.post("/api/v1/instances/provision", headers=auth_headers(actor_id), json=payload)

    db.rollback()
    assert db.query(SupersetInstance).count() == 0
    assert db.query(ProvisioningIdempotencyKey).count() == 0
    assert db.query(ProvisioningJob).count() == 0
    assert db.query(AuditEvent).count() == 0
    assert db.query(OutboxEvent).count() == 0
    mock_record_audit.assert_called_once()

@mock.patch("src.control_plane.app.api.routes.revoke_superset_user_access")
def test_revoke_superset_user_endpoint_allows_inactive_user(mock_revoke):
    client, db, actor_id, tenant_id = build_client()
    try:
        instance = SupersetInstance(tenant_id=tenant_id, url="http://localhost:8089", status=Status.active)
        user = User(email="disabled@example.local", display_name="Disabled User", status=Status.disabled)
        db.add_all([instance, user])
        db.commit()
        mock_revoke.return_value = {"superset_user_id": 44, "disabled": True, "revoked_role_ids": [2, 9]}

        response = client.post(
            "/api/v1/superset/revoke-user",
            headers=auth_headers(actor_id),
            json={
                "instance_id": instance.id,
                "user_id": user.id,
                "superset_admin_password": "admin-password",
            },
        )

        assert response.status_code == 200
        assert response.json() == {
            "instance_id": instance.id,
            "user_id": user.id,
            "superset_user_id": 44,
            "disabled": True,
            "revoked_role_ids": [2, 9],
        }
        mock_revoke.assert_called_once()
        event = db.query(AuditEvent).filter(AuditEvent.action == "superset.user_revoked").one()
        assert json.loads(event.payload_json)["revoked_role_ids"] == [2, 9]
    finally:
        db.close()
        app.dependency_overrides.clear()

def test_provisioning_retries_transient_docker_failure():
    client, db, actor_id, tenant_id = build_client()
    try:
        with mock.patch("src.control_plane.app.api.routes.DockerProvisioner") as docker_class, \
             mock.patch("src.control_plane.app.api.routes.wait_for_superset_admin_login"), \
             mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
             mock.patch("src.control_plane.app.api.routes.time.sleep"):
            provisioner = docker_class.return_value
            provisioner.provision.side_effect = [
                RuntimeError("temporary Docker daemon failure"),
                {"admin_password": "generated-admin-pw"},
            ]
            provisioner.get_containers_status.return_value = {"status": "active", "containers": {}}
            response = client.post(
                "/api/v1/instances/provision",
                headers=auth_headers(actor_id),
                json={
                    "tenant_id": tenant_id,
                    "deployment_type": "docker",
                    "port": 8089,
                    "redis_db": 1,
                    "superset_admin_password": "provided-admin-pw",
                },
            )

        assert response.status_code == 201
        instance = db.query(SupersetInstance).filter_by(tenant_id=tenant_id).one()
        job = db.query(ProvisioningJob).filter_by(instance_id=instance.id).one()
        assert instance.status == Status.active
        assert job.status == "succeeded"
        assert job.attempt_count == 2
        assert job.last_error is None
        assert provisioner.provision.call_count == 2
    finally:
        db.close()
        app.dependency_overrides.clear()

def test_provisioning_health_failure_compensates_docker_resources():
    client, db, actor_id, tenant_id = build_client()
    try:
        with mock.patch("src.control_plane.app.api.routes.DockerProvisioner") as docker_class, \
             mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
             mock.patch("src.control_plane.app.api.routes.time.sleep"):
            provisioner = docker_class.return_value
            provisioner.provision.return_value = {"admin_password": "generated-admin-pw"}
            provisioner.get_containers_status.return_value = {"status": "error", "error": "container exited"}
            response = client.post(
                "/api/v1/instances/provision",
                headers=auth_headers(actor_id),
                json={
                    "tenant_id": tenant_id,
                    "deployment_type": "docker",
                    "port": 8089,
                    "redis_db": 1,
                    "superset_admin_password": "provided-admin-pw",
                },
            )

        assert response.status_code == 201
        instance = db.query(SupersetInstance).filter_by(tenant_id=tenant_id).one()
        job = db.query(ProvisioningJob).filter_by(instance_id=instance.id).one()
        assert instance.status == Status.suspended
        assert job.status == "suspended"
        assert job.current_step == "health_check_failed"
        assert job.last_error == "Superset containers did not become healthy before timeout"
        provisioner.deprovision.assert_called_once_with("tenant-a")
    finally:
        db.close()
        app.dependency_overrides.clear()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
def test_simple_mutations_roll_back_when_audit_insert_fails(mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    try:
        role = PlatformRole(name="Rollback User", description="", level_rank=10)
        target_user = User(email="role-target@example.local", display_name="Role Target")
        db.add_all([role, target_user])
        db.flush()
        seed_assignment = UserTenantRole(
            user_id=actor_id,
            tenant_id=tenant_id,
            role_id=role.id,
            assigned_by=actor_id,
        )
        db.add(seed_assignment)
        db.commit()

        requests = [
            (
                "post",
                "/api/v1/users",
                {"email": "rollback@example.local", "display_name": "Rollback User"},
            ),
            (
                "post",
                "/api/v1/tenants",
                {"name": "Rollback Tenant", "slug": "rollback-tenant"},
            ),
            (
                "post",
                "/api/v1/instances",
                {"tenant_id": tenant_id, "url": "http://rollback.example"},
            ),
            (
                "post",
                "/api/v1/role-assignments",
                {"user_id": target_user.id, "tenant_id": tenant_id, "role_id": role.id},
            ),
        ]
        for method, path, payload in requests:
            with pytest.raises(RuntimeError, match="audit unavailable"):
                getattr(client, method)(path, headers=auth_headers(actor_id), json=payload)
            db.rollback()

        with pytest.raises(RuntimeError, match="audit unavailable"):
            client.delete(
                f"/api/v1/role-assignments/{seed_assignment.id}",
                headers=auth_headers(actor_id),
            )
        db.rollback()

        assert db.query(User).filter_by(email="rollback@example.local").count() == 0
        assert db.query(Tenant).filter_by(slug="rollback-tenant").count() == 0
        assert db.query(SupersetInstance).filter_by(url="http://rollback.example").count() == 0
        assert db.query(UserTenantRole).filter_by(user_id=actor_id, role_id=role.id).count() == 1
        assert db.get(UserTenantRole, seed_assignment.id) is not None
        assert mock_record_audit.call_count == 5
        assert all(call.kwargs["commit"] is False for call in mock_record_audit.call_args_list)
    finally:
        app.dependency_overrides.clear()
        db.close()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
def test_tenant_delete_rolls_back_when_audit_insert_fails(mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    try:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            client.delete(f"/api/v1/tenants/{tenant_id}", headers=auth_headers(actor_id))
        db.rollback()
        tenant = db.get(Tenant, tenant_id)
        assert tenant.status == Status.active
        assert tenant.slug == "tenant-a"
        assert db.query(UserTenantRole).filter_by(tenant_id=tenant_id).count() == 1
        assert mock_record_audit.call_args.kwargs["commit"] is False
    finally:
        app.dependency_overrides.clear()
        db.close()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
@mock.patch("src.control_plane.app.api.routes.SupersetClient")
def test_instance_activation_rolls_back_when_audit_insert_fails(mock_superset_client_class, mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    try:
        instance = SupersetInstance(tenant_id=tenant_id, url="http://activation.example", status=Status.suspended)
        db.add(instance)
        db.commit()
        mock_superset_client_class.return_value.health.return_value = {"status": "ok"}

        with pytest.raises(RuntimeError, match="audit unavailable"):
            client.post(
                f"/api/v1/instances/{instance.id}/activate-if-healthy",
                headers=auth_headers(actor_id),
            )
        db.rollback()
        db.refresh(instance)
        assert instance.status == Status.suspended
        assert mock_record_audit.call_args.kwargs["commit"] is False
    finally:
        app.dependency_overrides.clear()
        db.close()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
def test_provisioning_cancellation_rolls_back_when_audit_insert_fails(mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    try:
        instance = SupersetInstance(tenant_id=tenant_id, url="http://cancel.example", status=Status.provisioning)
        db.add(instance)
        db.flush()
        job = ProvisioningJob(instance_id=instance.id, tenant_id=tenant_id, actor_user_id=actor_id)
        db.add(job)
        db.commit()

        with pytest.raises(RuntimeError, match="audit unavailable"):
            client.post(
                f"/api/v1/instances/{instance.id}/provisioning-job/cancel",
                headers=auth_headers(actor_id),
            )
        db.rollback()
        db.refresh(instance)
        db.refresh(job)
        assert instance.status == Status.provisioning
        assert job.status == "queued"
        assert mock_record_audit.call_args.kwargs["commit"] is False
    finally:
        app.dependency_overrides.clear()
        db.close()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
def test_provisioning_reconciliation_rolls_back_when_audit_insert_fails(mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    try:
        instance = SupersetInstance(tenant_id=tenant_id, url="http://reconcile.example", status=Status.provisioning)
        db.add(instance)
        db.flush()
        job = ProvisioningJob(
            instance_id=instance.id,
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            status="running",
            current_step="health_check",
            attempt_count=1,
            lease_expires_at=routes.utc_now() - timedelta(minutes=1),
        )
        db.add(job)
        db.commit()

        with pytest.raises(RuntimeError, match="audit unavailable"):
            client.post("/api/v1/provisioning/jobs/reconcile", headers=auth_headers(actor_id))
        db.rollback()
        db.refresh(instance)
        db.refresh(job)
        assert instance.status == Status.provisioning
        assert job.status == "running"
        assert job.current_step == "health_check"
        assert mock_record_audit.call_args.kwargs["commit"] is False
    finally:
        app.dependency_overrides.clear()
        db.close()


@mock.patch("src.control_plane.app.api.routes.record_audit_event", side_effect=RuntimeError("audit unavailable"))
@mock.patch("src.control_plane.app.api.routes.SupersetClient")
def test_admin_secret_creation_rolls_back_when_audit_insert_fails(mock_superset_client_class, mock_record_audit):
    client, db, actor_id, tenant_id = build_client()
    try:
        instance = SupersetInstance(tenant_id=tenant_id, url="http://secret.example", status=Status.active)
        db.add(instance)
        db.commit()
        mock_superset_client_class.return_value.login.return_value = "token"

        with pytest.raises(RuntimeError, match="audit unavailable"):
            client.post(
                "/api/v1/secrets/superset-admin",
                headers=auth_headers(actor_id),
                json={"instance_id": instance.id, "username": "admin", "password": "admin-password", "provider": "db"},
            )
        db.rollback()
        assert db.query(Secret).count() == 0
        assert mock_record_audit.call_args.kwargs["commit"] is False
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_local_secret_reencrypt_endpoint_rotates_and_audits_local_ciphertext():
    client, db, actor_id, tenant_id = build_client()
    try:
        instance = SupersetInstance(
            tenant_id=tenant_id,
            url="http://rotate.example",
            status=Status.active,
        )
        db.add(instance)
        db.commit()
        secret = store_superset_admin_secret(
            db,
            instance=instance,
            username="admin",
            password="rotation-password",
            provider="db",
            actor_user_id=actor_id,
        )
        original_ciphertext = secret.ciphertext

        response = client.post(
            "/api/v1/secrets/re-encrypt-local",
            headers=auth_headers(actor_id),
        )

        assert response.status_code == 200
        assert response.json() == {"rotated": 1}
        db.refresh(secret)
        assert secret.ciphertext.startswith("v")
        assert secret.ciphertext != original_ciphertext
        assert "rotation-password" not in secret.ciphertext
        audit = (
            db.query(AuditEvent)
            .filter(AuditEvent.action == "secret.bulk_reencrypted")
            .one()
        )
        assert audit.actor_user_id == actor_id
        assert json.loads(audit.payload_json)["rotated_count"] == 1
    finally:
        app.dependency_overrides.clear()
        db.close()



def test_production_provisioning_is_enqueue_only(monkeypatch):
    client, db, actor_id, tenant_id = build_client()
    del client
    monkeypatch.setattr(
        routes,
        "get_settings",
        lambda: SimpleNamespace(
            app_env="production",
            tenant_superset_version="3.1.0",
            tenant_base_domain="superset.example.com",
        ),
    )
    background_tasks = BackgroundTasks()
    instance = routes.provision_instance(
        payload=InstanceProvisionRequest(
            tenant_id=tenant_id,
            deployment_type="docker",
            port=8098,
            redis_db=2,
        ),
        background_tasks=background_tasks,
        db=db,
        actor=Actor(db.get(User, actor_id)),
        idempotency_key="production-outbox-test",
    )

    db.refresh(instance)
    assert instance.status == Status.provisioning
    assert background_tasks.tasks == []
    job = db.query(ProvisioningJob).filter_by(instance_id=instance.id).one()
    event = db.query(OutboxEvent).filter_by(aggregate_id=str(job.id)).one()
    assert event.status == "pending"


def _durable_outbox_payload(tenant_id: int, actor_id: int, *, password_supplied: bool = False) -> dict:
    return {
        "instance_id": 91,
        "job_id": 92,
        "tenant_id": tenant_id,
        "actor_user_id": actor_id,
        "tenant_slug": "tenant-a",
        "instance_slug": "tenant-a-instance-91",
        "port": 8091,
        "redis_db": 9,
        "admin_username": "admin",
        "admin_provider": "db",
        "admin_password_supplied": password_supplied,
        "request_id": "outbox-replay-request",
    }


def test_provisioning_outbox_replays_password_free_events_and_reclaims_stale_leases(monkeypatch):
    client, db, actor_id, tenant_id = build_client()
    del client
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    monkeypatch.setattr(routes, "SessionLocal", session_factory)
    event = OutboxEvent(
        event_type="instance.provision_requested",
        aggregate_type="provisioning_job",
        aggregate_id="92",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        payload_json=json.dumps(_durable_outbox_payload(tenant_id, actor_id)),
        status="processing",
        available_at=routes.utc_now() - timedelta(seconds=routes.PROVISIONING_OUTBOX_LEASE_SECONDS + 1),
    )
    db.add(event)
    db.commit()

    with mock.patch.object(routes, "_async_provision_task") as mock_task:
        assert routes.dispatch_pending_provisioning_outbox_events(db) == 1
        mock_task.assert_called_once()
        task_kwargs = mock_task.call_args.kwargs
        assert task_kwargs["actor_user_id"] == actor_id
        assert task_kwargs["admin_password"] is None
        assert "password" not in task_kwargs

    db.expire_all()
    persisted = db.get(OutboxEvent, event.id)
    assert persisted.status == "processed"
    assert persisted.processed_at is not None
    db.close()



def test_provisioning_outbox_claim_is_atomic_and_single_use(monkeypatch):
    client, db, actor_id, tenant_id = build_client()
    del client
    event = OutboxEvent(
        event_type="instance.provision_requested",
        aggregate_type="provisioning_job",
        aggregate_id="94",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        payload_json="{}",
        status="pending",
        available_at=routes.utc_now(),
    )
    db.add(event)
    db.commit()
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    monkeypatch.setattr(routes, "SessionLocal", session_factory)

    with mock.patch.object(routes, "_async_provision_task") as mock_task:
        routes._dispatch_provisioning_outbox_event(event.id, {})
        routes._dispatch_provisioning_outbox_event(event.id, {})

    assert mock_task.call_count == 1
    db.refresh(event)
    assert event.status == "processed"
    db.close()


def test_provisioning_outbox_holds_explicit_password_events_for_manual_retry(monkeypatch):
    client, db, actor_id, tenant_id = build_client()
    del client
    event = OutboxEvent(
        event_type="instance.provision_requested",
        aggregate_type="provisioning_job",
        aggregate_id="93",
        tenant_id=tenant_id,
        actor_user_id=actor_id,
        payload_json=json.dumps(_durable_outbox_payload(tenant_id, actor_id, password_supplied=True)),
        status="pending",
        available_at=routes.utc_now(),
    )
    db.add(event)
    db.commit()

    with mock.patch.object(routes, "_async_provision_task") as mock_task:
        assert routes.dispatch_pending_provisioning_outbox_events(db) == 0
        mock_task.assert_not_called()

    db.refresh(event)
    assert event.status == "manual_retry_required"
    assert "password" not in event.last_error.lower()
    db.close()
