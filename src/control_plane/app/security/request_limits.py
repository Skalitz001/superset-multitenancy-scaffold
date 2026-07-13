from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RequestBodyTooLarge(Exception):
    pass


class RequestBodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int):
        self.app = app
        self.max_body_bytes = max_body_bytes

    @staticmethod
    def _content_length(scope: Scope) -> int | None:
        values = [value for key, value in scope.get("headers", []) if key.lower() == b"content-length"]
        if not values:
            return None
        if len(values) != 1:
            raise ValueError("multiple content-length headers")
        try:
            length = int(values[0].decode("ascii"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("invalid content-length header") from exc
        if length < 0:
            raise ValueError("negative content-length header")
        return length

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        try:
            content_length = self._content_length(scope)
        except ValueError:
            await self._error_response(400, "Invalid Content-Length header", scope, receive, send)
            return
        if content_length is not None and content_length > self.max_body_bytes:
            await self._error_response(413, "Request body too large", scope, receive, send)
            return

        received_bytes = 0

        async def limited_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_body_bytes:
                    raise RequestBodyTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except RequestBodyTooLarge:
            await self._error_response(413, "Request body too large", scope, receive, send)

    @staticmethod
    async def _error_response(
        status_code: int,
        detail: str,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        response = JSONResponse(status_code=status_code, content={"detail": detail})
        await response(scope, receive, send)
