import pytest

from src.control_plane.app.core.config import Settings, validate_tenant_memory_limit


def test_tenant_memory_quota_is_bounded_and_normalized():
    assert validate_tenant_memory_limit("768M") == "768m"
    with pytest.raises(ValueError, match="TENANT_MEMORY_LIMIT"):
        validate_tenant_memory_limit("64m")
    with pytest.raises(ValueError, match="TENANT_MEMORY_LIMIT"):
        validate_tenant_memory_limit("65g")


def test_production_settings_reject_development_defaults():
    with pytest.raises(ValueError) as exc:
        Settings(app_env="production")

    message = str(exc.value)
    assert "CONTROL_PLANE_API_KEY" in message
    assert "SECRET_BACKEND" in message
    assert "VAULT_ADDR" in message
    assert "VAULT_TOKEN" in message
    assert "TENANT_DATABASE_PASSWORD" in message
    assert "TENANT_DATABASE_USER" in message
    assert "BASE_SUPERSET_AUTO_START" in message
    assert "TENANT_SUPERSET_IMAGE" in message
    assert "ALLOWED_SUPERSET_HOSTS" in message
    assert "ALLOWED_DATA_SOURCE_HOSTS" in message
    assert "DATABASE_URL" in message
    assert "TENANT_SUPERSET_VERSION" in message
    assert "PROVISIONING_AGENT_SOCKET" in message
    assert "PROVISIONING_AGENT_TOKEN" in message
    assert "TENANT_RUNTIME_ROOT" in message
    assert "TENANT_BASE_DOMAIN" in message
    assert "TENANT_PROXY_CONTAINER" in message
    assert "OIDC_ENABLED" in message
    assert "OIDC_ISSUER_URL" in message
    assert "OIDC_CLIENT_ID" in message
    assert "OIDC_CLIENT_SECRET" in message
    assert "OIDC_REDIRECT_URI" in message


def test_production_settings_accept_non_development_values():
    settings = Settings(
        app_env="production",
        database_url="postgresql+psycopg://control:strong-password@control-plane-db:5432/control",
        control_plane_api_key="prod-control-plane-key",
        control_plane_jwt_keys="active:production-jwt-secret-value-with-at-least-32-bytes",
        control_plane_jwt_issuer="https://issuer.example.com",
        control_plane_jwt_audience="control-plane",
        oidc_enabled=True,
        oidc_issuer_url="https://idp.example.com",
        oidc_client_id="control-plane-browser",
        oidc_client_secret="production-oidc-client-secret",
        oidc_redirect_uri="https://control.example.com/api/v1/auth/oidc/callback",
        control_plane_service_jwt_keys="active:production-service-jwt-secret-value-with-at-least-32-bytes",
        control_plane_service_jwt_issuer="https://service-issuer.example.com",
        control_plane_service_jwt_audience="control-plane-service",
        secret_backend="vault",
        vault_addr="https://vault.example.com",
        vault_token="prod-vault-token",
        tenant_database_user="control-provisioner",
        tenant_database_password="tenant-db-password",
        tenant_superset_image="registry.example/superset@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        base_superset_auto_start=False,
        allowed_superset_hosts="*.superset.example.com",
        allowed_data_source_hosts="warehouse.example.com",
        trusted_proxy_cidrs="10.0.0.0/8",
        provisioning_agent_socket="/run/provisioning-agent/agent.sock",
        provisioning_agent_token="agent-token-value-with-at-least-32-characters",
        tenant_runtime_root="/var/lib/control-plane/tenants",
        tenant_base_domain="superset.example.com",
        tenant_proxy_container="superset-control-plane-production-proxy",
        tenant_superset_version="3.1.0",
    )

    assert settings.app_env == "production"


def test_production_settings_reject_legacy_service_api_key():
    with pytest.raises(ValueError, match="CONTROL_PLANE_SERVICE_API_KEY must be unset"):
        Settings(
            app_env="production",
            database_url="postgresql+psycopg://control:strong-password@control-plane-db:5432/control",
            control_plane_api_key="prod-control-plane-key",
            control_plane_service_api_key="legacy-service-api-key",
            control_plane_jwt_keys="active:production-jwt-secret-value-with-at-least-32-bytes",
            control_plane_jwt_issuer="https://issuer.example.com",
            control_plane_jwt_audience="control-plane",
            control_plane_service_jwt_keys="active:production-service-jwt-secret-value-with-at-least-32-bytes",
            control_plane_service_jwt_issuer="https://service-issuer.example.com",
            control_plane_service_jwt_audience="control-plane-service",
            secret_backend="vault",
            vault_addr="https://vault.example.com",
            vault_token="prod-vault-token",
            tenant_database_user="control-provisioner",
        tenant_database_password="tenant-db-password",
            tenant_superset_image="registry.example/superset@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            base_superset_auto_start=False,
            allowed_superset_hosts="*.superset.example.com",
            allowed_data_source_hosts="warehouse.example.com",
            trusted_proxy_cidrs="10.0.0.0/8",
            provisioning_agent_socket="/run/provisioning-agent/agent.sock",
            provisioning_agent_token="agent-token-value-with-at-least-32-characters",
            tenant_runtime_root="/var/lib/control-plane/tenants",
            tenant_base_domain="superset.example.com",
            tenant_proxy_container="superset-control-plane-production-proxy",
            tenant_superset_version="3.1.0",
        )


@pytest.mark.parametrize(
    "database_url",
    [
        "sqlite:///control.db",
        "postgresql+asyncpg://control:strong-password@control-plane-db:5432/control",
        "postgresql+psycopg://control:strong-password@localhost:5432/control",
        "postgresql+psycopg://postgres:strong-password@control-plane-db:5432/control",
        "postgresql+psycopg://control:postgres@control-plane-db:5432/control",
    ],
)
def test_production_settings_reject_unsafe_database_urls(database_url):
    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings(
            app_env="production",
            database_url=database_url,
            control_plane_api_key="prod-control-plane-key",
            control_plane_jwt_keys="active:production-jwt-secret-value-with-at-least-32-bytes",
            control_plane_jwt_issuer="https://issuer.example.com",
            control_plane_jwt_audience="control-plane",
            control_plane_service_jwt_keys="active:production-service-jwt-secret-value-with-at-least-32-bytes",
            control_plane_service_jwt_issuer="https://service-issuer.example.com",
            control_plane_service_jwt_audience="control-plane-service",
            secret_backend="vault",
            vault_addr="https://vault.example.com",
            vault_token="prod-vault-token",
            tenant_database_user="control-provisioner",
        tenant_database_password="tenant-db-password",
            tenant_superset_image="registry.example/superset@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
            base_superset_auto_start=False,
            allowed_superset_hosts="*.superset.example.com",
            allowed_data_source_hosts="warehouse.example.com",
            trusted_proxy_cidrs="10.0.0.0/8",
        )
