# Hardened Docker Production Bundle

This directory is the initial single-host production deployment artifact for
the control plane. It is separate from the development tenant Compose
templates. Kubernetes is not required for this deployment mode.

## Boundary

The bundle runs the control-plane API, a private durable outbox worker, and
the TLS reverse proxy. PostgreSQL, Redis, Vault, log storage, metrics, backups,
and tenant Superset metadata databases are external managed services. No service
mounts the Docker socket, and the control-plane container is not attached to the
public network.

The bundle does not provide host-level failover or multi-host scheduling. Move
to a scheduler when measured capacity, host-loss availability, or rollout
requirements exceed the documented single-host boundary.

The trust boundaries, data authority, residual risks, proposed initial capacity
envelope, recovery targets, and scheduler triggers are recorded in
[`THREAT_MODEL.md`](THREAT_MODEL.md). Platform and security owners must approve
that record before production exposure.

## Prerequisites

- A patched Docker Engine and Compose v2 on a hardened host.
- An immutable control-plane image reference, preferably by digest.
- An immutable Caddy image reference, preferably by digest.
- A Superset image built from Dockerfile.superset with an immutable
  SUPERSET_BASE_IMAGE digest; the build packages the maintained
  control_plane_security.py bridge and production configuration refuses to
  start without it.
- A separate host-side provisioning-agent service account running as UID 10001,
  with Docker permissions limited to the approved tenant runtime operations and
  a private Unix socket. The Compose worker exits after repeated poll failures
  so `restart: unless-stopped` can recover it.
- A protected env file outside the repository containing the production
  `Settings` contract from `docs/ENVIRONMENT.md`. The file must include
  `APP_ENV=production`, a non-local PostgreSQL `DATABASE_URL`, `SECRET_BACKEND=vault`,
  `VAULT_ADDR`, `VAULT_TOKEN`, non-default tenant settings, and the configured
  Superset destination allowlist. Set `TENANT_RUNTIME_ROOT` to a private host
  directory outside the source checkout for generated tenant Compose/config
  artifacts.
- A confidential OIDC client registered with the exact HTTPS callback
  `/api/v1/auth/oidc/callback`. Deliver its client secret through the protected
  environment file and complete the provider login/logout drill in staging.
- DNS for `CONTROL_PLANE_HOST` pointing to the reverse proxy and firewall rules
  allowing only intended TLS/HTTP ingress and operator access.
- A wildcard DNS record for `*.<TENANT_BASE_DOMAIN>` pointing to the same proxy.
- A stable `TENANT_PROXY_CONTAINER` name used by the proxy Compose service and
  the provisioning agent. The provisioning agent connects only that proxy to each
  tenant’s private network; tenant stacks never share an east-west network.
- Persistent encrypted storage for the Caddy certificate volumes and external
  backup/restore verification for all managed state.

The env file is injected by Compose and is never copied into the image or
committed. Set `CONTROL_PLANE_ENV_FILE` to its protected host path and ensure
the file is readable only by the deployment operator and Docker runtime policy.

## Deploy

Run from the repository root or pass the absolute Compose path:

```bash
export CONTROL_PLANE_IMAGE='registry.example/control-plane@sha256:...'
export PROXY_IMAGE='caddy@sha256:...'
export CONTROL_PLANE_ENV_FILE='/run/secrets/control-plane.env'
export CONTROL_PLANE_HOST='control.example.com'
export PROVISIONING_AGENT_SOCKET='/run/provisioning-agent/agent.sock'
export TENANT_BASE_DOMAIN="superset.example.com"
export TENANT_PROXY_CONTAINER="superset-control-plane-production-proxy"

CONTROL_PLANE_IMAGE="$CONTROL_PLANE_IMAGE" \
PROXY_IMAGE="$PROXY_IMAGE" \
TENANT_SUPERSET_IMAGE='registry.example/superset@sha256:...' \
python scripts/validate_production_images.py

docker compose \
  --file infra/docker/production/docker-compose.yml \
  config

docker compose \
  --file infra/docker/production/docker-compose.yml \
  up --detach
```

`config` is a review gate. Confirm that the rendered model contains no
plaintext secret values, no repository runtime mounts, no Docker socket mount, the
read-only provisioning-agent socket mount, the expected immutable image
references, the wildcard tenant route, and no production tenant host-port
bindings before running `up`.

Build the tenant image in a controlled image pipeline before publishing its
digest:

    docker build \
      --file infra/docker/production/Dockerfile.superset \
      --build-arg SUPERSET_BASE_IMAGE=apache/superset@sha256:... \
      --tag registry.example/superset-control-plane:release-candidate \
      infra/docker/production

The resulting image must be scanned, signed according to the deployment policy,
and smoke-tested for web, worker, beat, migration, and init commands before its
digest is placed in TENANT_SUPERSET_IMAGE. The tenant image receives its
generated superset_config.py and protected runtime env file at deployment; the
repository is not mounted into production containers.

CI runs the same Compose model validation with required image references and
an external env-file path substituted, without pulling or starting services.

The migration service must complete successfully before the application starts.
The proxy waits for the application health check and is the only public
service. `/readyz` remains the application-level migration-head gate.

## Operate and Roll Back

- Inspect `docker compose ps` and the proxy/app health checks after deployment.
- Drain the proxy before planned maintenance; preserve the Caddy data volume.
- Roll back by changing image references to the prior verified digests and
  rerunning the migration/readiness procedure. Do not downgrade across an
  incompatible schema without the database rollback plan.
- A host rebuild must restore the external PostgreSQL, Redis, Vault, backup,
  and telemetry connections before traffic is restored.
- Record image digests, Compose version, migration revision, smoke-test output,
  and operator approval as release evidence.
