import json
from unittest import mock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, Secret, SupersetInstance, Tenant, User, UserTenantRole, Status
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


@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
@mock.patch("src.control_plane.app.api.routes.store_superset_admin_secret")
def test_provision_instance_success(mock_store_secret, mock_docker_provisioner_class, tmp_path):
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
    
    # We patch SessionLocal inside routes to return our in-memory SQLite session
    # so the background task uses the exact same database.
    # We also mock time.sleep so the test runs instantly.
    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
         mock.patch("time.sleep", return_value=None):
         
        response = client.post(
            "/api/v1/instances/provision",
            headers=auth_headers(actor_id),
            json={"tenant_id": tenant_id, "deployment_type": "dedicated", "port": 8089, "redis_db": 1}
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

        mock_provisioner.provision.assert_called_once_with(
            tenant_slug="tenant-a",
            port=8089,
            redis_db=1
        )
        mock_store_secret.assert_called_once()
        _, kwargs = mock_store_secret.call_args
        assert kwargs["username"] == "admin"
        assert kwargs["password"] == "mypassword"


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

    client, db, actor_id, tenant_id = build_client()
    
    # Pre-populate an existing instance on port 8089
    existing_inst = SupersetInstance(
        tenant_id=tenant_id,
        url="http://localhost:8089",
        status=Status.active
    )
    db.add(existing_inst)
    db.commit()
    
    # Create another tenant
    new_tenant = Tenant(name="Tenant B", slug="tenant-b")
    db.add(new_tenant)
    db.commit()
    new_tenant_id = new_tenant.id
    
    with mock.patch("src.control_plane.app.api.routes.SessionLocal", return_value=db), \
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
        status=Status.active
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
    assert kwargs["fail_if_user_exists"] is True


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


def test_launch_access_rejects_existing_inactive_instance():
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
            "provision_if_missing": False,
        },
    )

    assert response.status_code == 409
    assert "does not have an active" in response.text


@mock.patch("src.control_plane.app.api.routes.sync_control_plane_user_to_superset")
@mock.patch("src.control_plane.app.api.routes.DockerProvisioner")
def test_launch_access_provisions_missing_instance_before_issuing_login(mock_docker_provisioner_class, mock_sync):
    mock_provisioner = mock.Mock()
    mock_docker_provisioner_class.return_value = mock_provisioner
    mock_provisioner.provision.return_value = {
        "compose_file": "mock_compose",
        "config_file": "mock_config",
        "metadata_db": "superset_tenant_a",
        "superset_secret_key": "secret",
        "admin_password": "newadminpw",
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
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["login_url"] == "http://localhost:8089/login/"
    instance = db.query(SupersetInstance).filter(SupersetInstance.tenant_id == tenant_id).one()
    assert instance.status == Status.active
    mock_provisioner.provision.assert_called_once_with(tenant_slug="tenant-a", port=8089, redis_db=1)
    _, kwargs = mock_sync.call_args
    assert kwargs["admin_password"] == "newadminpw"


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
