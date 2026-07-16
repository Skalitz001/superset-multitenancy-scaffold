import asyncio

from fastapi.testclient import TestClient

from src.control_plane.app.main import app
from src.control_plane.app.security.csrf import BrowserCSRFMiddleware


def _scope(method="POST", *, path="/api/v1/tenants", browser_headers=None):
    headers = [(b"host", b"control.example")]
    headers.extend(browser_headers or [])
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "server": ("control.example", 80),
        "client": ("198.51.100.10", 1234),
        "root_path": "",
    }


def _run(middleware, scope):
    sent = []
    called = []

    async def app(_scope, _receive, send):
        called.append(True)
        await send({"type": "http.response.start", "status": 204, "headers": []})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    middleware.app = app
    asyncio.run(middleware(scope, receive, send))
    return sent, called


def test_application_registers_csrf_middleware():
    response = TestClient(app).post(
        "/api/v1/health",
        headers={"Origin": "https://attacker.example"},
    )

    assert response.status_code == 403


def test_cross_site_origin_blocks_browser_api_write():
    sent, called = _run(
        BrowserCSRFMiddleware(lambda *_args: None),
        _scope(browser_headers=[(b"origin", b"https://attacker.example")]),
    )

    assert sent[0]["status"] == 403
    assert called == []
    assert b"Cross-site write blocked" in sent[1]["body"]


def test_same_host_origin_allows_browser_api_write():
    sent, called = _run(
        BrowserCSRFMiddleware(lambda *_args: None),
        _scope(browser_headers=[(b"origin", b"https://control.example")]),
    )

    assert sent[0]["status"] == 204
    assert called == [True]


def test_same_host_referer_allows_browser_api_write():
    sent, called = _run(
        BrowserCSRFMiddleware(lambda *_args: None),
        _scope(browser_headers=[(b"referer", b"https://control.example/admin")]),
    )

    assert sent[0]["status"] == 204
    assert called == [True]


def test_non_browser_client_without_origin_headers_remains_supported():
    sent, called = _run(BrowserCSRFMiddleware(lambda *_args: None), _scope())

    assert sent[0]["status"] == 204
    assert called == [True]


def test_cross_site_origin_does_not_block_safe_reads():
    sent, called = _run(
        BrowserCSRFMiddleware(lambda *_args: None),
        _scope(method="GET", browser_headers=[(b"origin", b"https://attacker.example")]),
    )

    assert sent[0]["status"] == 204
    assert called == [True]


def test_null_origin_is_rejected_for_browser_api_write():
    sent, called = _run(
        BrowserCSRFMiddleware(lambda *_args: None),
        _scope(browser_headers=[(b"origin", b"null")]),
    )

    assert sent[0]["status"] == 403
    assert called == []
