import hashlib
from pathlib import Path
from unittest import mock

import pytest

from scripts import backup_control_plane


def test_create_backup_uses_service_name_and_writes_verified_artifacts(tmp_path):
    calls = []
    toc = ";" + chr(10) + "TABLE public.users" + chr(10)

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command[0] == "pg_dump":
            dump_path = Path(next(value.removeprefix("--file=") for value in command if value.startswith("--file=")))
            dump_path.write_bytes(b"custom-format-backup")
            return mock.Mock(stdout="", stderr="")
        return mock.Mock(stdout=toc, stderr="")

    with mock.patch.object(backup_control_plane.subprocess, "run", side_effect=fake_run):
        artifacts = backup_control_plane.create_backup(
            pg_service="control-plane-backup",
            database_name="control_plane",
            backup_dir=tmp_path / "backups",
            timestamp="20260716T120000Z",
        )

    assert artifacts.dump.read_bytes() == b"custom-format-backup"
    assert artifacts.toc.read_text() == toc
    assert artifacts.checksum.read_text() == (
        f"{hashlib.sha256(b'custom-format-backup').hexdigest()}  {artifacts.dump.name}" + chr(10)
    )
    assert all(call[1]["env"]["PGSERVICE"] == "control-plane-backup" for call in calls)
    assert all("password" not in " ".join(call[0]).lower() for call in calls)
    assert all("DATABASE_URL" not in call[1]["env"] for call in calls)
    assert artifacts.dump.stat().st_mode & 0o777 == 0o600
    assert artifacts.toc.stat().st_mode & 0o777 == 0o600
    assert artifacts.checksum.stat().st_mode & 0o777 == 0o600
    assert artifacts.dump.parent.stat().st_mode & 0o777 == 0o700


def test_create_backup_removes_partial_artifacts_when_restore_verification_fails(tmp_path):
    def fake_run(command, **_kwargs):
        if command[0] == "pg_dump":
            dump_path = Path(next(value.removeprefix("--file=") for value in command if value.startswith("--file=")))
            dump_path.write_bytes(b"partial")
            return mock.Mock(stdout="", stderr="")
        raise backup_control_plane.subprocess.CalledProcessError(1, command)

    with mock.patch.object(backup_control_plane.subprocess, "run", side_effect=fake_run):
        with pytest.raises(backup_control_plane.BackupError, match="pg_restore failed"):
            backup_control_plane.create_backup(
                pg_service="control-plane-backup",
                database_name="control_plane",
                backup_dir=tmp_path / "backups",
                timestamp="20260716T120001Z",
            )

    assert not list((tmp_path / "backups").glob("*"))


def test_create_backup_rejects_insecure_destination_permissions(tmp_path):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(mode=0o755)

    with pytest.raises(backup_control_plane.BackupError, match="group- or world-accessible"):
        backup_control_plane.create_backup(
            pg_service="control-plane-backup",
            database_name="control_plane",
            backup_dir=backup_dir,
            timestamp="20260716T120002Z",
        )


def test_main_requires_protected_environment(monkeypatch, capsys):
    monkeypatch.delenv("CONTROL_PLANE_PGSERVICE", raising=False)
    monkeypatch.delenv("CONTROL_PLANE_DATABASE_NAME", raising=False)
    monkeypatch.delenv("BACKUP_DIR", raising=False)

    assert backup_control_plane.main([]) == 1
    assert "CONTROL_PLANE_PGSERVICE must be set" in capsys.readouterr().err
