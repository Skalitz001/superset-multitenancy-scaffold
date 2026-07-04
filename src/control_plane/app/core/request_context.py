from contextvars import ContextVar
from typing import NamedTuple
from uuid import uuid4

_REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)
_SOURCE_IP: ContextVar[str | None] = ContextVar("source_ip", default=None)
_USER_AGENT: ContextVar[str | None] = ContextVar("user_agent", default=None)


class RequestMetadataToken(NamedTuple):
    source_ip: object
    user_agent: object


def new_request_id() -> str:
    return uuid4().hex


def get_request_id() -> str | None:
    return _REQUEST_ID.get()


def set_request_id(request_id: str):
    return _REQUEST_ID.set(request_id)


def reset_request_id(token) -> None:
    _REQUEST_ID.reset(token)


def request_id_headers() -> dict[str, str]:
    request_id = get_request_id()
    return {"X-Request-ID": request_id} if request_id else {}


def set_request_metadata(*, source_ip: str | None = None, user_agent: str | None = None) -> RequestMetadataToken:
    return RequestMetadataToken(
        source_ip=_SOURCE_IP.set(source_ip),
        user_agent=_USER_AGENT.set(user_agent),
    )


def reset_request_metadata(token: RequestMetadataToken) -> None:
    _SOURCE_IP.reset(token.source_ip)
    _USER_AGENT.reset(token.user_agent)


def get_source_ip() -> str | None:
    return _SOURCE_IP.get()


def get_user_agent() -> str | None:
    return _USER_AGENT.get()


def request_context_payload() -> dict[str, str]:
    payload = {}
    request_id = get_request_id()
    source_ip = get_source_ip()
    user_agent = get_user_agent()
    if request_id:
        payload["correlation_id"] = request_id
    if source_ip:
        payload["source_ip"] = source_ip
    if user_agent:
        payload["user_agent"] = user_agent
    return payload
