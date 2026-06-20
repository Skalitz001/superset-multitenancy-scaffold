# Admin Portal

The local admin portal is served by the FastAPI control plane at:

```text
http://localhost:8080/admin
```

It is a lightweight static frontend under:

```text
src/control_plane/app/static/admin/
```

## Local Authentication

The portal sends the same local development headers as the API examples:

```text
X-Control-Plane-API-Key: dev-control-plane-key
X-Actor-User-Id: 1
```

Both values are editable in the portal header and saved in browser local storage.

## Current Sections

- Overview: counts for tenants, users, instances, secrets, plus recent instance/health data.
- Tenants: list and create tenants.
- Users & Roles: list users and role assignments, create users, assign roles.
- Instances: prepare/register instances, open Superset, update lifecycle, record and view health checks.
- Secrets: store Superset admin credentials as write-only secrets and list metadata.
- Charts & Assets: list Superset databases/datasets/charts, register databases, create datasets, create charts, and open created charts in Superset Explore.
- Superset Sync: sync users to Superset and copy tenant role permissions.

## Verified Local Workflow

1. Open the portal at `http://localhost:8080/admin`.
2. Use the default local auth values.
3. In Instances, open the active Superset instance at `http://localhost:8088`.
4. In Charts & Assets, load assets for instance `1` using secret `1`.
5. Create a table chart from an existing dataset id.
6. The portal opens the created chart in Superset Explore.

Verified chart creation produced:

```text
http://localhost:8088/explore/?slice_id=142
```

## Notes

- This is a local MVP portal. It intentionally uses the existing API-key and actor-header model.
- Production should replace this with OIDC login, session handling, CSRF protections, and role-aware filtered views.
- Secret values are never displayed by the portal after submission.
