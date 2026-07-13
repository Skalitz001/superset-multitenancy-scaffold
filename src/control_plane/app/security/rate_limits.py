import math
import threading
import time
from collections.abc import Mapping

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
    ) -> None:
        self.app = app
        self.enabled = enabled
        self.window_seconds = window_seconds
        self.limits = dict(limits)
        self._windows: dict[tuple[str, str], tuple[float, int]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _source_key(scope: Scope) -> str:
        client = scope.get("client")
        if client and client[0]:
            return str(client[0])
        return "unknown"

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
