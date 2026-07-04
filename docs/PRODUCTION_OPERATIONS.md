# Production Operations Guide

This guide is the production-facing companion to the local setup and integration notes. Existing Docker Compose and mock-source docs remain useful for development, but they are not production deployment instructions.

## Supported Deployment Modes

| Mode | Status | Notes |
| --- | --- | --- |
| Local Docker Compose | Development only | Useful for local provisioning, Superset API wiring, and mock data-source demos. Do not expose it as production. |
| Single control-plane container plus managed PostgreSQL | Transitional | Acceptable for staging once real auth, secret storage, and migrations are configured. |
| Kubernetes/Helm with managed PostgreSQL and Redis | Target production direction | Required for mature scheduling, NetworkPolicies, external secrets, autoscaling, and controlled rollouts. |

## Tenant Lifecycle Workflows

### Provision

1. Validate actor authorization and tenant scope.
2. Reserve tenant resources: metadata DB/schema, Redis namespace, service identity, hostname/path, and image version.
3. Render tenant Superset config from production templates and secret references.
4. Run database migrations and Superset initialization.
5. Verify Superset health, login, CSRF, role sync, and asset listing.
6. Mark the instance `active` only after smoke checks pass.

### Suspend

1. Confirm operator intent.
2. Mark the instance `suspended` or `disabled`.
3. Block new credential issuance and launch access.
4. Keep metadata and backups intact unless retention policy says otherwise.
5. Record an audit event with actor, reason, tenant, target, and request ID.

### Deprovision

1. Confirm destructive action and capture reason/ticket.
2. Stop Superset runtime resources.
3. Preserve backups according to tenant retention and legal hold policy.
4. Remove active secrets or revoke external secret references.
5. Mark the instance `deleted`; do not reuse identifiers until retention permits.

### Restore

1. Restore control-plane record if needed.
2. Restore tenant Superset metadata DB from backup.
3. Restore required secret references and Superset `SECRET_KEY` material.
4. Recreate runtime resources using the recorded image/config version.
5. Run health, login, CSRF, dashboard, and data-source smoke tests before returning to `active`.

## Superset Image Build and Upgrade Flow

1. Build from a pinned Superset release or lean image, not `latest`.
2. Install required database drivers and browser/system dependencies in CI.
3. Copy or mount production `superset_config.py` from controlled config/secret sources.
4. Add OCI labels for Superset version, control-plane version, build date, and git SHA.
5. Run image smoke tests for web, worker, beat, migration, and init jobs.
6. Upgrade by staging a canary tenant, running Superset migrations, validating dashboards/assets, then rolling forward tenant batches.
7. Keep rollback images and database backups available until post-upgrade validation is complete.

## Database Migrations and Rollback

- Use Alembic for control-plane schema changes; production must not call `Base.metadata.create_all()`.
- Apply migrations through a one-shot deployment job before starting new app replicas.
- Test upgrades from empty database and from the previous released version.
- Rollback policy:
  - Prefer forward fixes for schema-compatible bugs.
  - For destructive migrations, take a verified backup first and document manual restore steps.
  - Do not roll back application code across incompatible schema changes without a tested downgrade or restore plan.

## Incident Response

### Secret Leak

1. Revoke or rotate the exposed secret immediately.
2. Identify affected tenants, Superset instances, and data sources.
3. Rotate Superset `SECRET_KEY` using `PREVIOUS_SECRET_KEY` and `superset re-encrypt-secrets` when Superset metadata secrets are at risk.
4. Review audit logs and data-source access logs.
5. Record impact, containment, and follow-up controls.

### Tenant Data Leak

1. Disable affected tenant access paths.
2. Preserve logs, audit events, backups, and request IDs.
3. Identify cross-tenant reads/writes and affected assets.
4. Notify stakeholders according to policy.
5. Add regression tests before re-enabling access.

### Failed Provisioning

1. Leave the instance in a terminal failed/suspended state with step-level error details.
2. Run compensating cleanup for partially created DBs, containers, secrets, and config files.
3. Retry only from idempotent steps.
4. Escalate repeated failures to platform operators.

### Superset Outage

1. Confirm whether outage is tenant-specific or shared infrastructure.
2. Check health endpoints, metadata DB, Redis, worker queues, and ingress/TLS.
3. Disable launch/access issuance if authentication or role sync is degraded.
4. Restore from last known-good image/config or fail over according to deployment mode.

## SLOs, Alerts, Dashboards, and Escalation

Suggested initial SLOs:

| Area | Target |
| --- | --- |
| Control-plane API availability | 99.5% monthly for staging, higher once production architecture is complete. |
| Tenant Superset health | 99% per active tenant excluding planned maintenance. |
| Provisioning completion | 95% complete within the agreed tenant setup window. |
| Credential issuance | 99% successful requests under normal Superset health. |

Minimum alerts:

- Repeated provisioning failures.
- Tenant Superset unhealthy for more than the configured window.
- Metadata DB or Redis unavailable.
- Repeated auth failures.
- Secret access anomalies.
- Migration job failure.

Minimum dashboards:

- API latency/error rate.
- Provisioning queue depth and duration.
- Instance lifecycle counts.
- Superset health by tenant.
- Secret operations and audit volume.

Escalation should route first to the platform operator on call, then to the data/security owner for tenant data or secret incidents.

## Local MVP Documentation Boundary

The following docs are local or integration references, not production runbooks:

- `docs/SETUP_GUIDE.md`
- `docs/DEVELOPMENT.md`
- `docs/runbooks/DOCKER_SUPERSET_PROVISIONING.md`
- `docs/integration/*`

Production deployment work should update this guide, `docs/ENVIRONMENT.md`, and future Kubernetes/Helm documentation rather than changing local MVP notes into mixed-purpose instructions.
