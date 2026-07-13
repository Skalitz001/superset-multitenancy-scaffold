from fastapi.testclient import TestClient

from src.control_plane.app.main import app, settings


def test_control_plane_sets_browser_security_headers(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "development")

    response = TestClient(app).get("/healthz")

    assert response.status_code == 200
    assert response.headers["content-security-policy"].startswith("default-src 'self'")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["permissions-policy"] == "camera=(), geolocation=(), microphone=(), payment=()"
    assert "strict-transport-security" not in response.headers


def test_control_plane_adds_hsts_only_in_production(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")

    response = TestClient(app).get("/healthz")

    assert response.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
