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


def test_admin_portal_uses_oidc_session_asset_version():
    client = TestClient(app)
    response = client.get("/admin")

    assert response.status_code == 200
    assert "/static/admin/app.js?v=20260718-oidc-session" in response.text
    assert "/static/admin/styles.css?v=20260718-oidc-session" in response.text


def test_admin_portal_uses_cookie_session_and_local_only_development_fallback():
    root = Path(__file__).resolve().parents[2]
    index_html = (root / "src/control_plane/app/static/admin/index.html").read_text()
    app_js = (root / "src/control_plane/app/static/admin/app.js").read_text()
    auth_headers = app_js.split("function authHeaders()", 1)[1].split("async function api", 1)[0]

    assert 'id="logoutButton"' in index_html
    assert 'credentials: "same-origin"' in app_js
    assert 'api("/auth/session")' in app_js
    assert '/api/v1/auth/oidc/login?next=/admin' in app_js
    assert '["localhost", "127.0.0.1", "::1"]' in app_js
    assert 'dev-control-plane-key' not in auth_headers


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


def test_admin_portal_exposes_database_linking_workflow():
    root = Path(__file__).resolve().parents[2]
    index_html = (root / "src/control_plane/app/static/admin/index.html").read_text()
    app_js = (root / "src/control_plane/app/static/admin/app.js").read_text()
    database_block = app_js.split("#databaseForm", 1)[1].split("#datasetForm", 1)[0]

    assert "asset-context-panel" in index_html
    assert "asset-status-grid" in index_html
    assert "useMockDatabase" in index_html
    assert "Connect a database" in index_html
    assert 'name="database_name"' in index_html
    assert 'name="sqlalchemy_uri"' in index_html
    assert 'postgresql+psycopg2://user:password@host:5432/database' in index_html
    assert 'name="database_id"' in index_html
    assert '<select id="ch_dsid" name="datasource_id"' in index_html
    assert 'api("/superset/databases"' in database_block
    assert 'loadAssets({ quiet: true })' in database_block
    assert "syncAssetFormsFromContext" in app_js
    assert "fillAssetCredentialSelect" in app_js
    assert "Mock Pagila Local" in app_js



def test_admin_portal_removes_editable_auth_fields_and_shows_operator_scope():
    root = Path(__file__).resolve().parents[2]
    index_html = (root / "src/control_plane/app/static/admin/index.html").read_text()
    app_js = (root / "src/control_plane/app/static/admin/app.js").read_text()

    assert 'id="apiKey"' not in index_html
    assert 'id="actorUserId"' not in index_html
    assert 'id="operatorProfile"' in index_html
    assert 'data-requires="admin"' in index_html
    assert "renderOperatorProfile" in app_js
    assert "updateActionVisibility" in app_js
    assert "actorCanManage" in app_js


def test_admin_portal_adds_table_filtering_and_pagination():
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/control_plane/app/static/admin/app.js").read_text()
    styles = (root / "src/control_plane/app/static/admin/styles.css").read_text()

    assert "data-table-filter" in app_js
    assert "data-table-page" in app_js
    assert "refreshStoredTable" in app_js
    assert "table-toolbar" in styles
    assert "table-page-controls" in styles


def test_admin_portal_conceals_generated_passwords_until_revealed():
    root = Path(__file__).resolve().parents[2]
    index_html = (root / "src/control_plane/app/static/admin/index.html").read_text()
    app_js = (root / "src/control_plane/app/static/admin/app.js").read_text()

    assert 'type="password" autocomplete="new-password"' in index_html
    assert "data-reveal-secret" in app_js
    assert "Concealed" in app_js
    assert "renderCredentialIssueResult" in app_js
    assert "showOutput(\"#credentialIssueOutput" not in app_js


def test_admin_portal_propagates_request_ids_to_errors():
    app_js = (Path(__file__).resolve().parents[2] / "src/control_plane/app/static/admin/app.js").read_text()

    assert '"X-Request-ID"' in app_js
    assert "error.requestId" in app_js
    assert "request ${error.requestId}" in app_js


def test_admin_portal_requires_typed_confirmation_for_destructive_actions():
    root = Path(__file__).resolve().parents[2]
    index_html = (root / "src/control_plane/app/static/admin/index.html").read_text()
    app_js = (root / "src/control_plane/app/static/admin/app.js").read_text()
    styles = (root / "src/control_plane/app/static/admin/styles.css").read_text()

    assert 'id="confirmModal"' in index_html
    assert 'id="confirmTokenInput"' in index_html
    assert "confirmDangerousAction" in app_js
    assert 'token: "DELETE"' in app_js
    assert 'payload.status.toUpperCase()' in app_js
    assert '["suspended", "disabled", "deleted"].includes(payload.status)' in app_js
    assert "confirm-modal" in styles
