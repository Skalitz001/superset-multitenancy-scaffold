# Superset Multitenancy Control Plane

A practical FastAPI control plane for organizing people, tenants, roles, and
tenant-specific Apache Superset workspaces from one place.

It supports a friendly local Docker workflow and a separate, hardened
production path.

> **Status:** local workflows are usable today. Production deployment still
> requires security review and staging evidence; start with the
> [production operations guide](docs/PRODUCTION_OPERATIONS.md).

## Why it exists

A normal development Superset stack can leave web, worker, beat, proxy, and
tenant containers running together. That consumes resources and makes tenant
ownership, access, and cleanup difficult to reason about.

This project keeps the control-plane record in one database, starts tenant
services only when they are needed, and makes lifecycle and access decisions
explicit.

## What you can do

- Manage users, tenant hierarchy, platform roles, and role assignments.
- Register, provision, suspend, resume, and deprovision Superset instances.
- Issue, synchronize, and revoke tenant-scoped Superset access.
- Track provisioning jobs, health checks, audit events, and request IDs.
- Sign in to the production admin portal through OIDC and use revocable browser sessions.
- Use Vault-backed secret references and signed service tokens in production.
- Run production provisioning through a durable outbox worker.

## Quick start

You need Python 3.12+, PostgreSQL, and Docker with Compose v2. A local Apache
Superset checkout is required when you want this project to manage tenant
containers.

From the repository root:

```bash
make setup
./scripts/create_postgres_db.sh
make migrate-db
make seed-demo
make run
```

If PostgreSQL does not use the development default, create a local `.env` file
and set `DATABASE_URL`. Local peer authentication commonly uses:

```dotenv
DATABASE_URL=postgresql+psycopg:///superset_control_plane
```

The `.env` file and its backups are ignored by Git. Never commit them.

Open these local pages after the server starts:

- Admin portal: <http://localhost:8080/admin>
- API documentation: <http://localhost:8080/docs>
- Health check: <http://localhost:8080/api/v1/health>

The demo seed creates a local Super Admin with actor ID `1`. The portal uses
`dev-control-plane-key` in development. Neither value is a production security
model.

The default local Superset checkout is `/home/desktop/superset`. If yours is
elsewhere, set `TENANT_SUPERSET_DEV_ROOT` and `BASE_SUPERSET_COMPOSE_DIR` in
`.env`.

For normal tenant launches, let the control plane start only the shared
development database and Redis services it needs. Starting the complete base
Superset Compose stack defeats the on-demand resource model.

## Everyday workflows

### Open an existing workspace

1. Start the portal with `make run`.
2. Open **Instances**.
3. Select **Open** for the tenant instance.

The control plane checks lifecycle state, starts the tenant web and worker
containers when needed, and opens the registered Superset URL.

### Create access or provision a workspace

1. Open **Launch Access**.
2. Choose the person, tenant, and platform role.
3. Select an active instance or request a new one.
4. Create the login and open the returned link.

For a new local Docker instance, the backend allocates resources, renders the
tenant configuration, starts the tenant stack, verifies Superset health, and
syncs the requested user and role.

### Suspend or remove an instance

- Set lifecycle state to `suspended` or `disabled` to stop new access.
- Deprovision or delete an instance to remove its Docker resources and stored
  control-plane secret references.

## Useful Commands

| Command | Purpose |
| --- | --- |
| `make setup` | Create `.venv` and install development dependencies. |
| `make migrate-db` | Upgrade the database to the current Alembic head. |
| `make init-db` | Seed the standard platform roles. |
| `make seed-demo` | Seed a local demo tenant, users, roles, and instance. |
| `make run` | Start the API and admin portal on port 8080. |
| `make test` | Run the complete test suite. |
| `make health-checks` | Check registered Superset instances once. |

Inspect local containers with:

```bash
docker ps --format '{{.Names}}	{{.Status}}	{{.Ports}}'
```

Production provisioning runs outside the API process:

```bash
PYTHONPATH=. .venv/bin/python scripts/provisioning_outbox_worker.py --interval-seconds 5
```

## Local and production are intentionally different

Local mode uses development credentials, source mounts, generated host ports,
and direct Docker access. Those are conveniences, not production controls.

The production reference uses a separate Compose bundle, OIDC browser sessions,
signed service tokens, PostgreSQL migrations, Vault secret references,
immutable image digests, restrictive destination allowlists, and a dedicated provisioning
worker. Managed state and backups must survive loss of the Docker host.

Read these before any deployment work:

- [Production operations guide](docs/PRODUCTION_OPERATIONS.md)
- [Environment variable reference](docs/ENVIRONMENT.md)
- [Production Docker bundle](infra/docker/production/README.md)
- [Threat model](infra/docker/production/THREAT_MODEL.md)

## Repository map

| Path | What lives there |
| --- | --- |
| `src/control_plane/app/` | FastAPI routes, security controls, services, and portal assets. |
| `migrations/` | Alembic database history. |
| `scripts/` | Database, health, worker, and validation commands. |
| `infra/docker/` | Tenant templates and the hardened production bundle. |
| `tests/control_plane/` | API, migration, security, provisioning, and packaging tests. |
| `docs/` | Development, API, operations, recovery, and security documentation. |

Generated tenant configuration, logs, local databases, `.env` files, and
integration scratch notes are ignored. Keep real credentials, tokens, private
keys, database dumps, and secret-manager exports outside the repository.

For deeper guidance, see the [development guide](docs/DEVELOPMENT.md), the
[step-by-step setup guide](docs/SETUP_GUIDE.md), and the
[API reference](docs/API.md).

Contributions should keep local shortcuts separate from production controls,
add tests for behavior changes, and document operational evidence alongside the
relevant control.
