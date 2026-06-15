# Superset Role Permission Sync

Status: verified locally.

Implemented endpoint:

```text
POST /api/v1/superset/sync-role-permissions-local
```

Purpose:

- Copy permissions from a base Superset role, such as `Alpha` or `Gamma`, into a tenant-specific role, such as `TenantAManager`.
- This makes tenant-specific roles usable instead of empty shells.

Verified result:

```text
docs/integration/SUPERSET_ROLE_PERMISSION_SYNC_RESULT.txt
```

Current verified output:

```json
{
  "instance_id": 1,
  "source_role_name": "Alpha",
  "target_role_name": "TenantAManager",
  "source_permission_count": 133,
  "target_permission_count_before": 0,
  "target_permission_count_after": 133,
  "inserted_permission_count": 133
}
```

Run again:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make run
```

In another terminal:

```bash
./scripts/sync_demo_role_permissions.sh
```

## Important implementation note

This endpoint writes directly to the Superset metadata database table:

```text
ab_permission_view_role
```

This is acceptable for the local dedicated-instance MVP, where the control plane owns provisioning and metadata DB access.

For production, prefer one of these hardened approaches:

1. Add a secured Superset-side plugin/API for role permission copying.
2. Run a tenant-local Superset CLI command inside the tenant container.
3. Use direct DB sync only from a restricted provisioner service account.

## Current local metadata DB

The verified local Docker Superset metadata database is:

```text
postgresql+psycopg://superset:superset@localhost:15432/superset
```
