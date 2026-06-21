import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest import mock
import pytest

from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner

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
    # Call 1: psql check db existence
    # Call 2: docker compose up -d
    assert mock_run.call_count == 2
    compose_up_args = mock_run.call_args_list[1][0][0]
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
    assert "superset fab create-admin --username admin" in compose_content
    assert "superset fab reset-password --username admin --password mypassword" in compose_content
    assert "postgresql+psycopg2://superset:superset@superset-db-1:5432/superset_tenant_local" in config_content
    assert 'REDIS_HOST = os.environ.get("REDIS_HOST", "superset-redis-1")' in config_content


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

    compose_up_args = mock_run.call_args_list[1][0][0]
    assert "superset-tenant-a-12" in compose_up_args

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
