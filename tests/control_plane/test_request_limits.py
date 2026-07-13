import asyncio

from fastapi.testclient import TestClient

from src.control_plane.app.main import app
from src.control_plane.app.security.request_limits import RequestBodyLimitMiddleware


def _scope(headers=None):
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/test",
        "raw_path": b"/test",
        "query_string": b"",
        "headers": headers or [],
        "server": ("test", 80),
        "client": ("test", 1234),
        "root_path": "",
    }


def _run_middleware(messages, *, headers=None, limit=8):
    sent = []
    consumed = []

    async def receive():
        return messages.pop(0)

    async def send(message):
        sent.append(message)

    async def consuming_app(_scope, app_receive, app_send):
        while True:
            message = await app_receive()
            consumed.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        await app_send({"type": "http.response.start", "status": 204, "headers": []})
        await app_send({"type": "http.response.body", "body": b""})

    middleware = RequestBodyLimitMiddleware(consuming_app, max_body_bytes=limit)
    asyncio.run(middleware(_scope(headers), receive, send))
    return sent, consumed


def test_rejects_declared_oversized_body_without_consuming_it():
    sent, consumed = _run_middleware(
        [{"type": "http.request", "body": b"not consumed", "more_body": False}],
        headers=[(b"content-length", b"9")],
    )

    assert sent[0]["status"] == 413
    assert consumed == []


def test_rejects_chunked_body_when_streamed_total_exceeds_limit():
    sent, consumed = _run_middleware(
        [
            {"type": "http.request", "body": b"12345", "more_body": True},
            {"type": "http.request", "body": b"6789", "more_body": False},
        ],
    )

    assert sent[0]["status"] == 413
    assert consumed == [b"12345"]


def test_accepts_body_at_exact_limit():
    sent, consumed = _run_middleware(
        [{"type": "http.request", "body": b"12345678", "more_body": False}],
    )

    assert sent[0]["status"] == 204
    assert consumed == [b"12345678"]


def test_rejects_invalid_content_length():
    sent, _consumed = _run_middleware(
        [{"type": "http.request", "body": b"", "more_body": False}],
        headers=[(b"content-length", b"invalid")],
    )

    assert sent[0]["status"] == 400


def test_application_rejects_body_over_configured_limit():
    client = TestClient(app)

    response = client.post("/api/v1/users", content=b"x" * 1048577)

    assert response.status_code == 413
    assert response.json() == {"detail": "Request body too large"}
    assert response.headers["X-Request-ID"]
