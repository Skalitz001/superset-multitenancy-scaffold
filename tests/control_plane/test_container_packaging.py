from pathlib import Path


ROOT = Path(__file__).parents[2]


def test_control_plane_image_declares_non_root_runtime_user():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "addgroup --system --gid 10001 controlplane" in dockerfile
    assert "adduser --system --uid 10001 --ingroup controlplane" in dockerfile
    assert "USER controlplane" in dockerfile


def test_control_plane_image_uses_pinned_base_and_runtime_lock():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "FROM python:3.12-slim@sha256:" in dockerfile
    assert "COPY requirements-runtime.lock ./" in dockerfile
    assert "-r requirements-runtime.lock" in dockerfile
    assert '"--timeout-keep-alive", "5"' in dockerfile
    assert '"--timeout-graceful-shutdown", "30"' in dockerfile


def test_ci_runs_non_root_read_only_migration_smoke_test():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "load: true" in workflow
    assert "docker run --rm --read-only --tmpfs /tmp --user controlplane" in workflow
    assert "test ! -w /app" in workflow
    assert "test -w /tmp" in workflow
    assert "python scripts/migrate_db.py" in workflow
    assert "python -m pip_audit --requirement requirements-runtime.lock" in workflow


def test_ci_validates_the_production_compose_model():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "production-compose:" in workflow
    assert "CONTROL_PLANE_ENV_FILE: /dev/null" in workflow
    assert "PROVISIONING_AGENT_SOCKET: /run/provisioning-agent/agent.sock" in workflow
    assert "docker compose --file infra/docker/production/docker-compose.yml config --quiet" in workflow
