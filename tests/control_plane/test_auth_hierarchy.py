import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, RevokedSession, Secret, ServiceToken, Status, SupersetInstance, Tenant, User, UserTenantRole
from src.control_plane.app.security.oidc import issue_browser_session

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


def test_production_user_creation_requires_unique_external_identity(client, db_session, monkeypatch):
    monkeypatch.setattr("src.control_plane.app.api.routes.get_settings", lambda: SimpleNamespace(app_env="production"))
    actor = ids(db_session)["super"]
    base_payload = {"email": "production-user@example.local", "display_name": "Production User"}
    missing_identity = client.post("/api/v1/users", headers=headers(actor), json=base_payload)
    assert missing_identity.status_code == 422
    assert "external_identity_id" in missing_identity.json()["detail"]
    created = client.post("/api/v1/users", headers=headers(actor), json={**base_payload, "external_identity_id": "oidc-production-user"})
    assert created.status_code == 201
    duplicate_identity = client.post("/api/v1/users", headers=headers(actor), json={**base_payload, "email": "another-production-user@example.local", "external_identity_id": "oidc-production-user"})
    assert duplicate_identity.status_code == 409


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


def test_only_global_super_admin_can_change_user_status(client, db_session):
    data = ids(db_session)

    denied = client.patch(
        f"/api/v1/users/{data['target']}/status",
        headers=headers(data["manager"]),
        json={"status": "disabled"},
    )
    assert denied.status_code == 403

    allowed = client.patch(
        f"/api/v1/users/{data['target']}/status",
        headers=headers(data["super"]),
        json={"status": "disabled"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["status"] == "disabled"


def test_last_global_super_admin_cannot_be_disabled(client, db_session):
    actor = ids(db_session)["super"]

    response = client.patch(
        f"/api/v1/users/{actor}/status",
        headers=headers(actor),
        json={"status": "disabled"},
    )

    assert response.status_code == 409
    assert "active global Super Admin" in response.json()["detail"]


def _jwt_token(subject: str, secret: str, *, issuer: str = "https://issuer.example.com", audience="control-plane", expires_at=None, key_id="active", jti=None) -> str:
    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).rstrip(b"=").decode()

    now = int(time.time())
    jti = jti or f"session-{subject}"
    payload = {
        "sub": subject,
        "iss": issuer,
        "aud": audience,
        "iat": now,
        "jti": jti,
        "exp": expires_at if expires_at is not None else now + 300,
    }
    header = encode({"alg": "HS256", "kid": key_id, "typ": "JWT"})
    claims = encode(payload)
    signing_input = f"{header}.{claims}".encode()
    signature = base64.urlsafe_b64encode(hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{header}.{claims}.{signature}"


def _production_jwt_settings():
    return SimpleNamespace(
        app_env="production",
        control_plane_jwt_keys="active:production-jwt-secret-value-with-at-least-32-bytes,previous:previous-jwt-secret-value-with-at-least-32-bytes",
        control_plane_jwt_issuer="https://issuer.example.com",
        control_plane_jwt_audience="control-plane",
        oidc_session_ttl_seconds=300,
    )


def test_production_accepts_valid_rotating_bearer_token(client, db_session, monkeypatch):
    monkeypatch.setattr("src.control_plane.app.security.auth.get_settings", _production_jwt_settings)
    super_user = db_session.query(User).filter_by(email="super@example.local").one()
    super_user.external_identity_id = "oidc-super"
    db_session.commit()
    token = _jwt_token("oidc-super", "previous-jwt-secret-value-with-at-least-32-bytes", key_id="previous")

    response = client.post(
        "/api/v1/tenants",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "JWT Tenant", "slug": "jwt-tenant"},
    )

    assert response.status_code == 201
    assert response.json()["slug"] == "jwt-tenant"


def test_production_rejects_api_key_fallback_and_invalid_jwt_claims(client, db_session, monkeypatch):
    monkeypatch.setattr("src.control_plane.app.security.auth.get_settings", _production_jwt_settings)
    super_user = db_session.query(User).filter_by(email="super@example.local").one()
    super_user.external_identity_id = "oidc-super-invalid"
    db_session.commit()

    api_key_response = client.post(
        "/api/v1/tenants",
        headers=headers(super_user.id),
        json={"name": "API Key Tenant", "slug": "api-key-tenant"},
    )
    assert api_key_response.status_code == 401
    assert "Authenticated session" in api_key_response.json()["detail"]

    expired = _jwt_token("oidc-super-invalid", "production-jwt-secret-value-with-at-least-32-bytes", expires_at=int(time.time()) - 1)
    expired_response = client.post(
        "/api/v1/tenants",
        headers={"Authorization": f"Bearer {expired}"},
        json={"name": "Expired Tenant", "slug": "expired-tenant"},
    )
    assert expired_response.status_code == 401
    assert expired_response.json()["detail"].startswith("Invalid Bearer")

    wrong_audience = _jwt_token(
        "oidc-super-invalid",
        "production-jwt-secret-value-with-at-least-32-bytes",
        audience="other-service",
    )
    wrong_audience_response = client.post(
        "/api/v1/tenants",
        headers={"Authorization": f"Bearer {wrong_audience}"},
        json={"name": "Wrong Audience Tenant", "slug": "wrong-audience-tenant"},
    )
    assert wrong_audience_response.status_code == 401
    assert wrong_audience_response.json()["detail"].startswith("Invalid Bearer")


def test_logout_revokes_unexpired_bearer_session(client, db_session, monkeypatch):
    monkeypatch.setattr("src.control_plane.app.security.auth.get_settings", _production_jwt_settings)
    super_user = db_session.query(User).filter_by(email="super@example.local").one()
    super_user.external_identity_id = "oidc-logout"
    db_session.commit()
    token = _jwt_token("oidc-logout", "production-jwt-secret-value-with-at-least-32-bytes", jti="logout-session-1")
    token_headers = {"Authorization": f"Bearer {token}"}

    logout_response = client.post("/api/v1/auth/logout", headers=token_headers)

    assert logout_response.status_code == 204
    revoked = db_session.query(RevokedSession).filter_by(jti="logout-session-1").one()
    assert revoked.user_id == super_user.id
    assert revoked.expires_at is not None

    denied = client.post(
        "/api/v1/tenants",
        headers=token_headers,
        json={"name": "Revoked Tenant", "slug": "revoked-tenant"},
    )
    assert denied.status_code == 401



def test_super_admin_can_issue_and_rotate_registered_service_token(client, db_session, monkeypatch):
    data = ids(db_session)
    instance = SupersetInstance(
        tenant_id=data["root"],
        url="https://root.superset.example.com",
        status=Status.active,
    )
    db_session.add(instance)
    db_session.commit()
    settings = SimpleNamespace(
        app_env="development",
        control_plane_api_key="dev-control-plane-key",
        control_plane_service_api_key="",
        control_plane_service_jwt_keys="active:test-service-jwt-secret-value-with-at-least-32-bytes",
        control_plane_service_jwt_issuer="https://service-issuer.example.com",
        control_plane_service_jwt_audience="control-plane-service",
        control_plane_service_token_ttl_seconds=300,
    )
    secret_settings = SimpleNamespace(
        secret_backend="local",
        secret_encryption_key="service-token-test-encryption-key",
        secret_encryption_key_version=1,
        secret_encryption_previous_keys="",
    )
    monkeypatch.setattr("src.control_plane.app.api.routes.get_settings", lambda: settings)
    monkeypatch.setattr("src.control_plane.app.security.auth.get_settings", lambda: settings)
    monkeypatch.setattr("src.control_plane.app.services.secrets.get_settings", lambda: secret_settings)

    issued = client.post(
        f"/api/v1/instances/{instance.id}/service-token",
        headers=headers(data["super"]),
    )
    assert issued.status_code == 201
    first = issued.json()
    assert first["token_type"] == "Bearer"
    assert first["token"]
    assert db_session.query(ServiceToken).count() == 1
    service_secret = db_session.query(Secret).filter_by(name="control_plane_service_token").one()
    assert first["token"] not in service_secret.ciphertext

    duplicate = client.post(
        f"/api/v1/instances/{instance.id}/service-token",
        headers=headers(data["super"]),
    )
    assert duplicate.status_code == 409
    denied = client.post(
        f"/api/v1/instances/{instance.id}/service-token/rotate",
        headers=headers(data["admin"]),
    )
    assert denied.status_code == 403

    old_context = client.get(
        "/api/v1/superset/security-context/root",
        headers={"X-Control-Plane-Service-Token": f"Bearer {first["token"]}"},
    )
    assert old_context.status_code == 200
    assert old_context.json()["instance"]["id"] == instance.id

    rotated = client.post(
        f"/api/v1/instances/{instance.id}/service-token/rotate",
        headers=headers(data["super"]),
    )
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["rotated"] is True
    assert second["token"] != first["token"]
    assert db_session.query(ServiceToken).filter(ServiceToken.revoked_at.is_not(None)).count() == 1
    assert db_session.query(Secret).filter_by(name="control_plane_service_token").count() == 2

    old_context = client.get(
        "/api/v1/superset/security-context/root",
        headers={"X-Control-Plane-Service-Token": f"Bearer {first["token"]}"},
    )
    new_context = client.get(
        "/api/v1/superset/security-context/root",
        headers={"X-Control-Plane-Service-Token": f"Bearer {second["token"]}"},
    )
    assert old_context.status_code == 401
    assert new_context.status_code == 200
    assert new_context.json()["instance"]["id"] == instance.id


def test_browser_session_cookie_authenticates_and_logout_revokes_it(client, db_session, monkeypatch):
    settings = _production_jwt_settings()
    monkeypatch.setattr("src.control_plane.app.security.auth.get_settings", lambda: settings)
    super_user = db_session.query(User).filter_by(email="super@example.local").one()
    super_user.external_identity_id = "oidc-browser-session"
    db_session.commit()
    token, _expires_at = issue_browser_session(
        settings,
        subject=super_user.external_identity_id,
        identity_expires_at=int(time.time()) + 300,
    )
    client.cookies.set("cp_session", token)

    session_response = client.get("/api/v1/auth/session")
    assert session_response.status_code == 200
    assert session_response.json()["id"] == super_user.id
    assert session_response.json()["auth_mode"] == "browser_session"

    logout_response = client.post("/api/v1/auth/logout")
    assert logout_response.status_code == 204
    claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
    assert db_session.query(RevokedSession).filter_by(jti=claims["jti"]).one().user_id == super_user.id
    assert "cp_session=" in logout_response.headers["set-cookie"]
    assert "Max-Age=0" in logout_response.headers["set-cookie"]


def test_oidc_callback_binds_active_user_and_sets_secure_session_cookie(client, db_session, monkeypatch):
    super_user = db_session.query(User).filter_by(email="super@example.local").one()
    super_user.external_identity_id = "oidc-callback-user"
    db_session.commit()
    expires_at = int(time.time()) + 300
    settings = SimpleNamespace(
        app_env="production",
        oidc_enabled=True,
        oidc_issuer_url="https://idp.example.com",
    )
    monkeypatch.setattr("src.control_plane.app.api.routes.get_settings", lambda: settings)
    monkeypatch.setattr(
        "src.control_plane.app.api.routes.complete_authorization",
        lambda *_args, **_kwargs: ({"sub": "oidc-callback-user", "exp": expires_at}, "/admin"),
    )
    monkeypatch.setattr(
        "src.control_plane.app.api.routes.issue_browser_session",
        lambda *_args, **_kwargs: ("signed-browser-session", expires_at),
    )
    client.cookies.set("cp_oidc_flow", "signed-flow", path="/api/v1/auth/oidc/callback")

    response = client.get(
        "/api/v1/auth/oidc/callback?code=one-time-code&state=expected-state",
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/admin"
    set_cookie = response.headers["set-cookie"]
    assert "cp_session=signed-browser-session" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "SameSite=lax" in set_cookie
