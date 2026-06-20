# Original User Request

## Initial Request — 2026-06-17T18:17:15+05:30

Build automated per-tenant Superset instance container provisioning for the superset-multitenancy-scaffold project. The system should spin up a dedicated Superset container stack (app and Celery worker) for each tenant, while utilizing a shared database and redis with proper isolation namespaces.

Working directory: /home/desktop/superset-multitenancy-scaffold
Integrity mode: development

## Requirements

### R1. Jinja2 Templates for Tenant Compose and Config
Create Jinja2 templates under `infra/docker/` for rendering the per-tenant configurations:
- `docker-compose.tenant.yml.j2`: Generates a docker-compose file with services `superset-{tenant_slug}`, `superset-{tenant_slug}-init`, and `superset-{tenant_slug}-worker`. Must use `host.docker.internal` to connect to host-exposed shared PostgreSQL (port 15432) and Redis (port 6379) databases.
- `tenant_superset_config.py.j2`: Generates the `superset_config.py` mounted to `/app/pythonpath/superset_config.py` in the container.

### R2. DockerProvisioner Service
Implement the `DockerProvisioner` class in `src/control_plane/app/provisioning/docker_provisioner.py` to manage container lifecycle, including:
- Creating databases in the shared PostgreSQL container using `psql`.
- Rendering templates and saving them under `infra/docker/tenants/{tenant_slug}/`.
- Starting/stopping Compose stacks using subprocess command `docker compose -p {compose_project_name} -f {compose_file} up -d/down`.
- Checking health status and container running status.

### R3. FastAPI Provisioning API Endpoints
Register the following endpoints in `src/control_plane/app/api/routes.py` and update schemas in `src/control_plane/app/schemas/entities.py`:
- `POST /api/v1/instances/provision`: Accepts `tenant_id`, `deployment_type`, and optional `port`/`redis_db`. Runs the provisioner and saves a `SupersetInstance` record with correct status (provisioning -> active/suspended).
- `POST /api/v1/instances/{instance_id}/deprovision`: Deprovisions the tenant containers using the provisioner and updates the status to deleted.
- `GET /api/v1/instances/{instance_id}/containers`: Queries the container running status using the provisioner and returns it.

## Acceptance Criteria

### Infrastructure Verification
- [ ] Rendered Compose files successfully connect to postgres via `host.docker.internal:15432` and redis via `host.docker.internal:6379`.
- [ ] Database for a new tenant (e.g. `superset_tenant_a`) is successfully created in the shared postgres instance.
- [ ] Docker Compose project starts isolated containers named with the tenant slug.

### API & Verification
- [ ] Provisioning endpoint returns 201 and spawns the container stack.
- [ ] Instance status is updated to `active` once healthy, or `suspended` on failure.
- [ ] Deprovisioning endpoint stops the containers and updates status to `deleted`.
- [ ] An automated pytest test suite verifies the new API endpoints and the `DockerProvisioner` class.
