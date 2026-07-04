# Environment Reference

This file separates production-sensitive configuration from local development defaults. Values marked secret must come from a secret manager, Kubernetes Secret, or equivalent protected store in production.

## Control Plane

| Variable | Secret | Purpose | Production requirement |
| --- | --- | --- | --- |
| `APP_ENV` | No | Runtime mode. | Use `production` or `prod` for production. |
| `DATABASE_URL` | Yes | SQLAlchemy URL for the control-plane database. | Use managed PostgreSQL or a hardened PostgreSQL cluster. Do not use local peer auth. |
| `CONTROL_PLANE_API_KEY` | Yes | Legacy local API-key shim. | Replace with real auth before production; never use `dev-control-plane-key`. |
| `SECRET_ENCRYPTION_KEY` | Yes | Current local secret encryption input. | Replace with KMS/Vault/cloud secret manager. |
| `LOG_LEVEL` | No | Application log level. | Prefer `INFO`; use structured stdout collection. |
| `LOG_DIR` | No | Local file log directory. | Prefer stdout in containers; file logs are local-dev only. |
| `ALLOWED_DATA_SOURCE_HOSTS` | No | Comma-separated host allowlist for Superset data-source creation. | Set explicitly for production data-source egress policy. |
| `BLOCKED_DATA_SOURCE_HOSTS` | No | Extra comma-separated data-source hosts to block. | Include internal control-plane/service hosts not derived from `DATABASE_URL`. |

## Tenant Superset Runtime

| Variable | Secret | Purpose | Production requirement |
| --- | --- | --- | --- |
| `TENANT_SUPERSET_IMAGE` | No | Image used for tenant Superset containers. | Pin to an immutable version or digest; do not use `latest`. |
| `SUPERSET_APP_ENV` | No | Tenant Superset config mode. | Use `production` for production instances. |
| `SUPERSET_SECRET_KEY` | Yes | Superset metadata secret encryption/signing key. | Strong, per environment/tenant as appropriate, stored in secret backend. |
| `PREVIOUS_SECRET_KEY` | Yes | Prior Superset key during rotation. | Required during `superset re-encrypt-secrets` rotation. |
| `GUEST_TOKEN_JWT_SECRET` | Yes | Guest token signing secret if guest embedding is enabled. | Strong secret from secret backend, or unset if feature disabled. |
| `TENANT_DATABASE_HOST` | No | Metadata DB host for tenant Superset. | Use production PostgreSQL endpoint. |
| `TENANT_DATABASE_PORT` | No | Metadata DB port. | Usually `5432`. |
| `TENANT_DATABASE_USER` | Yes | Metadata DB user. | Prefer a separate user per tenant instance. |
| `TENANT_DATABASE_PASSWORD` | Yes | Metadata DB password. | Secret-manager value; never `superset` or `postgres`. |
| `TENANT_REDIS_HOST` | No | Redis/cache host. | Use production Redis or managed equivalent. |
| `TENANT_REDIS_PORT` | No | Redis/cache port. | Usually `6379`. |
| `BASE_SUPERSET_AUTO_START` | No | Local helper for starting shared Superset services. | Must be disabled in production. |

## Local-Only Variables

`TENANT_SUPERSET_DEV_ROOT`, `BASE_SUPERSET_COMPOSE_DIR`, `BASE_SUPERSET_COMPOSE_FILE`, and `BASE_SUPERSET_SERVICES` are for local Docker Compose workflows. They should not be required by production deployment manifests.
