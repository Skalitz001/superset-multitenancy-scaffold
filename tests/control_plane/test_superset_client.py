from unittest import mock

from src.control_plane.app.core.request_context import reset_request_id, set_request_id
from src.control_plane.app.integrations.superset_client import SupersetClient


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
