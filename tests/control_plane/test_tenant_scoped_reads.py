from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import (
    InstanceHealthCheck,
    PlatformRole,
    Secret,
    Status,
    SupersetInstance,
    Tenant,
    User,
    UserTenantRole,
)

API_KEY = "dev-control-plane-key"


def auth_headers(actor_id: int):
    return {"X-Control-Plane-API-Key": API_KEY, "X-Actor-User-Id": str(actor_id)}


def build_scoped_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSessionLocal()

    super_role = PlatformRole(name="Super Admin", description="", level_rank=100)
    admin_role = PlatformRole(name="Admin", description="", level_rank=80)
    manager_role = PlatformRole(name="Manager", description="", level_rank=50)
    user_role = PlatformRole(name="User", description="", level_rank=10)
    super_user = User(email="super@example.local", display_name="Super")
    root_admin = User(email="root-admin@example.local", display_name="Root Admin")
    child_manager = User(email="child-manager@example.local", display_name="Child Manager")
    child_admin = User(email="child-admin@example.local", display_name="Child Admin")
    child_user = User(email="child-user@example.local", display_name="Child User")
    sibling_user = User(email="sibling-user@example.local", display_name="Sibling User")
    root = Tenant(name="Root", slug="root")
    child = Tenant(name="Child", slug="child", parent=root)
    sibling = Tenant(name="Sibling", slug="sibling", parent=root)
    db.add_all([
        super_role, admin_role, manager_role, user_role,
        super_user, root_admin, child_manager, child_admin, child_user, sibling_user,
        root, child, sibling,
    ])
    db.commit()

    db.add_all([
        UserTenantRole(user_id=super_user.id, tenant_id=root.id, role_id=super_role.id),
        UserTenantRole(user_id=root_admin.id, tenant_id=root.id, role_id=admin_role.id),
        UserTenantRole(user_id=child_manager.id, tenant_id=child.id, role_id=manager_role.id),
        UserTenantRole(user_id=child_admin.id, tenant_id=child.id, role_id=admin_role.id),
        UserTenantRole(user_id=child_user.id, tenant_id=child.id, role_id=user_role.id),
        UserTenantRole(user_id=sibling_user.id, tenant_id=sibling.id, role_id=user_role.id),
        SupersetInstance(tenant_id=child.id, url="http://child.example", status=Status.active),
        SupersetInstance(tenant_id=sibling.id, url="http://sibling.example", status=Status.active),
    ])
    db.commit()

    child_instance = db.query(SupersetInstance).filter_by(tenant_id=child.id).one()
    sibling_instance = db.query(SupersetInstance).filter_by(tenant_id=sibling.id).one()
    db.add_all([
        Secret(tenant_id=child.id, target_type="superset_instance", target_id=str(child_instance.id), name="child_admin", ciphertext="child-secret"),
        Secret(tenant_id=sibling.id, target_type="superset_instance", target_id=str(sibling_instance.id), name="sibling_admin", ciphertext="sibling-secret"),
        InstanceHealthCheck(instance_id=child_instance.id, tenant_id=child.id, status="ok", detail_json="{}"),
        InstanceHealthCheck(instance_id=sibling_instance.id, tenant_id=sibling.id, status="ok", detail_json="{}"),
    ])
    db.commit()

    ids = {
        "super": super_user.id,
        "root_admin": root_admin.id,
        "child_manager": child_manager.id,
        "child_admin": child_admin.id,
        "child_user": child_user.id,
        "sibling_user": sibling_user.id,
        "user_role": user_role.id,
        "child": child.id,
        "sibling": sibling.id,
        "child_instance": child_instance.id,
        "sibling_instance": sibling_instance.id,
    }

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    return client, db, ids


def teardown_client(db):
    app.dependency_overrides.clear()
    db.close()


def test_list_endpoints_are_scoped_to_actor_tenant_hierarchy():
    client, db, ids = build_scoped_client()
    try:
        headers = auth_headers(ids["child_manager"])

        tenants = client.get("/api/v1/tenants", headers=headers).json()
        assert [tenant["slug"] for tenant in tenants] == ["child"]

        users = client.get("/api/v1/users", headers=headers).json()
        user_emails = {user["email"] for user in users}
        assert "child-manager@example.local" in user_emails
        assert "child-user@example.local" in user_emails
        assert "sibling-user@example.local" not in user_emails
        assert "root-admin@example.local" not in user_emails

        instances = client.get("/api/v1/instances", headers=headers).json()
        assert [instance["tenant_id"] for instance in instances] == [ids["child"]]

        assignments = client.get("/api/v1/role-assignments", headers=headers).json()
        assert {assignment["tenant_id"] for assignment in assignments} == {ids["child"]}
    finally:
        teardown_client(db)


def test_root_admin_list_endpoints_include_descendant_tenants():
    client, db, ids = build_scoped_client()
    try:
        response = client.get("/api/v1/tenants", headers=auth_headers(ids["root_admin"]))
        assert response.status_code == 200
        assert {tenant["slug"] for tenant in response.json()} == {"root", "child", "sibling"}
    finally:
        teardown_client(db)


def test_instance_health_requires_visible_instance_scope():
    client, db, ids = build_scoped_client()
    try:
        sibling_instance = db.query(SupersetInstance).filter_by(tenant_id=ids["sibling"]).one()
        response = client.get(
            f"/api/v1/instances/{sibling_instance.id}/health",
            headers=auth_headers(ids["child_manager"]),
        )
        missing = client.get("/api/v1/instances/999999/health", headers=auth_headers(ids["child_manager"]))
        assert response.status_code == 404
        assert response.json() == missing.json() == {"detail": "Instance not found"}
    finally:
        teardown_client(db)


def test_superset_probe_endpoints_are_super_admin_only():
    client, db, ids = build_scoped_client()
    try:
        response = client.post(
            "/api/v1/superset/health",
            headers=auth_headers(ids["child_manager"]),
            json={"base_url": "http://arbitrary.example"},
        )
        assert response.status_code == 403
    finally:
        teardown_client(db)


def test_secret_and_health_check_reads_are_scoped_to_visible_tenants():
    client, db, ids = build_scoped_client()
    try:
        headers = auth_headers(ids["child_manager"])

        secrets = client.get("/api/v1/secrets", headers=headers)
        assert secrets.status_code == 200
        assert [secret["name"] for secret in secrets.json()] == ["child_admin"]
        assert "ciphertext" not in secrets.text
        assert "sibling-secret" not in secrets.text

        health_checks = client.get(
            "/api/v1/instances/" + str(ids["child_instance"]) + "/health-checks",
            headers=headers,
        )
        assert health_checks.status_code == 200
        assert [check["tenant_id"] for check in health_checks.json()] == [ids["child"]]

        sibling_health_checks = client.get(
            "/api/v1/instances/" + str(ids["sibling_instance"]) + "/health-checks",
            headers=headers,
        )
        assert sibling_health_checks.status_code == 404
    finally:
        teardown_client(db)


def test_scoped_list_endpoints_support_limit_and_offset():
    client, db, ids = build_scoped_client()
    try:
        response = client.get("/api/v1/tenants?limit=1&offset=1", headers=auth_headers(ids["root_admin"]))
        assert response.status_code == 200
        assert [tenant["slug"] for tenant in response.json()] == ["child"]

        search = client.get("/api/v1/users?q=child-user", headers=auth_headers(ids["root_admin"]))
        assert search.status_code == 200
        assert [user["email"] for user in search.json()] == ["child-user@example.local"]

        secret_search = client.get("/api/v1/secrets?q=child_admin", headers=auth_headers(ids["root_admin"]))
        assert secret_search.status_code == 200
        assert [secret["name"] for secret in secret_search.json()] == ["child_admin"]

        invalid = client.get("/api/v1/instances?limit=0", headers=auth_headers(ids["root_admin"]))
        assert invalid.status_code == 422
    finally:
        teardown_client(db)


def test_write_routes_reject_cross_tenant_user_binding():
    client, db, ids = build_scoped_client()
    try:
        headers = auth_headers(ids["child_admin"])
        response = client.post(
            "/api/v1/role-assignments",
            headers=headers,
            json={"user_id": ids["sibling_user"], "tenant_id": ids["child"], "role_id": ids["user_role"]},
        )
        assert response.status_code == 404

        allowed = client.post(
            "/api/v1/role-assignments",
            headers=headers,
            json={"user_id": ids["child_user"], "tenant_id": ids["child"], "role_id": ids["user_role"]},
        )
        assert allowed.status_code == 409

        hidden_tenant = client.delete(
            "/api/v1/tenants/" + str(ids["sibling"]),
            headers=headers,
        )
        assert hidden_tenant.status_code == 404

        hidden_parent = client.post(
            "/api/v1/tenants",
            headers=headers,
            json={"name": "Hidden Child", "slug": "hidden-child", "parent_tenant_id": ids["sibling"]},
        )
        assert hidden_parent.status_code == 404

        hidden_instance = client.post(
            "/api/v1/instances",
            headers=headers,
            json={"tenant_id": ids["sibling"], "url": "http://hidden.example"},
        )
        assert hidden_instance.status_code == 404
    finally:
        teardown_client(db)


def test_issue_credentials_rejects_cross_tenant_user_binding_before_superset_login():
    client, db, ids = build_scoped_client()
    try:
        response = client.post(
            "/api/v1/superset/issue-credentials",
            headers=auth_headers(ids["child_admin"]),
            json={
                "instance_id": ids["child_instance"],
                "user_id": ids["sibling_user"],
                "platform_role_id": ids["user_role"],
                "superset_password": "GeneratedPass123!",
                "superset_admin_password": "admin",
            },
        )
        assert response.status_code == 404
    finally:
        teardown_client(db)
