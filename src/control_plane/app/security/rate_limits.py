import math
import threading
import time
from collections.abc import Mapping
from ipaddress import ip_address, ip_network

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class RequestRateLimitMiddleware:
    """Apply conservative per-source limits to high-cost control-plane routes."""

    _MAX_TRACKED_KEYS = 10_000

    def __init__(
        self,
        app: ASGIApp,
        *,
        enabled: bool,
        window_seconds: int,
        limits: Mapping[str, int],
        trusted_proxy_cidrs: str = "",
    ) -> None:
        self.app = app
        self.enabled = enabled
        self.window_seconds = window_seconds
        self.limits = dict(limits)
        self._trusted_proxy_networks = self._parse_trusted_proxy_cidrs(trusted_proxy_cidrs)
        self._windows: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _parse_trusted_proxy_cidrs(raw_cidrs: str) -> tuple:
        networks = []
        for raw_cidr in raw_cidrs.split(","):
            if not raw_cidr.strip():
                continue
            try:
                networks.append(ip_network(raw_cidr.strip(), strict=False))
            except ValueError:
                continue
        return tuple(networks)

    def _source_key(self, scope: Scope) -> str:
        client = scope.get("client")
        peer = str(client[0]) if client and client[0] else "unknown"
        if peer == "unknown" or not self._trusted_proxy_networks:
            return peer
        try:
            peer_address = ip_address(peer)
        except ValueError:
            return peer
        if not any(peer_address in network for network in self._trusted_proxy_networks):
            return peer

        forwarded_values = [
            value.decode("latin-1")
            for key, value in scope.get("headers", [])
            if key.lower() == b"x-forwarded-for"
        ]
        forwarded_chain = [
            value.strip()
            for value in ",".join(forwarded_values).split(",")
            if value.strip()
        ]
        for candidate in reversed(forwarded_chain + [peer]):
            try:
                candidate_address = ip_address(candidate)
            except ValueError:
                continue
            if not any(candidate_address in network for network in self._trusted_proxy_networks):
                return candidate
        return peer

    def _policy_for_path(self, path: str) -> str | None:
        for prefix, policy in (
            ("/api/v1/superset/login-probe", "auth"),
            ("/api/v1/superset/admin-probe", "auth"),
            ("/api/v1/superset/security-context", "auth"),
            ("/api/v1/superset/issue-credentials", "credentials"),
            ("/api/v1/superset/launch-access", "credentials"),
            ("/api/v1/provisioning", "provisioning"),
        ):
            if path == prefix or path.startswith(prefix + "/"):
                return policy
        return None

    def _allow(self, policy: str, source: str, now: float) -> tuple[bool, int, int]:
        limit = self.limits[policy]
        key = (policy, source)
        with self._lock:
            window_start, count = self._windows.get(key, (now, 0))
            if now - window_start >= self.window_seconds:
                window_start, count = now, 0
            if len(self._windows) > self._MAX_TRACKED_KEYS:
                self._windows = {
                    tracked_key: value
                    for tracked_key, value in self._windows.items()
                    if now - value[0] < self.window_seconds
                }
            allowed = count < limit
            if allowed:
                count += 1
            self._windows[key] = (window_start, count)
            retry_after = max(1, math.ceil(window_start + self.window_seconds - now))
            return allowed, max(0, limit - count), retry_after

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self.enabled or scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        policy = self._policy_for_path(scope.get("path", ""))
        if policy is None:
            await self.app(scope, receive, send)
            return

        allowed, remaining, retry_after = self._allow(policy, self._source_key(scope), time.monotonic())
        if not allowed:
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many requests; retry later"},
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Remaining": str(remaining),
                },
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
