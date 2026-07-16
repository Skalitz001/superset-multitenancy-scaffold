import asyncio

from src.control_plane.app.security.rate_limits import RequestRateLimitMiddleware


def _scope(
    path="/api/v1/superset/issue-credentials",
    *,
    client=("198.51.100.10", 1234),
    forwarded_for=None,
):
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode("ascii")))
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers,
        "server": ("test", 80),
        "client": client,
        "root_path": "",
    }


def test_high_cost_routes_are_rate_limited_per_source():
    sent = []

    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    middleware = RequestRateLimitMiddleware(
        app,
        enabled=True,
        window_seconds=60,
        limits={"auth": 20, "credentials": 1, "provisioning": 1},
    )
    asyncio.run(middleware(_scope(), receive, send))
    asyncio.run(middleware(_scope(), receive, send))

    assert sent[0]["status"] == 204
    assert sent[1]["status"] == 429
    headers = dict(sent[1]["headers"])
    assert headers[b"retry-after"] == b"60"
    assert headers[b"x-ratelimit-remaining"] == b"0"


def test_trusted_proxy_forwarding_partitions_rate_limit_buckets_by_client():
    sent = []

    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    middleware = RequestRateLimitMiddleware(
        app,
        enabled=True,
        window_seconds=60,
        limits={"auth": 20, "credentials": 1, "provisioning": 1},
        trusted_proxy_cidrs="10.0.0.0/8",
    )
    first_client = _scope(
        client=("10.0.0.10", 1234),
        forwarded_for="198.51.100.10, 10.0.0.11",
    )
    second_request_same_client = _scope(
        client=("10.0.0.10", 1234),
        forwarded_for="198.51.100.10, 10.0.0.11",
    )
    different_client = _scope(
        client=("10.0.0.10", 1234),
        forwarded_for="198.51.100.20, 10.0.0.11",
    )

    asyncio.run(middleware(first_client, receive, send))
    asyncio.run(middleware(second_request_same_client, receive, send))
    asyncio.run(middleware(different_client, receive, send))

    assert [message["status"] for message in sent if message["type"] == "http.response.start"] == [204, 429, 204]


def test_untrusted_peer_cannot_spoof_forwarded_rate_limit_identity():
    middleware = RequestRateLimitMiddleware(
        lambda *_args: None,
        enabled=True,
        window_seconds=60,
        limits={"auth": 1, "credentials": 1, "provisioning": 1},
        trusted_proxy_cidrs="10.0.0.0/8",
    )

    assert middleware._source_key(
        _scope(
            client=("198.51.100.99", 1234),
            forwarded_for="203.0.113.44",
        )
    ) == "198.51.100.99"


def test_rate_limit_can_be_disabled_and_ignores_unmatched_routes():
    calls = []

    async def app(_scope, _receive, _send):
        calls.append(True)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(_message):
        return None

    middleware = RequestRateLimitMiddleware(
        app,
        enabled=False,
        window_seconds=60,
        limits={"auth": 1, "credentials": 1, "provisioning": 1},
    )
    asyncio.run(middleware(_scope(), receive, send))
    asyncio.run(middleware(_scope("/api/v1/users"), receive, send))

    assert len(calls) == 2
