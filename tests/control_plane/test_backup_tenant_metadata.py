import hashlib
import json
from pathlib import Path
from unittest import mock

import pytest

from scripts import backup_control_plane, backup_tenant_metadata


def _write_manifest(path: Path, document: dict, mode: int = 0o600) -> Path:
    path.write_text(json.dumps(document))
    path.chmod(mode)
    return path


def test_backup_tenants_uses_each_service_and_writes_verified_artifacts(tmp_path):
    manifest = _write_manifest(
        tmp_path / "tenants.json",
        {
            "targets": [
                {"name": "tenant-a", "pg_service": "tenant-a-backup", "database_name": "superset_tenant_a"},
                {"name": "tenant-b", "pg_service": "tenant-b-backup", "database_name": "superset_tenant_b"},
            ]
        },
    )
    calls = []
    toc = ";" + chr(10) + "TABLE public.dashboard" + chr(10)

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command[0] == "pg_dump":
            dump_path = Path(next(value.removeprefix("--file=") for value in command if value.startswith("--file=")))
            dump_path.write_bytes(b"tenant-backup" + command[1].encode())
            return mock.Mock(stdout="", stderr="")
        return mock.Mock(stdout=toc, stderr="")

    with mock.patch.object(backup_control_plane.subprocess, "run", side_effect=fake_run):
        results = backup_tenant_metadata.backup_tenants(
            manifest_path=manifest,
            backup_dir=tmp_path / "backups",
            timestamp="20260716T130000Z",
        )

    assert [target.name for target, _artifacts in results] == ["tenant-a", "tenant-b"]
    assert {call[1]["env"]["PGSERVICE"] for call in calls} == {"tenant-a-backup", "tenant-b-backup"}
    assert all("password" not in " ".join(call[0]).lower() for call in calls)
    for target, artifacts in results:
        expected_dump = b"tenant-backup" + f"--dbname={target.database_name}".encode()
        assert artifacts.dump.read_bytes() == expected_dump
        assert artifacts.toc.read_text() == toc
        assert artifacts.checksum.read_text() == f"{hashlib.sha256(expected_dump).hexdigest()}  {artifacts.dump.name}\n"
        assert artifacts.dump.stat().st_mode & 0o777 == 0o600
        assert artifacts.toc.stat().st_mode & 0o777 == 0o600
        assert artifacts.checksum.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "backups").stat().st_mode & 0o777 == 0o700


def test_load_manifest_rejects_insecure_permissions_and_unknown_fields(tmp_path):
    insecure = _write_manifest(
        tmp_path / "insecure.json",
        {"targets": [{"name": "tenant-a", "pg_service": "tenant-a", "database_name": "db"}]},
        mode=0o644,
    )
    with pytest.raises(backup_tenant_metadata.BackupError, match="group- or world-accessible"):
        backup_tenant_metadata.load_manifest(insecure)

    invalid = _write_manifest(
        tmp_path / "invalid.json",
        {"targets": [{"name": "tenant-a", "pg_service": "tenant-a", "database_name": "db", "password": "secret"}]},
    )
    with pytest.raises(backup_tenant_metadata.BackupError, match="invalid shape"):
        backup_tenant_metadata.load_manifest(invalid)


def test_load_manifest_rejects_duplicate_and_unsafe_targets(tmp_path):
    duplicate = _write_manifest(
        tmp_path / "duplicate.json",
        {"targets": [
            {"name": "tenant-a", "pg_service": "tenant-a", "database_name": "db_a"},
            {"name": "tenant-a", "pg_service": "tenant-b", "database_name": "db_b"},
        ]},
    )
    with pytest.raises(backup_tenant_metadata.BackupError, match="duplicated"):
        backup_tenant_metadata.load_manifest(duplicate)

    unsafe = _write_manifest(
        tmp_path / "unsafe.json",
        {"targets": [{"name": "../host", "pg_service": "tenant-a", "database_name": "db"}]},
    )
    with pytest.raises(backup_tenant_metadata.BackupError, match="name is invalid"):
        backup_tenant_metadata.load_manifest(unsafe)


def test_batch_removes_completed_artifacts_when_a_later_target_fails(tmp_path):
    manifest = _write_manifest(
        tmp_path / "tenants.json",
        {"targets": [
            {"name": "tenant-a", "pg_service": "tenant-a", "database_name": "db_a"},
            {"name": "tenant-b", "pg_service": "tenant-b", "database_name": "db_b"},
        ]},
    )
    backup_dir = tmp_path / "backups"

    def fake_backup(**kwargs):
        if kwargs["artifact_prefix"] == "tenant-tenant-b":
            raise backup_tenant_metadata.BackupError("second target failed")
        backup_dir.mkdir(mode=0o700, exist_ok=True)
        dump = backup_dir / "tenant-tenant-a.dump"
        toc = backup_dir / "tenant-tenant-a.dump.toc"
        checksum = backup_dir / "tenant-tenant-a.dump.sha256"
        dump.write_bytes(b"dump")
        toc.write_text("toc")
        checksum.write_text("checksum")
        return backup_control_plane.BackupArtifacts(dump=dump, toc=toc, checksum=checksum)

    with mock.patch.object(backup_tenant_metadata, "create_postgres_backup", side_effect=fake_backup):
        with pytest.raises(backup_tenant_metadata.BackupError, match="second target failed"):
            backup_tenant_metadata.backup_tenants(manifest_path=manifest, backup_dir=backup_dir, timestamp="20260716T130001Z")

    assert not list(backup_dir.glob("*"))


def test_main_requires_protected_environment(monkeypatch, capsys):
    monkeypatch.delenv("TENANT_BACKUP_MANIFEST", raising=False)
    monkeypatch.delenv("BACKUP_DIR", raising=False)

    assert backup_tenant_metadata.main([]) == 1
    assert "TENANT_BACKUP_MANIFEST must be set" in capsys.readouterr().err
