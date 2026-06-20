# Project: Superset Tenant Provisioner

## Architecture
This project implements automated container provisioning for isolated, per-tenant Apache Superset stacks (app server, initialization process, and Celery worker) running alongside a shared PostgreSQL metadata database and Redis cache instance on the host.

### Data & Resource Flow
1. **API Request**: FastAPI routes trigger the provisioning flow.
2. **Database Isolation**: The `DockerProvisioner` uses `psql` to create a dedicated database (e.g., `superset_tenant_slug`) inside the shared PostgreSQL container.
3. **Template Rendering**: The provisioner renders custom Compose files and Superset configurations for each tenant using Jinja2 templates.
4. **Stack Lifecycle**: The provisioner runs `docker compose -p {compose_project_name} -f {compose_file} up -d` (or `down` for deprovisioning) via subprocess.
5. **Port Routing**: Each tenant runs on its own specified port (e.g. 8088), communicating back to host-level postgres/redis using `host.docker.internal`.

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| 1 | Jinja2 Templates | Create templates `docker-compose.tenant.yml.j2` and `tenant_superset_config.py.j2` under `infra/docker/` | None | DONE |
| 2 | Docker Provisioner | Implement `DockerProvisioner` class in `src/control_plane/app/provisioning/docker_provisioner.py` | M1 | DONE |
| 3 | Provisioning API | Register routes in `src/control_plane/app/api/routes.py` and schemas in `src/control_plane/app/schemas/entities.py` | M2 | DONE |
| 4 | Verification & E2E | Run verification tests and E2E testing to ensure all requirements and acceptance criteria are met | M3 | DONE |

## Interface Contracts
- **DockerProvisioner Class**:
  - `provision(self, tenant_slug: str, port: int, redis_db: int = 0) -> dict`
  - `deprovision(self, tenant_slug: str) -> None`
  - `get_containers_status(self, tenant_slug: str) -> dict`
- **FastAPI Endpoints**:
  - `POST /api/v1/instances/provision`
  - `POST /api/v1/instances/{instance_id}/deprovision`
  - `GET /api/v1/instances/{instance_id}/containers`

## Code Layout
- `infra/docker/docker-compose.tenant.yml.j2`
- `infra/docker/tenant_superset_config.py.j2`
- `src/control_plane/app/provisioning/docker_provisioner.py`
- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/schemas/entities.py`
