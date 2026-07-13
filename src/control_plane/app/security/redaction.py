import re
from collections.abc import Mapping
from typing import Any


SENSITIVE_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "authorization",
        "csrf_token",
        "ciphertext",
        "control_plane_api_key",
        "database_password",
        "guest_token_jwt_secret",
        "password",
        "previous_secret_key",
        "secret",
        "secret_key",
        "superset_admin_password",
        "superset_password",
        "tenant_database_password",
        "token",
        "vault_token",
    }
)
_URI_USERINFO = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*://)(?P<userinfo>[^/\s@]+)@", re.IGNORECASE)
_AUTHORIZATION_VALUE = re.compile(
    r"(?P<prefix>[\"']?authorization[\"']?\s*[:=]\s*)(?:Bearer\s+)?[^\s,;}]+",
    re.IGNORECASE,
)
_BEARER_TOKEN = re.compile(r"\bBearer\s+[^\s,;]+", re.IGNORECASE)
_KEY_VALUE = re.compile(
    r"(?P<prefix>[\"']?(?:password|passwd|secret(?:[_-]key)?|token|access[_-]?token|api[_-]?key)[\"']?\s*[:=]\s*[\"']?)(?P<value>[^\"'\s,;}]+)",
    re.IGNORECASE,
)


def redact_sensitive_text(value: str) -> str:
    redacted = _URI_USERINFO.sub(r"\g<scheme>***:***@", value)
    redacted = _AUTHORIZATION_VALUE.sub(r"\g<prefix>Bearer [REDACTED]", redacted)
    redacted = _BEARER_TOKEN.sub("Bearer [REDACTED]", redacted)
    return _KEY_VALUE.sub(r"\g<prefix>[REDACTED]", redacted)


def redact_payload(value: Any) -> Any:
    if isinstance(value, Mapping):
        redacted = {}
        for key, item in value.items():
            normalized_key = str(key).lower().replace("-", "_")
            redacted[key] = "[REDACTED]" if normalized_key in SENSITIVE_KEYS else redact_payload(item)
        return redacted
    if isinstance(value, list):
        return [redact_payload(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_payload(item) for item in value)
    if isinstance(value, str):
        return redact_sensitive_text(value)
    return value
