from fastapi.testclient import TestClient

from src.control_plane.app.main import app


def test_admin_portal_serves_static_shell():
    client = TestClient(app)
    response = client.get("/admin")
    assert response.status_code == 200
    assert "Multitenancy Control Plane" in response.text
    assert "/static/admin/app.js" in response.text
    assert "launchAccessForm" in response.text
    assert "Create Login &amp; Launch Link" in response.text
    assert "Active / Total People" in response.text
    assert "Admin connection" not in response.text
