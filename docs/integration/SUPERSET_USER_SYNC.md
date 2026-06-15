# Superset User and Role Sync

Status: initial sync verified locally.

Implemented endpoint:

```text
POST /api/v1/superset/sync-user
```

What it does:

1. Loads a registered Superset instance from the control-plane DB.
2. Loads a control-plane user and platform role.
3. Logs into the tenant Superset instance using bootstrap/admin credentials.
4. Gets a CSRF token.
5. Finds or creates a tenant-specific Superset role.
6. Finds or creates the Superset user.
7. Writes an audit event.

Verified result:

```text
docs/integration/SUPERSET_USER_SYNC_RESULT.txt
```

Example:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make run
```

In another terminal:

```bash
./scripts/sync_demo_user.sh
```

Expected first-run response:

```json
{
  "instance_id": 1,
  "user_id": 2,
  "superset_user_id": 4,
  "superset_role_id": 8,
  "superset_role_name": "TenantAManager",
  "created_user": true,
  "created_role": true
}
```

Expected later runs return `created_user: false` and `created_role: false` if both already exist.

## Current limitation

Tenant-specific roles are created by name but permissions are not copied yet. The next step is to either:

- map platform roles directly to built-in Superset roles (`Admin`, `Alpha`, `Gamma`), or
- copy permissions from a base role into the tenant-specific role.

For strict multitenancy, tenant-specific roles plus explicit permission copying/filtering are preferred.
