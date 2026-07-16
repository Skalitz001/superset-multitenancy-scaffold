from pathlib import Path
import logging
from threading import Thread
from unittest import mock

import pytest

from scripts.provisioning_agent import create_server, validate_request
from src.control_plane.app.provisioning import docker_provisioner
from src.control_plane.app.provisioning.agent_client import ProvisioningAgentClient, ProvisioningAgentError


TOKEN = "agent-token-value-with-at-least-32-characters"


def test_validate_request_allows_only_bounded_operations_and_slugs():
    operation, payload = validate_request(
        {
            "operation": "provision",
            "payload": {
                "tenant_slug": "tenant-a",
                "instance_slug": "tenant-a-7",
                "instance_id": 42,
                "port": 8090,
                "redis_db": 2,
                "admin_password": "one-time-password",
            },
        }
    )

    assert operation == "provision"
    assert payload["instance_slug"] == "tenant-a-7"
    assert payload["instance_id"] == 42
    with pytest.raises(ValueError, match="instance_id is invalid"):
        validate_request(
            {
                "operation": "provision",
                "payload": {"tenant_slug": "tenant-a", "instance_id": 0, "port": 8090, "redis_db": 2},
            }
        )
    with pytest.raises(ValueError, match="resource_slug"):
        validate_request({"operation": "status", "payload": {"resource_slug": "../host"}})
    with pytest.raises(ValueError, match="operation"):
        validate_request({"operation": "exec", "payload": {}})


def test_agent_socket_requires_bearer_token_and_dispatches_without_docker_access(tmp_path):
    socket_path = tmp_path / "agent" / "provisioning.sock"
    provisioner = mock.Mock()
    provisioner.provision.return_value = {"instance_slug": "tenant-a-7", "admin_password": "one-time-password"}
    server = create_server(str(socket_path), TOKEN, provisioner=provisioner)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = ProvisioningAgentClient(str(socket_path), TOKEN, timeout_seconds=2)
        result = client.provision(
            tenant_slug="tenant-a",
            instance_slug="tenant-a-7",
            instance_id=42,
            port=8090,
            redis_db=2,
            admin_password="one-time-password",
        )
        assert result["instance_slug"] == "tenant-a-7"
        provisioner.provision.assert_called_once_with(
            tenant_slug="tenant-a",
            instance_slug="tenant-a-7",
            instance_id=42,
            port=8090,
            redis_db=2,
            admin_password="one-time-password",
        )

        with pytest.raises(ProvisioningAgentError, match="rejected"):
            ProvisioningAgentClient(str(socket_path), "wrong-token-value-with-at-least-32-chars").call(
                "status", {"resource_slug": "tenant-a-7"}
            )
        with pytest.raises(ProvisioningAgentError, match="rejected"):
            client.call("status", {"resource_slug": "../host"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        Path(socket_path).unlink(missing_ok=True)


def test_agent_socket_and_parent_are_private(tmp_path):
    socket_path = tmp_path / "private-agent" / "provisioning.sock"
    server = create_server(str(socket_path), TOKEN, provisioner=mock.Mock())
    try:
        assert socket_path.stat().st_mode & 0o777 == 0o600
        assert socket_path.parent.stat().st_mode & 0o777 == 0o700
    finally:
        server.server_close()
        socket_path.unlink(missing_ok=True)


def test_production_docker_provisioner_delegates_all_container_operations(monkeypatch, tmp_path):
    settings = mock.Mock(
        app_env="production",
        provisioning_agent_socket="/run/provisioning-agent/agent.sock",
        provisioning_agent_token=TOKEN,
        provisioning_agent_timeout_seconds=3,
    )
    agent = mock.Mock()
    agent.call.side_effect = lambda operation, _payload: {"operation": operation}
    monkeypatch.setattr(docker_provisioner, "get_settings", lambda: settings)
    monkeypatch.setattr(docker_provisioner, "ProvisioningAgentClient", lambda **_kwargs: agent)

    provisioner = docker_provisioner.DockerProvisioner(template_dir=tmp_path)

    assert provisioner.provision(tenant_slug="tenant-a", port=8090, redis_db=2, instance_id=42) == {"operation": "provision"}
    provisioner.start("tenant-a-7")
    provisioner.stop("tenant-a-7")
    provisioner.deprovision("tenant-a-7")
    assert provisioner.get_containers_status("tenant-a-7") == {"operation": "status"}

    assert [call.args[0] for call in agent.call.call_args_list] == [
        "provision",
        "start",
        "stop",
        "deprovision",
        "status",
    ]
    assert agent.call.call_args_list[0].args[1]["instance_id"] == 42


def test_production_docker_provisioner_fails_closed_without_agent(monkeypatch, tmp_path):
    settings = mock.Mock(app_env="production", provisioning_agent_socket="", provisioning_agent_token="")
    monkeypatch.setattr(docker_provisioner, "get_settings", lambda: settings)

    with pytest.raises(RuntimeError, match="restricted provisioning agent"):
        docker_provisioner.DockerProvisioner(template_dir=tmp_path)


def test_agent_operation_failures_do_not_log_secret_exception_text(tmp_path, caplog):
    socket_path = tmp_path / "agent" / "provisioning.sock"
    provisioner = mock.Mock()
    provisioner.provision.side_effect = RuntimeError("database-password-that-must-not-be-logged")
    server = create_server(str(socket_path), TOKEN, provisioner=provisioner)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = ProvisioningAgentClient(str(socket_path), TOKEN, timeout_seconds=2)
        with caplog.at_level(logging.ERROR):
            with pytest.raises(ProvisioningAgentError, match="rejected"):
                client.provision(tenant_slug="tenant-a", port=8090, redis_db=2)
        assert "database-password-that-must-not-be-logged" not in caplog.text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        socket_path.unlink(missing_ok=True)
