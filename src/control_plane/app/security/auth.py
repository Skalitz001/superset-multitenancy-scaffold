from dataclasses import dataclass
from datetime import UTC, datetime
import base64
import hashlib
import hmac
import json
import time
from secrets import compare_digest

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from src.control_plane.app.core.alerting import record_auth_failure
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.db.session import get_db
from src.control_plane.app.models.entities import RevokedSession, ServiceToken, Status, SupersetInstance, Tenant, User


@dataclass(frozen=True)
class ServiceIdentity:
    subject: str
    tenant_slug: str
    instance_id: int



class Actor:
    def __init__(self, user: User, *, session_id: str | None = None, session_expires_at: float | None = None):
        self.user = user
        self.user_id = user.id
        self.session_id = session_id
        self.session_expires_at = session_expires_at


def _require_api_key(api_key: str | None, configured_key: str, failure_reason: str) -> bool:
    if not configured_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=failure_reason)
    if api_key is None or not compare_digest(api_key, configured_key):
        record_auth_failure("invalid_api_key")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid control-plane API key")
    return True


def require_control_plane_api_key(
    api_key: str | None = Header(default=None, alias="X-Control-Plane-API-Key"),
) -> bool:
    settings = get_settings()
    return _require_api_key(api_key, settings.control_plane_api_key, "Control-plane API key is not configured")


def require_service_api_key(
    db: Session = Depends(get_db),
    service_api_key: str | None = Header(default=None, alias="X-Control-Plane-Service-API-Key"),
    service_token: str | None = Header(default=None, alias="X-Control-Plane-Service-Token"),
) -> bool | ServiceIdentity:
    settings = get_settings()
    if service_token is not None:
        scheme, separator, token = service_token.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token.strip():
            record_auth_failure("invalid_service_authorization_header")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service bearer token")
        try:
            claims = _decode_signed_access_token(
                token.strip(),
                settings,
                keys_setting="control_plane_service_jwt_keys",
                expected_issuer=settings.control_plane_service_jwt_issuer,
                expected_audience=settings.control_plane_service_jwt_audience,
            )
        except (TypeError, ValueError):
            record_auth_failure("invalid_service_bearer_token")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service bearer token")
        tenant_slug = claims.get("tenant_slug")
        if not isinstance(tenant_slug, str) or not tenant_slug.strip():
            record_auth_failure("missing_service_tenant_claim")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Service token tenant claim is required")
        instance_id = claims.get("instance_id")
        if isinstance(instance_id, bool) or not isinstance(instance_id, int) or instance_id <= 0:
            record_auth_failure("missing_service_instance_claim")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Service token instance claim is required")
        registered = (
            db.query(ServiceToken)
            .join(SupersetInstance, SupersetInstance.id == ServiceToken.instance_id)
            .join(Tenant, Tenant.id == ServiceToken.tenant_id)
            .filter(
                ServiceToken.jti == claims["jti"],
                ServiceToken.instance_id == instance_id,
                ServiceToken.tenant_id == SupersetInstance.tenant_id,
                Tenant.slug == tenant_slug,
                Tenant.status == Status.active,
                SupersetInstance.status.in_((Status.provisioning, Status.active)),
                ServiceToken.revoked_at.is_(None),
                ServiceToken.expires_at > datetime.now(UTC),
            )
            .first()
        )
        if not registered:
            record_auth_failure("unregistered_or_revoked_service_bearer_token")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service bearer token")
        return ServiceIdentity(subject=claims["sub"], tenant_slug=tenant_slug, instance_id=instance_id)
    if settings.app_env.lower() in {"prod", "production"}:
        record_auth_failure("legacy_service_api_key_disabled")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Service bearer token is required",
        )
    configured_key = settings.control_plane_service_api_key
    if not configured_key and settings.app_env.lower() not in {"prod", "production"}:
        configured_key = settings.control_plane_api_key
    return _require_api_key(service_api_key, configured_key, "Control-plane service API key is not configured")


def _decode_base64url(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _configured_jwt_keys(settings, *, setting_name: str = "control_plane_jwt_keys") -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    for entry in getattr(settings, setting_name).split(","):
        entry = entry.strip()
        if not entry:
            continue
        key_id, separator, secret = entry.partition(":")
        if not separator or not key_id or not secret:
            raise ValueError("CONTROL_PLANE_JWT_KEYS must use key-id:secret entries")
        if key_id in keys:
            raise ValueError("CONTROL_PLANE_JWT_KEYS contains duplicate key IDs")
        keys[key_id] = secret.encode("utf-8")
    if not keys:
        raise ValueError("CONTROL_PLANE_JWT_KEYS is not configured")
    return keys


def _claim_timestamp(claims: dict, name: str) -> float | None:
    value = claims.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"JWT {name} claim is invalid")
    return float(value)


def _decode_signed_access_token(token: str, settings, *, keys_setting: str = "control_plane_jwt_keys", expected_issuer: str | None = None, expected_audience: str | None = None) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("JWT must have three segments")
    try:
        header = json.loads(_decode_base64url(parts[0]).decode("utf-8"))
        claims = json.loads(_decode_base64url(parts[1]).decode("utf-8"))
        signature = _decode_base64url(parts[2])
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("JWT encoding is invalid") from exc
    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ValueError("JWT algorithm is not allowed")
    if not isinstance(claims, dict):
        raise ValueError("JWT claims are invalid")

    keys = _configured_jwt_keys(settings, setting_name=keys_setting)
    key_id = header.get("kid")
    if key_id is None and len(keys) == 1:
        key = next(iter(keys.values()))
    elif isinstance(key_id, str) and key_id in keys:
        key = keys[key_id]
    else:
        raise ValueError("JWT key ID is invalid")
    expected_signature = hmac.new(
        key,
        f"{parts[0]}.{parts[1]}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not compare_digest(signature, expected_signature):
        raise ValueError("JWT signature is invalid")

    if claims.get("iss") != (expected_issuer or settings.control_plane_jwt_issuer):
        raise ValueError("JWT issuer is invalid")
    audience = claims.get("aud")
    if isinstance(audience, str):
        audiences = {audience}
    elif isinstance(audience, list) and all(isinstance(value, str) for value in audience):
        audiences = set(audience)
    else:
        audiences = set()
    if (expected_audience or settings.control_plane_jwt_audience) not in audiences:
        raise ValueError("JWT audience is invalid")

    now = time.time()
    expires_at = _claim_timestamp(claims, "exp")
    if expires_at is None or expires_at <= now:
        raise ValueError("JWT is expired")
    not_before = _claim_timestamp(claims, "nbf")
    if not_before is not None and not_before > now + 30:
        raise ValueError("JWT is not active")
    issued_at = _claim_timestamp(claims, "iat")
    if issued_at is not None and issued_at > now + 30:
        raise ValueError("JWT was issued in the future")
    if not isinstance(claims.get("sub"), str) or not claims["sub"].strip():
        raise ValueError("JWT subject is required")
    if not isinstance(claims.get("jti"), str) or not claims["jti"].strip():
        raise ValueError("JWT ID is required")
    return claims


def _actor_from_signed_token(db: Session, token: str, settings) -> Actor:
    try:
        claims = _decode_signed_access_token(token, settings)
    except (TypeError, ValueError):
        record_auth_failure("invalid_bearer_token")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    user = (
        db.query(User)
        .filter(User.external_identity_id == claims["sub"], User.status == Status.active)
        .first()
    )
    if not user:
        record_auth_failure("unknown_bearer_subject")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer subject is not an active user")
    if db.query(
        RevokedSession
    ).filter(
        RevokedSession.jti == claims["jti"],
        RevokedSession.expires_at > datetime.now(UTC),
    ).first():
        record_auth_failure("revoked_bearer_token")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer session has been revoked")
    return Actor(user, session_id=claims["jti"], session_expires_at=float(claims["exp"]))


def get_current_actor(
    db: Session = Depends(get_db),
    api_key: str | None = Header(default=None, alias="X-Control-Plane-API-Key"),
    actor_user_id: int | None = Header(default=None, alias="X-Actor-User-Id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    browser_session: str | None = Cookie(default=None, alias="cp_session"),
) -> Actor:
    settings = get_settings()
    if authorization is not None:
        scheme, separator, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token.strip():
            record_auth_failure("invalid_authorization_header")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer authorization is required")
        return _actor_from_signed_token(db, token.strip(), settings)
    if browser_session is not None:
        return _actor_from_signed_token(db, browser_session, settings)
    if settings.app_env.lower() in {"prod", "production"}:
        record_auth_failure("missing_browser_or_bearer_session")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authenticated session is required")
    require_control_plane_api_key(api_key)
    if actor_user_id is None:
        record_auth_failure("missing_actor_user_id")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="X-Actor-User-Id header is required")

    user = db.get(User, actor_user_id)
    if not user or user.status != Status.active:
        record_auth_failure("invalid_actor_user_id")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Actor user is not active or does not exist")
    return Actor(user)
