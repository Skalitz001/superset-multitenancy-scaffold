from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class BrowserCSRFMiddleware:
    """Reject cross-site browser writes while preserving non-browser API clients."""

    _UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _same_host(origin: str, host: str) -> bool:
        try:
            origin_url = urlsplit(origin)
            request_host = urlsplit(f"//{host}")
            if origin_url.scheme not in {"http", "https"}:
                return False
            if not origin_url.hostname or not request_host.hostname:
                return False
            if origin_url.username or origin_url.password:
                return False
            if origin_url.hostname.lower() != request_host.hostname.lower():
                return False
            if request_host.port is not None:
                return origin_url.port == request_host.port
            if origin_url.port is not None:
                return origin_url.port == (443 if origin_url.scheme == "https" else 80)
            return True
        except ValueError:
            return False

    @classmethod
    def _browser_origin_is_allowed(cls, scope: Scope) -> bool:
        headers = [(key.lower(), value.decode("latin-1")) for key, value in scope.get("headers", [])]
        host = next((value for key, value in headers if key == b"host"), "")
        if not host:
            return False

        browser_origins = []
        for key, value in headers:
            if key not in {b"origin", b"referer"}:
                continue
            if key == b"origin" and value.strip().lower() == "null":
                return False
            browser_origins.append(value)

        if not browser_origins:
            return True
        return all(cls._same_host(origin, host) for origin in browser_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope.get("type") == "http"
            and scope.get("path", "").startswith("/api/v1/")
            and scope.get("method", "").upper() in self._UNSAFE_METHODS
            and not self._browser_origin_is_allowed(scope)
        ):
            response = JSONResponse(status_code=403, content={"detail": "Cross-site write blocked"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
