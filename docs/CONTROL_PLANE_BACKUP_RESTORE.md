# Control-Plane Backup and Restore Runbook

This runbook covers the PostgreSQL control-plane database. It is required for
the hardened Docker deployment and must be exercised in staging before
production approval. Tenant Superset metadata databases and external secret
systems require their own backup policies and are listed in the recovery
matrix below.

## Recovery Targets

Record these values in the release change and review them after every recovery
drill:

| Target | Required evidence |
| --- | --- |
| RPO | Maximum acceptable age of the latest verified control-plane backup. |
| RTO | Elapsed time from restore approval to `/readyz` accepting traffic. |
| Backup owner | Named operator or team responsible for successful jobs and alerts. |
| Restore owner | Named operator or team authorized to restore or promote a recovered database. |
| Storage | Encrypted, access-controlled storage outside the Docker host. |

The backup must remain usable if the application host is lost. Do not store the
only copy under the source tree, in a container writable layer, or on the same
host as PostgreSQL.

## Prerequisites

- Install PostgreSQL client tools matching the supported server major version.
- Use a dedicated backup role with read access to the control-plane database;
  do not use the application owner or PostgreSQL superuser for scheduled dumps.
- Provide connection settings through `PGSERVICE`, `.pgpass`, or an approved
  secret-injection mechanism. Never put a password in a shell command, commit,
  ticket, or backup filename. Use service names for `pg_dump`, `pg_restore`,
  `createdb`, and `dropdb` so credentials do not appear in process arguments.
- Set `DATABASE_URL` only in the protected migration job environment. The
  production application still requires it to use the PostgreSQL driver and a
  non-local host.

## Create and Verify a Backup

Run this from a trusted backup job host. The destination must be encrypted and
must have retention and deletion protection configured by the storage owner.

The repository utility below is the preferred implementation. It accepts only a
PostgreSQL service name and database name, refuses group/world-accessible
destinations, creates `0600` dump/TOC/checksum artifacts, verifies the custom
dump with `pg_restore --list`, and removes incomplete artifacts on failure:

```bash
set -Eeuo pipefail
umask 077

: "${CONTROL_PLANE_PGSERVICE:?set the protected pg_service.conf entry}"
: "${CONTROL_PLANE_DATABASE_NAME:?set the control-plane database name}"
: "${BACKUP_DIR:?set an encrypted backup destination}"

PYTHONPATH=. python scripts/backup_control_plane.py
```

Expected output names the `backup`, `toc`, and `checksum` artifacts. Upload all
three as one retention unit.

For environments that cannot run the repository utility, the equivalent
manual commands are:

```bash
set -Eeuo pipefail
umask 077

: "${CONTROL_PLANE_PGSERVICE:?set the protected pg_service.conf entry}"
: "${CONTROL_PLANE_DATABASE_NAME:?set the control-plane database name}"
: "${BACKUP_DIR:?set an encrypted backup destination}"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_path="${BACKUP_DIR}/control-plane-${timestamp}.dump"
mkdir -p -- "${BACKUP_DIR}"

PGSERVICE="${CONTROL_PLANE_PGSERVICE}" pg_dump \
  --dbname="${CONTROL_PLANE_DATABASE_NAME}" \
  --format=custom \
  --no-owner \
  --no-acl \
  --file="${backup_path}"

test -s "${backup_path}"
pg_restore --list "${backup_path}" > "${backup_path}.toc"
sha256sum "${backup_path}" > "${backup_path}.sha256"
```

Verify the uploaded object checksum and record the backup timestamp, database
server identity, Alembic revision, storage object IDs, and job result. The TOC
is metadata only; do not treat it as a restore.

Before the first production schedule and at least once per retention period,
perform a restore drill using the procedure below. A successful `pg_dump`
exit status alone is not backup evidence.

## Back Up Tenant Superset Metadata

Each registered tenant metadata database must have its own provider backup or
verified PostgreSQL dump. When the database is reachable through protected
`pg_service.conf` entries, use the repository batch utility with a manifest
stored outside the source tree and mode `0600`:

```json
{
  "targets": [
    {"name": "tenant-a", "pg_service": "tenant-a-backup", "database_name": "superset_tenant_a"},
    {"name": "tenant-b", "pg_service": "tenant-b-backup", "database_name": "superset_tenant_b"}
  ]
}
```

Run the job from a trusted backup host; the manifest contains no passwords and
`pg_dump` receives only the service name and database name:

```bash
set -Eeuo pipefail
umask 077

: "${TENANT_BACKUP_MANIFEST:?set the protected tenant backup manifest}"
: "${BACKUP_DIR:?set an encrypted backup destination}"

PYTHONPATH=. python scripts/backup_tenant_metadata.py
```

The utility validates every target, writes `0600` custom-format dump/TOC/checksum
artifacts under a `0700` destination, and verifies each dump with
`pg_restore --list`. If any target fails, artifacts created by that batch are
removed so operators do not mistake a partial run for a complete tenant backup.
Restore each target into an isolated database with the restore procedure below,
then run the supported Superset migration and tenant smoke checks.

## Restore Into an Isolated Environment

Restore into a new PostgreSQL database or isolated PostgreSQL instance. Do not
restore over the live database during an incident until the recovered copy has
passed validation and an explicit promotion decision has been recorded.

```bash
set -Eeuo pipefail
umask 077

: "${CONTROL_PLANE_ADMIN_PGSERVICE:?set the isolated admin pg_service.conf entry}"
: "${CONTROL_PLANE_RESTORE_PGSERVICE:?set the isolated restore pg_service.conf entry}"
: "${CONTROL_PLANE_RESTORE_DATABASE_NAME:?set the empty restore database name}"
: "${BACKUP_PATH:?set the local verified dump path}"

sha256sum --check "${BACKUP_PATH}.sha256"
pg_restore --list "${BACKUP_PATH}" > /dev/null

PGSERVICE="${CONTROL_PLANE_ADMIN_PGSERVICE}" dropdb --if-exists \
  "${CONTROL_PLANE_RESTORE_DATABASE_NAME}"
PGSERVICE="${CONTROL_PLANE_ADMIN_PGSERVICE}" createdb \
  "${CONTROL_PLANE_RESTORE_DATABASE_NAME}"
PGSERVICE="${CONTROL_PLANE_RESTORE_PGSERVICE}" pg_restore \
  --dbname="${CONTROL_PLANE_RESTORE_DATABASE_NAME}" \
  --clean \
  --if-exists \
  --no-owner \
  --no-acl \
  "${BACKUP_PATH}"
```

For managed PostgreSQL, use the provider's database-create API instead of
`createdb` and configure the isolated service names through the provider's
approved secret-injection mechanism.

Run migrations only after confirming the restored database's current revision.
The application must not use `Base.metadata.create_all()` as a restore step.
Use the repository migration job with the restored `DATABASE_URL` and verify
that the database reaches the packaged Alembic head:

```bash
: "${DATABASE_URL:?set the protected restore DATABASE_URL}"
.venv/bin/python scripts/migrate_db.py
.venv/bin/python -c \
  'from sqlalchemy import create_engine, text; import os; e=create_engine(os.environ["DATABASE_URL"]); print(e.connect().execute(text("select version_num from alembic_version")).all())'
```

Do not point a recovered application at production traffic until the
following checks pass:

1. `/readyz` reports the expected migration head.
2. The recovered service starts without falling back to development settings.
3. Tenant, instance, role-assignment, health, and audit row counts are
   plausible against the backup record.
4. A non-secret control-plane read and an authorized tenant-scoped read pass.
5. Secret references and key metadata resolve through the approved secret
   system. Never print or compare plaintext secret values in validation logs.
6. Audit events remain append-only and the recovered instance lifecycle state
   matches the incident decision.

Capture command output, timestamps, image digest, migration revision, and
operator approvals as drill evidence. Destroy the isolated database only after
the evidence has been exported and retention requirements are satisfied.

## Recovery Matrix

| State | Required backup or recovery action |
| --- | --- |
| Control-plane database | Restore this runbook's custom-format dump, then run migration and readiness checks. |
| Tenant Superset metadata database | Restore the tenant-specific provider backup or volume snapshot, then run Superset migration and tenant smoke tests. |
| Secret references and encryption keys | Restore references and key metadata from the secret manager. Recover the active key and permitted previous keys before decrypting control-plane records. |
| Generated config or Compose files | Regenerate from versioned templates and secret references. Do not restore plaintext credentials from generated files. |
| Docker host | Rebuild from the approved host baseline, pull immutable image digests, reconnect managed state, and repeat service smoke tests. |

## Failure and Escalation

- Mark the backup job failed if the dump, upload, checksum, TOC, or retention
  verification fails. Do not silently overwrite the last known-good backup.
- Freeze destructive lifecycle actions while a restore or promotion decision is
  pending.
- Preserve the original database and audit trail until the incident owner
  approves promotion or rollback.
- After recovery, record actual RPO/RTO, missing controls, and follow-up owners;
  a drill that cannot produce this evidence does not satisfy the recovery-evidence requirement.
