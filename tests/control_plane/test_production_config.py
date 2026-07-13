import pytest

from src.control_plane.app.core.config import Settings


def test_production_settings_reject_development_defaults():
    with pytest.raises(ValueError) as exc:
        Settings(app_env="production")

    message = str(exc.value)
    assert "CONTROL_PLANE_API_KEY" in message
    assert "SECRET_ENCRYPTION_KEY" in message
    assert "TENANT_DATABASE_PASSWORD" in message
    assert "BASE_SUPERSET_AUTO_START" in message
    assert "TENANT_SUPERSET_IMAGE" in message
    assert "ALLOWED_SUPERSET_HOSTS" in message


def test_production_settings_accept_non_development_values():
    settings = Settings(
        app_env="production",
        control_plane_api_key="prod-control-plane-key",
        secret_encryption_key="prod-secret-encryption-key",
        tenant_database_password="tenant-db-password",
        tenant_superset_image="registry.example/superset:2026.07.03",
        base_superset_auto_start=False,
        allowed_superset_hosts="*.superset.example.com",
    )

    assert settings.app_env == "production"
