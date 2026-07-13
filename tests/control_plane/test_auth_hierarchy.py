import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, Status, Tenant, User, UserTenantRole

API_HEADERS = {"X-Control-Plane-API-Key": "dev-control-plane-key"}


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSessionLocal()
    try:
        super_role = PlatformRole(name="Super Admin", description="", level_rank=100)
        admin_role = PlatformRole(name="Admin", description="", level_rank=80)
        manager_role = PlatformRole(name="Manager", description="", level_rank=50)
        user_role = PlatformRole(name="User", description="", level_rank=10)
        super_user = User(email="super@example.local", display_name="Super")
        admin_user = User(email="admin@example.local", display_name="Admin")
        manager_user = User(email="manager@example.local", display_name="Manager")
        target_user = User(email="target@example.local", display_name="Target")
        root = Tenant(name="Root", slug="root")
        child = Tenant(name="Child", slug="child", parent=root)
        db.add_all([super_role, admin_role, manager_role, user_role, super_user, admin_user, manager_user, target_user, root, child])
        db.commit()
        db.add_all(
            [
                UserTenantRole(user_id=super_user.id, tenant_id=root.id, role_id=super_role.id),
                UserTenantRole(user_id=admin_user.id, tenant_id=root.id, role_id=admin_role.id),
                UserTenantRole(user_id=manager_user.id, tenant_id=child.id, role_id=manager_role.id),
            ]
        )
        db.commit()
        yield db
    finally:
        db.close()


@pytest.fixture()
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def headers(actor_id: int):
    return {**API_HEADERS, "X-Actor-User-Id": str(actor_id)}


def ids(db):
    return {
        "super": db.query(User).filter_by(email="super@example.local").one().id,
        "admin": db.query(User).filter_by(email="admin@example.local").one().id,
        "manager": db.query(User).filter_by(email="manager@example.local").one().id,
        "target": db.query(User).filter_by(email="target@example.local").one().id,
        "root": db.query(Tenant).filter_by(slug="root").one().id,
        "child": db.query(Tenant).filter_by(slug="child").one().id,
        "manager_role": db.query(PlatformRole).filter_by(name="Manager").one().id,
        "user_role": db.query(PlatformRole).filter_by(name="User").one().id,
    }


def test_mutating_routes_require_api_key_and_actor(client):
    response = client.post("/api/v1/users", json={"email": "new@example.local", "display_name": "New"})
    assert response.status_code == 401

    response = client.post(
        "/api/v1/users",
        headers=API_HEADERS,
        json={"email": "new@example.local", "display_name": "New"},
    )
    assert response.status_code == 401


def test_super_admin_can_create_root_tenant(client, db_session):
    actor = ids(db_session)["super"]
    response = client.post(
        "/api/v1/tenants",
        headers=headers(actor),
        json={"name": "New Root", "slug": "new-root"},
    )
    assert response.status_code == 201
    assert response.json()["slug"] == "new-root"


def test_manager_cannot_assign_equal_role_but_can_assign_lower_role(client, db_session):
    data = ids(db_session)
    equal_response = client.post(
        "/api/v1/role-assignments",
        headers=headers(data["manager"]),
        json={"user_id": data["target"], "tenant_id": data["child"], "role_id": data["manager_role"]},
    )
    assert equal_response.status_code == 403

    lower_response = client.post(
        "/api/v1/role-assignments",
        headers=headers(data["manager"]),
        json={"user_id": data["target"], "tenant_id": data["child"], "role_id": data["user_role"]},
    )
    assert lower_response.status_code == 201
    assert lower_response.json()["assigned_by"] == data["manager"]


def test_only_global_super_admin_can_create_users(client, db_session):
    data = ids(db_session)

    denied = client.post(
        "/api/v1/users",
        headers=headers(data["manager"]),
        json={"email": "created-by-manager@example.local", "display_name": "Denied"},
    )
    assert denied.status_code == 403

    allowed = client.post(
        "/api/v1/users",
        headers=headers(data["super"]),
        json={"email": "created-by-super@example.local", "display_name": "Allowed"},
    )
    assert allowed.status_code == 201


def test_owner_must_be_active_and_exist(client, db_session):
    data = ids(db_session)
    inactive = db_session.query(User).filter_by(email="target@example.local").one()
    inactive.status = Status.disabled
    db_session.commit()

    inactive_response = client.post(
        "/api/v1/instances",
        headers=headers(data["super"]),
        json={"tenant_id": data["root"], "owner_user_id": inactive.id, "url": "https://superset.example.com"},
    )
    assert inactive_response.status_code == 409

    missing_response = client.post(
        "/api/v1/instances",
        headers=headers(data["super"]),
        json={"tenant_id": data["root"], "owner_user_id": 999999, "url": "https://superset.example.com"},
    )
    assert missing_response.status_code == 404


def test_non_global_actor_cannot_bind_out_of_scope_owner(client, db_session):
    data = ids(db_session)

    response = client.post(
        "/api/v1/tenants",
        headers=headers(data["admin"]),
        json={
            "name": "Owned Child",
            "slug": "owned-child",
            "parent_tenant_id": data["root"],
            "owner_user_id": data["target"],
        },
    )

    assert response.status_code == 403


def test_global_super_admin_can_bind_active_owner(client, db_session):
    data = ids(db_session)

    response = client.post(
        "/api/v1/instances",
        headers=headers(data["super"]),
        json={"tenant_id": data["root"], "owner_user_id": data["target"], "url": "https://superset.example.com"},
    )

    assert response.status_code == 201
    assert response.json()["owner_user_id"] == data["target"]
