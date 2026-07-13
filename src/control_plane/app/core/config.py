from functools import lru_cache
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Superset Multitenancy Control Plane"
    app_env: str = "development"
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/superset_control_plane"
    log_level: str = "INFO"
    log_dir: str = "./logs"
    control_plane_api_key: str = "dev-control-plane-key"
    secret_encryption_key: str = "dev-secret-encryption-key-change-me"
    tenant_superset_image: str = "superset-superset:latest"
    tenant_superset_dev_root: str = "/home/desktop/superset"
    tenant_database_host: str = "superset-db-1"
    tenant_database_port: str = "5432"
    tenant_database_user: str = "superset"
    tenant_database_password: str = "superset"
    tenant_redis_host: str = "superset-redis-1"
    tenant_redis_port: str = "6379"
    allowed_data_source_hosts: str = ""
    blocked_data_source_hosts: str = ""
    allowed_superset_hosts: str = ""
    allowed_private_superset_hosts: str = ""
    allowed_superset_ports: str = "443"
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
        if self.secret_encryption_key in {"", "dev-secret-encryption-key-change-me"}:
            failures.append("SECRET_ENCRYPTION_KEY must be set to a non-development value")
        if self.tenant_database_password in {"", "superset", "postgres"}:
            failures.append("TENANT_DATABASE_PASSWORD must be set to a non-development value")
        if self.base_superset_auto_start:
            failures.append("BASE_SUPERSET_AUTO_START must be disabled in production")
        if self.tenant_superset_image.endswith(":latest"):
            failures.append("TENANT_SUPERSET_IMAGE must be pinned to an immutable production tag")
        if not self.allowed_superset_hosts.strip():
            failures.append("ALLOWED_SUPERSET_HOSTS must define production Superset destinations")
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
