import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from datetime import UTC, datetime, timedelta
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, ServiceToken, Status, SupersetInstance, Tenant


def test_superset_security_context_returns_tenant_role_mapping():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSessionLocal()
    db.add_all(
        [
            Tenant(name="Tenant A", slug="tenant-a"),
            PlatformRole(name="Manager", description="", level_rank=50),
        ]
    )
    db.commit()

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(app)
        human_response = client.get("/api/v1/superset/security-context/tenant-a", headers={"X-Control-Plane-API-Key": "dev-control-plane-key"})
        assert human_response.status_code == 401

        response = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-API-Key": "dev-control-plane-key"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["tenant"]["slug"] == "tenant-a"
        assert body["role_mappings"]["Manager"]["tenant_role_name"] == "TenantAManager"
        assert body["role_mappings"]["Manager"]["base_superset_role"] == "Alpha"
    finally:
        db.close()
        app.dependency_overrides.clear()


def _service_token(*, tenant_slug: str, secret: str, instance_id: int | None = None) -> str:
    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).rstrip(b"=").decode()

    now = int(time.time())
    header = encode({"alg": "HS256", "kid": "active", "typ": "JWT"})
    claims = {
        "sub": "superset-tenant-a",
        "tenant_slug": tenant_slug,
        "iss": "https://service-issuer.example.com",
        "aud": "control-plane-service",
        "jti": "service-session-1",
        "iat": now,
        "exp": now + 300,
    }
    if instance_id is not None:
        claims["instance_id"] = instance_id
    encoded_claims = encode(claims)
    signing_input = f"{header}.{encoded_claims}".encode()
    signature = base64.urlsafe_b64encode(hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{header}.{encoded_claims}.{signature}"


def test_signed_service_token_is_tenant_and_instance_bound(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSessionLocal()
    tenant_a = Tenant(name="Tenant A", slug="tenant-a")
    tenant_b = Tenant(name="Tenant B", slug="tenant-b")
    db.add_all([tenant_a, tenant_b, PlatformRole(name="Manager", description="", level_rank=50)])
    db.flush()
    instance_a = SupersetInstance(
        tenant_id=tenant_a.id,
        url="https://tenant-a.superset.example.com",
        status=Status.active,
    )
    instance_b = SupersetInstance(
        tenant_id=tenant_b.id,
        url="https://tenant-b.superset.example.com",
        status=Status.active,
    )
    db.add_all([instance_a, instance_b])
    db.flush()
    db.add(
        ServiceToken(
            instance_id=instance_a.id,
            tenant_id=tenant_a.id,
            jti="service-session-1",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    db.commit()

    def override_get_db():
        yield db

    settings = SimpleNamespace(
        app_env="production",
        control_plane_service_jwt_keys="active:production-service-jwt-secret-value-with-at-least-32-bytes",
        control_plane_service_jwt_issuer="https://service-issuer.example.com",
        control_plane_service_jwt_audience="control-plane-service",
    )
    monkeypatch.setattr("src.control_plane.app.security.auth.get_settings", lambda: settings)
    app.dependency_overrides[get_db] = override_get_db
    token = _service_token(
        tenant_slug="tenant-a",
        instance_id=instance_a.id,
        secret="production-service-jwt-secret-value-with-at-least-32-bytes",
    )
    try:
        client = TestClient(app)
        allowed = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert allowed.status_code == 200

        missing_instance_token = _service_token(
            tenant_slug="tenant-a",
            secret="production-service-jwt-secret-value-with-at-least-32-bytes",
        )
        missing_instance = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {missing_instance_token}"},
        )
        assert missing_instance.status_code == 401
        assert "instance claim" in missing_instance.json()["detail"].lower()

        wrong_instance_token = _service_token(
            tenant_slug="tenant-a",
            instance_id=instance_b.id,
            secret="production-service-jwt-secret-value-with-at-least-32-bytes",
        )
        wrong_instance = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {wrong_instance_token}"},
        )
        assert wrong_instance.status_code == 401

        denied_tenant = client.get(
            "/api/v1/superset/security-context/tenant-b",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert denied_tenant.status_code == 404

        legacy = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-API-Key": "production-service-api-key"},
        )
        assert legacy.status_code == 401
        assert "bearer" in legacy.json()["detail"].lower()

        db.query(ServiceToken).filter(ServiceToken.jti == "service-session-1").one().revoked_at = datetime.now(UTC)
        db.commit()
        revoked = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert revoked.status_code == 401
        db.query(ServiceToken).filter(ServiceToken.jti == "service-session-1").one().revoked_at = None
        instance_a.status = Status.provisioning
        db.commit()
        provisioning = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert provisioning.status_code == 200

        instance_a.status = Status.suspended
        db.commit()
        stale_instance = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert stale_instance.status_code == 401

        instance_a.status = Status.active
        tenant_a.status = Status.suspended
        db.commit()
        stale_tenant = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert stale_tenant.status_code == 401
    finally:
        db.close()
        app.dependency_overrides.clear()
