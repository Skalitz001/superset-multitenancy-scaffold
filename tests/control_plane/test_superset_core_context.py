import base64
import hashlib
import hmac
import json
import time
from types import SimpleNamespace
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, Status, Tenant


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


def _service_token(*, tenant_slug: str, secret: str) -> str:
    def encode(value):
        return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).rstrip(b"=").decode()

    now = int(time.time())
    header = encode({"alg": "HS256", "kid": "active", "typ": "JWT"})
    claims = encode({
        "sub": "superset-tenant-a",
        "tenant_slug": tenant_slug,
        "iss": "https://service-issuer.example.com",
        "aud": "control-plane-service",
        "jti": "service-session-1",
        "iat": now,
        "exp": now + 300,
    })
    signing_input = f"{header}.{claims}".encode()
    signature = base64.urlsafe_b64encode(hmac.new(secret.encode(), signing_input, hashlib.sha256).digest()).rstrip(b"=").decode()
    return f"{header}.{claims}.{signature}"


def test_signed_service_token_is_audience_and_tenant_bound(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    db = TestingSessionLocal()
    db.add_all([Tenant(name="Tenant A", slug="tenant-a"), PlatformRole(name="Manager", description="", level_rank=50)])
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
        secret="production-service-jwt-secret-value-with-at-least-32-bytes",
    )
    try:
        client = TestClient(app)
        allowed = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert allowed.status_code == 200

        denied = client.get(
            "/api/v1/superset/security-context/tenant-b",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert denied.status_code == 404
        legacy = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-API-Key": "production-service-api-key"},
        )
        assert legacy.status_code == 401
        assert "bearer" in legacy.json()["detail"].lower()
        tenant = db.query(Tenant).filter_by(slug="tenant-a").one()
        tenant.status = Status.suspended
        db.commit()
        stale = client.get(
            "/api/v1/superset/security-context/tenant-a",
            headers={"X-Control-Plane-Service-Token": f"Bearer {token}"},
        )
        assert stale.status_code == 404
    finally:
        db.close()
        app.dependency_overrides.clear()
