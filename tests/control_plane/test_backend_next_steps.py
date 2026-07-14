from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.integrations.superset_client import SupersetClientError
from src.control_plane.app.models.entities import PlatformRole, Secret, SupersetInstance, Tenant, User, UserTenantRole
from src.control_plane.app.services.superset_sync import revoke_superset_user_access, sync_control_plane_user_to_superset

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
    instance = SupersetInstance(tenant_id=tenant.id, owner_user_id=actor.id, url="http://localhost:8088")
    db.add(instance)
    db.commit()

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    return client, db, actor.id, instance.id


def auth_headers(actor_id: int):
    return {"X-Control-Plane-API-Key": API_KEY, "X-Actor-User-Id": str(actor_id)}


@mock.patch("src.control_plane.app.api.routes.SupersetClient")
def test_superset_admin_secret_is_stored_without_plaintext_response(mock_superset_client_class):
    mock_superset_client_class.return_value.login.return_value = "token"
    client, db, actor_id, instance_id = build_client()
    try:
        response = client.post(
            "/api/v1/secrets/superset-admin",
            headers=auth_headers(actor_id),
            json={"instance_id": instance_id, "username": "admin", "password": "admin", "provider": "db"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["name"] == "superset_admin_credentials"
        assert "ciphertext" not in body
        assert "password" not in str(body).lower()

        list_response = client.get("/api/v1/secrets", headers=auth_headers(actor_id))
        assert list_response.status_code == 200
        listed = list_response.json()
        assert listed[0]["id"] == body["id"]
        assert "ciphertext" not in listed[0]
        mock_superset_client_class.return_value.login.assert_called_once()
    finally:
        db.close()
        app.dependency_overrides.clear()


@mock.patch("src.control_plane.app.api.routes.SupersetClient")
def test_superset_admin_secret_rotation_allocates_versions(mock_superset_client_class):
    mock_superset_client_class.return_value.login.return_value = "token"
    client, db, actor_id, instance_id = build_client()
    try:
        first = client.post(
            "/api/v1/secrets/superset-admin",
            headers=auth_headers(actor_id),
            json={"instance_id": instance_id, "username": "admin", "password": "first", "provider": "db"},
        )
        second = client.post(
            "/api/v1/secrets/superset-admin",
            headers=auth_headers(actor_id),
            json={"instance_id": instance_id, "username": "admin", "password": "second", "provider": "db"},
        )

        assert first.status_code == 201
        assert second.status_code == 201
        versions = [secret.key_version for secret in db.query(Secret).order_by(Secret.key_version).all()]
        assert versions == [1, 2]
    finally:
        db.close()
        app.dependency_overrides.clear()


@mock.patch("src.control_plane.app.api.routes.SupersetClient")
def test_superset_admin_secret_rejects_invalid_credentials(mock_superset_client_class):
    mock_superset_client_class.return_value.login.side_effect = SupersetClientError("401 Unauthorized")
    client, db, actor_id, instance_id = build_client()
    try:
        response = client.post(
            "/api/v1/secrets/superset-admin",
            headers=auth_headers(actor_id),
            json={"instance_id": instance_id, "username": "admin", "password": "wrong", "provider": "db"},
        )
        assert response.status_code == 400
        assert "credential validation failed" in response.json()["detail"].lower()
        assert db.query(Secret).count() == 0
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_instance_lifecycle_rejects_backward_and_unknown_statuses():
    client, db, actor_id, instance_id = build_client()
    try:
        backward = client.post(
            f"/api/v1/instances/{instance_id}/lifecycle",
            headers=auth_headers(actor_id),
            json={"status": "requested"},
        )
        assert backward.status_code == 409
        assert backward.json()["detail"]["current_status"] == "provisioning"
        assert backward.json()["detail"]["requested_status"] == "requested"

        bad = client.post(
            f"/api/v1/instances/{instance_id}/lifecycle",
            headers=auth_headers(actor_id),
            json={"status": "unknown"},
        )
        assert bad.status_code == 422
    finally:
        db.close()
        app.dependency_overrides.clear()

@mock.patch("src.control_plane.app.services.superset_sync.copy_role_permissions", return_value=0)
@mock.patch("src.control_plane.app.services.superset_sync.SupersetClient")
def test_sync_existing_superset_user_updates_password_and_role(mock_client_class, _mock_copy_permissions):
    client, db, actor_id, instance_id = build_client()
    try:
        role = PlatformRole(name="User", description="", level_rank=10)
        user = User(email="repeat@example.local", display_name="Repeat User")
        db.add_all([role, user])
        db.commit()
        instance = db.get(SupersetInstance, instance_id)

        superset = mock_client_class.return_value
        superset.login.return_value = "access"
        superset.csrf_token.return_value = "csrf"
        superset.find_role_id_by_name.return_value = 3
        superset.find_user_id_by_username.return_value = 44
        superset.list_users.return_value = {"result": []}
        superset.update_user.return_value = {"id": 44}

        result = sync_control_plane_user_to_superset(
            db,
            instance=instance,
            user=user,
            platform_role=role,
            admin_username="admin",
            admin_password="adminpw",
            admin_provider="db",
            superset_password="NewPass123!",
            create_tenant_role=False,
            superset_username="repeat",
            fail_if_user_exists=False,
        )

        assert result["superset_user_id"] == 44
        assert result["created_user"] is False
        superset.update_user.assert_called_once()
        _, args, kwargs = superset.update_user.mock_calls[0]
        assert args[2] == 44
        assert kwargs["password"] == "NewPass123!"
        assert kwargs["role_ids"] == [3]
        superset.create_user.assert_not_called()
    finally:
        db.close()
        app.dependency_overrides.clear()


@mock.patch("src.control_plane.app.services.superset_sync.copy_role_permissions", return_value=0)
@mock.patch("src.control_plane.app.services.superset_sync.SupersetClient")
def test_sync_existing_superset_user_revokes_stale_roles(mock_client_class, _mock_copy_permissions):
    client, db, actor_id, instance_id = build_client()
    try:
        role = PlatformRole(name="Manager", description="", level_rank=50)
        user = User(email="multi.role@example.local", display_name="Multi Role")
        db.add_all([role, user])
        db.commit()
        instance = db.get(SupersetInstance, instance_id)

        superset = mock_client_class.return_value
        superset.login.return_value = "access"
        superset.csrf_token.return_value = "csrf"
        superset.find_role_id_by_name.return_value = 3
        superset.find_user_id_by_username.return_value = 44
        superset.list_users.return_value = {"result": [{"id": 44, "roles": [{"id": 2, "name": "TenantAUser"}]}]}
        superset.update_user.return_value = {"id": 44}

        result = sync_control_plane_user_to_superset(
            db,
            instance=instance,
            user=user,
            platform_role=role,
            admin_username="admin",
            admin_password="adminpw",
            admin_provider="db",
            superset_password="SecondPass123!",
            create_tenant_role=False,
            superset_username="multi_role",
            fail_if_user_exists=False,
        )

        assert result["superset_user_id"] == 44
        _, args, kwargs = superset.update_user.mock_calls[0]
        assert args[2] == 44
        assert kwargs["role_ids"] == [3]
        superset.create_user.assert_not_called()
    finally:
        db.close()
        app.dependency_overrides.clear()

@mock.patch("src.control_plane.app.services.superset_sync.copy_role_permissions", return_value=0)
@mock.patch("src.control_plane.app.services.superset_sync.SupersetClient")
def test_sync_existing_superset_user_matches_by_email_when_username_changes(mock_client_class, _mock_copy_permissions):
    client, db, actor_id, instance_id = build_client()
    try:
        role = PlatformRole(name="User", description="", level_rank=10)
        user = User(email="same.email@example.local", display_name="Same Email")
        db.add_all([role, user])
        db.commit()
        instance = db.get(SupersetInstance, instance_id)

        superset = mock_client_class.return_value
        superset.login.return_value = "access"
        superset.csrf_token.return_value = "csrf"
        superset.find_role_id_by_name.return_value = 3
        superset.find_user_id_by_username.return_value = None
        superset.find_user_id_by_email.return_value = 45
        superset.list_users.return_value = {"result": []}
        superset.update_user.return_value = {"id": 45}

        result = sync_control_plane_user_to_superset(
            db,
            instance=instance,
            user=user,
            platform_role=role,
            admin_username="admin",
            admin_password="adminpw",
            admin_provider="db",
            superset_password="ChangedPass123!",
            create_tenant_role=False,
            superset_username="new_username",
            fail_if_user_exists=False,
        )

        assert result["superset_user_id"] == 45
        assert result["created_user"] is False
        superset.find_user_id_by_email.assert_called_once_with("access", "same.email@example.local")
        superset.update_user.assert_called_once()
        _, args, kwargs = superset.update_user.mock_calls[0]
        assert args[2] == 45
        assert kwargs["username"] == "new_username"
        assert kwargs["password"] == "ChangedPass123!"
        superset.create_user.assert_not_called()
    finally:
        db.close()
        app.dependency_overrides.clear()

@mock.patch("src.control_plane.app.services.superset_sync.SupersetClient")
def test_revoke_superset_user_disables_user_and_removes_roles(mock_client_class):
    client, db, actor_id, instance_id = build_client()
    try:
        instance = db.get(SupersetInstance, instance_id)
        superset = mock_client_class.return_value
        superset.login.return_value = "access"
        superset.csrf_token.return_value = "csrf"
        superset.list_users.side_effect = [
            {"result": [{"id": 44, "username": "revoked_user", "email": "revoked@example.local", "first_name": "Revoked", "last_name": "User"}]},
            {"result": [{"id": 44, "roles": [{"id": 2}, {"id": 9}]}]},
        ]
        superset.update_user.return_value = {"id": 44}

        result = revoke_superset_user_access(
            instance=instance,
            user_email="revoked@example.local",
            user_username="revoked_user",
            admin_username="admin",
            admin_password="adminpw",
            admin_provider="db",
        )

        assert result == {"superset_user_id": 44, "disabled": True, "revoked_role_ids": [2, 9]}
        superset.update_user.assert_called_once()
        kwargs = superset.update_user.call_args.kwargs
        assert kwargs["role_ids"] == []
        assert kwargs["password"] is None
        assert kwargs["active"] is False
    finally:
        db.close()
        app.dependency_overrides.clear()
