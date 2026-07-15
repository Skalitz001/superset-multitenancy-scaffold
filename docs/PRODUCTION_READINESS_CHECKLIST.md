# Production Readiness Checklist

This checklist is ordered by value added and priority. The goal is to make the
current development-proven control plane and Superset bridge safe to operate on
a hardened production Docker deployment. Kubernetes/Helm is an optional
scale-out path, not a prerequisite for production readiness.

Priority key:

- P0: Security or data-loss blocker. Do before any external production exposure.
- P1: Required for a reliable private beta or controlled production rollout.
- P2: Required for scale, maintainability, and repeatable operations.
- P3: Optional platform migration and long-term operational maturity.

Status key:

- `[x]`: implemented and backed by repository-level acceptance evidence.
- `[~]`: partially implemented, local-only, or not yet exercised in a production-like environment.
- `[ ]`: not implemented or not demonstrated.

An item is not production-verified merely because code or documentation exists.
Each P0/P1 item should eventually record an owner, acceptance criteria, evidence
link, dependencies, and last verification date in the delivery system used by
the team.

## 0. Define Trust Boundaries and Production Architecture (P0)

Value added: prevents later controls from being built against an ambiguous
tenant, identity, or deployment model.

- [~] Approve a threat model covering control-plane users, service identities, tenant Superset instances, metadata databases, Redis, data sources, generated files, and the Docker host; [`infra/docker/production/THREAT_MODEL.md`](../infra/docker/production/THREAT_MODEL.md) records the model, with owner approval and staging evidence pending.
- [~] Define the authoritative source for users, tenant membership, platform roles, Superset roles, and access revocation; the threat model records the proposed ownership split, while synchronization and revocation behavior remain incomplete.
- [~] Define which operations are platform-only, tenant-admin, service-only, and local-development-only; the operation classes are documented, but production human authentication is pending.
- [~] Select the production tenant isolation model and document which resources are shared versus dedicated; dedicated metadata DBs are the target, while Redis and host-level isolation remain residual risks.
- [~] Select hardened single-host Docker Compose as the initial production target, with explicit capacity, RTO, and maintenance-window limits; the proposed envelope is documented and awaits operator approval and staging measurement.
- [~] Define objective triggers for moving to Kubernetes or another scheduler, such as multi-host placement, host-level HA, or zero-downtime rolling updates; triggers are documented and await approval.
- [~] Document supported Superset and control-plane versions and their upgrade compatibility contract; the image/migration/version evidence contract is documented, while cross-version staging tests remain pending.

## 1. Replace Development Authentication and Authorization (P0)

Value added: prevents trivial impersonation and makes every later admin workflow
safe enough to expose beyond a local machine.

- [~] Replace `X-Control-Plane-API-Key` plus `X-Actor-User-Id` trust with real user authentication; production now requires a signed bearer JWT mapped to an active external identity, production-created users require that identity, and the database enforces one-to-one identity mapping, while OIDC/SAML login remains pending.
- [ ] Add OIDC/SAML login for the admin portal.
- [x] Add signed JWT validation with issuer, audience, expiry, clock-claim checks, and a configurable `kid` key ring for rotation; OIDC/SAML token issuance remains an integration responsibility.
- [ ] Add CSRF protection for browser-based write operations.
- [~] Separate human admin auth from service-to-service auth; human and service key rings/audiences are distinct, while the external Superset caller still needs migration from its API-key header.
- [~] Accept audience-bound signed service tokens carrying a tenant claim on the service-only context route; OAuth client-credential issuance and external caller migration remain pending.
- [~] Reject the default `dev-control-plane-key` in production control-plane settings and tenant secret env files; human/service API keys are separate, production human routes reject the API-key shim, and service-only routes reject the legacy API-key shim and require a separate audience-bound bearer token.
- [~] Add explicit role-policy checks for each route, not only broad tenant-manage checks; sync-user now requires an exact control-plane user/tenant/role assignment, while the full route policy matrix remains pending.
- [ ] Add authorization tests for super admin, tenant admin, manager, user, and unauthorized actors.
- [~] Bind Superset login to an allowed tenant claim and reject tenant/instance mismatches; the signed service security-context route now requires a tenant claim matching the requested tenant, while instance-level claim binding remains pending.
- [~] Define fail-closed behavior when the identity provider or control-plane security context is unavailable or stale; the security-context route now rejects suspended or deleted tenants, while IdP outage, session freshness, and stale-cache behavior remain pending.
- [x] Enforce active user, tenant, and instance state on credential, launch, sync, and asset routes.
- [~] Revoke or downgrade Superset users and roles when control-plane access changes; deletion of a user’s final tenant role now removes control-plane-held Superset credential secrets, while external account disablement and automatic hooks remain pending.
- [~] Add session revocation and reauthentication for destructive or secret-sensitive operations; JWT logout now writes a database denylist checked on every bearer request, while step-up reauthentication remains pending.
- [~] Add process-local rate limits for authentication, credential issuance, probes, and provisioning; shared reverse-proxy or Redis-backed enforcement remains required for multi-worker deployments.

Relevant current surfaces:

- `src/control_plane/app/security/auth.py`
- `src/control_plane/app/static/admin/app.js`
- `src/control_plane/app/api/routes.py`

## 2. Move Secrets to Managed Secret Storage (P0)

Value added: removes credential disclosure risk and enables key rotation.

- [x] Replace local HMAC/XOR-style secret storage with a Vault KV v2 adapter and fail-closed production validation; local storage remains development/legacy-only.
- [x] Store only Vault secret references in the control-plane database when the managed production backend is enabled.
- [~] Add version-tagged local ciphertext with explicit previous-key decryption and new-key issuance; bulk local re-encryption is available through a local-only Super Admin endpoint, while Vault key-rotation drills remain pending.
- [x] Add [Superset `SECRET_KEY` rotation runbook](SUPERSET_SECRET_KEY_ROTATION.md) using `PREVIOUS_SECRET_KEY` and `superset re-encrypt-secrets`.
- [x] Stop rendering long-lived secrets into production-generated Compose/config files; local development retains its explicitly non-production rendering path.
- [~] Require explicit admin credentials and external secret files for production provisioning; local generated-password retrieval remains a development-only workflow.
- [x] Add secret access audit events with actor, tenant, target, and purpose, without secret values.
- [~] Redact credentials from API errors, structured logs, and audit payloads; production-generated file values are now removed, while broader runtime secret-leak testing remains pending.
- [x] Add tests proving secret values are never returned by list/read endpoints.
- [x] Revoke and remove both instance-admin and per-user credentials during instance deletion.
- [x] Write generated files atomically with `0700` tenant directories and `0600` file permissions until long-lived secrets are removed from them.

Relevant current surfaces:

- `src/control_plane/app/core/config.py`
- `src/control_plane/app/services/secrets.py`
- `infra/docker/docker-compose.tenant.yml.j2`
- `infra/docker/tenant_superset_config.py.j2`

## 3. Harden Superset Runtime Configuration (P0)

Value added: converts Superset from local dev behavior to a secure web
application profile.

- [ ] Create a production Superset config separate from `docker/pythonpath_dev/superset_config.py`.
- [ ] Require strong `SECRET_KEY` and `GUEST_TOKEN_JWT_SECRET` from secret storage.
- [~] Enable secure cookies: `SESSION_COOKIE_SECURE=True`, `SESSION_COOKIE_HTTPONLY=True`, and a deliberate `SESSION_COOKIE_SAMESITE` setting.
- [~] Re-enable Talisman or replace it with equivalent strict security headers; the control plane now emits CSP, clickjacking, MIME-sniffing, referrer, permissions, and production HSTS headers.
- [~] Define explicit CSP, including strict `frame-ancestors` for embedded dashboards; the control-plane admin policy uses `frame-ancestors 'none'`, while tenant embedding policy remains deployment-specific.
- [~] Disable development flags: production-generated tenant Compose services set `DEV_MODE=false`, while full Superset image/config smoke coverage remains pending.
- [~] Disable example data loading in production.
- [ ] Replace local URLs such as `localhost` and `host.docker.internal` with configured external/internal service URLs.
- [~] Configure `ENABLE_PROXY_FIX` only behind trusted reverse proxies/load balancers.
- [ ] Configure production metadata DB, Redis, Celery, worker, and beat settings.
- [ ] Decide which feature flags are allowed in production and document why.
- [~] Add a config smoke test that starts Superset with production settings and fails on dev defaults.
- [x] Ensure generated production tenant Compose services set `DEV_MODE=false` and contain no `DEV_MODE=true` values.
- [ ] Run the config smoke test against the built production Superset image behind the production reverse proxy.
- [ ] Maintain one authoritative Superset configuration template to prevent drift between local and production renderers.

Relevant current surfaces:

- `/home/desktop/superset/docker/pythonpath_dev/superset_config.py`
- `/home/desktop/superset/docker/.env`
- `infra/docker/tenant_superset_config.py.j2`

## 4. Complete Control-Plane Database Migrations (P0)

Value added: makes deploys repeatable and protects control-plane state.

- [x] Replace `Base.metadata.create_all()` production usage with Alembic-only schema management.
- [x] Create full baseline migrations for users, tenants, platform roles, assignments, instances, secrets, health checks, and audit events.
- [x] Add unique constraints for role assignments and secret target/name/version combinations.
- [x] Add required indexes for tenant-scoped reads and lifecycle operations.
- [x] Use explicit `ON DELETE RESTRICT` for control-plane foreign keys and document soft deletion for tenants and instances.
- [x] Add `updated_at` where lifecycle state can change.
- [x] Add optimistic locking and explicit state-transition guards for Superset instance lifecycle rows.
- [x] Add migration upgrade/downgrade tests against PostgreSQL in the CI service job, alongside SQLite schema checks.
- [x] Add [backup and restore runbook](CONTROL_PLANE_BACKUP_RESTORE.md) for the control-plane database, including isolated restore verification.
- [x] Verify the deployed database is at the expected Alembic head before `/readyz` accepts traffic.
- [x] Use timezone-aware UTC columns and database-side timestamp defaults.
- [x] Configure connection health checks, bounded pools, acquisition/connect timeouts, recycling, and PostgreSQL statement timeouts.

Relevant current surfaces:

- `scripts/init_db.py`
- `migrations/versions/20260616_0001_baseline_control_plane.py`
- `src/control_plane/app/models/entities.py`

## 5. Scope API Reads and Split Operator APIs (P0)

Value added: prevents cross-tenant data exposure and limits blast radius.

- [x] Filter `/users`, `/tenants`, `/instances`, `/role-assignments`, `/secrets`, health, and asset reads by actor scope.
- [ ] Split platform-operator APIs from tenant-admin APIs.
- [x] Restrict Superset probe endpoints to operator users or remove them from production.
- [~] Validate that requested users, tenants, roles, and instances belong to the same allowed scope; tenant visibility guards now cover registration, deletion, assignment, launch, and provisioning targets, with remaining owner/nested-scope edge cases pending.
- [x] Add pagination and search filters to list endpoints.
- [~] Add consistent error semantics that do not leak resource existence across tenant boundaries; instance-scoped reads and tenant/user mutation targets now normalize unknown and out-of-scope resources to `404`, while nested external workflows remain pending.
- [x] Add route-level tests for cross-tenant read and write denial.
- [x] Add OpenAPI tags/metadata marking public, tenant-admin, platform-admin, and service-only routes.
- [x] Restrict user creation to global Super Admins and validate active tenant/instance owner references against actor scope.
- [x] Disable and hide local filesystem, direct permission sync, Docker inspection, dry-run, and development-probe routes in production.
- [x] Add schema-boundary constraints and enforce configured whole-request byte limits for both declared and streamed bodies.

Relevant current surfaces:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/security/hierarchy.py`
- `src/control_plane/app/schemas/entities.py`

## 6. Define Strong Tenant Isolation Before Scaling (P0)

Value added: establishes whether the platform is actually multi-tenant or just
multi-instance.

- [ ] Choose the production isolation model per tenant: dedicated Superset metadata DB, schema, or shared DB with strict ownership.
- [ ] Use separate DB users/credentials per tenant instance.
- [ ] Use separate Redis namespaces or separate Redis databases/clusters where risk requires it.
- [ ] Avoid relying only on Redis DB numbers and cache key prefixes for security isolation.
- [ ] Add network boundaries so tenant Superset instances can only reach allowed control-plane, metadata DB, Redis, and data sources.
- [ ] Add resource quotas per tenant instance.
- [ ] Add tenant lifecycle states with allowed transitions and owner approvals.
- [ ] Define tenant deletion retention, backup purge, and legal hold behavior.
- [ ] Add isolation tests proving one tenant cannot list, access, or mutate another tenant's assets.
- [ ] Use dedicated Celery queues and result-key namespaces so one tenant worker cannot execute another tenant's jobs.
- [~] Issue separate, audience-bound control-plane service credentials to each tenant Superset instance; the verifier and tenant claim binding are implemented, while per-tenant token issuance/delivery remains pending.
- [ ] Prevent tenant containers from reading generated files, volumes, or secrets belonging to another tenant.
- [ ] Keep the internet-facing control plane away from the raw Docker socket; use a restricted provisioning agent or socket proxy.
- [ ] Document the residual shared-host risk and the tenant classes permitted on one Docker host.

Relevant current surfaces:

- `infra/docker/tenant_superset_config.py.j2`
- `src/control_plane/app/provisioning/docker_provisioner.py`
- `src/control_plane/app/services/superset_sync.py`

## 7. Make Provisioning Durable and Idempotent (P1)

Value added: removes common production failure modes: duplicate resources,
half-created tenants, and invisible background failures.

- [~] Move long-running provisioning out of FastAPI request/background tasks; production requests now commit and return after enqueueing a durable outbox event, while local development retains the background shortcut and worker supervision remains pending.
- [~] Use a durable job queue such as Celery, RQ, Dramatiq, or an external workflow engine; the database-backed provisioning outbox worker is implemented, while migration to a managed queue and operational supervision remain pending.
- [~] Add actor-scoped, payload-fingerprinted idempotency keys for tenant/instance provisioning requests; database outbox delivery is implemented, while distributed reconciliation remains pending.
- [~] Add distributed locks around port/resource allocation and instance creation; PostgreSQL provisioning paths now use a transaction-scoped advisory lock, while explicit resource reservations and non-PostgreSQL multi-process coordination remain pending.
- [~] Persist provisioning progress and terminal step errors in a database-backed provisioning job row; step history remains pending; a dedicated durable outbox worker now executes committed jobs.
- [~] Add bounded Docker provisioning retries with 5/15-second backoff, persisted attempt counts, redacted retry errors, and terminal exhaustion; health-step retries and compensating cleanup remain pending.
- [~] Add best-effort Docker stack cleanup for provisioning exceptions and failed health checks; database/config/Superset metadata rollback and user-sync compensation remain pending.
- [ ] Stop using generated host ports as production routing identity.
- [~] Record the configured `TENANT_SUPERSET_VERSION` on provisioned instances instead of hardcoded `3.1.0`; verifying it against image contents and release evidence remains pending.
- [ ] Add admin-secret bootstrap through a service account or one-time setup job, not a reusable admin password.
- [ ] Add integration tests for duplicate requests, failure during each step, retry, and deprovision.
- [~] Persist allocated ports and Redis database assignments on instance rows with nullable unique constraints and release them on deletion; database names, queue assignments, and hostnames remain pending.
- [~] Add job leases, cancellation, timeout handling, and a reconciler for work abandoned by a crashed worker; cancellation endpoints, worker checks, and expired-lease reconciliation are implemented, while durable worker timeouts and compensating cleanup remain pending.
- [~] Use a transactional outbox so provisioning requests and queued jobs cannot diverge; provisioning stores a password-free request event with the instance/idempotency/job transaction, and the database worker now reclaims stale leases and replays generated- or explicit-password events through encrypted pending-secret references, while worker supervision and external side-effect compensation remain pending.

Relevant current surfaces:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/provisioning/docker_provisioner.py`

## 8. Package the Control Plane for Production (P1)

Value added: creates a deployable artifact instead of a local Python process.

- [x] Add a control-plane Dockerfile.
- [x] Run as a non-root user.
- [x] Use a non-reload ASGI server command, for example `uvicorn` workers behind a process manager or `gunicorn` with Uvicorn workers.
- [~] Add `/healthz` and `/readyz` endpoints with database and dependency checks.
- [x] Add environment-specific config validation that fails startup on dev defaults.
- [~] Pin the resolved runtime dependency set and run `pip-audit` against it in CI; hash-verified lock generation and broader image scanning remain pending.
- [x] Split runtime dependencies from test/dev dependencies.
- [~] Add CI gates for bytecode compilation, unit tests, dependency audit, Docker image build, and production Compose interpolation; lint, type check, and production integration tests remain pending.
- [ ] Add SBOM generation and image signing if required by the deployment environment.
- [x] Build and run the image in CI as the non-root user, including a read-only-rootfs, writable-`/tmp`, and migration smoke test.
- [~] Define 5-second keep-alive and 30-second graceful-shutdown settings in the image and production Compose bundle; worker count, request timeout, and maximum concurrency remain deployment-tuned.
- [~] Trust forwarded client addresses only from configured production reverse-proxy CIDRs; forwarded scheme/header policy and edge enforcement still require staging verification.

Relevant current surfaces:

- `requirements.txt`
- `Makefile`
- `src/control_plane/app/main.py`

## 9. Build a Production Superset Image (P1)

Value added: removes bind mounts and makes Superset reproducible.

- [ ] Build from Superset `lean` image or a pinned release tag.
- [ ] Install required DB drivers and browser dependencies in CI, not at container startup.
- [ ] Package `control_plane_security.py` as a maintained module or Superset extension.
- [ ] Copy production `superset_config.py` into the image or mount it as a secret/config.
- [ ] Remove local source bind mounts from tenant runtime.
- [~] Avoid root containers in production; generated production tenant services explicitly run as `superset`, while built-image runtime smoke coverage remains pending.
- [ ] Add image version labels and expose the version to the control plane.
- [ ] Add image smoke tests for web, worker, beat, and migration/init jobs.

Relevant current surfaces:

- `/home/desktop/superset/Dockerfile`
- `/home/desktop/superset/docker-compose.yml`
- `/home/desktop/superset/docker/pythonpath_dev/control_plane_security.py`

## 10. Replace Direct Metadata DB Permission Writes (P1)

Value added: avoids corrupting Superset internals and improves upgrade safety.

- [ ] Stop writing directly to Superset FAB permission tables from the control plane.
- [ ] Prefer Superset REST APIs, a tenant-local Superset CLI command, or a minimal authenticated Superset-side service hook.
- [ ] Make role creation and permission copying version-aware.
- [ ] Add rollback behavior for failed role/user sync.
- [~] Reconcile Superset roles to the exact desired control-plane state instead of preserving stale elevated roles; sync updates now replace the user role set and record revoked role IDs, while disable/delete reconciliation remains pending.
- [~] Provide authenticated Superset user revocation that removes all roles and disables the user; automatic hooks for every control-plane assignment/status mutation remain pending.
- [ ] Make control-plane assignment changes and Superset synchronization retryable and externally consistent.
- [ ] Add tests against the actual Superset version in use.
- [ ] Document the supported Superset versions for the bridge.

Relevant current surfaces:

- `src/control_plane/app/services/superset_sync.py`
- `src/control_plane/app/services/superset_permission_sync.py`

## 11. Secure Data-Source and Asset Operations (P0)

Value added: prevents tenant admins from turning Superset into an SSRF or data
exfiltration path.

- [x] Validate database engines and optionally allowlist hosts for `sqlalchemy_uri`.
- [~] Reject localhost, link-local, and metadata service targets; production requires an explicit data-source host allowlist and DNS resolution fails closed, while host/network egress controls remain pending.
- [~] Reject internal control-plane targets unless explicitly allowed.
- [x] Store data-source credentials in Superset's encrypted metadata store and keep raw URIs out of control-plane audit payloads.
- [ ] Add managed secret-reference support for data-source credentials when a production secret backend and Superset resolver/plugin are selected.
- [x] Add policy checks for who can create databases, datasets, charts, and dashboards.
- [x] Add audit fields for created/updated Superset asset IDs.
- [x] Disable CTAS/CVAS/DML by default unless a tenant policy allows them.
- [x] Add tests for forbidden URI schemes and forbidden hosts.
- [x] Add tests for cross-tenant asset access.
- [x] Validate every registered and probe-supplied Superset base URL before sending health requests or credentials.
- [x] Resolve hostnames and reject private, loopback, link-local, reserved, and metadata IPs after DNS resolution.
- [x] Restrict redirects, require TLS in production, and validate certificates and approved destination ports.
- [ ] Enforce the same policy with Docker-host or network-level egress controls so application validation is not the only boundary.

Relevant current surfaces:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/integrations/superset_client.py`

## 12. Add Observability, Audit, and Alerting (P1)

Value added: lets operators detect failures and prove who changed what.

- [x] Emit structured logs to stdout for central log collection.
- [x] Add request IDs and propagate them to API responses and Superset calls.
- [x] Propagate request/correlation IDs into provisioning jobs.
- [~] Add metrics for API latency, errors, provisioning duration, lifecycle state counts, tenant count, and Superset health.
- [~] Add traces for control-plane to Superset calls.
- [~] Add alerting for failed provisioning, unhealthy instances, repeated auth failures, and secret access anomalies.
- [x] Make audit events append-only from the application perspective.
- [x] Include actor, tenant, target, correlation ID, source IP, and user agent in audit events.
- [ ] Add retention policy for operational logs and audit events.
- [ ] Export metrics through a supported multi-process collector and verify scrape behavior after restarts.
- [ ] Export real OpenTelemetry spans to a configured collector with sampling and redaction policy.
- [ ] Configure alert rules, routing, deduplication, notification delivery, and staging fire drills.
- [~] Commit business mutations and their audit/outbox records atomically; provisioning, user/tenant/instance registration, role assignment/deletion, tenant deletion, health-gated activation, admin-secret creation, cancellation, and reconciliation now stage their audit insert in the same transaction, while external Superset/Docker mutations, compensation, and non-provisioning outbox events remain pending.
- [ ] Prevent audit update/delete with a restricted database role and export events to immutable storage.

Relevant current surfaces:

- `src/control_plane/app/core/logging.py`
- `src/control_plane/app/services/audit.py`

## 13. Add Backup, Restore, and Disaster Recovery (P1)

Value added: protects customer dashboards, credentials, and control-plane state.

- [ ] Back up the control-plane database.
- [ ] Back up every tenant Superset metadata database.
- [ ] Back up external secret references and key metadata.
- [~] Define RPO/RTO targets; the initial Docker proposal is RPO 1 hour and replacement-host RTO 4 hours, pending platform approval and a timed restore drill.
- [ ] Test restore into a separate environment.
- [ ] Add dashboard/dataset export strategy for tenant-level recovery.
- [ ] Add runbook for accidental tenant deletion.
- [ ] Add runbook for Superset `SECRET_KEY` loss or rotation.

## 14. Add Production Test Gates (P1)

Value added: prevents regressions as hardening changes land and blocks unsafe
images or Compose bundles from being promoted.

- [ ] Keep existing unit tests, but add PostgreSQL-backed integration tests.
- [ ] Add real Superset smoke tests for login, CSRF, role sync, user sync, asset list, and dashboard access.
- [ ] Add provisioning tests with concurrent requests.
- [ ] Add security tests for auth bypass, cross-tenant reads, bad URLs, DNS rebinding, and secret leakage.
- [ ] Add migration tests from empty DB and from a seeded previous version.
- [ ] Add browser tests for the admin portal's authenticated flows.
- [ ] Add static analysis and dependency vulnerability checks in CI.
- [ ] Add performance tests for list endpoints and provisioning queue throughput.
- [ ] Launch the production Docker Compose bundle in CI or staging and exercise a full tenant lifecycle.
- [ ] Test backup restore, host rebuild, and secret/key recovery against the production Docker layout.
- [ ] Publish test evidence with the image digests and Compose version promoted to production.

Relevant current surfaces:

- `tests/control_plane/`
- `/home/desktop/superset/tests/`

## 15. Improve Admin Portal for Production Operators (P2)

Value added: makes operator workflows safer and less error-prone.

- [~] Remove editable API key and actor ID fields from the UI.
- [~] Add authenticated user profile and active role/scope display.
- [~] Hide actions the actor cannot perform.
- [~] Add confirmation flows for destructive lifecycle operations.
- [~] Add async provisioning progress/status panels instead of blocking request/response flows.
- [~] Add pagination, filtering, and tenant-scoped table views.
- [~] Conceal generated one-time passwords by default and reveal only on explicit operator action.
- [~] Add accessible error handling and request correlation IDs in UI errors.
- [ ] Replace local-storage development identity with the production login/session flow.
- [ ] Add session-expiry, reauthentication, logout, and permission-change handling.
- [ ] Verify authenticated workflows with browser tests and the production CSP/reverse proxy.

Relevant current surfaces:

- `src/control_plane/app/static/admin/`

## 16. Create Deployment and Operations Documentation (P2)

Value added: makes production support repeatable.

- [~] Document environment variables and mark secret vs non-secret values.
- [~] Document local-development and hardened production Docker Compose modes separately.
- [~] Document tenant provisioning, suspension, deprovisioning, and restore workflows.
- [~] Document Superset image build and version upgrade flow.
- [~] Document DB migration process and rollback policy.
- [~] Document incident response for secret leak, tenant data leak, failed provisioning, Docker host loss, and Superset outage.
- [~] Document SLOs, alerts, dashboards, and escalation paths.
- [x] Keep stale local MVP docs separate from production docs.
- [ ] Add named owners, prerequisites, executable commands, expected outputs, and rollback points to each production runbook.
- [ ] Exercise each P0/P1 runbook in staging and record the date and evidence.

## 17. Hardened Production Docker Compose Deployment (P1)

Value added: provides a practical controlled-production deployment without
requiring Kubernetes. This target is appropriate when capacity fits on one host,
planned maintenance is acceptable, and the documented host-loss RTO is acceptable.

- [x] Create a separate production Compose bundle; never promote the current development Compose files.
- [x] Require immutable, digest-pinned control-plane, proxy, and tenant Superset image references; image signing/scanning remains a separate pending supply-chain control.
- [ ] Remove source bind mounts, development flags, host-gateway shortcuts, and startup package installation.
- [x] Put TLS and hostname routing behind a hardened Caddy reverse proxy in the production bundle.
- [ ] Use stable tenant hostnames rather than generated host ports as external identity.
- [ ] Prefer managed PostgreSQL, Redis, and secret storage so Docker host loss does not destroy control-plane or tenant state.
- [ ] Use separate metadata database credentials and dedicated Redis/Celery routing per tenant.
- [ ] Deliver secrets as short-lived files or references; do not render them into Compose YAML or image layers.
- [x] Do not mount the raw Docker socket into the internet-facing control plane.
- [ ] Run a restricted provisioning agent or narrowly configured Docker socket proxy on an internal network.
- [ ] Create explicit control-plane, proxy, management, and tenant networks with default-deny host firewall rules.
- [~] Add per-service memory, PID, CPU, file-descriptor, and log-size limits in the control-plane and tenant Compose artifacts; host-density tuning and centralized log export remain pending.
- [~] Drop Linux capabilities, enable `no-new-privileges`, and use read-only filesystems in the control-plane and production tenant artifacts; generated tenant services now also enforce the non-root `superset` user, while built-image runtime verification remains pending.
- [~] Add health checks, dependency conditions, restart policies, and 30-second graceful shutdown periods to the control-plane and generated production tenant stacks; staging lifecycle validation and host-level orchestration remain pending.
- [x] Run control-plane migrations as an explicit one-shot job before application startup; tenant Superset initialization remains pending.
- [ ] Store persistent volumes outside the source tree on encrypted, monitored storage.
- [ ] Centralize logs, metrics, traces, and alerts outside the Docker host.
- [ ] Harden and patch the Linux host and Docker daemon; restrict SSH, firewall access, and administrator membership.
- [ ] Define maximum tenant density and stop placement before CPU, memory, disk, port, or Redis capacity is exhausted.
- [ ] Document maintenance-mode, image rollout, rollback, and per-tenant drain sequencing.
- [ ] Rebuild a replacement host and restore all services from backups in a timed staging drill.
- [ ] Run end-to-end smoke tests after every Compose, image, proxy, database, or Docker Engine upgrade.

Relevant current surfaces:

- `Dockerfile`
- `infra/docker/docker-compose.tenant.yml.j2`
- `src/control_plane/app/provisioning/docker_provisioner.py`
- `docs/PRODUCTION_OPERATIONS.md`

## 18. Optional Kubernetes/Helm Scale-Out (P3)

Value added: adds multi-host scheduling, automated rescheduling, rolling updates,
and stronger infrastructure policy when Docker host limits become unacceptable.

Do not begin this section until the application, security model, images, and
operational contracts pass the same production gates on Docker.

- [ ] Approve a migration trigger based on measured capacity, host-level availability, tenant count, or rollout requirements.
- [ ] Reuse the production control-plane and Superset images without Kubernetes-specific application behavior.
- [ ] Create a Helm chart or Kustomize manifests for the control plane.
- [ ] Use the official Superset Helm chart as the starting point for Superset runtime.
- [ ] Decide whether each tenant is a namespace, Helm release, deployment group, or operator-managed resource.
- [ ] Use managed PostgreSQL and Redis where possible.
- [ ] Add Ingress/TLS, external secrets, and NetworkPolicies.
- [ ] Add CPU/memory requests, limits, autoscaling policies, and pod disruption budgets.
- [ ] Add migration sequencing, rolling updates, backup/restore jobs, and per-environment values.
- [ ] Add cluster smoke tests for provisioning, access, isolation, rescheduling, and restore.

## Suggested Execution Order

- [ ] Phase 0: Item 0. Approve trust boundaries, isolation, and the Docker production architecture.
- [ ] Phase 1: Items 1-6 and 11. Close identity, secret, database, API, isolation, and outbound-access blockers.
- [ ] Phase 2: Items 7-10 and 17. Build durable provisioning, production images, and the hardened Docker deployment.
- [ ] Phase 3: Items 12-16. Prove observability, recovery, test gates, operator workflows, and runbooks.
- [ ] Phase 4: Item 18 only when documented scale or availability triggers justify Kubernetes.
