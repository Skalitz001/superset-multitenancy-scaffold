from src.control_plane.app.main import app


def test_openapi_marks_route_audience_tags():
    schema = app.openapi()
    tag_names = {tag["name"] for tag in schema["tags"]}
    assert {"public", "tenant-admin", "platform-admin", "service-only"} <= tag_names

    paths = schema["paths"]
    assert paths["/api/v1/health"]["get"]["tags"] == ["public"]
    assert paths["/api/v1/tenants"]["get"]["tags"] == ["tenant-admin"]
    assert paths["/api/v1/superset/health"]["post"]["tags"] == ["platform-admin"]
    assert paths["/api/v1/superset/security-context/{tenant_slug}"]["get"]["tags"] == ["service-only"]
