from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.control_plane.app.db.session import Base, get_db
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import PlatformRole, Tenant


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
