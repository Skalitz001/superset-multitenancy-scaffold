import base64
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt
import pytest

from src.control_plane.app.security.oidc import (
    OIDCAuthenticationError,
    build_authorization_request,
    complete_authorization,
    issue_browser_session,
)


def _settings():
    return SimpleNamespace(
        app_env="production",
        oidc_issuer_url="https://idp.example.com",
        oidc_client_id="control-plane-browser",
        oidc_client_secret="oidc-client-secret-value",
        oidc_redirect_uri="https://control.example.com/api/v1/auth/oidc/callback",
        oidc_scopes="openid profile email",
        oidc_http_timeout_seconds=5,
        oidc_session_ttl_seconds=900,
        control_plane_jwt_keys="active:browser-session-signing-key-with-at-least-32-bytes",
        control_plane_jwt_issuer="https://control.example.com",
        control_plane_jwt_audience="control-plane",
    )


def _base64url_integer(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _provider_documents(private_key, id_token_holder, token_forms):
    public_numbers = private_key.public_key().public_numbers()
    discovery = {
        "issuer": "https://idp.example.com",
        "authorization_endpoint": "https://idp.example.com/authorize",
        "token_endpoint": "https://idp.example.com/token",
        "jwks_uri": "https://idp.example.com/jwks",
        "token_endpoint_auth_methods_supported": ["client_secret_basic"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": "provider-key-1",
                "n": _base64url_integer(public_numbers.n),
                "e": _base64url_integer(public_numbers.e),
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json=discovery)
        if request.url.path == "/token":
            token_forms.append(parse_qs(request.content.decode("utf-8")))
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json={"id_token": id_token_holder["value"]})
        if request.url.path == "/jwks":
            return httpx.Response(200, json=jwks)
        raise AssertionError(f"Unexpected provider request: {request.url}")

    return discovery, httpx.MockTransport(handler)


def test_oidc_authorization_code_flow_uses_pkce_and_validates_rs256_identity():
    settings = _settings()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    id_token_holder = {"value": None}
    token_forms = []
    _discovery, transport = _provider_documents(private_key, id_token_holder, token_forms)

    with httpx.Client(transport=transport, follow_redirects=False) as client:
        authorization_url, flow_cookie = build_authorization_request(
            settings,
            next_path="/admin",
            client=client,
        )
        parameters = parse_qs(urlsplit(authorization_url).query)
        flow_claims = jwt.decode(flow_cookie, options={"verify_signature": False})
        assert parameters["response_type"] == ["code"]
        assert parameters["code_challenge_method"] == ["S256"]
        assert parameters["state"] == [flow_claims["state"]]
        assert parameters["nonce"] == [flow_claims["nonce"]]
        assert "code_verifier" not in parameters

        now = int(time.time())
        id_token_holder["value"] = jwt.encode(
            {
                "iss": settings.oidc_issuer_url,
                "aud": settings.oidc_client_id,
                "sub": "operator-subject-1",
                "iat": now,
                "exp": now + 600,
                "nonce": flow_claims["nonce"],
            },
            private_key,
            algorithm="RS256",
            headers={"kid": "provider-key-1"},
        )
        claims, next_path = complete_authorization(
            settings,
            flow_cookie=flow_cookie,
            state=flow_claims["state"],
            code="one-time-code",
            client=client,
        )

    assert claims["sub"] == "operator-subject-1"
    assert next_path == "/admin"
    assert token_forms[0]["grant_type"] == ["authorization_code"]
    assert token_forms[0]["code_verifier"] == [flow_claims["code_verifier"]]
    assert "client_secret" not in token_forms[0]


def test_oidc_flow_rejects_state_mismatch_and_cross_origin_discovery():
    settings = _settings()
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    holder = {"value": "unused"}
    _discovery, transport = _provider_documents(private_key, holder, [])
    with httpx.Client(transport=transport, follow_redirects=False) as client:
        _authorization_url, flow_cookie = build_authorization_request(settings, client=client)
        with pytest.raises(OIDCAuthenticationError, match="state"):
            complete_authorization(
                settings,
                flow_cookie=flow_cookie,
                state="attacker-state",
                code="one-time-code",
                client=client,
            )

    def malicious_discovery(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "issuer": settings.oidc_issuer_url,
                "authorization_endpoint": "https://attacker.example/authorize",
                "token_endpoint": "https://idp.example.com/token",
                "jwks_uri": "https://idp.example.com/jwks",
            },
        )

    with httpx.Client(transport=httpx.MockTransport(malicious_discovery)) as client:
        with pytest.raises(OIDCAuthenticationError, match="configured issuer origin"):
            build_authorization_request(settings, client=client)


def test_browser_session_is_shorter_than_identity_and_uses_rotatable_key_id():
    settings = _settings()
    now = int(time.time())
    token, expires_at = issue_browser_session(
        settings,
        subject="operator-subject-1",
        identity_expires_at=now + 300,
    )
    header = jwt.get_unverified_header(token)
    claims = jwt.decode(token, options={"verify_signature": False})

    assert header["alg"] == "HS256"
    assert header["kid"] == "active"
    assert claims["sub"] == "operator-subject-1"
    assert expires_at == claims["exp"]
    assert expires_at <= now + 300
    assert claims["jti"]
