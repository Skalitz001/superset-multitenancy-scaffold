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


def require_service_api_key(
    api_key: str | None = Header(default=None, alias="X-Control-Plane-API-Key"),
) -> bool:
    settings = get_settings()
    if not settings.control_plane_api_key:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Control-plane API key is not configured")
    if api_key is None or not compare_digest(api_key, settings.control_plane_api_key):
        record_auth_failure("invalid_api_key")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid control-plane API key")
    return True


def get_current_actor(
    db: Session = Depends(get_db),
    api_key: str | None = Header(default=None, alias="X-Control-Plane-API-Key"),
    actor_user_id: int | None = Header(default=None, alias="X-Actor-User-Id"),
) -> Actor:
    require_service_api_key(api_key)
    if actor_user_id is None:
        record_auth_failure("missing_actor_user_id")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="X-Actor-User-Id header is required")

    user = db.get(User, actor_user_id)
    if not user or user.status != Status.active:
        record_auth_failure("invalid_actor_user_id")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Actor user is not active or does not exist")
    return Actor(user)
