from contextvars import ContextVar
from uuid import uuid4

_REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)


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
