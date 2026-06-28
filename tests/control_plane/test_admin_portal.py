from pathlib import Path

from fastapi.testclient import TestClient

from src.control_plane.app.main import app


def test_admin_portal_serves_static_shell():
    client = TestClient(app)
    response = client.get("/admin")
    assert response.status_code == 200
    assert "Multitenancy Control Plane" in response.text
    assert "/static/admin/app.js" in response.text
    assert "launchAccessForm" in response.text
    assert "Create Login &amp; Launch Link" in response.text
    assert "Active / Total People" in response.text
    assert "Admin connection" not in response.text


def test_admin_portal_uses_base_autostart_cleanup_asset_version():
    client = TestClient(app)
    response = client.get("/admin")

    assert response.status_code == 200
    assert "/static/admin/app.js?v=20260628-base-autostart-cleanup" in response.text
    assert "/static/admin/styles.css?v=20260628-base-autostart-cleanup" in response.text


def test_launch_access_frontend_preserves_generated_credentials_during_refresh():
    app_js = (Path(__file__).resolve().parents[2] / "src/control_plane/app/static/admin/app.js").read_text()
    submit_block = app_js.split("#launchAccessForm", 1)[1].split("#tenantForm", 1)[0]
    refresh_block = app_js.split("async function refreshAfterLaunch(result)", 1)[1].split("async function submitJson", 1)[0]

    index_html = (Path(__file__).resolve().parents[2] / "src/control_plane/app/static/admin/index.html").read_text()

    assert "cache: \"no-store\"" in app_js
    assert "name=\"force_new_instance\"" in index_html
    assert "renderLaunchProgress(payload);" in submit_block
    assert submit_block.index("renderLaunchProgress(payload);") < submit_block.index("await api(\"/superset/launch-access\"")
    assert submit_block.index("renderLaunchResult(result);") < submit_block.index("await refreshAfterLaunch(result);")
    assert "toast(`Dashboard refresh failed: ${error.message}`, \"error\");" in submit_block
    assert "renderLaunchResult(result);" in refresh_block


def test_instance_open_frontend_activates_before_opening():
    app_js = (Path(__file__).resolve().parents[2] / "src/control_plane/app/static/admin/app.js").read_text()

    assert "data-open-instance" in app_js
    assert "openInstanceFromTable" in app_js
    assert "api(`/instances/${instanceId}/lifecycle`" in app_js
    assert "JSON.stringify({ status: \"active\" })" in app_js

