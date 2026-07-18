from __future__ import annotations

from dataclasses import dataclass
import base64
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from src.control_plane.app.security.auth import _configured_jwt_keys


OIDC_FLOW_COOKIE = "cp_oidc_flow"
BROWSER_SESSION_COOKIE = "cp_session"
OIDC_CALLBACK_PATH = "/api/v1/auth/oidc/callback"
_MAX_OIDC_DOCUMENT_BYTES = 1024 * 1024
_FLOW_TTL_SECONDS = 600


class OIDCAuthenticationError(ValueError):
    """An OIDC response failed the control-plane trust contract."""


@dataclass(frozen=True)
class OIDCFlow:
    state: str
    nonce: str
    code_verifier: str
    next_path: str


def _issuer(settings) -> str:
    return settings.oidc_issuer_url.strip().rstrip("/")


def _safe_next_path(value: str | None) -> str:
    candidate = (value or "/admin").strip()
    parsed = urlsplit(candidate)
    if (
        not candidate.startswith("/")
        or candidate.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or any(character in candidate for character in "\r\n\\")
    ):
        return "/admin"
    return candidate


def _active_signing_key(settings) -> tuple[str, bytes]:
    keys = _configured_jwt_keys(settings)
    return next(iter(keys.items()))


def _same_origin_https(endpoint: str, issuer: str) -> bool:
    try:
        endpoint_url = urlsplit(endpoint)
        issuer_url = urlsplit(issuer)
        return (
            endpoint_url.scheme == "https"
            and endpoint_url.username is None
            and endpoint_url.password is None
            and endpoint_url.query == ""
            and endpoint_url.fragment == ""
            and endpoint_url.hostname == issuer_url.hostname
            and (endpoint_url.port or 443) == (issuer_url.port or 443)
        )
    except ValueError:
        return False


def _json_response(response: httpx.Response, context: str) -> dict[str, Any]:
    if len(response.content) > _MAX_OIDC_DOCUMENT_BYTES:
        raise OIDCAuthenticationError(f"OIDC {context} response is too large")
    try:
        response.raise_for_status()
        value = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise OIDCAuthenticationError(f"OIDC {context} request failed") from exc
    if not isinstance(value, dict):
        raise OIDCAuthenticationError(f"OIDC {context} response is invalid")
    return value


def _discovery_document(client: httpx.Client, settings) -> dict[str, Any]:
    issuer = _issuer(settings)
    response = client.get(
        f"{issuer}/.well-known/openid-configuration",
        headers={"Accept": "application/json"},
    )
    document = _json_response(response, "discovery")
    if document.get("issuer") != issuer:
        raise OIDCAuthenticationError("OIDC discovery issuer does not match configuration")
    for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        endpoint = document.get(name)
        if not isinstance(endpoint, str) or not _same_origin_https(endpoint, issuer):
            raise OIDCAuthenticationError(f"OIDC {name} must use the configured issuer origin")
    return document


def _encode_flow_cookie(settings, flow: OIDCFlow) -> str:
    key_id, key = _active_signing_key(settings)
    now = int(time.time())
    return jwt.encode(
        {
            "iss": settings.control_plane_jwt_issuer,
            "aud": "control-plane-oidc-flow",
            "iat": now,
            "exp": now + _FLOW_TTL_SECONDS,
            "state": flow.state,
            "nonce": flow.nonce,
            "code_verifier": flow.code_verifier,
            "next_path": flow.next_path,
        },
        key,
        algorithm="HS256",
        headers={"kid": key_id, "typ": "JWT"},
    )


def _decode_flow_cookie(settings, value: str) -> OIDCFlow:
    try:
        header = jwt.get_unverified_header(value)
        if header.get("alg") != "HS256" or not isinstance(header.get("kid"), str):
            raise OIDCAuthenticationError("OIDC flow cookie algorithm is invalid")
        key = _configured_jwt_keys(settings).get(header["kid"])
        if key is None:
            raise OIDCAuthenticationError("OIDC flow cookie key is invalid")
        claims = jwt.decode(
            value,
            key,
            algorithms=["HS256"],
            audience="control-plane-oidc-flow",
            issuer=settings.control_plane_jwt_issuer,
            options={"require": ["exp", "iat", "iss", "aud", "state", "nonce", "code_verifier"]},
            leeway=30,
        )
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        raise OIDCAuthenticationError("OIDC flow cookie is invalid or expired") from exc
    required = (claims.get("state"), claims.get("nonce"), claims.get("code_verifier"))
    if not all(isinstance(item, str) and item for item in required):
        raise OIDCAuthenticationError("OIDC flow cookie claims are invalid")
    return OIDCFlow(
        state=claims["state"],
        nonce=claims["nonce"],
        code_verifier=claims["code_verifier"],
        next_path=_safe_next_path(claims.get("next_path")),
    )


def build_authorization_request(
    settings,
    *,
    next_path: str | None = None,
    client: httpx.Client | None = None,
) -> tuple[str, str]:
    owns_client = client is None
    client = client or httpx.Client(timeout=settings.oidc_http_timeout_seconds, follow_redirects=False)
    try:
        document = _discovery_document(client, settings)
    except httpx.HTTPError as exc:
        raise OIDCAuthenticationError("OIDC discovery request failed") from exc
    finally:
        if owns_client:
            client.close()

    code_verifier = secrets.token_urlsafe(64)
    code_challenge = base64.urlsafe_b64encode(
        hashlib.sha256(code_verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    flow = OIDCFlow(
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        code_verifier=code_verifier,
        next_path=_safe_next_path(next_path),
    )
    parameters = {
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "response_type": "code",
        "scope": settings.oidc_scopes,
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{document['authorization_endpoint']}?{urlencode(parameters)}", _encode_flow_cookie(settings, flow)


def _id_token_signing_key(document: dict[str, Any], jwks: dict[str, Any], id_token: str):
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise OIDCAuthenticationError("OIDC ID token header is invalid") from exc
    if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
        raise OIDCAuthenticationError("OIDC ID token must use RS256 with a key ID")
    signing_algorithms = document.get("id_token_signing_alg_values_supported")
    if isinstance(signing_algorithms, list) and "RS256" not in signing_algorithms:
        raise OIDCAuthenticationError("OIDC provider does not advertise RS256 ID tokens")
    keys = jwks.get("keys")
    if not isinstance(keys, list):
        raise OIDCAuthenticationError("OIDC JWKS response is invalid")
    matching = [
        key for key in keys
        if isinstance(key, dict)
        and key.get("kid") == header["kid"]
        and key.get("kty") == "RSA"
        and key.get("use", "sig") == "sig"
        and key.get("alg", "RS256") == "RS256"
    ]
    if len(matching) != 1:
        raise OIDCAuthenticationError("OIDC ID token signing key is unavailable or ambiguous")
    try:
        return jwt.PyJWK.from_dict(matching[0], algorithm="RS256").key
    except (jwt.PyJWTError, ValueError) as exc:
        raise OIDCAuthenticationError("OIDC ID token signing key is invalid") from exc


def complete_authorization(
    settings,
    *,
    flow_cookie: str,
    state: str,
    code: str,
    client: httpx.Client | None = None,
) -> tuple[dict[str, Any], str]:
    flow = _decode_flow_cookie(settings, flow_cookie)
    if not secrets.compare_digest(flow.state, state):
        raise OIDCAuthenticationError("OIDC state does not match the login request")
    if not code or len(code) > 4096 or any(character in code for character in "\r\n"):
        raise OIDCAuthenticationError("OIDC authorization code is invalid")

    owns_client = client is None
    client = client or httpx.Client(timeout=settings.oidc_http_timeout_seconds, follow_redirects=False)
    try:
        document = _discovery_document(client, settings)
        token_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings.oidc_redirect_uri,
            "client_id": settings.oidc_client_id,
            "code_verifier": flow.code_verifier,
        }
        methods = document.get("token_endpoint_auth_methods_supported")
        if not isinstance(methods, list) or "client_secret_basic" in methods:
            token_response = client.post(
                document["token_endpoint"],
                data=token_data,
                auth=(settings.oidc_client_id, settings.oidc_client_secret),
                headers={"Accept": "application/json"},
            )
        elif "client_secret_post" in methods:
            token_response = client.post(
                document["token_endpoint"],
                data={**token_data, "client_secret": settings.oidc_client_secret},
                headers={"Accept": "application/json"},
            )
        else:
            raise OIDCAuthenticationError("OIDC provider does not support a confidential client")
        token_payload = _json_response(token_response, "token")
        id_token = token_payload.get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise OIDCAuthenticationError("OIDC token response does not contain an ID token")
        jwks = _json_response(
            client.get(document["jwks_uri"], headers={"Accept": "application/json"}),
            "JWKS",
        )
        signing_key = _id_token_signing_key(document, jwks, id_token)
        claims = jwt.decode(
            id_token,
            signing_key,
            algorithms=["RS256"],
            audience=settings.oidc_client_id,
            issuer=_issuer(settings),
            options={"require": ["exp", "iat", "iss", "aud", "sub", "nonce"]},
            leeway=30,
        )
    except httpx.HTTPError as exc:
        raise OIDCAuthenticationError("OIDC provider request failed") from exc
    except jwt.PyJWTError as exc:
        raise OIDCAuthenticationError("OIDC ID token validation failed") from exc
    finally:
        if owns_client:
            client.close()

    nonce = claims.get("nonce")
    subject = claims.get("sub")
    if not isinstance(nonce, str) or not secrets.compare_digest(nonce, flow.nonce):
        raise OIDCAuthenticationError("OIDC nonce does not match the login request")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 255:
        raise OIDCAuthenticationError("OIDC subject is invalid")
    audience = claims.get("aud")
    if isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != settings.oidc_client_id:
        raise OIDCAuthenticationError("OIDC authorized party is invalid")
    return claims, flow.next_path


def issue_browser_session(settings, *, subject: str, identity_expires_at: int | float) -> tuple[str, int]:
    key_id, key = _active_signing_key(settings)
    now = int(time.time())
    expires_at = min(now + settings.oidc_session_ttl_seconds, int(identity_expires_at))
    if expires_at <= now:
        raise OIDCAuthenticationError("OIDC identity has already expired")
    token = jwt.encode(
        {
            "iss": settings.control_plane_jwt_issuer,
            "aud": settings.control_plane_jwt_audience,
            "sub": subject,
            "iat": now,
            "nbf": now,
            "exp": expires_at,
            "jti": secrets.token_urlsafe(24),
        },
        key,
        algorithm="HS256",
        headers={"kid": key_id, "typ": "JWT"},
    )
    return token, expires_at
