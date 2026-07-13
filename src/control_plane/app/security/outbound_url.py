from __future__ import annotations

import socket
from ipaddress import ip_address
from typing import Callable, Iterable
from urllib.parse import urlsplit

from src.control_plane.app.core.config import Settings, get_settings


class SupersetURLPolicyError(ValueError):
    pass

FORBIDDEN_METADATA_ADDRESSES = {
    ip_address("169.254.169.254"),
    ip_address("100.100.100.200"),
    ip_address("fd00:ec2::254"),
}


Resolver = Callable[..., Iterable[tuple]]


def _patterns(raw: str) -> set[str]:
    return {item.strip().rstrip(".").lower() for item in raw.split(",") if item.strip()}


def _host_matches(host: str, patterns: set[str]) -> bool:
    for pattern in patterns:
        if pattern.startswith("*."):
            suffix = pattern[1:]
            if host.endswith(suffix) and host != suffix[1:]:
                return True
        elif host == pattern:
            return True
    return False


def _ports(raw: str) -> set[int]:
    ports: set[int] = set()
    for value in raw.split(","):
        value = value.strip()
        if not value:
            continue
        try:
            port = int(value)
        except ValueError as exc:
            raise SupersetURLPolicyError("Allowed Superset ports must be integers") from exc
        if not 1 <= port <= 65535:
            raise SupersetURLPolicyError("Allowed Superset ports must be between 1 and 65535")
        ports.add(port)
    return ports


def _resolved_addresses(host: str, port: int, resolver: Resolver | None) -> set:
    resolve = resolver or socket.getaddrinfo
    try:
        records = resolve(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SupersetURLPolicyError("Superset host could not be resolved") from exc

    addresses = set()
    for record in records:
        sockaddr = record[4]
        if sockaddr:
            addresses.add(ip_address(sockaddr[0]))
    if not addresses:
        raise SupersetURLPolicyError("Superset host did not resolve to an address")
    return addresses


def validate_superset_base_url(
    base_url: str,
    *,
    resolve_dns: bool,
    settings: Settings | None = None,
    resolver: Resolver | None = None,
) -> str:
    config = settings or get_settings()
    parsed = urlsplit(base_url)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SupersetURLPolicyError("Superset URL must use http or https")
    if parsed.username or parsed.password:
        raise SupersetURLPolicyError("Superset URL must not contain credentials")
    if parsed.query or parsed.fragment:
        raise SupersetURLPolicyError("Superset base URL must not contain a query or fragment")

    hostname = parsed.hostname
    if not hostname:
        raise SupersetURLPolicyError("Superset URL must include a hostname")
    host = hostname.rstrip(".").lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise SupersetURLPolicyError("Superset hostname is invalid") from exc

    production = config.app_env.lower() in {"prod", "production"}
    allowed_hosts = _patterns(config.allowed_superset_hosts)
    private_hosts = _patterns(config.allowed_private_superset_hosts)
    if production:
        if scheme != "https":
            raise SupersetURLPolicyError("Superset URL must use https in production")
        if not allowed_hosts or not _host_matches(host, allowed_hosts):
            raise SupersetURLPolicyError("Superset host is not in the production allowlist")

    port = parsed.port or (443 if scheme == "https" else 80)
    if production:
        allowed_ports = _ports(config.allowed_superset_ports)
        if port not in allowed_ports:
            raise SupersetURLPolicyError("Superset port is not in the production allowlist")

    if resolve_dns:
        for address in _resolved_addresses(host, port, resolver):
            if address in FORBIDDEN_METADATA_ADDRESSES:
                raise SupersetURLPolicyError("Superset host resolved to a metadata service address")
            if address.is_link_local or address.is_unspecified or address.is_multicast or address.is_reserved:
                raise SupersetURLPolicyError("Superset host resolved to a forbidden address")
            if production and (address.is_private or address.is_loopback):
                if not _host_matches(host, private_hosts):
                    raise SupersetURLPolicyError("Superset host resolved to an unapproved private address")

    return base_url.rstrip("/")
