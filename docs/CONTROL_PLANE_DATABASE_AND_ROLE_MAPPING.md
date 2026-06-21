# Control Plane Database and Superset Role Mapping

## Mock data and SQLAlchemy URI

The common control-plane database linked to this repo is configured through `.env`:

```text
DATABASE_URL=postgresql+psycopg:///superset_control_plane
```

Effective SQLAlchemy URI:

```text
postgresql+psycopg:///superset_control_plane
```

This local URI connects through the PostgreSQL Unix socket. A Superset container normally needs a TCP URI with a real host/user/password, for example:

```text
postgresql+psycopg2://desktop:<password>@host.docker.internal:5432/superset_control_plane
```

Mock data can be seeded with:

```bash
cd /home/desktop/superset-multitenancy-scaffold
PYTHONPATH=. .venv/bin/python scripts/seed_mock_common_data.py
```

The seed script adds:

- Organizations: `mock-global`, `mock-finance`, `mock-operations`
- Users: mock super admin, admin, managers, analyst
- Multiple role assignments per organization
- Mock instance registry rows
- Reporting tables: `mock_revenue_metrics`, `mock_superset_usage`

## Superset permission mapping

Platform roles map to Superset base roles as follows:

```text
Super Admin -> Superset Admin
Admin       -> Superset Admin
Manager     -> Superset Alpha
User        -> Superset Gamma
```

When `create_tenant_role=true`, the app creates tenant-specific Superset roles such as `MockFinanceManager` or `TenantAUser`. It then copies permissions from the mapped Superset base role into that tenant role.

The mapping lives in:

```text
src/control_plane/app/services/superset_sync.py
```

The security-context endpoint exposes the same mapping to Superset:

```text
GET /api/v1/superset/security-context/{tenant_slug}
```

## Database mapping for generated Superset instances

The control-plane database stores organizations, users, platform roles, role assignments, instance records, secrets, audit events, and health checks.

Each generated Superset tenant instance gets its own Superset metadata database. The provisioner derives that database name from the instance resource slug:

```text
tenant-a      -> superset_tenant_a
tenant-a-12   -> superset_tenant_a_12
mock-finance  -> superset_mock_finance
```

The database name is stored on `superset_instances.metadata_db_ref`. During Docker provisioning, the compose template renders it into:

```text
SUPERSET_METADATA_DATABASE_URI
```

That means each generated Superset app/worker stack points at its own metadata database while sharing the same PostgreSQL server and Redis service.

## Roles and instances per organization

Multiple roles per organization are supported by the data model. `user_tenant_roles` is an assignment table with `user_id`, `tenant_id`, and `role_id`, so one organization can have many users and a user can hold more than one role in the same organization.

The provisioning flow originally enforced one non-deleted Superset instance per organization. The updated flow supports multiple provisioned instances by separating:

- organization slug, used by the control-plane security context
- instance resource slug, used for Docker resources and Superset metadata database names

Launch Access reuses the latest active instance for normal login creation unless `force_new_instance=true` is supplied. In the admin portal this is exposed as `Provision a new Superset instance for this launch`. The explicit `/instances/provision` endpoint can also create additional instances for the same organization.

When credentials are issued for a Superset user that already exists, the sync layer now preserves existing Superset role ids and appends the newly requested role. This keeps a user from losing an earlier role when another role is issued for the same organization or instance.
