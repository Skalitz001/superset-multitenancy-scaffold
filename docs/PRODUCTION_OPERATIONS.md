# Production Operations Guide

This guide is the production-facing companion to the local setup and
integration notes. The existing local Compose stack remains development-only. A
separate hardened Docker Compose bundle is the initial controlled-production
target; Kubernetes is optional when measured availability or scale requirements
outgrow one Docker host.

## Supported Deployment Modes

| Mode | Status | Notes |
| --- | --- | --- |
| Local Docker Compose | Development only | Current source mounts, development flags, shared credentials, and host ports are not production controls. |
| Hardened single-host Docker Compose | Initial production target | Suitable when workloads fit one host, managed state is external, planned maintenance is acceptable, and host-loss RTO is documented and tested. |
| Manually managed multi-host Docker | Not a default target | Compose does not provide scheduling or failover. Use an orchestrator instead of inventing an untested host-placement layer. |
| Kubernetes/Helm | Optional scale-out target | Adopt when multi-host rescheduling, stronger policy, autoscaling, or zero-downtime rollout requirements justify the operational cost. |

## Can Docker Replace Kubernetes?

Yes, for the intended initial rollout, provided production Docker is treated as
a separate deployment product rather than a renamed development stack. It can
support a private beta or controlled production service when:

- A single hardened host has measured CPU, memory, disk, and tenant capacity.
- PostgreSQL, Redis, secrets, logs, metrics, and backups survive loss of that host.
- Planned maintenance is acceptable and the host rebuild/restore RTO is tested.
- Tenant risk classes permit sharing one Docker daemon and kernel.
- A reverse proxy provides TLS, stable tenant hostnames, request limits, and trusted forwarding.
- A restricted provisioning agent controls Docker without exposing the raw socket to the web application.

Docker Compose alone does not provide host-level high availability, automatic
rescheduling, multi-host placement, or orchestrated zero-downtime rollouts. Move
to Kubernetes or another scheduler when those are requirements rather than
attempting to reproduce them with custom scripts.

## Production Docker Reference Architecture

- The reverse proxy is the only public container and routes the admin portal and tenant hostnames over TLS.
- The control plane runs on an internal management network and uses managed PostgreSQL and a managed secret backend.
- A restricted provisioning agent receives authenticated jobs from the control plane and owns narrowly scoped Docker operations.
- Each tenant project has dedicated web and worker services, metadata credentials, Celery routing, volumes, and network policy.
- The restricted provisioning agent writes generated tenant Compose/config artifacts under `TENANT_RUNTIME_ROOT`, a private host path outside the source checkout; the repository is never the production tenant runtime directory.
- Production tenant Superset services publish no host ports. The TLS reverse proxy
  reaches them through a private network created for that instance; the host-side
  provisioning agent attaches only the proxy to that network. Stable URLs use
  `https://<instance-slug>.<TENANT_BASE_DOMAIN>`. A generated port is only
  retained as legacy allocation metadata and is never external routing identity.
- Redis, metadata databases, data sources, and the control-plane service API are reachable only through explicit internal or egress rules.
- Central logging, metrics, tracing, alerting, and backups live outside the Docker host.
- Production images and Compose files are immutable release artifacts identified by digest and source revision.

## Tenant Resource Quotas

Each production tenant Compose project receives validated per-container quotas:
`TENANT_MEMORY_LIMIT` applies to init, web, and worker services;
`TENANT_INIT_CPU_LIMIT` applies to initialization; `TENANT_CPU_LIMIT` applies to
web and worker services; and `TENANT_PIDS_LIMIT` bounds process creation. These
limits are enforced by the generated Compose model and are not a substitute for
host-wide capacity planning, monitoring, or a storage quota. The deployment must
stop placement before the reserved host capacity is exhausted, and higher-risk
tenants require a separate host or scheduler policy.

## Capacity Guardrails

MAX_TENANT_INSTANCES defaults to 10 and should be set to the measured host
envelope. Provisioning and launch-access auto-provisioning count all non-deleted
tenant instances while holding the PostgreSQL allocator lock. They return HTTP
503 when the configured ceiling is reached, including for suspended or
in-progress allocations, so capacity pressure cannot create untracked
placements.

Automatic Redis namespace allocation uses databases 1 through 15 and returns
HTTP 503 when every namespace is occupied; it never falls back to reusing DB 1.
Deprovision or expand the managed Redis namespace capacity before retrying.
Explicit Redis DB requests remain subject to the database uniqueness constraint
and must still be reviewed against the tenant isolation policy.

## Production Superset Bridge

Build tenant images with infra/docker/production/Dockerfile.superset from an
immutable Apache Superset base digest. That image packages the maintained
control_plane_security.py bridge; the production tenant config fails startup
when the bridge is missing or disabled. The bridge requests the security context
with the registered instance service bearer token and verifies the tenant and
instance binding returned by the control plane.

The bridge caches a valid context for at most 30 seconds by default. A failed
refresh is not allowed to serve stale production authorization state: the
security-manager request fails closed until the control plane is reachable and
returns an active, matching context. Keep the bridge image, generated config,
and TENANT_SUPERSET_VERSION in the same release evidence record.

## Browser Identity and Sessions

The admin portal uses the OIDC authorization-code flow with PKCE S256, signed state, and nonce validation. Discovery is accepted only from the configured HTTPS issuer, and the authorization, token, and JWKS endpoints must remain on that issuer origin. ID tokens must use RS256 and a unique matching signing key from the provider JWKS.

The callback never creates users. Its verified OIDC `sub` must match the `external_identity_id` of an existing active control-plane user. A successful login creates a short-lived `cp_session` cookie with `HttpOnly`, `SameSite=Lax`, and `Secure` in production. The session expires no later than the upstream ID token. Logout adds its JTI to the revocation table and removes the cookie; rotate the first `CONTROL_PLANE_JWT_KEYS` entry to change the active signing key while retaining old entries until their sessions expire.

Register the exact HTTPS callback `/api/v1/auth/oidc/callback` with the provider. Before external exposure, exercise login, logout, expiration, signing-key rollover, inactive-user rejection, provider outage, and reverse-proxy Host handling against the staging identity provider. Repository tests validate protocol and failure behavior but are not staging evidence.

## Request Identity and Rate Limits

The control-plane middleware keys its high-cost route limits by the direct network
peer by default. If that peer belongs to TRUSTED_PROXY_CIDRS, it walks
X-Forwarded-For from right to left and uses the first address outside those
trusted proxy networks. Forwarded headers from an untrusted peer are ignored.

These limits are process-local safety controls. Keep equivalent shared limits at
the public reverse proxy or in a shared rate-limit store when running multiple
workers or replicas; otherwise each process has a separate counter. Keep the
trusted CIDR list limited to the actual ingress proxies and test it after every
routing or network change.

Unsafe control-plane API methods also perform a browser-origin check. When a
request includes Origin or Referer metadata, the value must resolve to the
request Host; null, malformed, or cross-site browser origins are rejected.
Same-origin browser writes must also send the `X-CSRF-Token` value matching the
`cp_csrf_token` cookie issued by the control plane. Requests without browser
origin metadata remain usable for authenticated non-browser API clients, but
they do not bypass authentication. The reverse proxy must preserve the public
Host header, and production must keep the CSRF cookie Secure.

## Docker Production Acceptance Boundary

Production Docker is not approved until the hardened bundle passes a staging
acceptance drill covering tenant provisioning, access, suspension, backup,
full-host rebuild, restore, and deprovisioning. The deployment decision must
record maximum tenant density, maintenance expectations, host-loss RPO/RTO, and
the trigger for adopting an orchestrator.

The repository's reference artifact is [the hardened Docker production bundle](../infra/docker/production/README.md). It runs the control plane and TLS proxy only; PostgreSQL, Redis, Vault, backups, and tenant metadata remain external managed state.

## Superset Service Identity Boundary

Production Superset callers use a signed service bearer token with the
configured issuer and audience plus `tenant_slug` and positive integer
`instance_id` claims. The security-context route returns tenant policy only
when the claim matches the requested tenant and the registered instance belongs
to that tenant in `provisioning` or `active` state. Suspended, disabled, deleted,
unknown, or cross-tenant instances receive the same not-found response.

The legacy service API-key header remains development-only. Platform Super Admins
issue a token for a registered instance with:

```text
POST /api/v1/instances/{instance_id}/service-token
POST /api/v1/instances/{instance_id}/service-token/rotate
```

The first endpoint refuses to overwrite an active credential; the rotate
endpoint revokes the previous JTI before committing the replacement. The token
is short-lived, stored through the managed secret backend, returned only in the
issuance response, and never included in audit payloads or logs. Deliver it
through the tenant secret path as `CONTROL_PLANE_SERVICE_TOKEN` together
with the matching `CONTROL_PLANE_INSTANCE_ID`; the Superset caller must send it
as `X-Control-Plane-Service-Token: Bearer <token>`. Do not put either value in
Compose YAML, source control, or command-line arguments. The generated
production tenant config refuses startup when either value is missing, malformed,
or bound to a security context for another tenant.

The adjacent Superset integration must consume this token contract before a
production rollout; its current local-development bridge still uses the
development API-key shim. Suspended, disabled, deleted, expired, rotated, or
unknown credentials fail closed at the control plane.

## Restricted Provisioning Agent

Run the host-side provisioning agent as a dedicated non-root service account. Its
private Unix socket is the only Docker-control capability shared with the
control-plane process; never mount the Docker socket into the control-plane or
public proxy containers. Deliver PROVISIONING_AGENT_TOKEN through the protected
service environment, not source-controlled files or command-line history.

```sh
PYTHONPATH=. python scripts/provisioning_agent.py
```

Set PROVISIONING_AGENT_SOCKET to the same absolute socket path on the host and
inside the control-plane container. Keep the socket parent directory mode 0700
and the socket mode 0600. Run the agent with the same numeric UID as the
container controlplane user (UID 10001), so only that owner can connect. Verify
the UID and mode with stat during staging instead of widening socket permissions.
Set `TENANT_RUNTIME_ROOT` to a dedicated host directory outside the source
checkout. Keep its root and generated tenant directories at mode 0700; the
agent owns the files and runs Compose from that runtime root. Never mount the
repository `infra/docker/tenants` directory into a production tenant.
Rotate the token when the agent service or control-plane deployment is replaced.
Audit the allowed host account, Docker permissions, tenant runtime root, and
firewall policy during the staging acceptance drill.

## Durable Provisioning Worker

Production provisioning is enqueue-only: the ASGI process commits the request and returns, and a dedicated internal worker reclaims and executes pending outbox events. The hardened production Compose bundle runs this worker as a private `control-plane-worker` service with no public ports and only the read-only provisioning-agent socket mount. The worker exits after five consecutive poll failures so Compose can restart it; do not place it on the public proxy network.

```sh
PYTHONPATH=. python scripts/provisioning_outbox_worker.py --interval-seconds 5 --max-consecutive-failures 5
```

Use `--once` for a controlled polling pass during maintenance or recovery. Event claims are atomic, stale processing leases are requeued, and plaintext credentials are loaded only from encrypted pending-secret references. The same worker also delivers final-role Superset access-revocation events. If an instance has no saved admin credential, the event is marked `manual_retry_required` instead of guessing or placing a password in the outbox. The worker delegates Docker operations through the authenticated Unix-socket agent; neither the worker nor public API process may have Docker socket access.

## Stable Tenant Hostnames

Production provisioning assigns each instance a stable hostname derived from its
resource slug, for example `https://tenant-a-12.superset.example.com`. DNS should
provide a wildcard record for the configured `TENANT_BASE_DOMAIN`. Caddy validates
the hostname label and resolves the matching `superset-<instance-slug>` service on
a per-instance private network. The proxy is the only public entry point; tenant
Compose services must not publish generated host ports, and tenant stacks must
never join another tenant’s network.

Keep the base domain and proxy container name in the protected production
environment contract. When an instance is replaced, its new resource slug
intentionally gets a new hostname and private network; do not reuse a deleted
hostname until DNS, proxy, and tenant runtime state have been drained.

## Tenant Redis and Celery Isolation

Generated tenant Superset configs use the tenant resource slug for more than cache
keys. Each instance gets its own Celery default queue, exchange, and routing key,
plus distinct Redis broker and result-backend key prefixes. A tenant worker
therefore consumes only its own routed jobs, and task results do not use another
tenant instance namespace.

The configured Redis database number remains a placement and capacity setting,
not a security boundary. Production still requires Redis ACLs, network policy,
and a separate Redis database or cluster for tenants whose risk class cannot
share the managed Redis service. Do not treat the queue or prefix controls as a
replacement for those host/service boundaries.

## Superset Access Revocation

When a user's final role assignment for a tenant is removed, the control-plane
transaction deletes the control-plane-held user credential secrets and records a
password-free outbox event for every non-deleted Superset instance in that
tenant. The internal worker loads the current instance-admin credential from the
managed secret backend, disables the matching Superset user, removes its roles,
and writes an audit event. Before the external call it rechecks whether a role
was restored; restored access cancels the stale revoke event. Missing admin
credentials are retained as an explicit manual-retry condition for operators.

Authenticated lifecycle controls are available at
PATCH /api/v1/users/{user_id}/status for global Super Admins and
PATCH /api/v1/tenants/{tenant_id}/status for scoped tenant administrators.
Moving a user or tenant to suspended or disabled queues revocation for every
assigned Superset instance and removes control-plane-held user credentials.
Reactivating the control-plane record never reissues credentials or restores
Superset roles automatically; an operator must perform an explicit sync or
credential-issue workflow after access review.

## Tenant Lifecycle Workflows

### Provision

1. Validate actor authorization and tenant scope.
2. Reserve tenant resources: metadata DB/schema, Redis namespace, service identity, hostname/path, and image version.
3. Issue the short-lived service token for the registered instance, then materialize the per-tenant runtime env file with `CONTROL_PLANE_SERVICE_TOKEN` from the managed secret system outside the source checkout; the control plane must not write secret values to it.
4. Deliver `SUPERSET_METADATA_DATABASE_URI` with the instance database name and a distinct per-instance username/password; provisioning rejects default/shared credentials, local hosts, and database-name mismatches.
5. Render tenant Superset config from production templates and the external env-file reference, binding the registered `CONTROL_PLANE_INSTANCE_ID` into the runtime environment.
6. Run database migrations and Superset initialization.
7. Verify Superset health, login, CSRF, role sync, and asset listing.
8. Mark the instance `active` only after smoke checks pass.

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
4. Package the maintained control-plane security-manager module in the Superset image; production config startup fails if it is unavailable or disabled.
5. Add OCI labels for Superset version, control-plane version, build date, and git SHA.
6. Run image smoke tests for web, worker, beat, migration, and init jobs.
7. Upgrade by staging a canary tenant, running Superset migrations, validating dashboards/assets, then rolling forward tenant batches.
8. Keep rollback images and database backups available until post-upgrade validation is complete.

The control-plane CI image gate also runs the built image as the non-root
`controlplane` user with a read-only root filesystem, a writable `/tmp`, and an
Alembic migration against a disposable SQLite database. This catches runtime
filesystem assumptions before an image is promoted.

## Database Migrations and Rollback

- Use Alembic for control-plane schema changes; production must not call `Base.metadata.create_all()`.
- Apply migrations through a one-shot deployment job before starting new app replicas.
- Keep new replicas out of service while `/readyz` reports that the database is behind the Alembic head packaged with the application.
- Test upgrades from empty database and from the previous released version.
- Control-plane foreign keys use `ON DELETE RESTRICT`. Tenant and instance lifecycle APIs use soft deletion; hard deletes require an explicit, reviewed retention migration that handles audit events, secrets, role assignments, and health history.
- Control-plane timestamps are stored as timezone-aware UTC values with database-side creation defaults; operational comparisons and reports must use UTC.
- Use [the control-plane backup and restore runbook](CONTROL_PLANE_BACKUP_RESTORE.md) for scheduled dumps, isolated restore drills, checksum verification, and recovery evidence.
- Rollback policy:
  - Prefer forward fixes for schema-compatible bugs.
  - For destructive migrations, take a verified backup first and document manual restore steps.
  - Do not roll back application code across incompatible schema changes without a tested downgrade or restore plan.

## Incident Response

### Secret Leak

1. Revoke or rotate the exposed secret immediately.
2. Identify affected tenants, Superset instances, and data sources.
3. Follow the [Superset `SECRET_KEY` rotation runbook](SUPERSET_SECRET_KEY_ROTATION.md), including `PREVIOUS_SECRET_KEY` and `superset re-encrypt-secrets`, when Superset metadata secrets are at risk.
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

### Docker Host Loss

1. Remove the failed host from reverse-proxy routing and fence its provisioning-agent credentials.
2. Provision a patched replacement host from the approved host baseline.
3. Pull the recorded image digests and production Compose release.
4. Reconnect managed PostgreSQL, Redis, secret storage, telemetry, and backup services.
5. Restore only persistent state that was intentionally host-local.
6. Run control-plane, tenant login, role, dashboard, worker, and data-source smoke tests before restoring traffic.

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
- Rate-limit rejections or repeated credential/provisioning attempts from one source.
- Secret access anomalies.
- Docker host, daemon, or provisioning agent unavailable.
- Disk, inode, memory, CPU, or tenant-density capacity threshold exceeded.
- TLS certificate expiry or reverse-proxy routing failure.
- Backup or scheduled restore-verification failure.
- Migration job failure.

Minimum dashboards:

- API latency/error rate.
- Provisioning queue depth and duration.
- Instance lifecycle counts.
- Superset health by tenant.
- Secret operations and audit volume.
- Docker host and per-container resource saturation.
- Capacity remaining for tenant placement, volumes, and queues.

Escalation should route first to the platform operator on call, then to the data/security owner for tenant data or secret incidents.

## Local MVP Documentation Boundary

The following docs are local or integration references, not production runbooks:

- `docs/SETUP_GUIDE.md`
- `docs/DEVELOPMENT.md`
- `docs/runbooks/DOCKER_SUPERSET_PROVISIONING.md`
- `docs/integration/*`

Production deployment work should update this guide, `docs/ENVIRONMENT.md`, the production Docker release documentation, and any optional Kubernetes documentation rather than changing local MVP notes into mixed-purpose instructions.
