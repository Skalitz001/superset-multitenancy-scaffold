from types import SimpleNamespace
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from src.control_plane.app.api import routes
from src.control_plane.app.main import app
from src.control_plane.app.models.entities import SupersetInstance


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("post", "/api/v1/provisioning/dry-run", {"tenant_slug": "tenant", "deployment_type": "docker"}),
        ("post", "/api/v1/superset/health", {"base_url": "https://tenant.example.com"}),
        (
            "post",
            "/api/v1/superset/login-probe",
            {"base_url": "https://tenant.example.com", "username": "admin", "password": "secret"},
        ),
        (
            "post",
            "/api/v1/superset/admin-probe",
            {"base_url": "https://tenant.example.com", "username": "admin", "password": "secret"},
        ),
        (
            "post",
            "/api/v1/superset/sync-role-permissions-local",
            {"instance_id": 1, "source_role_name": "Gamma", "target_role_name": "Tenant"},
        ),
        ("post", "/api/v1/provisioning/prepare-local", {"tenant_id": 1, "port": 8088}),
        ("get", "/api/v1/instances/1/containers", None),
    ],
)
def test_development_routes_are_not_available_in_production(monkeypatch, method, path, payload):
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(app_env="production"))
    client = TestClient(app)

    response = client.request(method, path, json=payload)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not found"}


def test_development_routes_are_hidden_from_openapi():
    schema = app.openapi()
    paths = schema["paths"]

    assert "/api/v1/provisioning/dry-run" not in paths
    assert "/api/v1/superset/health" not in paths
    assert "/api/v1/superset/login-probe" not in paths
    assert "/api/v1/superset/admin-probe" not in paths
    assert "/api/v1/superset/sync-role-permissions-local" not in paths
    assert "/api/v1/provisioning/prepare-local" not in paths
    assert "/api/v1/instances/{instance_id}/containers" not in paths


def test_production_does_not_recover_admin_password_from_compose(monkeypatch):
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(app_env="production"))
    db = mock.Mock()
    instance = SupersetInstance(id=1, tenant_id=1, deployment_type="docker", url="https://tenant.example.com")

    routes.ensure_saved_docker_admin_secret(db, instance, actor_user_id=1)

    db.query.assert_not_called()
