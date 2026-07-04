from unittest import mock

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
