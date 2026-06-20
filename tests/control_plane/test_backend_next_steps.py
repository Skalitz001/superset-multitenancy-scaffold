from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, SupersetInstance, Tenant, User, UserTenantRole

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


def test_superset_admin_secret_is_stored_without_plaintext_response():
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
    finally:
        db.close()
        app.dependency_overrides.clear()


def test_instance_lifecycle_accepts_requested_and_rejects_unknown_status():
    client, db, actor_id, instance_id = build_client()
    try:
        response = client.post(
            f"/api/v1/instances/{instance_id}/lifecycle",
            headers=auth_headers(actor_id),
            json={"status": "requested"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "requested"

        bad = client.post(
            f"/api/v1/instances/{instance_id}/lifecycle",
            headers=auth_headers(actor_id),
            json={"status": "unknown"},
        )
        assert bad.status_code == 422
    finally:
        db.close()
        app.dependency_overrides.clear()
