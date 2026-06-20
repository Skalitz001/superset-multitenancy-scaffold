# Docker-Aware Superset Provisioning

This project provisions one isolated Superset stack per tenant with Docker Compose. Each tenant gets its own generated Compose file, generated `superset_config.py`, Superset web container, init container, Celery worker, metadata database, Redis DB index, and Superset home volume. In local dev, tenant containers also mount the Superset checkout so the UI static assets match the main dev instance.

The existing local Superset dev stack still provides the shared infrastructure services:

- PostgreSQL container: `superset-db-1`
- Redis container: `superset-redis-1`
- Docker network: `superset_default`

## Generated Files

`DockerProvisioner.provision(...)` renders these files from Jinja templates:

```text
infra/docker/docker-compose.tenant.yml.j2
infra/docker/tenant_superset_config.py.j2
```

For tenant `tenant-a`, the generated runtime files are:

```text
infra/docker/tenants/tenant-a/docker-compose.yml
infra/docker/tenants/tenant-a/superset_config.py
```

Generated tenant files contain secrets and are ignored by git via `infra/docker/tenants/*`.

## Provision Tenants Directly

```bash
cd /home/desktop/superset-multitenancy-scaffold
.venv/bin/python - <<'PY'
from src.control_plane.app.provisioning.docker_provisioner import DockerProvisioner

p = DockerProvisioner()
p.provision("tenant-a", port=8089, redis_db=1)
p.provision("tenant-b", port=8090, redis_db=2)
PY
```

The provisioner performs three steps:

1. Creates `superset_{tenant_slug}` in the shared PostgreSQL service if it does not already exist.
2. Renders `docker-compose.yml` and `superset_config.py` under `infra/docker/tenants/{tenant_slug}/`.
3. Runs `docker compose -p superset-{tenant_slug} -f ... up -d`.

## Runtime Defaults

The default local development values are defined in `src/control_plane/app/core/config.py` and can be overridden through environment variables:

```text
TENANT_SUPERSET_IMAGE=superset-superset:latest
TENANT_SUPERSET_DEV_ROOT=/home/desktop/superset
TENANT_DATABASE_HOST=superset-db-1
TENANT_DATABASE_PORT=5432
TENANT_DATABASE_USER=superset
TENANT_DATABASE_PASSWORD=superset
TENANT_REDIS_HOST=superset-redis-1
TENANT_REDIS_PORT=6379
```

Host-side database creation still uses `PGHOST`/`PGPORT` or `DB_HOST`/`DB_PORT`, defaulting to `localhost:15432` for the local dev stack.

## Verify

```bash
python3 - <<'PY'
import urllib.request
for port in (8088, 8089, 8090):
    r = urllib.request.urlopen(f"http://localhost:{port}/health", timeout=10)
    print(port, r.status, r.read().decode().strip())
PY
```

Container status can be checked with:

```bash
docker ps --format '{{.Names}} {{.Status}} {{.Ports}}' | sort
```
