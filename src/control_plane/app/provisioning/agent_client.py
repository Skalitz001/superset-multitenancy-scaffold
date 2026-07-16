"""Client for the restricted host-side Docker provisioning agent."""

from __future__ import annotations

import json
import socket
from dataclasses import dataclass
from typing import Any


class ProvisioningAgentError(RuntimeError):
    """The provisioning agent rejected or failed an operation."""


@dataclass(frozen=True)
class ProvisioningAgentClient:
    socket_path: str
    token: str
    timeout_seconds: float = 20.0

    def __post_init__(self) -> None:
        if not self.socket_path.startswith("/"):
            raise ValueError("Provisioning agent socket path must be absolute")
        if not self.token or any(character in self.token for character in "\r\n"):
            raise ValueError("Provisioning agent token is invalid")

    def call(self, operation: str, payload: dict[str, Any]) -> Any:
        request_body = json.dumps(
            {"operation": operation, "payload": payload},
            separators=(",", ":"),
        ).encode("utf-8")
        request = (
            b"POST /v1/operations HTTP/1.1\r\n"
            b"Host: provisioning-agent\r\n"
            + f"Authorization: Bearer {self.token}\r\n".encode("utf-8")
            + b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(request_body)}\r\n".encode("ascii")
            + b"Connection: close\r\n\r\n"
            + request_body
        )
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(self.timeout_seconds)
                connection.connect(self.socket_path)
                connection.sendall(request)
                response = self._read_response(connection)
        except (OSError, TimeoutError) as exc:
            raise ProvisioningAgentError("Provisioning agent is unavailable") from exc

        header, separator, body = response.partition(b"\r\n\r\n")
        if not separator:
            raise ProvisioningAgentError("Provisioning agent returned an invalid response")
        try:
            status_code = int(header.splitlines()[0].split()[1])
            decoded = json.loads(body.decode("utf-8"))
        except (IndexError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProvisioningAgentError("Provisioning agent returned an invalid response") from exc
        if status_code != 200 or not isinstance(decoded, dict) or decoded.get("ok") is not True:
            raise ProvisioningAgentError("Provisioning agent rejected the operation")
        return decoded.get("result")

    @staticmethod
    def _read_response(connection: socket.socket) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = connection.recv(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > 2 * 1024 * 1024:
                raise ProvisioningAgentError("Provisioning agent response is too large")
            chunks.append(chunk)
        return b"".join(chunks)

    def provision(self, **payload: Any) -> dict[str, Any]:
        return self.call("provision", payload)

    def start(self, resource_slug: str) -> None:
        self.call("start", {"resource_slug": resource_slug})

    def stop(self, resource_slug: str) -> None:
        self.call("stop", {"resource_slug": resource_slug})

    def deprovision(self, resource_slug: str) -> None:
        self.call("deprovision", {"resource_slug": resource_slug})

    def status(self, resource_slug: str) -> dict[str, Any]:
        return self.call("status", {"resource_slug": resource_slug})
