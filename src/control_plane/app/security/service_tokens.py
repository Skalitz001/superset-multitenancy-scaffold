import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from src.control_plane.app.models.entities import SupersetInstance, Tenant
from src.control_plane.app.security.auth import _configured_jwt_keys


@dataclass(frozen=True)
class IssuedServiceToken:
    token: str
    jti: str
    expires_at: datetime


def _encode_base64url(value: dict) -> str:
    encoded = json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).rstrip(b"=").decode("ascii")


def issue_service_token(*, instance: SupersetInstance, tenant: Tenant, settings) -> IssuedServiceToken:
    if instance.id is None or instance.id <= 0 or tenant.id is None or tenant.id <= 0:
        raise ValueError("Service token requires persisted tenant and instance records")
    if instance.tenant_id != tenant.id:
        raise ValueError("Service token tenant scope does not match the instance")
    keys = _configured_jwt_keys(settings, setting_name="control_plane_service_jwt_keys")
    key_id, key = next(iter(keys.items()))
    issued_at = int(time.time())
    expires_at = issued_at + settings.control_plane_service_token_ttl_seconds
    claims = {
        "aud": settings.control_plane_service_jwt_audience,
        "exp": expires_at,
        "iat": issued_at,
        "instance_id": instance.id,
        "iss": settings.control_plane_service_jwt_issuer,
        "jti": secrets.token_urlsafe(32),
        "sub": f"superset-instance-{instance.id}",
        "tenant_slug": tenant.slug,
    }
    header = {"alg": "HS256", "kid": key_id, "typ": "JWT"}
    encoded_header = _encode_base64url(header)
    encoded_claims = _encode_base64url(claims)
    signing_input = f"{encoded_header}.{encoded_claims}".encode("ascii")
    signature = base64.urlsafe_b64encode(hmac.new(key, signing_input, hashlib.sha256).digest()).rstrip(b"=").decode("ascii")
    return IssuedServiceToken(
        token=f"{encoded_header}.{encoded_claims}.{signature}",
        jti=claims["jti"],
        expires_at=datetime.fromtimestamp(expires_at, UTC),
    )
