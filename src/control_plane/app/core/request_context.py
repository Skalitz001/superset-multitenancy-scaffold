from contextvars import ContextVar
from typing import NamedTuple
from uuid import uuid4

_REQUEST_ID: ContextVar[str | None] = ContextVar("request_id", default=None)
_SOURCE_IP: ContextVar[str | None] = ContextVar("source_ip", default=None)
_USER_AGENT: ContextVar[str | None] = ContextVar("user_agent", default=None)
_TRACE_ID: ContextVar[str | None] = ContextVar("trace_id", default=None)


class RequestMetadataToken(NamedTuple):
    source_ip: object
    user_agent: object
    trace_id: object


def new_request_id() -> str:
    return uuid4().hex


def new_trace_id() -> str:
    return uuid4().hex


def new_span_id() -> str:
    return uuid4().hex[:16]


def trace_id_from_traceparent(traceparent: str | None) -> str | None:
    if not traceparent:
        return None
    parts = traceparent.split("-")
    if len(parts) != 4:
        return None
    version, trace_id, span_id, flags = parts
    if version != "00":
        return None
    if len(trace_id) != 32 or len(span_id) != 16 or len(flags) != 2:
        return None
    if trace_id == "0" * 32 or span_id == "0" * 16:
        return None
    try:
        int(trace_id + span_id + flags, 16)
    except ValueError:
        return None
    return trace_id


def get_request_id() -> str | None:
    return _REQUEST_ID.get()


def set_request_id(request_id: str):
    return _REQUEST_ID.set(request_id)


def reset_request_id(token) -> None:
    _REQUEST_ID.reset(token)


def get_trace_id() -> str | None:
    return _TRACE_ID.get()


def set_trace_id(trace_id: str):
    return _TRACE_ID.set(trace_id)


def reset_trace_id(token) -> None:
    _TRACE_ID.reset(token)


def request_id_headers() -> dict[str, str]:
    request_id = get_request_id()
    return {"X-Request-ID": request_id} if request_id else {}


def trace_context_headers() -> dict[str, str]:
    trace_id = get_trace_id()
    if not trace_id:
        return {}
    return {"traceparent": f"00-{trace_id}-{new_span_id()}-01"}


def outbound_context_headers() -> dict[str, str]:
    return {**request_id_headers(), **trace_context_headers()}


def set_request_metadata(
    *,
    source_ip: str | None = None,
    user_agent: str | None = None,
    trace_id: str | None = None,
) -> RequestMetadataToken:
    return RequestMetadataToken(
        source_ip=_SOURCE_IP.set(source_ip),
        user_agent=_USER_AGENT.set(user_agent),
        trace_id=_TRACE_ID.set(trace_id),
    )


def reset_request_metadata(token: RequestMetadataToken) -> None:
    _SOURCE_IP.reset(token.source_ip)
    _USER_AGENT.reset(token.user_agent)
    _TRACE_ID.reset(token.trace_id)


def get_source_ip() -> str | None:
    return _SOURCE_IP.get()


def get_user_agent() -> str | None:
    return _USER_AGENT.get()


def request_context_payload() -> dict[str, str]:
    payload = {}
    request_id = get_request_id()
    source_ip = get_source_ip()
    user_agent = get_user_agent()
    trace_id = get_trace_id()
    if request_id:
        payload["correlation_id"] = request_id
    if source_ip:
        payload["source_ip"] = source_ip
    if user_agent:
        payload["user_agent"] = user_agent
    if trace_id:
        payload["trace_id"] = trace_id
    return payload
