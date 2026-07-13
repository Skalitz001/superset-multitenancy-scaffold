from pathlib import Path


ROOT = Path(__file__).parents[2]


def test_control_plane_image_declares_non_root_runtime_user():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "adduser --system --ingroup controlplane" in dockerfile
    assert "USER controlplane" in dockerfile


def test_ci_runs_non_root_read_only_migration_smoke_test():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")

    assert "load: true" in workflow
    assert "docker run --rm --read-only --tmpfs /tmp --user controlplane" in workflow
    assert "test ! -w /app" in workflow
    assert "test -w /tmp" in workflow
    assert "python scripts/migrate_db.py" in workflow
