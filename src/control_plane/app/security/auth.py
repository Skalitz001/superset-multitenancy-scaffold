from secrets import compare_digest

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from src.control_plane.app.core.alerting import record_auth_failure
from src.control_plane.app.core.config import get_settings
from src.control_plane.app.db.session import get_db
from src.control_plane.app.models.entities import Status, User


class Actor:
    def __init__(self, user: User):
        self.user = user
        self.user_id = user.id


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
    service_api_key: str | None = Header(default=None, alias="X-Control-Plane-Service-API-Key"),
) -> bool:
    settings = get_settings()
    configured_key = settings.control_plane_service_api_key
    if not configured_key and settings.app_env.lower() not in {"prod", "production"}:
        configured_key = settings.control_plane_api_key
    return _require_api_key(service_api_key, configured_key, "Control-plane service API key is not configured")


def get_current_actor(
    db: Session = Depends(get_db),
    api_key: str | None = Header(default=None, alias="X-Control-Plane-API-Key"),
    actor_user_id: int | None = Header(default=None, alias="X-Actor-User-Id"),
) -> Actor:
    require_control_plane_api_key(api_key)
    if actor_user_id is None:
        record_auth_failure("missing_actor_user_id")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="X-Actor-User-Id header is required")

    user = db.get(User, actor_user_id)
    if not user or user.status != Status.active:
        record_auth_failure("invalid_actor_user_id")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Actor user is not active or does not exist")
    return Actor(user)
