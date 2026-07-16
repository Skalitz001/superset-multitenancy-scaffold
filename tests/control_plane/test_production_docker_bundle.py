from pathlib import Path

import yaml


BUNDLE_DIR = Path("infra/docker/production")
COMPOSE_PATH = BUNDLE_DIR / "docker-compose.yml"


def _compose_config():
    return yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))


def test_production_bundle_is_separate_and_does_not_expose_control_plane():
    config = _compose_config()
    services = config["services"]
    app = services["control-plane"]
    migrate = services["control-plane-migrate"]
    worker = services["control-plane-worker"]
    proxy = services["proxy"]

    assert set(services) == {"control-plane-migrate", "control-plane", "control-plane-worker", "proxy"}
    assert "ports" not in app
    assert app["networks"] == ["control-plane"]
    assert app["volumes"] == ["${PROVISIONING_AGENT_SOCKET:?set the host provisioning-agent socket}:${PROVISIONING_AGENT_SOCKET:?set the container provisioning-agent socket}:ro"]
    assert app["read_only"] is True
    assert "ALL" in app["cap_drop"]
    assert "no-new-privileges:true" in app["security_opt"]
    assert app["depends_on"]["control-plane-migrate"]["condition"] == "service_completed_successfully"
    assert migrate["command"] == ["python", "scripts/migrate_db.py"]
    assert migrate["stop_grace_period"] == "30s"
    assert app["stop_grace_period"] == "30s"
    assert worker["command"] == ["python", "scripts/provisioning_outbox_worker.py", "--interval-seconds", "5", "--max-consecutive-failures", "5"]
    assert worker["depends_on"]["control-plane-migrate"]["condition"] == "service_completed_successfully"
    assert worker["networks"] == ["control-plane"]
    assert "ports" not in worker
    assert worker["volumes"] == app["volumes"]
    assert worker["read_only"] is True
    assert worker["restart"] == "unless-stopped"
    assert worker["stop_grace_period"] == "30s"
    assert proxy["stop_grace_period"] == "15s"
    assert proxy["container_name"] == "${TENANT_PROXY_CONTAINER:?set the stable tenant proxy container name}"
    assert app["command"][-4:] == ["--timeout-keep-alive", "5", "--timeout-graceful-shutdown", "30"]
    assert proxy["ports"] == ["80:80", "443:443"]
    assert proxy["depends_on"]["control-plane"]["condition"] == "service_healthy"

    rendered_text = COMPOSE_PATH.read_text(encoding="utf-8")
    assert "docker.sock" not in rendered_text
    assert "SUPERSET_SECRET_KEY:" not in rendered_text
    assert "DATABASE_URL:" not in rendered_text
    assert "VAULT_TOKEN:" not in rendered_text


def test_production_bundle_network_and_proxy_configuration_are_restricted():
    config = _compose_config()
    networks = config["networks"]
    proxy = config["services"]["proxy"]
    caddyfile = (BUNDLE_DIR / "Caddyfile").read_text(encoding="utf-8")

    assert networks["control-plane"]["internal"] is True
    assert "public" in proxy["networks"]
    assert "control-plane" in proxy["networks"]
    assert proxy["networks"] == ["public", "control-plane"]
    assert "tenant-proxy" not in networks
    assert "reverse_proxy control-plane:8080" in caddyfile
    assert "*.{$TENANT_BASE_DOMAIN}" in caddyfile
    assert "superset-{http.regexp.tenant.slug}:8088" in caddyfile
    assert "host.docker.internal" not in caddyfile



def test_production_superset_image_packages_the_maintained_security_bridge():
    dockerfile = (BUNDLE_DIR / "Dockerfile.superset").read_text(encoding="utf-8")
    bridge = (BUNDLE_DIR / "control_plane_security.py").read_text(encoding="utf-8")

    assert "ARG SUPERSET_BASE_IMAGE" in dockerfile
    assert "FROM $" + "{SUPERSET_BASE_IMAGE}" in dockerfile
    assert "COPY control_plane_security.py /app/pythonpath/control_plane_security.py" in dockerfile
    assert "USER superset" in dockerfile
    assert "CONTROL_PLANE_SERVICE_TOKEN" in bridge
    assert "X-Control-Plane-API-Key" in bridge
    assert "elif _is_production()" in bridge
    assert "Control-plane security context is unavailable" in bridge
    assert "stale" in bridge.lower()
