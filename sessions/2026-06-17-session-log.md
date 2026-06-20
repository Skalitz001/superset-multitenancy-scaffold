# Session Log - 2026-06-17

## Goal

Implement one Superset instance container per tenant. Currently the project serves every tenant a common admin/admin local Superset instance at `http://localhost:8088`. The goal is to automate per-tenant Docker container provisioning so each tenant gets an isolated Superset stack.

## Starting state

- Control plane: FastAPI at port 8080 (not currently running)
- Superset: single shared Docker container at `http://localhost:8088`
- Provisioner: dry-run only — prints commands but does not create containers
- Docker images: superset-superset, postgres:17, redis:7 already built/cached
- All tenants share the same Superset instance, same metadata DB, same admin user

## Plan

### Phase 1: Per-tenant Docker Compose infrastructure

1. Create a tenant Docker Compose template that defines an isolated Superset stack per tenant:
   - Dedicated PostgreSQL database (created in the shared DB container)
   - Dedicated Redis namespace
   - Dedicated Superset app container with unique port
   - Dedicated Celery worker
   - Tenant-specific environment variables and config
   - Health check configuration

2. Create a Docker provisioner service that can:
   - Generate a per-tenant docker-compose override file
   - Create the tenant metadata database in the shared postgres
   - Start the tenant Superset stack
   - Wait for initialization to complete
   - Register the instance in the control plane

### Phase 2: Control plane API for provisioning

3. Add provisioning API endpoint:
   - `POST /api/v1/instances/provision` — triggers automated provisioning
   - Returns the created instance with lifecycle tracking

4. Add deprovisioning API endpoint:
   - `POST /api/v1/instances/{id}/deprovision` — stops and removes tenant containers

### Phase 3: Integration and verification

5. Verify end-to-end:
   - Provision tenant-a on port 8088 (existing)
   - Provision tenant-b on a new port (e.g., 8089)
   - Verify both instances are isolated and healthy
   - Update health checks to cover both instances

6. Update documentation and scripts

---

## Progress

### Completed: Per-tenant Docker Compose provisioning system

All phases of the per-tenant Superset provisioning implementation are completed:

1. **Templates & Configs**: Created Jinja2 templates for docker-compose and superset config (`docker-compose.tenant.yml.j2` and `tenant_superset_config.py.j2`) in `infra/docker/`.
2. **DockerProvisioner Service**: Implemented `DockerProvisioner` class in `src/control_plane/app/provisioning/docker_provisioner.py` to handle database creation, config rendering, startup/shutdown via `docker compose` CLI, and container health checks.
3. **FastAPI Endpoints**: Registered `/api/v1/instances/provision`, `/api/v1/instances/{id}/deprovision`, and `/api/v1/instances/{id}/containers` in `src/control_plane/app/api/routes.py`.
4. **Verification**: Added comprehensive test coverage in `tests/control_plane/test_docker_provisioner.py` and `tests/control_plane/test_provisioning_api.py`. All 19 tests are passing cleanly.
