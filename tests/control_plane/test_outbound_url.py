import socket
from types import SimpleNamespace

import pytest

from src.control_plane.app.integrations import superset_client
from src.control_plane.app.integrations.superset_client import SupersetClient, SupersetClientError
from src.control_plane.app.security.outbound_url import SupersetURLPolicyError, validate_superset_base_url


def _settings(**overrides):
    values = {
        "app_env": "development",
        "allowed_superset_hosts": "",
        "allowed_private_superset_hosts": "",
        "allowed_superset_ports": "443",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _resolver(address):
    def resolve(host, port, *, type):
        return [(socket.AF_INET, type, socket.IPPROTO_TCP, "", (address, port))]

    return resolve


def test_production_allows_https_host_and_port_with_public_dns():
    result = validate_superset_base_url(
        "https://tenant-a.superset.example.com",
        resolve_dns=True,
        settings=_settings(
            app_env="production",
            allowed_superset_hosts="*.superset.example.com",
        ),
        resolver=_resolver("93.184.216.34"),
    )

    assert result == "https://tenant-a.superset.example.com"


@pytest.mark.parametrize(
    "url",
    [
        "ftp://tenant-a.superset.example.com",
        "https://user:password@tenant-a.superset.example.com",
        "https://tenant-a.superset.example.com?token=secret",
        "https://tenant-a.superset.example.com#fragment",
    ],
)
def test_rejects_unsafe_base_url_shapes(url):
    with pytest.raises(SupersetURLPolicyError):
        validate_superset_base_url(url, resolve_dns=False, settings=_settings())


def test_production_requires_https_and_explicit_host_allowlist():
    with pytest.raises(SupersetURLPolicyError, match="https"):
        validate_superset_base_url(
            "http://tenant-a.superset.example.com",
            resolve_dns=False,
            settings=_settings(app_env="production", allowed_superset_hosts="*.superset.example.com"),
        )

    with pytest.raises(SupersetURLPolicyError, match="allowlist"):
        validate_superset_base_url(
            "https://tenant-a.superset.example.com",
            resolve_dns=False,
            settings=_settings(app_env="production"),
        )


def test_production_rejects_private_dns_unless_host_is_explicitly_approved():
    settings = _settings(
        app_env="production",
        allowed_superset_hosts="*.superset.internal",
    )
    with pytest.raises(SupersetURLPolicyError, match="private"):
        validate_superset_base_url(
            "https://tenant-a.superset.internal",
            resolve_dns=True,
            settings=settings,
            resolver=_resolver("10.20.30.40"),
        )

    settings.allowed_private_superset_hosts = "*.superset.internal"
    result = validate_superset_base_url(
        "https://tenant-a.superset.internal",
        resolve_dns=True,
        settings=settings,
        resolver=_resolver("10.20.30.40"),
    )
    assert result == "https://tenant-a.superset.internal"


@pytest.mark.parametrize(
    ("address", "message"),
    [
        ("169.254.169.254", "metadata service"),
        ("100.100.100.200", "metadata service"),
        ("fd00:ec2::254", "metadata service"),
        ("224.0.0.1", "forbidden"),
    ],
)
def test_metadata_and_forbidden_resolutions_are_always_rejected(address, message):
    with pytest.raises(SupersetURLPolicyError, match=message):
        validate_superset_base_url(
            "http://metadata.invalid",
            resolve_dns=True,
            settings=_settings(),
            resolver=_resolver(address),
        )


def test_superset_client_blocks_policy_failure_before_http(monkeypatch):
    called = False

    def fail_policy(*args, **kwargs):
        raise SupersetURLPolicyError("blocked destination")

    def unexpected_http(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("HTTP should not be called")

    monkeypatch.setattr(superset_client, "validate_superset_base_url", fail_policy)
    monkeypatch.setattr(superset_client.httpx, "get", unexpected_http)

    with pytest.raises(SupersetClientError, match="blocked destination"):
        SupersetClient("https://blocked.example").health()

    assert called is False
