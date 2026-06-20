# Session Log - 2026-06-16

## Summary

Built the first working version of a PostgreSQL-backed multitenancy control-plane scaffold around the existing local Apache Superset development environment.

The project now contains a FastAPI control plane that can register tenants, users, roles, Superset instances, audit events, and communicate with a running Superset instance through Superset REST APIs. The local Superset bridge has been verified against the running Superset container on `http://localhost:8088`.

## What was completed

### Project setup

- Created project directory:
  - `/home/desktop/superset-multitenancy-scaffold`
- Initialized git repository on branch `main`.
- Added `.gitignore`, `VERSION`, `CHANGELOG.md`, `Makefile`, `.env.example`, and project documentation.
- Added structured directories:
  - `src/`
  - `docs/`
  - `scripts/`
  - `config/`
  - `infra/`
  - `tests/`
  - `logs/`
  - `sessions/`

### Backend/control plane

- Added FastAPI backend skeleton.
- Added PostgreSQL persistence using SQLAlchemy.
- Added models for:
  - users
  - tenants
  - platform roles
  - user tenant role assignments
  - Superset instances
  - audit events
- Added default platform roles:
  - Super Admin
  - Admin
  - Manager
  - User
- Added APIs for:
  - health check
  - users
  - tenants
  - platform roles
  - role assignments
  - Superset instance registry
  - Superset instance health check
  - activating an instance if healthy

### Logging and audit

- Added rotating JSON application log:
  - `logs/control-plane.log`
- Added rotating audit log:
  - `logs/audit.log`
- Added audit events for privileged actions such as tenant creation, user sync, role sync, and instance activation.

### PostgreSQL setup

- Switched from SQLite to PostgreSQL.
- Local machine uses peer auth successfully for the control-plane DB:
  - `postgresql+psycopg:///superset_control_plane`
- Created and initialized:
  - `superset_control_plane`
- Added helper script:
  - `scripts/create_postgres_db.sh`

### Superset integration preparation

- Inspected existing Superset checkout:
  - `/home/desktop/superset`
- Confirmed Superset is running through Docker and exposed at:
  - `http://localhost:8088`
- Confirmed Superset metadata database is available at:
  - `postgresql+psycopg://superset:superset@localhost:15432/superset`
- Added Superset config templates.
- Added tenant config renderer.
- Added local tenant bootstrap helper.
- Added local Superset discovery output.

### Superset REST bridge

Implemented a minimal Superset client that can:

- call `/health`
- log in through `/api/v1/security/login`
- fetch CSRF token
- fetch current user
- list Superset users
- list Superset roles
- create Superset roles
- create Superset users

Verified bridge operations against running Superset:

- health check succeeded
- login succeeded
- CSRF retrieval succeeded
- current user lookup succeeded
- roles list succeeded
- users list succeeded

### User and role sync

Implemented:

- `POST /api/v1/superset/sync-user`

This can sync a control-plane user into a tenant Superset instance by:

1. loading the control-plane user
2. loading the platform role
3. logging into Superset as admin
4. creating/finding tenant-specific Superset role
5. creating/finding Superset user
6. assigning the role to the Superset user
7. writing an audit event

Verified sync result:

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

### Superset tenant role permission sync

Implemented:

- `POST /api/v1/superset/sync-role-permissions-local`

This copies permissions from a base Superset role to a tenant-specific Superset role by writing to Superset metadata DB table:

- `ab_permission_view_role`

Verified:

```text
Alpha -> TenantAManager
```

Result:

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

### Documentation added

Important docs created/updated:

- `README.txt`
- `docs/DEVELOPMENT.md`
- `docs/API.md`
- `docs/LOGGING.md`
- `docs/PROVISIONING.md`
- `docs/integration/SUPERSET_CORE_INTEGRATION.md`
- `docs/integration/NEXT_SUPERSET_CORE_STEPS.md`
- `docs/integration/SUPERSET_BRIDGE_VERIFIED.md`
- `docs/integration/SUPERSET_USER_SYNC.md`
- `docs/integration/SUPERSET_ROLE_PERMISSION_SYNC.md`
- `docs/runbooks/LOCAL_POSTGRES.md`
- ADRs under `docs/adr/`

### Scripts added

- `scripts/init_db.py`
- `scripts/seed_demo.py`
- `scripts/create_postgres_db.sh`
- `scripts/inspect_local_superset.sh`
- `scripts/integration_smoke.sh`
- `scripts/sync_demo_user.sh`
- `scripts/sync_demo_role_permissions.sh`
- `scripts/superset/render_tenant_config.py`
- `scripts/superset/bootstrap_tenant_instance.sh`

### Git commits made

Current recent commits:

```text
d2bd4c5 Add Superset tenant role permission sync
b7f776e Add control-plane user sync to Superset
0e1ed57 Verify Superset bridge integration
27c404e Record Superset CLI discovery
042ee95 Add Superset login bridge and demo seed
f5f1bcc Add local Superset preparation endpoint
03af963 Add Superset core integration preparation
c8f894a Initial PostgreSQL-backed control plane scaffold
```

## Roadblocks and problems encountered

### 1. PostgreSQL authentication mismatch

Initial `.env.example` assumed:

```text
postgresql+psycopg://postgres:postgres@localhost:5432/superset_control_plane
```

But local PostgreSQL rejected the `postgres` password login. Peer auth worked using:

```text
postgresql+psycopg:///superset_control_plane
```

Resolution:

- Updated local `.env` to use peer auth.
- Improved `scripts/create_postgres_db.sh` to work without forcing host/user.

Needs follow-up:

- Decide final local/dev DB URL convention.
- Do not hardcode credentials in production configs.

### 2. Superset CLI was not available on host PATH

Discovery showed:

```text
Superset CLI on PATH: not-found
```

But Superset is running via Docker.

Resolution:

- Used Superset REST API and Docker-exposed services instead of host Superset CLI.

Needs follow-up:

- Add Docker-aware bootstrap commands using `docker compose exec superset ...`.
- Avoid assuming local host CLI availability.

### 3. Existing Superset checkout has local modifications

The local Superset checkout has modified files:

```text
/home/desktop/superset
```

Resolution:

- Avoided editing Superset core directly.
- Built integration through external control plane, REST APIs, config templates, and metadata DB access.

Needs follow-up:

- Review local Superset modifications before adding any integration code inside Superset.
- Keep Superset core changes minimal.

### 4. Superset metadata DB location mismatch

Initial tenant bootstrap created local DB:

```text
superset_tenant_a
```

But the running Superset instance was actually Docker-based and used:

```text
postgresql+psycopg://superset:superset@localhost:15432/superset
```

Resolution:

- Updated demo instance metadata DB reference to Docker Superset DB.

Needs follow-up:

- Instance registry should distinguish host-native Superset vs Docker Superset vs Kubernetes Superset.
- Provisioner should set metadata DB refs automatically.

### 5. Superset role permission API limitation

Superset REST role endpoints list role permissions, but a simple REST update with `permission_ids` failed:

```text
422 UNPROCESSABLE ENTITY: permission_ids unknown field
```

Resolution:

- Implemented local MVP permission sync by writing directly to Superset metadata table `ab_permission_view_role`.

Needs follow-up:

- For production, replace direct DB write with one of:
  - secured Superset-side plugin/API
  - Superset CLI command inside tenant container
  - restricted provisioner service account with explicit DB permissions

### 6. Superset association table ID handling

`ab_permission_view_role.id` did not auto-generate on direct insert in the local DB, causing:

```text
null value in column "id" violates not-null constraint
```

Resolution:

- Insert now computes IDs using `max(id) + row_number()` during bulk copy.

Needs follow-up:

- This is acceptable for local MVP only.
- Production should use ORM/Superset-side code or verify sequence/autoincrement behavior.

### 7. Stale uvicorn server caused old code to run

At one point an older uvicorn process was still listening on port `8080`, causing tests against old endpoint behavior.

Resolution:

- Killed stale uvicorn processes and restarted.

Needs follow-up:

- Add a dev helper script to safely stop/start control plane.
- Consider using a process manager or Docker Compose for the control plane.

## What remains to be done

### High priority

1. Add real authentication to the control plane.
   - Keycloak/Auth/OIDC recommended.
   - Current APIs are unauthenticated.

2. Add authorization and hierarchy enforcement.
   - Super Admin -> Admin -> Manager -> User.
   - Users should only manage descendants.
   - Users should not assign equal/higher roles unless permitted.

3. Secure secrets.
   - Superset admin password is currently passed through API payloads for testing.
   - Need encrypted credential storage or service-account token model.

4. Docker-aware Superset provisioning.
   - Automate tenant Superset bootstrap against Docker environment.
   - Avoid manual commands.

5. Harden role permission sync.
   - Avoid direct DB writes in production.
   - Implement Superset-side plugin/CLI path.

### Medium priority

6. Add migrations with Alembic.
   - Current DB init uses `Base.metadata.create_all()`.

7. Add more tests.
   - API tests
   - hierarchy tests
   - Superset sync tests with mocked Superset client
   - permission sync tests

8. Add instance lifecycle states.
   - requested
   - provisioning
   - active
   - suspended
   - deleted

9. Add monitoring table and periodic health checks.

10. Add UI/admin portal.

### Later / production hardening

11. Add OIDC-based Superset login and role mapping.
12. Add custom Superset SecurityManager.
13. Add reverse proxy tenant routing.
14. Add backup/restore process per tenant.
15. Add quotas and billing/resource limits.
16. Add Kubernetes/Helm-based tenant provisioning.
17. Add tenant isolation tests and cross-tenant access tests.

## Current working state

Control plane:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make run
```

Superset:

```text
http://localhost:8088
```

Integration smoke test:

```bash
./scripts/integration_smoke.sh
```

User sync:

```bash
./scripts/sync_demo_user.sh
```

Role permission sync:

```bash
./scripts/sync_demo_role_permissions.sh
```


## Progress update - auth and hierarchy hardening

Completed the first high-priority security slice from the roadmap.

### Added local control-plane authentication

- Added API-key authentication dependency:
  - `src/control_plane/app/security/auth.py`
- All endpoints except `GET /api/v1/health` now require:
  - `X-Control-Plane-API-Key`
  - `X-Actor-User-Id`
- Local default key is:
  - `dev-control-plane-key`
- Added configurable setting:
  - `CONTROL_PLANE_API_KEY`
- Updated `.env.example` with `CONTROL_PLANE_API_KEY=change-me-local-dev-key`.

### Added hierarchy authorization enforcement

Extended `src/control_plane/app/security/hierarchy.py` with authorization helpers.

Rules now enforced:

- Root tenant creation requires a Super Admin actor.
- Child tenant creation requires Admin-or-higher scope over the parent tenant.
- Instance registration, activation, local preparation, Superset user sync, and role-permission sync require Admin-or-higher tenant scope.
- Role assignment requires the actor to have a strictly higher role than the assigned role in that tenant scope, unless the actor is Super Admin.
- Missing parent tenant ids now return a clean `404 Parent tenant not found`.

### Updated scripts and docs

Updated helper scripts to pass the new auth headers:

- `scripts/integration_smoke.sh`
- `scripts/sync_demo_user.sh`
- `scripts/sync_demo_role_permissions.sh`

Updated API docs:

- `docs/API.md`

### Tests added

Added:

- `tests/control_plane/test_auth_hierarchy.py`

Coverage includes:

- mutating routes reject missing auth headers
- Super Admin can create root tenants
- Manager cannot assign Manager, but can assign User

### Verification

Commands run successfully:

```bash
.venv/bin/python -m pytest -q
./scripts/integration_smoke.sh
```

Results:

- `4 passed`
- Control-plane health returned `200`
- Protected role endpoint rejected missing auth with `401`
- Protected role endpoint succeeded with actor `1`
- Superset instance health succeeded
- Instance activation succeeded
- Superset login probe succeeded
- Superset admin probe succeeded

### Current runtime state

Control plane restarted and running on:

```text
http://127.0.0.1:8080
```

Superset remains running on:

```text
http://localhost:8088
```

### Remaining next steps

Continue with the roadmap items not completed yet:

1. Replace local API-key auth with OIDC/Keycloak/Auth provider integration.
2. Add encrypted secret storage or service-account token model for Superset credentials.
3. Add Docker-aware Superset provisioning commands using `docker compose exec`.
4. Harden role permission sync away from direct metadata DB writes.
5. Add Alembic migrations.
6. Add API/authorization test coverage for list filtering, instance operations, Superset sync routes, and cross-tenant denials.

## Progress update - pre-frontend backend roadmap completed

Continued through the backend roadmap until the next major step becomes frontend/admin portal creation.

### Secure secret handling MVP

Added encrypted-at-rest local secret storage for Superset admin credentials.

New files/changes:

- `src/control_plane/app/services/secrets.py`
- `Secret` model in `src/control_plane/app/models/entities.py`
- `POST /api/v1/secrets/superset-admin`
- `SupersetUserSyncRequest.superset_admin_secret_id`

Verified:

- Secret creation returns metadata only, not ciphertext or plaintext password.
- `scripts/sync_demo_user.sh` can now use `SUPERSET_ADMIN_SECRET_ID=1` instead of passing `SUPERSET_ADMIN_PASSWORD`.
- Stored-secret Superset user sync succeeded against local Superset.

Note: this uses a local keyed stream encryption helper to keep plaintext out of the DB for MVP. Production should replace this with KMS/Vault/Fernet and formal key rotation.

### Instance lifecycle states

Added missing lifecycle state:

- `requested`

Supported statuses now:

- requested
- provisioning
- active
- suspended
- disabled
- deleted

Added endpoint:

- `POST /api/v1/instances/{instance_id}/lifecycle`

Verified lifecycle update locally.

### Monitoring and health history

Added persistent health-check table/model:

- `InstanceHealthCheck`
- `instance_health_checks`

Added endpoints:

- `POST /api/v1/instances/{instance_id}/health-checks`
- `GET /api/v1/instances/{instance_id}/health-checks`

Added batch runner:

- `scripts/run_instance_health_checks.py`
- `make health-checks`

Verified:

```bash
make health-checks
```

Result:

```text
instance_id=1 status=ok url=http://localhost:8088
checked=1
```

### Docker-aware Superset provisioning

Added Docker-aware bootstrap helper:

- `scripts/superset/docker_bootstrap_tenant_instance.sh`

Added runbook:

- `docs/runbooks/DOCKER_SUPERSET_PROVISIONING.md`

Updated:

- `docs/PROVISIONING.md`

The helper renders tenant config and prints or executes `docker compose exec` Superset commands, avoiding the earlier host CLI mismatch.

### Migration path

Added local migration bridge:

- `scripts/migrate_db.py`
- `make migrate-db`

Applied locally. New tables now exist:

- `secrets`
- `instance_health_checks`

Added Alembic scaffolding:

- `alembic.ini`
- `migrations/env.py`
- `migrations/script.py.mako`
- `migrations/versions/20260616_0001_baseline_control_plane.py`

Added dependency entry:

- `alembic==1.14.0`

Note: local dependency install was not rerun because the current venv already supports the app/tests and the local bridge migration is working. Run `make setup` before using Alembic CLI.

### Tests added/updated

Added:

- `tests/control_plane/test_backend_next_steps.py`

Coverage includes:

- Superset admin secret creation does not expose plaintext
- lifecycle accepts `requested`
- lifecycle rejects unknown status

Full test result:

```text
6 passed
```

### Verification completed

Commands run successfully:

```bash
bash -n scripts/sync_demo_user.sh scripts/superset/docker_bootstrap_tenant_instance.sh
.venv/bin/python -m pytest -q
make migrate-db
make health-checks
./scripts/integration_smoke.sh
SUPERSET_ADMIN_SECRET_ID=1 ./scripts/sync_demo_user.sh
```

### Current working runtime

Control plane:

```text
http://127.0.0.1:8080
```

Superset:

```text
http://localhost:8088
```

Stored Superset admin secret created locally:

```text
secret_id=1
```

### Next step reached

The next roadmap item is now:

```text
Add UI/admin portal.
```

Recommended frontend/admin portal scope:

1. Admin login/header that sends `X-Control-Plane-API-Key` and `X-Actor-User-Id` during local development.
2. Tenants page.
3. Superset instances page with lifecycle and health history.
4. Secrets page for storing/rotating Superset admin credentials without displaying plaintext.
5. User/role assignment page with hierarchy-aware error display.
6. Superset sync actions page for user sync and role permission sync.

## Progress update - frontend/admin portal created

Proceeding from the previous stopping point, created the first local admin portal MVP.

### Portal entry point

The control plane now serves a static admin portal at:

```text
http://localhost:8080/admin
```

Static files live under:

```text
src/control_plane/app/static/admin/
```

Files added:

- `src/control_plane/app/static/admin/index.html`
- `src/control_plane/app/static/admin/styles.css`
- `src/control_plane/app/static/admin/app.js`

FastAPI changes:

- Mounted `/static` assets.
- Added `/admin` route returning the portal shell.

### Portal capabilities

Implemented sections:

1. Overview
   - tenant/user/instance/secret counts
   - instance summary
   - recent health summary

2. Tenants
   - list tenants
   - create tenants

3. Users & Roles
   - list users
   - create users
   - list role assignments
   - assign roles with backend hierarchy enforcement

4. Instances
   - list Superset instances
   - register instances
   - update lifecycle state
   - record instance health checks
   - view health history

5. Secrets
   - store Superset admin credentials as encrypted write-only secrets
   - list secret metadata only

6. Superset Sync
   - sync a control-plane user into Superset
   - support stored admin secret or direct local password
   - sync role permissions from a base Superset role to tenant role
   - display JSON action results

### API support added for portal

Added metadata-only endpoint:

```text
GET /api/v1/secrets
```

This returns `SecretRead` records without plaintext or ciphertext.

### Docs added/updated

Added:

- `docs/ADMIN_PORTAL.md`

Updated:

- `docs/DEVELOPMENT.md`
- `docs/API.md`

### Verification

Portal and assets verified over HTTP:

```text
GET /admin -> 200
GET /static/admin/app.js -> 200
GET /static/admin/styles.css -> 200
```

Portal data endpoints verified with local auth headers:

```text
/api/v1/tenants -> 200
/api/v1/users -> 200
/api/v1/roles -> 200
/api/v1/role-assignments -> 200
/api/v1/instances -> 200
/api/v1/secrets -> 200
```

Full tests:

```text
7 passed
```

Superset smoke test still passes:

```bash
./scripts/integration_smoke.sh
```

### Current runtime

Control plane and admin portal:

```text
http://127.0.0.1:8080
http://127.0.0.1:8080/admin
```

Superset:

```text
http://localhost:8088
```

Local portal auth defaults:

```text
API key: dev-control-plane-key
Actor user id: 1
```

### Recommended next frontend refinements

1. Replace local header auth with OIDC login/session handling.
2. Add role-aware filtering instead of showing all records to broad actors.
3. Add confirmation dialogs for lifecycle changes and permission sync.
4. Add inline validation and friendlier backend error rendering.
5. Add audit event viewer.
6. Add tenant topology/tree visualization.
7. Add Docker provisioning execution/status screen.

## Progress update - Superset core integration

Integrated the scaffold with the local Superset Docker core through Superset's supported config/security extension points.

### Control-plane side

Added service endpoint for Superset to fetch tenant security context:

```text
GET /api/v1/superset/security-context/{tenant_slug}
```

Auth:

```text
X-Control-Plane-API-Key: dev-control-plane-key
```

The endpoint returns:

- tenant id/name/slug/status
- platform-role to tenant-Superset-role mappings
- base Superset role mappings
- expected claim keys for future OIDC mapping
- feature flags to merge into Superset config

Added service API-key dependency:

- `require_service_api_key`

Added test:

- `tests/control_plane/test_superset_core_context.py`

Verification:

```text
8 passed
GET /api/v1/superset/security-context/tenant-a -> 200
role mappings: Admin, Manager, Super Admin, User
```

### Superset core side

Added Superset Docker pythonpath module:

```text
/home/desktop/superset/docker/pythonpath_dev/control_plane_security.py
```

It provides:

- `ControlPlaneSecurityManager`
- `load_control_plane_security_context()`
- `role_mapping_from_context()`

Updated Superset Docker config:

```text
/home/desktop/superset/docker/pythonpath_dev/superset_config.py
```

The config now enables the custom SecurityManager only when:

```text
ENABLE_CONTROL_PLANE_SECURITY_MANAGER=true
```

Updated Superset Docker env:

```text
/home/desktop/superset/docker/.env
```

Current values:

```text
ENABLE_CONTROL_PLANE_SECURITY_MANAGER=true
CONTROL_PLANE_URL=http://host.docker.internal:8080
CONTROL_PLANE_API_KEY=dev-control-plane-key
CONTROL_PLANE_TENANT_SLUG=tenant-a
CONTROL_PLANE_SYNC_ROLES_ON_LOGIN=false
CONTROL_PLANE_CONTEXT_CACHE_SECONDS=60
```

Important runtime note:

The control plane must bind to `0.0.0.0:8080`, not only `127.0.0.1`, so the Superset container can call it through `host.docker.internal`. The scaffold `make run` command already does this.

### Superset runtime actions

Recreated only the Superset web container so changed env vars were applied:

```bash
cd /home/desktop/superset
docker compose up -d --force-recreate --no-deps superset
```

Verified container env:

```text
ENABLE_CONTROL_PLANE_SECURITY_MANAGER=true
CONTROL_PLANE_URL=http://host.docker.internal:8080
CONTROL_PLANE_TENANT_SLUG=tenant-a
```

Verified inside the Superset container/app config:

```text
CUSTOM_SECURITY_MANAGER = ControlPlaneSecurityManager
AUTH_ROLES_MAPPING includes Manager and tenant role mappings
DASHBOARD_RBAC = True
EMBEDDED_SUPERSET = True
```

Verified Superset is healthy and existing bridge still works:

```bash
./scripts/integration_smoke.sh
```

Result:

- Superset health OK
- Superset login probe OK
- admin probe OK

### Current integration behavior

- Superset loads tenant-aware role mappings from the control plane at startup/import time.
- DB login remains usable.
- OIDC/OAuth role claim extraction hooks are present in `ControlPlaneSecurityManager`.
- Automatic role mutation on login remains disabled until tenant roles and IdP claims are fully validated:

```text
CONTROL_PLANE_SYNC_ROLES_ON_LOGIN=false
```

### Next core integration work

1. Add real OIDC provider configuration and test login claims.
2. Turn on `CONTROL_PLANE_SYNC_ROLES_ON_LOGIN=true` only after claims and tenant roles are verified.
3. Add dashboard/database import/export bridge methods.
4. Add reverse-proxy tenant routing.
5. Move local API-key based service auth to a dedicated service token or mTLS.

## Progress update - portal can open Superset and create charts

Completed the final local workflow goal for the scaffold portal.

### Superset asset automation

Extended the Superset REST client to support:

- retaining CSRF session cookies for POST APIs
- listing databases
- listing datasets
- listing charts
- creating databases
- creating datasets
- creating charts

Added scaffold endpoints:

```text
POST /api/v1/superset/assets
POST /api/v1/superset/databases
POST /api/v1/superset/datasets
POST /api/v1/superset/charts
```

These endpoints use either:

- `superset_admin_secret_id`, or
- direct local admin password fields

### Portal updates

Updated `http://localhost:8080/admin` with:

- open Superset links from the Instances table
- local instance preparation form
- Charts & Assets section
- asset refresh using stored Superset admin secret
- database registration form
- dataset creation form
- chart creation form
- automatic open of created chart in Superset Explore

### Verified end-to-end workflow

Live local verification succeeded:

1. Scaffold listed Superset assets for instance `1` using secret `1`.
2. Scaffold created a real Superset chart through `POST /api/v1/superset/charts`.
3. Created chart id:

```text
142
```

4. The created chart opened successfully in Superset:

```text
http://localhost:8088/explore/?slice_id=142
```

HTTP result:

```text
200
```

### Final verification

Commands passed:

```bash
./scripts/integration_smoke.sh
.venv/bin/python -m pytest -q
```

Result:

```text
8 passed
```

### Current goal state

The scaffold portal can now:

- create/register local Superset instance records
- open the active Superset instance from the portal
- store Superset admin credentials as a secret
- list Superset databases/datasets/charts
- create Superset charts through the scaffold
- open created charts in Superset Explore
