# Initial Control Plane API

Base path: `/api/v1`

Authentication:

- `GET /health` is public for local health checks.
- All other endpoints require `X-Control-Plane-API-Key` and `X-Actor-User-Id`.
- Local default API key is `dev-control-plane-key`; override it with `CONTROL_PLANE_API_KEY`.
- `X-Actor-User-Id` identifies the control-plane user whose tenant-role assignments are used for authorization.

Example auth headers used below:

```bash
-H 'X-Control-Plane-API-Key: dev-control-plane-key' \
-H 'X-Actor-User-Id: 1'
```

Authorization rules now enforced:

- Root tenants require a Super Admin actor.
- Child tenants and instance operations require Admin-or-higher scope over the tenant hierarchy.
- Role assignment requires a higher role than the role being assigned, unless the actor is Super Admin.

Implemented endpoints:

- `GET /health`
- `POST /users`
- `GET /users`
- `POST /tenants`
- `GET /tenants`
- `POST /instances`
- `GET /instances`
- `GET /instances/{instance_id}/health`
- `POST /instances/{instance_id}/activate-if-healthy`
- `POST /instances/{instance_id}/lifecycle`
- `POST /instances/{instance_id}/health-checks`
- `GET /instances/{instance_id}/health-checks`
- `GET /roles`
- `POST /role-assignments`
- `GET /role-assignments`
- `POST /provisioning/dry-run`
- `POST /provisioning/prepare-local`
- `GET /secrets`
- `POST /secrets/superset-admin`
- `GET /superset/security-context/{tenant_slug}`
- `POST /superset/health`
- `POST /superset/login-probe`
- `POST /superset/admin-probe`
- `POST /superset/sync-user`
- `POST /superset/assets`
- `POST /superset/databases`
- `POST /superset/datasets`
- `POST /superset/charts`
- `POST /superset/sync-role-permissions-local`

Example dry-run request:

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/dry-run \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"tenant_slug":"tenant-a","deployment_type":"dedicated"}'
```

Prepare local tenant Superset config and register an instance:

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/prepare-local \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"tenant_id":1,"port":8088,"deployment_type":"dedicated"}'
```

Check registered instance health by ID:

```bash
curl http://localhost:8080/api/v1/instances/1/health \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1'
```

Superset health check example:

```bash
curl -X POST http://localhost:8080/api/v1/superset/health \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"base_url":"http://localhost:8088"}'
```

Activate a registered instance after health check:

```bash
curl -X POST http://localhost:8080/api/v1/instances/1/activate-if-healthy \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1'
```

Store Superset admin credentials as an encrypted local secret:

```bash
curl -X POST http://localhost:8080/api/v1/secrets/superset-admin \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"username":"admin","password":"admin","provider":"db"}'
```

Update instance lifecycle state:

```bash
curl -X POST http://localhost:8080/api/v1/instances/1/lifecycle \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"status":"requested"}'
```

Record and list persistent instance health checks:

```bash
curl -X POST http://localhost:8080/api/v1/instances/1/health-checks \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1'

curl http://localhost:8080/api/v1/instances/1/health-checks \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1'
```

Superset login bridge probe, after tenant Superset is running:

```bash
curl -X POST http://localhost:8080/api/v1/superset/login-probe \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"base_url":"http://localhost:8088","username":"admin","password":"admin"}'
```

List Superset databases, datasets, and charts for an instance:

```bash
curl -X POST http://localhost:8080/api/v1/superset/assets \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"superset_admin_secret_id":1}'
```

Create a Superset table chart from an existing dataset id:

```bash
curl -X POST http://localhost:8080/api/v1/superset/charts \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"superset_admin_secret_id":1,"slice_name":"Scaffold Portal Chart","datasource_id":35,"datasource_type":"table","viz_type":"table"}'
```

Open created charts in Superset:

```text
http://localhost:8088/explore/?slice_id=<chart_id>
```

Sync a control-plane user into tenant Superset using a direct local admin password:

```bash
curl -X POST http://localhost:8080/api/v1/superset/sync-user \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"user_id":2,"platform_role_id":3,"superset_admin_password":"admin","superset_password":"Manager123!","create_tenant_role":true}'
```

Sync a control-plane user into tenant Superset using a stored admin secret:

```bash
curl -X POST http://localhost:8080/api/v1/superset/sync-user \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"user_id":2,"platform_role_id":3,"superset_admin_secret_id":1,"superset_password":"Manager123!","create_tenant_role":true}'
```

Copy permissions from a base Superset role into a tenant-specific role, for local/dedicated instances where the control plane can access the Superset metadata DB:

```bash
curl -X POST http://localhost:8080/api/v1/superset/sync-role-permissions-local \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"source_role_name":"Alpha","target_role_name":"TenantAManager"}'
```

Superset admin bridge probe, after tenant Superset is running:

```bash
curl -X POST http://localhost:8080/api/v1/superset/admin-probe \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"base_url":"http://localhost:8088","username":"admin","password":"admin","include_users":true,"include_roles":true}'
```

This is an initial registry API. API-key authentication and hierarchy authorization are now in place for local development. OIDC/SSO integration, encrypted secret storage, live Superset provisioning, and production-grade Superset permission sync remain next implementation steps.
