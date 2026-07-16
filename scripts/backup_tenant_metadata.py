#!/usr/bin/env python3
"""Create and verify credential-safe backups for registered tenant metadata databases."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import sys

from scripts.backup_control_plane import BackupArtifacts, BackupError, create_postgres_backup


_NAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_MAX_TARGETS = 256


@dataclass(frozen=True)
class BackupTarget:
    name: str
    pg_service: str
    database_name: str


def load_manifest(path: Path) -> tuple[BackupTarget, ...]:
    if path.is_symlink() or not path.is_file():
        raise BackupError(f"Tenant backup manifest is not a regular file: {path}")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise BackupError(f"Tenant backup manifest must not be group- or world-accessible: {path}")
    try:
        document = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupError(f"Tenant backup manifest is invalid: {path}") from exc
    if not isinstance(document, dict) or set(document) != {"targets"} or not isinstance(document["targets"], list):
        raise BackupError("Tenant backup manifest must contain only a targets list")
    if not document["targets"] or len(document["targets"]) > _MAX_TARGETS:
        raise BackupError(f"Tenant backup manifest must contain 1 to {_MAX_TARGETS} targets")

    targets: list[BackupTarget] = []
    names: set[str] = set()
    for index, raw_target in enumerate(document["targets"]):
        if not isinstance(raw_target, dict) or set(raw_target) != {"name", "pg_service", "database_name"}:
            raise BackupError(f"Tenant backup target {index} has an invalid shape")
        name = raw_target["name"]
        pg_service = raw_target["pg_service"]
        database_name = raw_target["database_name"]
        if not isinstance(name, str) or not _NAME_PATTERN.fullmatch(name):
            raise BackupError(f"Tenant backup target {index} name is invalid")
        if name in names:
            raise BackupError(f"Tenant backup target is duplicated: {name}")
        if not isinstance(pg_service, str) or not pg_service.strip() or any(character.isspace() for character in pg_service):
            raise BackupError(f"Tenant backup target {name} pg_service is invalid")
        if not isinstance(database_name, str) or not database_name.strip() or any(character.isspace() for character in database_name):
            raise BackupError(f"Tenant backup target {name} database_name is invalid")
        names.add(name)
        targets.append(BackupTarget(name=name, pg_service=pg_service, database_name=database_name))
    return tuple(targets)


def backup_tenants(*, manifest_path: Path, backup_dir: Path, timestamp: str | None = None) -> tuple[tuple[BackupTarget, BackupArtifacts], ...]:
    targets = load_manifest(manifest_path)
    created: list[tuple[BackupTarget, BackupArtifacts]] = []
    try:
        for target in targets:
            artifacts = create_postgres_backup(
                pg_service=target.pg_service,
                database_name=target.database_name,
                backup_dir=backup_dir,
                artifact_prefix=f"tenant-{target.name}",
                timestamp=timestamp,
            )
            created.append((target, artifacts))
    except Exception:
        for _target, artifacts in created:
            for path in (artifacts.dump, artifacts.toc, artifacts.checksum):
                path.unlink(missing_ok=True)
        raise
    return tuple(created)


def _required_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise BackupError(f"{name} must be set")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timestamp", help="UTC timestamp suffix for controlled reruns")
    args = parser.parse_args(argv)
    previous_umask = os.umask(0o077)
    try:
        results = backup_tenants(
            manifest_path=Path(_required_environment("TENANT_BACKUP_MANIFEST")).expanduser(),
            backup_dir=Path(_required_environment("BACKUP_DIR")).expanduser(),
            timestamp=args.timestamp,
        )
    except BackupError as exc:
        print(f"tenant backup failed: {exc}", file=sys.stderr)
        return 1
    finally:
        os.umask(previous_umask)

    for target, artifacts in results:
        print(f"target={target.name} backup={artifacts.dump} toc={artifacts.toc} checksum={artifacts.checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
