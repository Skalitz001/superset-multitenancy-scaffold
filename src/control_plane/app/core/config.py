from functools import lru_cache
import re
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from urllib.parse import urlsplit

from src.control_plane.app.core.tenant_routing import (
    normalize_tenant_base_domain,
    validate_tenant_proxy_container,
)


_MEMORY_LIMIT_REFERENCE = re.compile(r"^(?P<value>[1-9][0-9]*)(?P<unit>[kmgt]?)$", re.IGNORECASE)
_MEMORY_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}


def validate_tenant_memory_limit(value: str) -> str:
    normalized = value.strip().lower() if isinstance(value, str) else ""
    match = _MEMORY_LIMIT_REFERENCE.fullmatch(normalized)
    if not match:
        raise ValueError("TENANT_MEMORY_LIMIT must be an integer Docker memory limit such as 768m or 2g")
    size_bytes = int(match.group("value")) * _MEMORY_UNITS[match.group("unit")]
    if size_bytes < 128 * 1024**2 or size_bytes > 64 * 1024**3:
        raise ValueError("TENANT_MEMORY_LIMIT must be between 128m and 64g")
    return normalized


IMMUTABLE_IMAGE_REFERENCE = re.compile(r"^[^@\s]+@sha256:[0-9a-f]{64}$")


class Settings(BaseSettings):
    app_name: str = "Superset Multitenancy Control Plane"
    app_env: str = "development"
    max_request_body_bytes: int = Field(default=1048576, ge=1024, le=104857600)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_auth_requests: int = Field(default=20, ge=1, le=10000)
    rate_limit_credentials_requests: int = Field(default=10, ge=1, le=10000)
    rate_limit_provisioning_requests: int = Field(default=5, ge=1, le=10000)
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/superset_control_plane"
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    database_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    database_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400)
    database_connect_timeout_seconds: int = Field(default=10, ge=1, le=60)
    database_statement_timeout_ms: int = Field(default=30000, ge=100, le=300000)
    log_level: str = "INFO"
    log_dir: str = "./logs"
    trusted_proxy_cidrs: str = ""
    control_plane_api_key: str = "dev-control-plane-key"
    control_plane_service_api_key: str = ""
    control_plane_jwt_keys: str = ""
    control_plane_jwt_issuer: str = ""
    control_plane_jwt_audience: str = ""
    oidc_enabled: bool = False
    oidc_issuer_url: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid profile email"
    oidc_http_timeout_seconds: int = Field(default=5, ge=1, le=30)
    oidc_session_ttl_seconds: int = Field(default=3600, ge=300, le=28800)
    control_plane_service_jwt_keys: str = ""
    control_plane_service_jwt_issuer: str = ""
    control_plane_service_jwt_audience: str = "control-plane-service"
    control_plane_service_token_ttl_seconds: int = Field(default=900, ge=60, le=86400)
    secret_backend: str = "local"
    secret_encryption_key: str = "dev-secret-encryption-key-change-me"
    secret_encryption_key_version: int = Field(default=1, ge=1, le=1000000)
    secret_encryption_previous_keys: str = ""
    vault_addr: str = ""
    vault_token: str = ""
    vault_mount: str = "secret"
    vault_namespace: str = ""
    vault_timeout_seconds: int = Field(default=5, ge=1, le=30)
    tenant_superset_image: str = "superset-superset:latest"
    tenant_superset_version: str = ""
    tenant_superset_dev_root: str = "/home/desktop/superset"
    tenant_database_host: str = "superset-db-1"
    tenant_database_port: str = "5432"
    tenant_database_user: str = "superset"
    tenant_database_password: str = "superset"
    max_tenant_instances: int = Field(default=10, ge=1, le=100000)
    tenant_secret_env_dir: str = "/run/control-plane/tenant-secrets"
    tenant_runtime_root: str = ""
    tenant_base_domain: str = ""
    tenant_proxy_network: str = ""
    tenant_proxy_container: str = ""
    tenant_memory_limit: str = "2g"
    tenant_init_cpu_limit: float = Field(default=1.0, ge=0.1, le=8.0)
    tenant_cpu_limit: float = Field(default=2.0, ge=0.1, le=8.0)
    tenant_pids_limit: int = Field(default=512, ge=64, le=4096)
    tenant_redis_host: str = "superset-redis-1"
    tenant_redis_port: str = "6379"
    allowed_data_source_hosts: str = ""
    blocked_data_source_hosts: str = ""
    allowed_superset_hosts: str = ""
    allowed_private_superset_hosts: str = ""
    allowed_superset_ports: str = "443"
    provisioning_agent_socket: str = ""
    provisioning_agent_token: str = ""
    provisioning_agent_timeout_seconds: int = Field(default=20, ge=1, le=120)
    base_superset_auto_start: bool = True
    base_superset_compose_dir: str = "/home/desktop/superset"
    base_superset_compose_file: str = "docker-compose.yml"
    base_superset_services: str = "db redis"

    @model_validator(mode="after")
    def validate_production_settings(self):
        if self.app_env.lower() not in {"prod", "production"}:
            return self

        failures = []
        if self.control_plane_api_key in {"", "dev-control-plane-key"}:
            failures.append("CONTROL_PLANE_API_KEY must be set to a non-development value")
        if self.control_plane_service_api_key.strip():
            failures.append("CONTROL_PLANE_SERVICE_API_KEY must be unset in production")
        jwt_entries = [entry.strip() for entry in self.control_plane_jwt_keys.split(",") if entry.strip()]
        if not jwt_entries:
            failures.append("CONTROL_PLANE_JWT_KEYS must contain at least one signing key")
        else:
            for entry in jwt_entries:
                key_id, separator, secret = entry.partition(":")
                if not separator or not key_id or len(secret) < 32:
                    failures.append("CONTROL_PLANE_JWT_KEYS must use key-id:secret entries with 32-byte secrets")
                    break
        if not self.control_plane_jwt_issuer.strip():
            failures.append("CONTROL_PLANE_JWT_ISSUER must be configured in production")
        if not self.control_plane_jwt_audience.strip():
            failures.append("CONTROL_PLANE_JWT_AUDIENCE must be configured in production")
        if not self.oidc_enabled:
            failures.append("OIDC_ENABLED must be true in production")
        oidc_issuer = urlsplit(self.oidc_issuer_url)
        if (
            oidc_issuer.scheme != "https"
            or not oidc_issuer.netloc
            or oidc_issuer.username
            or oidc_issuer.password
            or oidc_issuer.query
            or oidc_issuer.fragment
            or oidc_issuer.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            failures.append("OIDC_ISSUER_URL must be a non-local HTTPS issuer without credentials, query, or fragment data")
        oidc_redirect = urlsplit(self.oidc_redirect_uri)
        if (
            oidc_redirect.scheme != "https"
            or not oidc_redirect.netloc
            or oidc_redirect.username
            or oidc_redirect.password
            or oidc_redirect.query
            or oidc_redirect.fragment
            or oidc_redirect.path != "/api/v1/auth/oidc/callback"
        ):
            failures.append("OIDC_REDIRECT_URI must be the public HTTPS /api/v1/auth/oidc/callback URL")
        if not self.oidc_client_id.strip():
            failures.append("OIDC_CLIENT_ID must be configured in production")
        if len(self.oidc_client_secret) < 16 or any(character in self.oidc_client_secret for character in "\r\n"):
            failures.append("OIDC_CLIENT_SECRET must contain at least 16 safe characters")
        oidc_scopes = {scope for scope in self.oidc_scopes.split() if scope}
        if "openid" not in oidc_scopes:
            failures.append("OIDC_SCOPES must include openid")
        service_jwt_entries = [entry.strip() for entry in self.control_plane_service_jwt_keys.split(",") if entry.strip()]
        if not service_jwt_entries:
            failures.append("CONTROL_PLANE_SERVICE_JWT_KEYS must contain at least one signing key")
        else:
            for entry in service_jwt_entries:
                key_id, separator, secret = entry.partition(":")
                if not separator or not key_id or len(secret) < 32:
                    failures.append("CONTROL_PLANE_SERVICE_JWT_KEYS must use key-id:secret entries with 32-byte secrets")
                    break
        if not self.control_plane_service_jwt_issuer.strip():
            failures.append("CONTROL_PLANE_SERVICE_JWT_ISSUER must be configured in production")
        if not self.control_plane_service_jwt_audience.strip():
            failures.append("CONTROL_PLANE_SERVICE_JWT_AUDIENCE must be configured in production")
        if self.control_plane_service_token_ttl_seconds > 3600:
            failures.append("CONTROL_PLANE_SERVICE_TOKEN_TTL_SECONDS must not exceed 3600 in production")
        if self.secret_backend.strip().lower() != "vault":
            failures.append("SECRET_BACKEND must be vault in production")
        vault_url = urlsplit(self.vault_addr)
        if (
            vault_url.scheme != "https"
            or not vault_url.netloc
            or vault_url.query
            or vault_url.fragment
        ):
            failures.append("VAULT_ADDR must be an HTTPS URL without query or fragment data")
        if not self.vault_token.strip():
            failures.append("VAULT_TOKEN must be set in production")
        if not self.vault_mount or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for character in self.vault_mount):
            failures.append("VAULT_MOUNT must contain only letters, numbers, underscores, and hyphens")
        try:
            database_url = make_url(self.database_url)
        except Exception:
            database_url = None
        if database_url is None or database_url.drivername != "postgresql+psycopg":
            failures.append("DATABASE_URL must use the postgresql+psycopg driver in production")
        elif database_url.host in {None, "localhost", "127.0.0.1", "::1"}:
            failures.append("DATABASE_URL must use a non-local production database host")
        elif database_url.username in {"postgres", "superset"} or database_url.password in {"postgres", "superset", "password"}:
            failures.append("DATABASE_URL must not use default database credentials")
        if self.tenant_database_password in {"", "superset", "postgres"}:
            failures.append("TENANT_DATABASE_PASSWORD must be set to a non-development value")
        if self.tenant_database_user.strip().lower() in {"", "superset", "postgres"}:
            failures.append("TENANT_DATABASE_USER must be a dedicated non-development provisioning account")
        if self.base_superset_auto_start:
            failures.append("BASE_SUPERSET_AUTO_START must be disabled in production")
        if not IMMUTABLE_IMAGE_REFERENCE.fullmatch(self.tenant_superset_image.strip()):
            failures.append("TENANT_SUPERSET_IMAGE must use an immutable sha256 digest in production")
        if not self.tenant_superset_version.strip():
            failures.append("TENANT_SUPERSET_VERSION must identify the deployed Superset application version")
        if not self.allowed_data_source_hosts.strip():
            failures.append("ALLOWED_DATA_SOURCE_HOSTS must define production data-source destinations")
        if not self.allowed_superset_hosts.strip():
            failures.append("ALLOWED_SUPERSET_HOSTS must define production Superset destinations")
        if not self.trusted_proxy_cidrs.strip():
            failures.append("TRUSTED_PROXY_CIDRS must identify production reverse-proxy networks")
        else:
            try:
                from ipaddress import ip_network

                for cidr in self.trusted_proxy_cidrs.split(","):
                    if cidr.strip():
                        ip_network(cidr.strip(), strict=False)
            except ValueError:
                failures.append("TRUSTED_PROXY_CIDRS must contain valid CIDR networks")
        if not self.provisioning_agent_socket.strip().startswith("/") or any(
            character in self.provisioning_agent_socket for character in "\r\n"
        ):
            failures.append("PROVISIONING_AGENT_SOCKET must be an absolute private Unix-socket path")
        if len(self.provisioning_agent_token) < 32 or any(
            character in self.provisioning_agent_token for character in "\r\n"
        ):
            failures.append("PROVISIONING_AGENT_TOKEN must contain at least 32 safe characters")
        if not self.tenant_runtime_root.strip().startswith("/") or any(
            character in self.tenant_runtime_root for character in "\r\n"
        ):
            failures.append("TENANT_RUNTIME_ROOT must be an absolute private path outside the source checkout")
        try:
            self.tenant_memory_limit = validate_tenant_memory_limit(self.tenant_memory_limit)
        except ValueError as exc:
            failures.append(str(exc))
        try:
            normalize_tenant_base_domain(self.tenant_base_domain)
        except ValueError as exc:
            failures.append(str(exc))
        try:
            validate_tenant_proxy_container(self.tenant_proxy_container)
        except ValueError as exc:
            failures.append(str(exc))
        try:
            ports = {int(value.strip()) for value in self.allowed_superset_ports.split(",") if value.strip()}
        except ValueError:
            ports = set()
        if not ports or any(port < 1 or port > 65535 for port in ports):
            failures.append("ALLOWED_SUPERSET_PORTS must contain valid TCP ports")
        if failures:
            raise ValueError("Production configuration is unsafe: " + "; ".join(failures))
        return self

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    return Settings()
