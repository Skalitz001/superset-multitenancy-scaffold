import hashlib
import re


_DNS_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_INSTANCE_SLUG = _DNS_LABEL
_NETWORK_NAME = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9_.-]{0,61}[a-zA-Z0-9])?$")
_CONTAINER_NAME = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9_.-]{0,126}[a-zA-Z0-9])?$")


def normalize_tenant_base_domain(value: str) -> str:
    domain = value.strip().lower().rstrip(".")
    labels = domain.split(".") if domain else []
    if len(labels) < 2 or len(domain) > 253 or any(not _DNS_LABEL.fullmatch(label) for label in labels):
        raise ValueError("TENANT_BASE_DOMAIN must be a DNS domain with valid labels")
    return domain


def validate_tenant_proxy_network(value: str) -> str:
    network = value.strip()
    if not _NETWORK_NAME.fullmatch(network):
        raise ValueError("TENANT_PROXY_NETWORK must be a valid Docker network name")
    return network


def validate_tenant_proxy_container(value: str) -> str:
    container = value.strip()
    if not _CONTAINER_NAME.fullmatch(container):
        raise ValueError("TENANT_PROXY_CONTAINER must be a valid Docker container name")
    return container


def build_tenant_network_name(instance_slug: str) -> str:
    """Return a stable, bounded Docker network name for one tenant instance."""
    slug = instance_slug.strip().lower()
    if not _INSTANCE_SLUG.fullmatch(slug):
        raise ValueError("instance slug is not a valid tenant network identity")
    prefix = "superset-tenant-"
    if len(prefix) + len(slug) <= 63:
        return f"{prefix}{slug}"
    digest = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}{slug[:34]}-{digest}"


def build_tenant_url(
    *, instance_slug: str, port: int, app_env: str, base_domain: str = ""
) -> str:
    if app_env.lower() in {"prod", "production"}:
        if not _INSTANCE_SLUG.fullmatch(instance_slug):
            raise ValueError("instance slug is not a valid hostname label")
        return f"https://{instance_slug}.{normalize_tenant_base_domain(base_domain)}"
    return f"http://localhost:{port}"
