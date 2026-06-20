# Apache Superset Core Integration Plan

This document describes the bridge between the control plane and your local Superset checkout at `/home/desktop/superset`.

## Current status

Implemented now:

- Control-plane PostgreSQL registry
- Tenant/user/role/instance APIs
- Audit logging
- Dry-run provisioning plan
- Tenant Superset config rendering
- Local tenant metadata DB bootstrap helper
- Control-plane endpoint to prepare local tenant config and register the instance
- Minimal Superset REST client with health/login foundations
- Service endpoint for Superset to fetch tenant security context:
  - `GET /api/v1/superset/security-context/{tenant_slug}`
- Superset Docker config integration through:
  - `/home/desktop/superset/docker/pythonpath_dev/control_plane_security.py`
  - `/home/desktop/superset/docker/pythonpath_dev/superset_config.py`
- Opt-in custom Superset SecurityManager:
  - `ControlPlaneSecurityManager`

## Local Superset discovery

The local Superset checkout was inspected and found at:

```text
/home/desktop/superset
```

Discovery snapshot is stored in:

```text
docs/integration/LOCAL_SUPERSET_DISCOVERY.txt
```

Important observation: the Superset checkout currently has local modifications. Do not overwrite them casually.

## Local integration preparation

Generate tenant config and metadata DB:

```bash
cd /home/desktop/superset-multitenancy-scaffold
./scripts/superset/bootstrap_tenant_instance.sh tenant-a 8088
```

The script prints environment variables and Superset commands to run from your Superset environment.

## Manual Superset core run sequence

From your existing Superset environment, usually `/home/desktop/superset`:

```bash
export SUPERSET_CONFIG_PATH="/home/desktop/superset-multitenancy-scaffold/config/superset/tenant-a/superset_config.py"
export SUPERSET_SECRET_KEY="change-me-tenant-a"
export SUPERSET_METADATA_DATABASE_URI="postgresql+psycopg://postgres:postgres@localhost:5432/superset_tenant_a"
export SUPERSET_WEBSERVER_PORT="8088"
superset db upgrade
superset fab create-admin --username admin --firstname Tenant --lastname Admin --email admin@tenant-a.local --password admin
superset init
superset run -p 8088 --with-threads --reload --debugger
```

Alternatively, after creating a tenant through the control-plane API, prepare local config and register the instance:

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/prepare-local \
  -H 'content-type: application/json' \
  -d '{"tenant_id":1,"port":8088,"deployment_type":"dedicated"}'
```

Then test from the control plane:

```bash
curl -X POST http://localhost:8080/api/v1/superset/health \
  -H 'content-type: application/json' \
  -d '{"base_url":"http://localhost:8088"}'
```

## Superset Core Bridge

The local Superset Docker service now has an enabled control-plane bridge in `docker/.env`:

```text
ENABLE_CONTROL_PLANE_SECURITY_MANAGER=true
CONTROL_PLANE_URL=http://host.docker.internal:8080
CONTROL_PLANE_API_KEY=dev-control-plane-key
CONTROL_PLANE_TENANT_SLUG=tenant-a
CONTROL_PLANE_SYNC_ROLES_ON_LOGIN=false
CONTROL_PLANE_CONTEXT_CACHE_SECONDS=60
```

The control plane must listen on `0.0.0.0:8080` so the Superset container can reach it through `host.docker.internal`. The scaffold `make run` command already uses `--host 0.0.0.0`.

The Superset integration is intentionally guarded:

- `CUSTOM_SECURITY_MANAGER = ControlPlaneSecurityManager` only when `ENABLE_CONTROL_PLANE_SECURITY_MANAGER=true`.
- Role claim synchronization is disabled unless `CONTROL_PLANE_SYNC_ROLES_ON_LOGIN=true`.
- Existing DB login behavior remains usable.

Verified inside the running Superset container:

```text
CUSTOM_SECURITY_MANAGER = ControlPlaneSecurityManager
AUTH_ROLES_MAPPING includes TenantAAdmin, TenantAManager, TenantAUser, TenantASuperAdmin
DASHBOARD_RBAC = True
EMBEDDED_SUPERSET = True
```

## Next integration tasks

1. Convert manual/bootstrap Docker commands into a full executable provisioner.
2. Add Superset REST client methods for:
   - database registration
   - dashboard import/export
3. Add real OIDC/Keycloak/Auth integration and claims from the IdP.
4. Enable and validate `CONTROL_PLANE_SYNC_ROLES_ON_LOGIN=true` after tenant roles are guaranteed to exist.
5. Add reverse proxy routing for tenant subdomains.

## Integration principle

Avoid modifying Superset core unless necessary. Prefer:

- `superset_config.py`
- custom SecurityManager
- Superset REST API
- Superset CLI
- deployment/config automation
