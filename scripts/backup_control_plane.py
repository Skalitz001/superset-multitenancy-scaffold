#!/usr/bin/env python3
"""Create and verify a credential-safe PostgreSQL control-plane backup."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import os
import re
import stat
import subprocess
import sys
from pathlib import Path


_TIMESTAMP_PATTERN = re.compile(r"^[0-9]{8}T[0-9]{6}Z$")


class BackupError(RuntimeError):
    """A backup could not be created and verified."""


@dataclass(frozen=True)
class BackupArtifacts:
    dump: Path
    toc: Path
    checksum: Path


def _private_directory(path: Path) -> None:
    if path.exists():
        if not path.is_dir():
            raise BackupError(f"Backup destination is not a directory: {path}")
    else:
        path.mkdir(parents=True, mode=0o700)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise BackupError(f"Backup destination must not be group- or world-accessible: {path}")


def _private_write(path: Path, content: str | bytes) -> None:
    mode = "xb" if isinstance(content, bytes) else "x"
    with path.open(mode) as handle:
        handle.write(content)
    path.chmod(0o600)


def _postgres_environment(pg_service: str) -> dict[str, str]:
    environment = {
        "HOME": os.environ.get("HOME", ""),
        "PATH": os.environ.get("PATH", ""),
        "PGSERVICE": pg_service,
    }
    for name in ("PGSERVICEFILE", "PGSYSCONFDIR", "PGSSLROOTCERT", "PGSSLCERT", "PGSSLKEY"):
        value = os.environ.get(name)
        if value:
            environment[name] = value
    return environment


def _run_checked(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )
    except FileNotFoundError as exc:
        raise BackupError(f"{command[0]} is not installed") from exc
    except subprocess.CalledProcessError as exc:
        raise BackupError(f"{command[0]} failed") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_postgres_backup(
    *,
    pg_service: str,
    database_name: str,
    backup_dir: Path,
    artifact_prefix: str,
    timestamp: str | None = None,
) -> BackupArtifacts:
    if not pg_service or any(character.isspace() for character in pg_service):
        raise BackupError("CONTROL_PLANE_PGSERVICE must be a non-empty service name")
    if not database_name.strip() or any(character.isspace() for character in database_name):
        raise BackupError("CONTROL_PLANE_DATABASE_NAME must be a non-empty database name")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?", artifact_prefix):
        raise BackupError("artifact prefix must be a lowercase slug")

    timestamp = timestamp or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    if not _TIMESTAMP_PATTERN.fullmatch(timestamp):
        raise BackupError("timestamp must use YYYYMMDDTHHMMSSZ")
    _private_directory(backup_dir)

    stem = f"{artifact_prefix}-{timestamp}"
    artifacts = BackupArtifacts(
        dump=backup_dir / f"{stem}.dump",
        toc=backup_dir / f"{stem}.dump.toc",
        checksum=backup_dir / f"{stem}.dump.sha256",
    )
    if any(path.exists() for path in (artifacts.dump, artifacts.toc, artifacts.checksum)):
        raise BackupError(f"Backup artifacts already exist for timestamp {timestamp}")

    environment = _postgres_environment(pg_service)
    try:
        _run_checked(
            [
                "pg_dump",
                f"--dbname={database_name}",
                "--format=custom",
                "--no-owner",
                "--no-acl",
                f"--file={artifacts.dump}",
            ],
            environment,
        )
        if not artifacts.dump.is_file() or artifacts.dump.stat().st_size == 0:
            raise BackupError("pg_dump produced an empty backup")
        artifacts.dump.chmod(0o600)

        restore_listing = _run_checked(["pg_restore", "--list", str(artifacts.dump)], environment)
        if not restore_listing.stdout.strip():
            raise BackupError("pg_restore produced an empty table-of-contents listing")
        _private_write(artifacts.toc, restore_listing.stdout)
        _private_write(
            artifacts.checksum,
            f"{_sha256(artifacts.dump)}  {artifacts.dump.name}\n",
        )
    except Exception:
        for path in (artifacts.dump, artifacts.toc, artifacts.checksum):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        raise

    return artifacts


def create_backup(
    *,
    pg_service: str,
    database_name: str,
    backup_dir: Path,
    timestamp: str | None = None,
) -> BackupArtifacts:
    return create_postgres_backup(
        pg_service=pg_service,
        database_name=database_name,
        backup_dir=backup_dir,
        artifact_prefix="control-plane",
        timestamp=timestamp,
    )

def _required_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise BackupError(f"{name} must be set")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--timestamp",
        help="UTC timestamp suffix for the artifact names (for controlled reruns)",
    )
    args = parser.parse_args(argv)

    previous_umask = os.umask(0o077)
    try:
        artifacts = create_backup(
            pg_service=_required_environment("CONTROL_PLANE_PGSERVICE"),
            database_name=_required_environment("CONTROL_PLANE_DATABASE_NAME"),
            backup_dir=Path(_required_environment("BACKUP_DIR")).expanduser(),
            timestamp=args.timestamp,
        )
    except BackupError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    finally:
        os.umask(previous_umask)

    print(f"backup={artifacts.dump}")
    print(f"toc={artifacts.toc}")
    print(f"checksum={artifacts.checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
