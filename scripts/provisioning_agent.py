#!/usr/bin/env python3
"""Run the restricted host-side Docker provisioning agent.

The agent listens on a private Unix socket.  The control-plane process receives
only this socket and a separate bearer token; it never receives the Docker
socket.  Keep this process under a dedicated, non-root service account with
access only to the approved tenant runtime root and Docker operations.
"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socketserver
import stat
from typing import Any

from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner


log = logging.getLogger("control_plane.provisioning_agent")
_MAX_REQUEST_BYTES = 64 * 1024
_SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_OPERATIONS = {"provision", "start", "stop", "deprovision", "status"}


class AgentRequestError(ValueError):
    """The agent request is outside the deliberately narrow operation API."""


def _safe_slug(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _SLUG_PATTERN.fullmatch(value):
        raise AgentRequestError(f"{field_name} is invalid")
    return value


def _optional_string(value: Any, field_name: str, *, max_length: int = 4096) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > max_length:
        raise AgentRequestError(f"{field_name} is invalid")
    return value


def validate_request(value: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(value, dict) or set(value) != {"operation", "payload"}:
        raise AgentRequestError("request shape is invalid")
    operation = value["operation"]
    payload = value["payload"]
    if operation not in _OPERATIONS or not isinstance(payload, dict):
        raise AgentRequestError("operation is invalid")

    if operation == "provision":
        allowed = {"tenant_slug", "instance_slug", "instance_id", "port", "redis_db", "secret_key", "admin_password"}
        if set(payload) - allowed or {"tenant_slug", "port", "redis_db"} - set(payload):
            raise AgentRequestError("provision payload is invalid")
        clean: dict[str, Any] = {
            "tenant_slug": _safe_slug(payload["tenant_slug"], "tenant_slug"),
            "port": payload["port"],
            "redis_db": payload["redis_db"],
        }
        if isinstance(clean["port"], bool) or not isinstance(clean["port"], int) or not 1 <= clean["port"] <= 65535:
            raise AgentRequestError("port is invalid")
        if isinstance(clean["redis_db"], bool) or not isinstance(clean["redis_db"], int) or not 0 <= clean["redis_db"] <= 15:
            raise AgentRequestError("redis_db is invalid")
        if "instance_slug" in payload:
            clean["instance_slug"] = _safe_slug(payload["instance_slug"], "instance_slug")
        if "instance_id" in payload:
            instance_id = payload["instance_id"]
            if isinstance(instance_id, bool) or not isinstance(instance_id, int) or instance_id <= 0:
                raise AgentRequestError("instance_id is invalid")
            clean["instance_id"] = instance_id
        for name in ("secret_key", "admin_password"):
            if name in payload:
                clean[name] = _optional_string(payload[name], name)
        return operation, clean

    if set(payload) != {"resource_slug"}:
        raise AgentRequestError("resource payload is invalid")
    return operation, {"resource_slug": _safe_slug(payload["resource_slug"], "resource_slug")}


def dispatch_operation(provisioner: DockerProvisioner, operation: str, payload: dict[str, Any]) -> Any:
    if operation == "provision":
        return provisioner.provision(**payload)
    if operation == "start":
        provisioner.start(payload["resource_slug"])
        return None
    if operation == "stop":
        provisioner.stop(payload["resource_slug"])
        return None
    if operation == "deprovision":
        provisioner.deprovision(payload["resource_slug"])
        return None
    if operation == "status":
        return provisioner.get_containers_status(payload["resource_slug"])
    raise AgentRequestError("operation is invalid")


class _ProvisioningAgentHandler(BaseHTTPRequestHandler):
    server: "ProvisioningAgentServer"

    def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        if self.path != "/v1/operations":
            self._respond(404, {"ok": False, "detail": "Not found"})
            return
        authorization = self.headers.get("Authorization", "")
        if not secrets.compare_digest(authorization, f"Bearer {self.server.token}"):
            self._respond(401, {"ok": False, "detail": "Unauthorized"})
            return
        try:
            content_length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            content_length = -1
        if content_length < 0 or content_length > _MAX_REQUEST_BYTES:
            self._respond(413, {"ok": False, "detail": "Request is too large"})
            return
        request: Any = None
        try:
            request = json.loads(self.rfile.read(content_length).decode("utf-8"))
            operation, payload = validate_request(request)
            result = dispatch_operation(self.server.provisioner, operation, payload)
        except (AgentRequestError, UnicodeDecodeError, json.JSONDecodeError):
            self._respond(400, {"ok": False, "detail": "Invalid provisioning request"})
            return
        except Exception:
            log.error("provisioning_agent_operation_failed", extra={"operation": request.get("operation") if isinstance(request, dict) else None})
            self._respond(500, {"ok": False, "detail": "Provisioning operation failed"})
            return
        self._respond(200, {"ok": True, "result": result})

    def _respond(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def log_message(self, _format: str, *_args: Any) -> None:
        return


class ProvisioningAgentServer(socketserver.UnixStreamServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, socket_path: str, token: str, provisioner: DockerProvisioner):
        self.socket_path = socket_path
        self.token = token
        self.provisioner = provisioner
        super().__init__(socket_path, _ProvisioningAgentHandler)
        os.chmod(socket_path, 0o600)


def _prepare_socket_path(socket_path: Path) -> None:
    parent = socket_path.parent
    if not parent.exists():
        parent.mkdir(parents=True, mode=0o700)
    if not parent.is_dir() or stat.S_IMODE(parent.stat().st_mode) & 0o077:
        raise RuntimeError("Provisioning agent socket directory must be private")
    if socket_path.exists() or socket_path.is_symlink():
        raise RuntimeError("Provisioning agent socket already exists")


def create_server(socket_path: str, token: str, *, provisioner: DockerProvisioner | None = None) -> ProvisioningAgentServer:
    if len(token) < 32 or any(character in token for character in "\r\n"):
        raise ValueError("Provisioning agent token must contain at least 32 safe characters")
    path = Path(socket_path)
    if not path.is_absolute():
        raise ValueError("Provisioning agent socket path must be absolute")
    _prepare_socket_path(path)
    try:
        return ProvisioningAgentServer(str(path), token, provisioner or DockerProvisioner(allow_agent_delegation=False))
    except Exception:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        raise


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket-path", default=os.environ.get("PROVISIONING_AGENT_SOCKET", ""))
    parser.add_argument("--token", default=os.environ.get("PROVISIONING_AGENT_TOKEN", ""))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if not args.socket_path:
        _parser().error("--socket-path or PROVISIONING_AGENT_SOCKET is required")
    if not args.token:
        _parser().error("--token or PROVISIONING_AGENT_TOKEN is required")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    server = create_server(args.socket_path, args.token)
    log.info("provisioning_agent_started", extra={"socket_path": args.socket_path})
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
        try:
            Path(args.socket_path).unlink()
        except FileNotFoundError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
