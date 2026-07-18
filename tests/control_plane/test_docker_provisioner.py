import importlib.util
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
import pytest
import yaml

from src.control_plane.app.core.config import get_settings
from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner

@pytest.fixture(autouse=True)
def configured_base_superset(monkeypatch, tmp_path):
    compose_dir = tmp_path / "base-superset"
    compose_dir.mkdir()
    (compose_dir / "docker-compose.yml").write_text("services: {}")
    monkeypatch.setenv("BASE_SUPERSET_COMPOSE_DIR", str(compose_dir))
    get_settings.cache_clear()
    yield compose_dir
    get_settings.cache_clear()

@pytest.fixture
def temp_template_dir(tmp_path):
    # Create temporary templates for testing rendering
    infra_dir = tmp_path / "infra" / "docker"
    infra_dir.mkdir(parents=True)
    
    # Write mock templates
    compose_tpl = (
        "version: '3.8'\n"
        "services:\n"
        "  superset-{{ tenant_slug }}:\n"
        "    container_name: superset-{{ tenant_slug }}\n"
        "    ports: [\"{{ port }}:8088\"]\n"
        "  superset-{{ tenant_slug }}-init:\n"
        "    container_name: superset-{{ tenant_slug }}-init\n"
        "    command: \"{{ admin_password }}\"\n"
    )
    (infra_dir / "docker-compose.tenant.yml.j2").write_text(compose_tpl)
    
    config_tpl = (
        "SECRET_KEY = \"{{ secret_key }}\"\n"
        "REDIS_DB = {{ redis_db }}\n"
    )
    (infra_dir / "tenant_superset_config.py.j2").write_text(config_tpl)
    
    return infra_dir

def test_get_safe_db_name():
    provisioner = DockerProvisioner()
    assert provisioner._get_safe_db_name("tenant-a") == "superset_tenant_a"
    assert provisioner._get_safe_db_name("Tenant-B-123") == "superset_tenant_b_123"
    with pytest.raises(ValueError):
        # Unsafe slug empty or containing only symbols
        provisioner._get_safe_db_name("---")

@mock.patch("subprocess.run")
def test_create_database_if_not_exists_already_exists(mock_run):
    # Mocking check query returning "1" (database exists)
    mock_run.return_value = mock.Mock(stdout="1\n", returncode=0)
    
    provisioner = DockerProvisioner()
    provisioner.create_database_if_not_exists("superset_tenant_a")
    
    # subprocess.run should only be called once to check database existence
    assert mock_run.call_count == 1
    args, kwargs = mock_run.call_args
    assert "SELECT 1 FROM pg_database WHERE datname = 'superset_tenant_a';" in args[0]

@mock.patch("subprocess.run")
def test_create_database_if_not_exists_creates_db(mock_run):
    # Mocking check query returning "" (database does not exist)
    # First call: check database, returns empty stdout
    # Second call: create database, returns success
    mock_run.side_effect = [
        mock.Mock(stdout="", returncode=0),
        mock.Mock(stdout="", returncode=0)
    ]
    
    provisioner = DockerProvisioner()
    provisioner.create_database_if_not_exists("superset_tenant_a")
    
    assert mock_run.call_count == 2
    
    # Verify first call (check database)
    first_call_args = mock_run.call_args_list[0][0][0]
    assert "SELECT 1 FROM pg_database WHERE datname = 'superset_tenant_a';" in first_call_args
    
    # Verify second call (create database)
    second_call_args = mock_run.call_args_list[1][0][0]
    assert "CREATE DATABASE superset_tenant_a;" in second_call_args

@mock.patch("subprocess.run")
def test_ensure_base_services_running_starts_configured_shared_services(mock_run, configured_base_superset):
    provisioner = DockerProvisioner()
    provisioner.ensure_base_services_running()

    args = mock_run.call_args[0][0]
    assert args[:4] == ["docker", "compose", "-f", str(configured_base_superset / "docker-compose.yml")]
    assert args[-4:] == ["up", "-d", "db", "redis"]
    assert mock_run.call_args.kwargs["cwd"] == str(configured_base_superset)


@mock.patch("subprocess.run")
def test_provision_renders_and_runs_compose(mock_run, temp_template_dir):
    # Mock psql and docker compose runs
    mock_run.return_value = mock.Mock(stdout="1\n", returncode=0)
    
    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    result = provisioner.provision(
        tenant_slug="test-tenant",
        port=9090,
        redis_db=5,
        secret_key="mysecret",
        admin_password="mypassword"
    )
    
    # Check returned paths and values
    tenant_dir = temp_template_dir / "tenants" / "test-tenant"
    assert result["compose_file"] == str(tenant_dir / "docker-compose.yml")
    assert result["config_file"] == str(tenant_dir / "superset_config.py")
    assert result["metadata_db"] == "superset_test_tenant"
    assert result["superset_secret_key"] == "mysecret"
    assert result["admin_password"] == "mypassword"
    assert tenant_dir.stat().st_mode & 0o777 == 0o700
    assert Path(result["compose_file"]).stat().st_mode & 0o777 == 0o600
    assert Path(result["config_file"]).stat().st_mode & 0o777 == 0o600
    
    # Check rendered docker-compose file content
    compose_content = Path(result["compose_file"]).read_text()
    assert "superset-test-tenant" in compose_content
    assert "9090:8088" in compose_content
    assert "mypassword" in compose_content
    
    # Check rendered superset_config file content
    config_content = Path(result["config_file"]).read_text()
    assert "SECRET_KEY = \"mysecret\"" in config_content
    assert "REDIS_DB = 5" in config_content
    
    # Verify subprocess.run calls
    # Call 1: base Superset db/redis startup
    # Call 2: psql check db existence
    # Call 3: tenant docker compose up -d
    assert mock_run.call_count == 3
    base_up_args = mock_run.call_args_list[0][0][0]
    assert base_up_args[-4:] == ["up", "-d", "db", "redis"]
    compose_up_args = mock_run.call_args_list[2][0][0]
    assert "docker" in compose_up_args
    assert "compose" in compose_up_args
    assert "-p" in compose_up_args
    assert "superset-test-tenant" in compose_up_args
    assert "up" in compose_up_args
    assert "-d" in compose_up_args

@mock.patch("subprocess.run")
def test_provision_renders_runtime_defaults_for_local_docker_stack(mock_run, monkeypatch, tmp_path):
    mock_run.return_value = mock.Mock(stdout="1\n", returncode=0)
    monkeypatch.setenv("TENANT_SUPERSET_IMAGE", "superset-superset:latest")
    monkeypatch.setenv("TENANT_SUPERSET_DEV_ROOT", "/tmp/superset-dev")
    monkeypatch.setenv("TENANT_DATABASE_USER", "superset")
    monkeypatch.setenv("TENANT_DATABASE_PASSWORD", "superset")

    template_dir = tmp_path / "docker"
    template_dir.mkdir()
    shutil.copy(Path("infra/docker/docker-compose.tenant.yml.j2"), template_dir)
    shutil.copy(Path("infra/docker/tenant_superset_config.py.j2"), template_dir)

    from src.control_plane.app.core.config import get_settings

    get_settings.cache_clear()
    try:
        provisioner = DockerProvisioner(template_dir=template_dir)
        result = provisioner.provision(
            tenant_slug="tenant-local",
            port=8091,
            redis_db=3,
            secret_key="mysecret",
            admin_password="mypassword",
        )
    finally:
        get_settings.cache_clear()

    compose_content = Path(result["compose_file"]).read_text()
    config_content = Path(result["config_file"]).read_text()
    assert 'image: "superset-superset:latest"' in compose_content
    assert "8091:8088" in compose_content
    assert "superset-tenant-local-home:/app/superset_home" in compose_content
    assert "/tmp/superset-dev/superset:/app/superset" in compose_content
    assert "/tmp/superset-dev/docker/pythonpath_dev/control_plane_security.py:/app/pythonpath/control_plane_security.py" in compose_content
    assert "/tmp/superset-dev/superset-frontend:/app/superset-frontend" in compose_content
    assert 'host.docker.internal:host-gateway' in compose_content
    assert '["/app/docker/docker-bootstrap.sh", "app"]' in compose_content
    assert 'DEV_MODE: "true"' in compose_content
    assert "REDIS_HOST" in compose_content
    assert "restart: always" not in compose_content
    assert compose_content.count('restart: "no"') == 3
    assert "superset fab create-admin --username admin" in compose_content
    assert "superset fab reset-password --username admin --password mypassword" in compose_content
    assert "postgresql+psycopg2://superset:superset@superset-db-1:5432/superset_tenant_local" in config_content
    assert 'REDIS_HOST = os.environ.get("REDIS_HOST", "superset-redis-1")' in config_content


@mock.patch("subprocess.run")
def test_production_provisioning_keeps_secrets_in_external_env_file(mock_run, monkeypatch, tmp_path):
    mock_run.return_value = mock.Mock(stdout="1\n", returncode=0)
    secret_dir = tmp_path / "runtime-secrets"
    secret_dir.mkdir()
    secret_values = {
        "SUPERSET_SECRET_KEY": "external-superset-secret-0001",
        "SUPERSET_GUEST_TOKEN_JWT_SECRET": "external-guest-secret-0001",
        "SUPERSET_METADATA_DATABASE_URI": "postgresql+psycopg2://tenant:external-db-password@db:5432/superset_tenant_prod",
        "CONTROL_PLANE_SERVICE_TOKEN": "service-token-value-with-at-least-32-characters",
        "SUPERSET_ADMIN_PASSWORD": "provided-admin-password",
    }
    (secret_dir / "tenant-prod.env").write_text(
        "\n".join(f"{name}={value}" for name, value in secret_values.items()) + "\n"
    )
    (secret_dir / "tenant-prod.env").chmod(0o600)

    template_dir = tmp_path / "docker"
    template_dir.mkdir()
    shutil.copy(Path("infra/docker/docker-compose.tenant.yml.j2"), template_dir)
    shutil.copy(Path("infra/docker/tenant_superset_config.py.j2"), template_dir)
    digest = "registry.example/superset@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://control:strong-password@control-plane-db:5432/control")
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "production-control-plane-key")
    monkeypatch.setenv("CONTROL_PLANE_JWT_KEYS", "active:production-jwt-secret-value-with-at-least-32-bytes")
    monkeypatch.setenv("CONTROL_PLANE_JWT_ISSUER", "https://issuer.example.com")
    monkeypatch.setenv("CONTROL_PLANE_JWT_AUDIENCE", "control-plane")
    monkeypatch.setenv("OIDC_ENABLED", "true")
    monkeypatch.setenv("OIDC_ISSUER_URL", "https://idp.example.com")
    monkeypatch.setenv("OIDC_CLIENT_ID", "control-plane-browser")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "production-oidc-client-secret")
    monkeypatch.setenv("OIDC_REDIRECT_URI", "https://control.example.com/api/v1/auth/oidc/callback")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_JWT_KEYS", "active:production-service-jwt-secret-value-with-at-least-32-bytes")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_JWT_ISSUER", "https://service-issuer.example.com")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_JWT_AUDIENCE", "control-plane-service")
    monkeypatch.setenv("SECRET_BACKEND", "vault")
    monkeypatch.setenv("VAULT_ADDR", "https://vault.example.com")
    monkeypatch.setenv("VAULT_TOKEN", "production-vault-token")
    monkeypatch.setenv("TENANT_DATABASE_USER", "control-provisioner")
    monkeypatch.setenv("TENANT_DATABASE_PASSWORD", "production-tenant-db-password")
    monkeypatch.setenv("TENANT_SUPERSET_IMAGE", digest)
    monkeypatch.setenv("TENANT_SUPERSET_VERSION", "3.1.0")
    monkeypatch.setenv("BASE_SUPERSET_AUTO_START", "false")
    monkeypatch.setenv("ALLOWED_SUPERSET_HOSTS", "*.superset.example.com")
    monkeypatch.setenv("ALLOWED_DATA_SOURCE_HOSTS", "warehouse.example.com")
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", "10.0.0.0/8")
    monkeypatch.setenv("PROVISIONING_AGENT_SOCKET", "/run/provisioning-agent/agent.sock")
    monkeypatch.setenv("PROVISIONING_AGENT_TOKEN", "agent-token-value-with-at-least-32-characters")
    monkeypatch.setenv("TENANT_SECRET_ENV_DIR", str(secret_dir))
    runtime_root = tmp_path / "tenant-runtime"
    monkeypatch.setenv("TENANT_RUNTIME_ROOT", str(runtime_root))
    monkeypatch.setenv("TENANT_BASE_DOMAIN", "superset.example.com")
    monkeypatch.setenv("TENANT_PROXY_CONTAINER", "superset-control-plane-production-proxy")
    get_settings.cache_clear()
    try:
        provisioner = DockerProvisioner(template_dir=template_dir, allow_agent_delegation=False)
        result = provisioner.provision(
            tenant_slug="tenant-prod",
            port=8093,
            redis_db=2,
            admin_password=secret_values["SUPERSET_ADMIN_PASSWORD"],
            instance_id=42,
        )
    finally:
        get_settings.cache_clear()

    compose_content = Path(result["compose_file"]).read_text()
    config_content = Path(result["config_file"]).read_text()

    rendered_compose = yaml.safe_load(compose_content)

    assert "ports" not in rendered_compose["services"]["superset-tenant-prod"]
    assert rendered_compose["networks"]["tenant-private"]["name"] == "superset-tenant-tenant-prod"
    assert "superset-shared" not in rendered_compose["networks"]
    assert result["url"] == "https://tenant-prod.superset.example.com"
    assert set(rendered_compose["services"]) == {
        "superset-tenant-prod-init",
        "superset-tenant-prod",
        "superset-tenant-prod-worker",
    }
    for service in rendered_compose["services"].values():
        assert service["user"] == "superset"
        assert service["read_only"] is True
        assert service["tmpfs"] == ["/tmp"]
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]
        assert service["pids_limit"] == 512
        assert service["mem_limit"] == "2g"
        assert service["stop_grace_period"] == "30s"
        assert service["ulimits"]["nofile"] == {"soft": 65536, "hard": 65536}
        assert service["logging"] == {
            "driver": "json-file",
            "options": {"max-size": "10m", "max-file": "5"},
        }
    assert rendered_compose["services"]["superset-tenant-prod-init"]["cpus"] == 1.0
    assert rendered_compose["services"]["superset-tenant-prod"]["cpus"] == 2.0
    assert rendered_compose["services"]["superset-tenant-prod-worker"]["cpus"] == 2.0
    assert rendered_compose["services"]["superset-tenant-prod-init"]["restart"] == "no"
    assert rendered_compose["services"]["superset-tenant-prod"]["restart"] == "unless-stopped"
    assert rendered_compose["services"]["superset-tenant-prod-worker"]["restart"] == "unless-stopped"
    assert rendered_compose["services"]["superset-tenant-prod"]["depends_on"]["superset-tenant-prod-init"]["condition"] == "service_completed_successfully"
    assert rendered_compose["services"]["superset-tenant-prod"]["healthcheck"]["retries"] == 5
    assert rendered_compose["services"]["superset-tenant-prod-worker"]["healthcheck"]["disable"] is True
    assert f'- "{secret_dir / "tenant-prod.env"}"' in compose_content
    assert 'DEV_MODE: "false"' in compose_content
    assert 'DEV_MODE: "true"' not in compose_content
    assert "host.docker.internal" not in compose_content
    assert Path(result["compose_file"]).parent == runtime_root / "tenant-prod"
    assert Path(result["compose_file"]).parent.stat().st_mode & 0o777 == 0o700
    assert not (template_dir / "tenants").exists()
    assert "/superset:/app/superset" not in compose_content
    assert "SUPERSET_SECRET_KEY:" not in compose_content
    assert "SUPERSET_METADATA_DATABASE_URI:" not in compose_content
    assert "CONTROL_PLANE_API_KEY:" not in compose_content
    assert "CONTROL_PLANE_SERVICE_API_KEY:" not in compose_content
    assert "CONTROL_PLANE_INSTANCE_ID: \"42\"" in compose_content
    assert 'os.environ["SUPERSET_METADATA_DATABASE_URI"]' in config_content
    assert 'tenant_queue = "tenant-prod_default"' in config_content
    assert 'tenant_broker_key_prefix = "tenant-prod:broker:"' in config_content
    assert 'tenant_result_key_prefix = "tenant-prod:result:"' in config_content
    assert 'task_routes = {"*": {"queue": tenant_queue, "routing_key": tenant_queue}}' in config_content
    assert result["superset_secret_key"] is None
    assert result["admin_password"] == secret_values["SUPERSET_ADMIN_PASSWORD"]
    for secret_value in secret_values.values():
        assert secret_value not in compose_content
        assert secret_value not in config_content


def test_tenant_configs_use_distinct_celery_namespaces(tmp_path):
    from jinja2 import Environment, FileSystemLoader

    template = Environment(loader=FileSystemLoader("infra/docker")).get_template("tenant_superset_config.py.j2")
    first = template.render(tenant_slug="tenant-a", production=True, redis_db=2)
    second = template.render(tenant_slug="tenant-b", production=True, redis_db=2)

    assert "tenant_queue = \"tenant-a_default\"" in first
    assert "tenant_queue = \"tenant-b_default\"" in second
    assert "tenant_broker_key_prefix = \"tenant-b:broker:\"" not in first
    assert "tenant_result_key_prefix = \"tenant-a:result:\"" not in second


def test_production_provisioning_requires_registered_instance_id(tmp_path):
    provisioner = DockerProvisioner.__new__(DockerProvisioner)
    provisioner.settings = mock.Mock(app_env="production")

    with pytest.raises(RuntimeError, match="registered instance ID"):
        provisioner.provision(tenant_slug="tenant-prod", port=8090, redis_db=2)


def test_production_runtime_root_cannot_be_the_source_checkout(tmp_path):
    provisioner = DockerProvisioner.__new__(DockerProvisioner)
    provisioner.settings = mock.Mock(app_env="production", tenant_runtime_root=str(Path.cwd()))
    provisioner.template_dir = tmp_path / "templates"

    with pytest.raises(RuntimeError, match="outside the source checkout"):
        provisioner._tenant_dir_and_compose_file("tenant-prod")

def _render_production_tenant_config(tmp_path):
    template_dir = tmp_path / "docker"
    template_dir.mkdir()
    shutil.copy(Path("infra/docker/tenant_superset_config.py.j2"), template_dir)
    from jinja2 import Environment, FileSystemLoader

    return Environment(loader=FileSystemLoader(str(template_dir))).get_template(
        "tenant_superset_config.py.j2"
    ).render(tenant_slug="tenant-prod", production=True, redis_db=2)


def _set_production_control_plane_env(monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_URL", "http://control-plane:8080")
    monkeypatch.setenv("CONTROL_PLANE_TENANT_SLUG", "tenant-prod")
    monkeypatch.setenv("CONTROL_PLANE_INSTANCE_ID", "42")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_TOKEN", "service-token-value-with-at-least-32-characters")


def test_production_tenant_config_fails_closed_when_security_manager_is_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SUPERSET_SECRET_KEY", "s" * 40)
    monkeypatch.setenv("SUPERSET_GUEST_TOKEN_JWT_SECRET", "g" * 40)
    monkeypatch.setenv(
        "SUPERSET_METADATA_DATABASE_URI",
        "postgresql+psycopg2://tenant:strong-password@metadata-db:5432/superset_tenant",
    )
    monkeypatch.setenv("ENABLE_CONTROL_PLANE_SECURITY_MANAGER", "true")
    _set_production_control_plane_env(monkeypatch)
    monkeypatch.setitem(sys.modules, "control_plane_security", None)

    rendered = _render_production_tenant_config(tmp_path)
    with pytest.raises(RuntimeError, match="control_plane_security module is required"):
        exec(compile(rendered, "tenant_superset_config.py", "exec"), {"__name__": "superset_config"})


def test_production_tenant_config_fails_closed_when_security_context_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SUPERSET_SECRET_KEY", "s" * 40)
    monkeypatch.setenv("SUPERSET_GUEST_TOKEN_JWT_SECRET", "g" * 40)
    monkeypatch.setenv("SUPERSET_METADATA_DATABASE_URI", "postgresql+psycopg2://tenant:strong-password@metadata-db:5432/superset_tenant")
    monkeypatch.setenv("ENABLE_CONTROL_PLANE_SECURITY_MANAGER", "true")
    _set_production_control_plane_env(monkeypatch)
    security_module = types.ModuleType("control_plane_security")
    security_module.ControlPlaneSecurityManager = type("ControlPlaneSecurityManager", (), {})
    security_module.role_mapping_from_context = lambda: {}
    security_module.load_control_plane_security_context = lambda: {}
    monkeypatch.setitem(sys.modules, "control_plane_security", security_module)

    rendered = _render_production_tenant_config(tmp_path)
    with pytest.raises(RuntimeError, match="tenant binding is invalid"):
        exec(compile(rendered, "tenant_superset_config.py", "exec"), {"__name__": "superset_config"})


def test_production_tenant_config_cannot_disable_security_manager(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SUPERSET_SECRET_KEY", "s" * 40)
    monkeypatch.setenv("SUPERSET_GUEST_TOKEN_JWT_SECRET", "g" * 40)
    monkeypatch.setenv(
        "SUPERSET_METADATA_DATABASE_URI",
        "postgresql+psycopg2://tenant:strong-password@metadata-db:5432/superset_tenant",
    )
    monkeypatch.setenv("ENABLE_CONTROL_PLANE_SECURITY_MANAGER", "false")

    rendered = _render_production_tenant_config(tmp_path)
    with pytest.raises(RuntimeError, match="must remain enabled"):
        exec(compile(rendered, "tenant_superset_config.py", "exec"), {"__name__": "superset_config"})


@mock.patch("subprocess.run")
def test_provision_can_use_unique_instance_slug_with_control_plane_tenant_slug(mock_run, monkeypatch, tmp_path):
    mock_run.return_value = mock.Mock(stdout="1\n", returncode=0)
    monkeypatch.setenv("TENANT_SUPERSET_IMAGE", "superset-superset:latest")

    template_dir = tmp_path / "docker"
    template_dir.mkdir()
    shutil.copy(Path("infra/docker/docker-compose.tenant.yml.j2"), template_dir)
    shutil.copy(Path("infra/docker/tenant_superset_config.py.j2"), template_dir)

    from src.control_plane.app.core.config import get_settings

    get_settings.cache_clear()
    try:
        provisioner = DockerProvisioner(template_dir=template_dir)
        result = provisioner.provision(
            tenant_slug="tenant-a",
            instance_slug="tenant-a-12",
            port=8092,
            redis_db=4,
            secret_key="mysecret",
            admin_password="mypassword",
        )
    finally:
        get_settings.cache_clear()

    instance_dir = template_dir / "tenants" / "tenant-a-12"
    assert result["instance_slug"] == "tenant-a-12"
    assert result["metadata_db"] == "superset_tenant_a_12"
    assert result["compose_file"] == str(instance_dir / "docker-compose.yml")

    compose_content = Path(result["compose_file"]).read_text()
    assert "container_name: superset-tenant-a-12" in compose_content
    assert 'CONTROL_PLANE_TENANT_SLUG: "tenant-a"' in compose_content
    assert "superset_tenant_a_12" in compose_content

    compose_up_args = mock_run.call_args_list[2][0][0]
    assert "superset-tenant-a-12" in compose_up_args

@mock.patch("subprocess.run")
def test_start_runs_compose_up_for_existing_stack(mock_run, temp_template_dir):
    tenant_dir = temp_template_dir / "tenants" / "test-tenant"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    (tenant_dir / "docker-compose.yml").write_text("version: '3.8'")

    mock_run.return_value = mock.Mock(stdout="", returncode=0)

    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    provisioner.start("test-tenant")

    compose_args = mock_run.call_args[0][0]
    assert compose_args[:2] == ["docker", "compose"]
    assert "superset-test-tenant" in compose_args
    assert compose_args[-4:] == ["up", "-d", "superset-test-tenant", "superset-test-tenant-worker"]
    assert mock_run.call_args.kwargs["cwd"] == str(tenant_dir)


@mock.patch("subprocess.run")
def test_stop_runs_compose_stop_for_existing_stack(mock_run, temp_template_dir):
    tenant_dir = temp_template_dir / "tenants" / "test-tenant"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    (tenant_dir / "docker-compose.yml").write_text("version: '3.8'")

    mock_run.return_value = mock.Mock(stdout="", returncode=0)

    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    provisioner.stop("test-tenant")

    compose_args = mock_run.call_args[0][0]
    assert compose_args[:2] == ["docker", "compose"]
    assert "superset-test-tenant" in compose_args
    assert compose_args[-3:] == ["stop", "superset-test-tenant", "superset-test-tenant-worker"]
    assert mock_run.call_args.kwargs["cwd"] == str(tenant_dir)


@mock.patch("subprocess.run")
def test_deprovision_runs_compose_down_and_cleans_up(mock_run, temp_template_dir):
    tenant_dir = temp_template_dir / "tenants" / "test-tenant"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    compose_file = tenant_dir / "docker-compose.yml"
    compose_file.write_text("version: '3.8'")
    
    mock_run.return_value = mock.Mock(stdout="", returncode=0)
    
    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    provisioner.deprovision("test-tenant")
    
    # Verify subprocess run (docker compose down -v)
    assert mock_run.call_count == 1
    compose_down_args = mock_run.call_args[0][0]
    assert "docker" in compose_down_args
    assert "compose" in compose_down_args
    assert "down" in compose_down_args
    assert "-v" in compose_down_args
    assert f"superset-test-tenant" in compose_down_args
    
    # Verify directory is deleted
    assert not tenant_dir.exists()

@mock.patch("subprocess.run")
def test_deprovision_without_compose_removes_labeled_project_resources(mock_run, temp_template_dir):
    mock_run.side_effect = [
        mock.Mock(stdout="container-a\ncontainer-b\n", returncode=0),
        mock.Mock(stdout="", returncode=0),
        mock.Mock(stdout="volume-a\n", returncode=0),
        mock.Mock(stdout="", returncode=0),
    ]

    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    provisioner.deprovision("missing-tenant")

    list_containers_args = mock_run.call_args_list[0][0][0]
    remove_containers_args = mock_run.call_args_list[1][0][0]
    list_volumes_args = mock_run.call_args_list[2][0][0]
    remove_volumes_args = mock_run.call_args_list[3][0][0]
    assert list_containers_args == ["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=superset-missing-tenant"]
    assert remove_containers_args == ["docker", "rm", "-f", "container-a", "container-b"]
    assert list_volumes_args == ["docker", "volume", "ls", "-q", "--filter", "label=com.docker.compose.project=superset-missing-tenant"]
    assert remove_volumes_args == ["docker", "volume", "rm", "volume-a"]


@mock.patch("subprocess.run")
def test_get_containers_status_json_list(mock_run, temp_template_dir):
    tenant_dir = temp_template_dir / "tenants" / "test-tenant"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    compose_file = tenant_dir / "docker-compose.yml"
    compose_file.write_text("version: '3.8'")
    
    # Mocking JSON array format
    mock_ps_out = json.dumps([
        {"Name": "superset-test-tenant", "Service": "superset-test-tenant", "State": "running", "Health": "healthy"},
        {"Name": "superset-test-tenant-worker", "Service": "superset-test-tenant-worker", "State": "running", "Health": ""}
    ])
    mock_run.return_value = mock.Mock(stdout=mock_ps_out, returncode=0)
    
    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    status_info = provisioner.get_containers_status("test-tenant")
    
    assert status_info["status"] == "active"
    assert "superset-test-tenant" in status_info["containers"]
    assert status_info["containers"]["superset-test-tenant"]["health"] == "healthy"
    assert status_info["containers"]["superset-test-tenant-worker"]["state"] == "running"

@mock.patch("subprocess.run")
def test_get_containers_status_multiline_json(mock_run, temp_template_dir):
    tenant_dir = temp_template_dir / "tenants" / "test-tenant"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    compose_file = tenant_dir / "docker-compose.yml"
    compose_file.write_text("version: '3.8'")
    
    # Mocking newline-separated JSON objects
    mock_ps_out = (
        '{"Name": "superset-test-tenant", "Service": "superset-test-tenant", "State": "running", "Health": "starting"}\n'
        '{"Name": "superset-test-tenant-worker", "Service": "superset-test-tenant-worker", "State": "running", "Health": ""}\n'
    )
    mock_run.return_value = mock.Mock(stdout=mock_ps_out, returncode=0)
    
    provisioner = DockerProvisioner(template_dir=temp_template_dir)
    status_info = provisioner.get_containers_status("test-tenant")
    
    assert status_info["status"] == "provisioning"
    assert "superset-test-tenant" in status_info["containers"]
    assert status_info["containers"]["superset-test-tenant"]["health"] == "starting"


def _load_rendered_superset_config(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_rendered_superset_config_rejects_weak_production_secrets(monkeypatch, tmp_path):
    from jinja2 import Environment, FileSystemLoader

    env = Environment(loader=FileSystemLoader("infra/docker"), autoescape=False)
    rendered = env.get_template("tenant_superset_config.py.j2").render(
        tenant_slug="tenant-prod",
        secret_key="short",
        guest_token_secret="short",
        metadata_db="superset_tenant_prod",
    )
    config_path = tmp_path / "superset_config.py"
    config_path.write_text(rendered)

    monkeypatch.setenv("SUPERSET_APP_ENV", "production")
    monkeypatch.delenv("SUPERSET_SECRET_KEY", raising=False)
    monkeypatch.delenv("SUPERSET_GUEST_TOKEN_JWT_SECRET", raising=False)

    with pytest.raises(RuntimeError, match="SUPERSET_SECRET_KEY"):
        _load_rendered_superset_config(config_path, "weak_superset_config")


def test_production_secret_env_file_rejects_legacy_api_keys(tmp_path):
    secret_file = tmp_path / "tenant.env"
    secret_file.write_text("\n".join([
        "SUPERSET_SECRET_KEY=secret",
        "SUPERSET_GUEST_TOKEN_JWT_SECRET=guest",
        "SUPERSET_METADATA_DATABASE_URI=postgresql://metadata",
        "CONTROL_PLANE_SERVICE_TOKEN=service-token-value-with-at-least-32-characters",
        "CONTROL_PLANE_API_KEY=legacy-api-key",
        "SUPERSET_ADMIN_PASSWORD=admin-password",
    ]) + "\n")
    provisioner = DockerProvisioner()
    provisioner.settings = mock.Mock()

    with pytest.raises(RuntimeError, match="legacy control-plane API keys"):
        provisioner._validate_production_secret_env_file(secret_file, expected_instance_id=1)


def test_rendered_superset_config_enables_production_security(monkeypatch, tmp_path):
    from jinja2 import Environment, FileSystemLoader

    env = Environment(loader=FileSystemLoader("infra/docker"), autoescape=False)
    rendered = env.get_template("tenant_superset_config.py.j2").render(
        tenant_slug="tenant-prod",
        secret_key="rendered-development-secret-value-0001",
        guest_token_secret="rendered-development-guest-secret-0001",
        metadata_db="superset_tenant_prod",
    )
    config_path = tmp_path / "superset_config.py"
    config_path.write_text(rendered)

    monkeypatch.setenv("SUPERSET_APP_ENV", "production")
    _set_production_control_plane_env(monkeypatch)
    monkeypatch.setenv("SUPERSET_SECRET_KEY", "prod-secret-key-value-that-is-long-enough")
    monkeypatch.setenv("SUPERSET_GUEST_TOKEN_JWT_SECRET", "prod-guest-token-secret-value-long-enough")
    monkeypatch.setenv("SUPERSET_METADATA_DATABASE_URI", "postgresql+psycopg2://superset:strong@metadata-db:5432/superset_tenant_prod")
    monkeypatch.setenv("SUPERSET_FRAME_ANCESTORS", "'self',https://control.example")
    security_module = types.ModuleType("control_plane_security")
    security_module.ControlPlaneSecurityManager = type("ControlPlaneSecurityManager", (), {})
    security_module.role_mapping_from_context = lambda: {}
    security_module.load_control_plane_security_context = lambda: {"tenant": {"slug": "tenant-prod"}}
    monkeypatch.setitem(sys.modules, "control_plane_security", security_module)

    module = _load_rendered_superset_config(config_path, "prod_superset_config")

    assert module.TALISMAN_ENABLED is True
    assert module.SESSION_COOKIE_HTTPONLY is True
    assert module.SESSION_COOKIE_SECURE is True
    assert module.SUPERSET_LOAD_EXAMPLES is False
    assert module.FLASK_DEBUG is False
    assert module.TALISMAN_CONFIG["content_security_policy"]["frame-ancestors"] == ["'self'", "https://control.example"]

@pytest.mark.parametrize(
    ("metadata_uri", "message"),
    [
        (
            "postgresql+psycopg2://control-provisioner:tenant-password@metadata-db:5432/superset_tenant_a",
            "per-instance database user",
        ),
        (
            "postgresql+psycopg2://tenant-user:production-tenant-db-password@metadata-db:5432/superset_tenant_a",
            "per-instance database password",
        ),
        (
            "postgresql+psycopg2://tenant-user:tenant-password@metadata-db:5432/wrong_database",
            "does not match",
        ),
    ],
)
def test_production_secret_env_file_rejects_shared_or_wrong_metadata_credentials(tmp_path, metadata_uri, message):
    secret_file = tmp_path / "tenant.env"
    secret_file.write_text("\n".join([
        "SUPERSET_SECRET_KEY=secret",
        "SUPERSET_GUEST_TOKEN_JWT_SECRET=guest",
        f"SUPERSET_METADATA_DATABASE_URI={metadata_uri}",
        "CONTROL_PLANE_SERVICE_TOKEN=service-token-value-with-at-least-32-characters",
        "SUPERSET_ADMIN_PASSWORD=admin-password",
    ]) + "\n")
    provisioner = DockerProvisioner()
    provisioner.settings = SimpleNamespace(
        tenant_database_user="control-provisioner",
        tenant_database_password="production-tenant-db-password",
    )

    with pytest.raises(RuntimeError, match=message):
        provisioner._validate_production_secret_env_file(
            secret_file, expected_instance_id=1, expected_database_name="superset_tenant_a"
        )


def test_production_secret_env_file_rejects_invalid_service_token(tmp_path):
    secret_file = tmp_path / "tenant.env"
    secret_file.write_text("\n".join([
        "SUPERSET_SECRET_KEY=secret",
        "SUPERSET_GUEST_TOKEN_JWT_SECRET=guest",
        "SUPERSET_METADATA_DATABASE_URI=postgresql://metadata",
        "CONTROL_PLANE_SERVICE_TOKEN=short",
        "SUPERSET_ADMIN_PASSWORD=admin-password",
    ]) + "\n")
    provisioner = DockerProvisioner()
    provisioner.settings = mock.Mock()

    with pytest.raises(RuntimeError, match="invalid service token"):
        provisioner._validate_production_secret_env_file(secret_file, expected_instance_id=1)


@mock.patch("subprocess.run")
def test_production_proxy_attachment_is_scoped_to_one_tenant_network(mock_run):
    provisioner = DockerProvisioner.__new__(DockerProvisioner)
    provisioner.settings = SimpleNamespace(
        app_env="production",
        tenant_proxy_container="superset-control-plane-production-proxy",
    )

    provisioner._connect_proxy_to_tenant_network("superset-tenant-tenant-a")
    provisioner._disconnect_proxy_from_tenant_network("superset-tenant-tenant-a")

    assert mock_run.call_args_list[0].args[0] == [
        "docker", "network", "connect",
        "superset-tenant-tenant-a", "superset-control-plane-production-proxy",
    ]
    assert mock_run.call_args_list[1].args[0] == [
        "docker", "network", "disconnect", "-f",
        "superset-tenant-tenant-a", "superset-control-plane-production-proxy",
    ]


def test_production_proxy_attachment_requires_a_safe_container_name():
    provisioner = DockerProvisioner.__new__(DockerProvisioner)
    provisioner.settings = SimpleNamespace(app_env="production", tenant_proxy_container="proxy/container")

    with pytest.raises(RuntimeError, match="TENANT_PROXY_CONTAINER"):
        provisioner._connect_proxy_to_tenant_network("superset-tenant-tenant-a")


def test_production_tenant_compose_renders_bounded_resource_quotas():
    from jinja2 import Environment, FileSystemLoader

    template = Environment(loader=FileSystemLoader("infra/docker")).get_template("docker-compose.tenant.yml.j2")
    rendered = yaml.safe_load(template.render(
        tenant_slug="tenant-quota",
        instance_slug="tenant-quota",
        instance_slug_under="tenant_quota",
        production=True,
        instance_id=7,
        tenant_network_name="superset-tenant-tenant-quota",
        tenant_memory_limit="768m",
        tenant_init_cpu_limit=0.5,
        tenant_cpu_limit=1.5,
        tenant_pids_limit=256,
    ))

    init = rendered["services"]["superset-tenant-quota-init"]
    web = rendered["services"]["superset-tenant-quota"]
    worker = rendered["services"]["superset-tenant-quota-worker"]
    assert all(service["mem_limit"] == "768m" for service in (init, web, worker))
    assert init["cpus"] == 0.5
    assert web["cpus"] == worker["cpus"] == 1.5
    assert all(service["pids_limit"] == 256 for service in (init, web, worker))
