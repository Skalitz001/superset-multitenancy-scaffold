"""Fail-closed Superset security bridge for production tenant images.

The module is copied into the immutable Superset image at build time. Runtime
configuration supplies the tenant-bound service token; no control-plane API key
fallback is permitted in production.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from superset.security import SupersetSecurityManager


logger = logging.getLogger(__name__)
_SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CONTEXT_CACHE: dict[str, Any] = {"loaded_at": 0.0, "payload": None}


def _is_production() -> bool:
    return os.getenv("SUPERSET_APP_ENV", os.getenv("APP_ENV", "development")).lower() in {"prod", "production"}


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value or any(character in value for character in "\r\n"):
        raise RuntimeError(f"{name} is required for the control-plane security bridge")
    return value


def _tenant_slug() -> str:
    value = _required_env("CONTROL_PLANE_TENANT_SLUG")
    if not _SLUG_PATTERN.fullmatch(value):
        raise RuntimeError("CONTROL_PLANE_TENANT_SLUG is invalid")
    return value


def _instance_id() -> int:
    value = _required_env("CONTROL_PLANE_INSTANCE_ID")
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RuntimeError("CONTROL_PLANE_INSTANCE_ID must be a positive integer") from exc
    if parsed <= 0:
        raise RuntimeError("CONTROL_PLANE_INSTANCE_ID must be a positive integer")
    return parsed


def _control_plane_url() -> str:
    value = os.getenv("CONTROL_PLANE_URL", "http://host.docker.internal:8080").strip().rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise RuntimeError("CONTROL_PLANE_URL must be an absolute HTTP(S) URL")
    if parsed.query or parsed.fragment:
        raise RuntimeError("CONTROL_PLANE_URL must not contain query or fragment data")
    if _is_production() and (
        parsed.scheme != "https"
        or parsed.hostname in {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
    ):
        raise RuntimeError("CONTROL_PLANE_URL must use a non-local HTTPS endpoint in production")
    return value


def control_plane_enabled() -> bool:
    if _is_production():
        return True
    return os.getenv("ENABLE_CONTROL_PLANE_SECURITY_MANAGER", "false").lower() in {"1", "true", "yes", "on"}


def _request_context() -> dict[str, Any]:
    tenant_slug = _tenant_slug()
    instance_id = _instance_id() if _is_production() or os.getenv("CONTROL_PLANE_INSTANCE_ID") else None
    service_token = os.getenv("CONTROL_PLANE_SERVICE_TOKEN", "").strip()
    headers = {"Accept": "application/json"}
    if service_token:
        if any(character in service_token for character in "\r\n"):
            raise RuntimeError("CONTROL_PLANE_SERVICE_TOKEN is invalid")
        headers["Authorization"] = f"Bearer {service_token}"
    elif _is_production():
        raise RuntimeError("CONTROL_PLANE_SERVICE_TOKEN is required in production")
    else:
        api_key = _required_env("CONTROL_PLANE_API_KEY")
        headers["X-Control-Plane-API-Key"] = api_key
    url = f"{_control_plane_url()}/api/v1/superset/security-context/{quote(tenant_slug, safe='')}"
    request = Request(url, headers=headers, method="GET")
    try:
        with urlopen(request, timeout=float(os.getenv("CONTROL_PLANE_TIMEOUT_SECONDS", "3"))) as response:
            body = response.read(1024 * 1024 + 1)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        if _is_production():
            raise RuntimeError("Control-plane security context is unavailable") from exc
        logger.warning("control_plane_security_context_unavailable")
        return {}
    if len(body) > 1024 * 1024:
        raise RuntimeError("Control-plane security context response is too large")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Control-plane security context response is invalid") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Control-plane security context response is invalid")
    tenant = payload.get("tenant")
    if not isinstance(tenant, dict) or tenant.get("slug") != tenant_slug or tenant.get("status") != "active":
        raise RuntimeError("Control-plane security context tenant binding is invalid")
    if instance_id is not None:
        context_instance = payload.get("instance")
        if not isinstance(context_instance, dict) or context_instance.get("id") != instance_id:
            raise RuntimeError("Control-plane security context instance binding is invalid")
    return payload


def load_control_plane_security_context(force: bool = False) -> dict[str, Any]:
    """Load a short-lived context; production never serves stale data on error."""
    try:
        ttl_seconds = max(1.0, min(float(os.getenv("CONTROL_PLANE_CONTEXT_CACHE_SECONDS", "30")), 300.0))
    except ValueError as exc:
        raise RuntimeError("CONTROL_PLANE_CONTEXT_CACHE_SECONDS is invalid") from exc
    now = time.time()
    cached = _CONTEXT_CACHE.get("payload")
    if not force and cached is not None and now - float(_CONTEXT_CACHE["loaded_at"]) < ttl_seconds:
        return cached
    payload = _request_context()
    if payload:
        _CONTEXT_CACHE["payload"] = payload
        _CONTEXT_CACHE["loaded_at"] = now
    return payload


def role_mapping_from_context() -> dict[str, list[str]]:
    context = load_control_plane_security_context()
    mappings: dict[str, list[str]] = {}
    for platform_role, role_data in (context.get("role_mappings") or {}).items():
        if not isinstance(role_data, dict):
            continue
        tenant_role = role_data.get("tenant_role_name")
        base_role = role_data.get("base_superset_role")
        if tenant_role:
            mappings[platform_role] = [tenant_role]
            mappings[tenant_role] = [tenant_role]
        if base_role:
            mappings[f"base:{platform_role}"] = [base_role]
    return mappings


class ControlPlaneSecurityManager(SupersetSecurityManager):
    """Map control-plane role claims and fail closed when context is stale."""

    def oauth_user_info(self, provider: str, response: Any = None) -> dict[str, Any]:
        parent = getattr(super(), "oauth_user_info", None)
        userinfo = dict(parent(provider, response) or {}) if callable(parent) else {}
        role_keys = set(userinfo.get("role_keys") or [])
        role_keys.update(self._extract_role_keys(response or {}))
        if role_keys:
            userinfo["role_keys"] = sorted(role_keys)
        return userinfo

    def auth_user_oauth(self, userinfo: dict[str, Any]):
        parent = getattr(super(), "auth_user_oauth", None)
        if not callable(parent):
            return None
        user = parent(userinfo)
        if user and os.getenv("CONTROL_PLANE_SYNC_ROLES_ON_LOGIN", "true").lower() in {"1", "true", "yes", "on"}:
            self._sync_user_roles_from_claims(user, userinfo)
        return user

    def _extract_role_keys(self, claims: Any) -> set[str]:
        if not isinstance(claims, dict):
            return set()
        auth_config = load_control_plane_security_context().get("auth", {})
        claim_keys = auth_config.get("role_claim_keys") or ["superset_roles", "roles", "groups"]
        role_keys: set[str] = set()
        for key in claim_keys:
            value = claims.get(key)
            if isinstance(value, str):
                role_keys.add(value)
            elif isinstance(value, (list, tuple, set)):
                role_keys.update(str(item) for item in value)
        return role_keys

    def _sync_user_roles_from_claims(self, user: Any, userinfo: dict[str, Any]) -> None:
        requested_keys = set(userinfo.get("role_keys") or [])
        mapping = role_mapping_from_context()
        role_names = sorted({role for key in requested_keys for role in mapping.get(key, [])})
        if not role_names:
            return
        roles = [role for role_name in role_names if (role := self.find_role(role_name))]
        if not roles:
            return
        user.roles = roles
        session = getattr(self, "get_session", None)
        session = session() if callable(session) else None
        if session is None and getattr(self, "appbuilder", None) is not None:
            session = getattr(self.appbuilder, "get_session", None)
            session = session() if callable(session) else None
        if session is None:
            raise RuntimeError("Superset role-sync session is unavailable")
        session.merge(user)
        session.commit()
