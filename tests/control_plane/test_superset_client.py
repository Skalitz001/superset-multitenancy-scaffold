import socket
from unittest import mock

import pytest

from src.control_plane.app.core.request_context import reset_request_id, reset_request_metadata, set_request_id, set_request_metadata
from src.control_plane.app.integrations.superset_client import SupersetClient, SupersetCredentials
from src.control_plane.app.security import outbound_url


@pytest.fixture(autouse=True)
def resolve_superset_example(monkeypatch):
    def resolve(host, port, *, type):
        return [(socket.AF_INET, type, socket.IPPROTO_TCP, "", ("93.184.216.34", port))]

    monkeypatch.setattr(outbound_url.socket, "getaddrinfo", resolve)


def test_create_database_disables_write_capable_sql_lab_features_by_default():
    client = SupersetClient("http://superset.example")

    with mock.patch.object(SupersetClient, "authenticated_post", return_value={"id": 7}) as post:
        result = client.create_database(
            "access-token",
            "csrf-token",
            database_name="Warehouse",
            sqlalchemy_uri="postgresql+psycopg2://user:pass@warehouse.example.com:5432/app",
        )

    assert result == {"id": 7}
    post.assert_called_once()
    _, _, path_arg, payload = post.call_args.args
    assert path_arg == "/api/v1/database/"
    assert payload["allow_ctas"] is False
    assert payload["allow_cvas"] is False
    assert payload["allow_dml"] is False
    assert payload["allow_run_async"] is False


def test_authenticated_writes_propagate_request_id():
    client = SupersetClient("http://superset.example")
    token = set_request_id("req-superset-1")
    response = mock.Mock()
    response.json.return_value = {"id": 7}
    response.raise_for_status.return_value = None

    try:
        with mock.patch("httpx.post", return_value=response) as post:
            result = client.authenticated_post("access-token", "csrf-token", "/api/v1/database/", {"database_name": "Warehouse"})
    finally:
        reset_request_id(token)

    assert result == {"id": 7}
    assert post.call_args.kwargs["headers"]["X-Request-ID"] == "req-superset-1"


def test_authenticated_gets_propagate_request_id():
    client = SupersetClient("http://superset.example")
    token = set_request_id("req-superset-2")
    response = mock.Mock()
    response.json.return_value = {"result": []}
    response.raise_for_status.return_value = None

    try:
        with mock.patch("httpx.get", return_value=response) as get:
            result = client.authenticated_get("access-token", "/api/v1/database/")
    finally:
        reset_request_id(token)

    assert result == {"result": []}
    assert get.call_args.kwargs["headers"]["X-Request-ID"] == "req-superset-2"


def test_authenticated_writes_propagate_trace_context():
    client = SupersetClient("http://superset.example")
    token = set_request_id("req-superset-trace")
    metadata_token = set_request_metadata(trace_id="0123456789abcdef0123456789abcdef")
    response = mock.Mock()
    response.status_code = 200
    response.json.return_value = {"id": 8}
    response.raise_for_status.return_value = None

    try:
        with mock.patch("httpx.post", return_value=response) as post:
            client.authenticated_post("access-token", "csrf-token", "/api/v1/database/", {"database_name": "Warehouse"})
    finally:
        reset_request_metadata(metadata_token)
        reset_request_id(token)

    headers = post.call_args.kwargs["headers"]
    assert headers["X-Request-ID"] == "req-superset-trace"
    assert headers["traceparent"].startswith("00-0123456789abcdef0123456789abcdef-")
    assert headers["traceparent"].endswith("-01")


def test_health_and_login_propagate_trace_context():
    client = SupersetClient("http://superset.example")
    metadata_token = set_request_metadata(trace_id="abcdefabcdefabcdefabcdefabcdefab")
    health_response = mock.Mock()
    health_response.status_code = 200
    health_response.json.return_value = {"status": "ok"}
    health_response.raise_for_status.return_value = None
    login_response = mock.Mock()
    login_response.status_code = 200
    login_response.json.return_value = {"access_token": "token"}
    login_response.raise_for_status.return_value = None

    try:
        with mock.patch("httpx.get", return_value=health_response) as get:
            assert client.health() == {"status": "ok"}
        with mock.patch("httpx.post", return_value=login_response) as post:
            assert client.login(SupersetCredentials("http://superset.example", "admin", "secret")) == "token"
    finally:
        reset_request_metadata(metadata_token)

    assert get.call_args.kwargs["headers"]["traceparent"].startswith("00-abcdefabcdefabcdefabcdefabcdefab-")
    assert post.call_args.kwargs["headers"]["traceparent"].startswith("00-abcdefabcdefabcdefabcdefabcdefab-")
    assert get.call_args.kwargs["follow_redirects"] is False
    assert post.call_args.kwargs["follow_redirects"] is False

def test_update_user_omits_password_when_not_rotating_credentials():
    client = SupersetClient("http://superset.example")

    with mock.patch.object(SupersetClient, "authenticated_put", return_value={"id": 44}) as put:
        result = client.update_user(
            "access-token",
            "csrf-token",
            44,
            username="revoked_user",
            first_name="Revoked",
            last_name="User",
            email="revoked@example.local",
            role_ids=[],
            active=False,
        )

    assert result == {"id": 44}
    payload = put.call_args.args[3]
    assert payload["roles"] == []
    assert payload["active"] is False
    assert "password" not in payload
