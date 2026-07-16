import pytest

from src.control_plane.app.core.tenant_routing import (
    build_tenant_network_name,
    build_tenant_url,
    normalize_tenant_base_domain,
    validate_tenant_proxy_container,
    validate_tenant_proxy_network,
)


def test_production_url_uses_instance_hostname_not_port():
    assert build_tenant_url(
        instance_slug="tenant-a-12",
        port=8099,
        app_env="production",
        base_domain="Superset.Example.com.",
    ) == "https://tenant-a-12.superset.example.com"


def test_development_url_keeps_local_port_behavior():
    assert build_tenant_url(
        instance_slug="tenant-a", port=8089, app_env="development"
    ) == "http://localhost:8089"


@pytest.mark.parametrize("value", ["", "localhost", "example.com/path", "-bad.example.com", "bad..example.com"])
def test_base_domain_rejects_unsafe_values(value):
    with pytest.raises(ValueError):
        normalize_tenant_base_domain(value)


@pytest.mark.parametrize("value", ["tenant-proxy", "tenant_proxy.v1"])
def test_proxy_network_accepts_bounded_names(value):
    assert validate_tenant_proxy_network(value) == value


def test_proxy_network_rejects_unsafe_names():
    with pytest.raises(ValueError):
        validate_tenant_proxy_network("tenant/proxy")


def test_tenant_network_names_are_bounded_and_stable():
    assert build_tenant_network_name("tenant-a-12") == "superset-tenant-tenant-a-12"
    long_slug = "tenant-" + "a" * 56
    network_name = build_tenant_network_name(long_slug)
    assert len(network_name) <= 63
    assert network_name == build_tenant_network_name(long_slug)


@pytest.mark.parametrize("value", ["superset-control-plane-production-proxy", "proxy.v1"])
def test_proxy_container_accepts_bounded_names(value):
    assert validate_tenant_proxy_container(value) == value


def test_proxy_container_rejects_unsafe_names():
    with pytest.raises(ValueError):
        validate_tenant_proxy_container("proxy/container")
