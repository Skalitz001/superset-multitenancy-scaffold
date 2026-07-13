from types import SimpleNamespace

from starlette.requests import Request

from src.control_plane.app import main


def _request(peer, forwarded_for=None):
    headers = []
    if forwarded_for is not None:
        headers.append((b"x-forwarded-for", forwarded_for.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/healthz",
        "raw_path": b"/healthz",
        "query_string": b"",
        "headers": headers,
        "server": ("test", 80),
        "client": (peer, 1234),
        "root_path": "",
    }
    return Request(scope)


def test_forwarded_for_is_ignored_from_untrusted_peer(monkeypatch):
    monkeypatch.setattr(main, "settings", SimpleNamespace(trusted_proxy_cidrs="10.0.0.0/8"))

    assert main._source_ip(_request("198.51.100.10", "203.0.113.20")) == "198.51.100.10"


def test_forwarded_for_uses_first_untrusted_address_from_trusted_proxy(monkeypatch):
    monkeypatch.setattr(main, "settings", SimpleNamespace(trusted_proxy_cidrs="10.0.0.0/8"))

    assert main._source_ip(_request("10.0.0.10", "203.0.113.20, 10.0.0.11")) == "203.0.113.20"
