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

