from http.cookies import CookieError, SimpleCookie
import secrets
from urllib.parse import urlsplit

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class BrowserCSRFMiddleware:
    """Protect browser writes with same-origin and double-submit-token checks."""

    _UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
    _CSRF_COOKIE = "cp_csrf_token"
    _CSRF_HEADER = b"x-csrf-token"

    def __init__(self, app: ASGIApp, *, secure_cookie: bool = False) -> None:
        self.app = app
        self.secure_cookie = secure_cookie

    @classmethod
    def _headers(cls, scope: Scope) -> dict[bytes, str]:
        return {
            key.lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }

    @classmethod
    def _has_browser_origin_metadata(cls, scope: Scope) -> bool:
        return any(
            key.lower() in {b"origin", b"referer"}
            for key, _value in scope.get("headers", [])
        )

    @classmethod
    def _csrf_cookie_value(cls, scope: Scope) -> str | None:
        cookie_header = cls._headers(scope).get(b"cookie")
        if not cookie_header:
            return None
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except CookieError:
            return None
        morsel = cookies.get(cls._CSRF_COOKIE)
        return morsel.value if morsel is not None else None

    @classmethod
    def _csrf_header_value(cls, scope: Scope) -> str | None:
        return cls._headers(scope).get(cls._CSRF_HEADER)

    def _set_cookie_header(self, token: str) -> bytes:
        secure = "; Secure" if self.secure_cookie else ""
        return f"{self._CSRF_COOKIE}={token}; Path=/; SameSite=Lax{secure}".encode("ascii")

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
        is_api_request = scope.get("type") == "http" and scope.get("path", "").startswith("/api/v1/")
        is_browser_write = (
            is_api_request
            and scope.get("method", "").upper() in self._UNSAFE_METHODS
            and self._has_browser_origin_metadata(scope)
        )
        csrf_cookie = self._csrf_cookie_value(scope)
        csrf_token = self._csrf_header_value(scope)
        csrf_failure = None
        if is_browser_write and not self._browser_origin_is_allowed(scope):
            csrf_failure = "Cross-site write blocked"
        elif is_browser_write and (
            not csrf_cookie
            or not csrf_token
            or not secrets.compare_digest(csrf_cookie, csrf_token)
        ):
            csrf_failure = "CSRF token is missing or invalid"

        response_token = csrf_cookie or secrets.token_urlsafe(32)

        async def send_with_csrf_cookie(message):
            if is_api_request and message["type"] == "http.response.start" and not csrf_cookie:
                headers = list(message.get("headers", []))
                headers.append((b"set-cookie", self._set_cookie_header(response_token)))
                message = {**message, "headers": headers}
            await send(message)

        if csrf_failure is not None:
            response = JSONResponse(status_code=403, content={"detail": csrf_failure})
            await response(scope, receive, send_with_csrf_cookie)
            return
        await self.app(scope, receive, send_with_csrf_cookie)
