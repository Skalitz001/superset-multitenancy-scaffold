# Production Readiness Checklist

This checklist is ordered by value added and priority. The goal is to make the
current development-proven control plane and Superset bridge safe to operate
before changing the runtime platform. Kubernetes/Helm migration is intentionally
kept last.

Priority key:

- P0: Security or data-loss blocker. Do before any external production exposure.
- P1: Required for a reliable private beta or controlled production rollout.
- P2: Required for scale, maintainability, and repeatable operations.
- P3: Platform migration and long-term operational maturity.

## 1. Replace Development Authentication and Authorization (P0)

Value added: prevents trivial impersonation and makes every later admin workflow
safe enough to expose beyond a local machine.

- [ ] Replace `X-Control-Plane-API-Key` plus `X-Actor-User-Id` trust with real user authentication.
- [ ] Add OIDC/SAML login for the admin portal.
- [ ] Add signed server-side sessions or JWT validation with issuer, audience, expiry, and key rotation.
- [ ] Add CSRF protection for browser-based write operations.
- [ ] Separate human admin auth from service-to-service auth.
- [ ] Use OAuth client credentials, mTLS, or signed service tokens for Superset-to-control-plane calls.
- [ ] Remove default `dev-control-plane-key` behavior from production config.
- [ ] Add explicit role-policy checks for each route, not only broad tenant-manage checks.
- [ ] Add authorization tests for super admin, tenant admin, manager, user, and unauthorized actors.

Relevant current surfaces:

- `src/control_plane/app/security/auth.py`
- `src/control_plane/app/static/admin/app.js`
- `src/control_plane/app/api/routes.py`

## 2. Move Secrets to Managed Secret Storage (P0)

Value added: removes credential disclosure risk and enables key rotation.

- [ ] Replace local HMAC/XOR-style secret storage with KMS, Vault, AWS Secrets Manager, GCP Secret Manager, or equivalent.
- [ ] Store only secret references in the control-plane database.
- [ ] Add encryption-key versioning and rotation.
- [ ] Add Superset `SECRET_KEY` rotation runbook using `PREVIOUS_SECRET_KEY` and `superset re-encrypt-secrets`.
- [ ] Stop rendering long-lived secrets into generated compose/config files.
- [ ] Stop saving generated admin/user passwords unless there is a defined credential retrieval and expiration policy.
- [ ] Add secret access audit events with actor, tenant, target, and purpose.
- [ ] Redact credentials from API errors, logs, generated files, and audit payloads.
- [x] Add tests proving secret values are never returned by list/read endpoints.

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
- [x] Enable secure cookies: `SESSION_COOKIE_SECURE=True`, `SESSION_COOKIE_HTTPONLY=True`, and a deliberate `SESSION_COOKIE_SAMESITE` setting.
- [x] Re-enable Talisman or replace it with equivalent strict security headers.
- [x] Define explicit CSP, including strict `frame-ancestors` for embedded dashboards.
- [ ] Disable development flags: `DEV_MODE`, `FLASK_DEBUG`, reload, debugger, and webpack dev server assumptions.
- [x] Disable example data loading in production.
- [ ] Replace local URLs such as `localhost` and `host.docker.internal` with configured external/internal service URLs.
- [x] Configure `ENABLE_PROXY_FIX` only behind trusted reverse proxies/load balancers.
- [ ] Configure production metadata DB, Redis, Celery, worker, and beat settings.
- [ ] Decide which feature flags are allowed in production and document why.
- [x] Add a config smoke test that starts Superset with production settings and fails on dev defaults.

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
- [ ] Add foreign-key delete behavior deliberately: restrict, cascade, or soft-delete.
- [x] Add `updated_at` where lifecycle state can change.
- [ ] Add optimistic locking or state-transition guards for provisioning/lifecycle rows.
- [ ] Add migration upgrade/downgrade tests against PostgreSQL, not only SQLite.
- [ ] Add backup and restore runbook for the control-plane database.

Relevant current surfaces:

- `scripts/init_db.py`
- `migrations/versions/20260616_0001_baseline_control_plane.py`
- `src/control_plane/app/models/entities.py`

## 5. Scope API Reads and Split Operator APIs (P0)

Value added: prevents cross-tenant data exposure and limits blast radius.

- [x] Filter `/users`, `/tenants`, `/instances`, `/role-assignments`, `/secrets`, health, and asset reads by actor scope.
- [ ] Split platform-operator APIs from tenant-admin APIs.
- [x] Restrict Superset probe endpoints to operator users or remove them from production.
- [x] Validate that requested users, tenants, roles, and instances belong to the same allowed scope.
- [x] Add pagination and search filters to list endpoints.
- [ ] Add consistent error semantics that do not leak resource existence across tenant boundaries.
- [x] Add route-level tests for cross-tenant read and write denial.
- [x] Add OpenAPI tags/metadata marking public, tenant-admin, platform-admin, and service-only routes.

Relevant current surfaces:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/security/hierarchy.py`
- `src/control_plane/app/schemas/entities.py`

## 6. Define Strong Tenant Isolation Before Scaling (P1)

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

Relevant current surfaces:

- `infra/docker/tenant_superset_config.py.j2`
- `src/control_plane/app/provisioning/docker_provisioner.py`
- `src/control_plane/app/services/superset_sync.py`

## 7. Make Provisioning Durable and Idempotent (P1)

Value added: removes common production failure modes: duplicate resources,
half-created tenants, and invisible background failures.

- [ ] Move long-running provisioning out of FastAPI request/background tasks.
- [ ] Use a durable job queue such as Celery, RQ, Dramatiq, or an external workflow engine.
- [ ] Add idempotency keys for tenant/instance provisioning requests.
- [ ] Add distributed locks around port/resource allocation and instance creation.
- [ ] Persist provisioning steps and step-level errors.
- [ ] Add retry policies with backoff and terminal failure states.
- [ ] Add compensating cleanup for failed DB creation, config rendering, Superset init, and user sync.
- [ ] Stop using generated host ports as production routing identity.
- [ ] Record the actual Superset image/app version instead of hardcoded `3.1.0`.
- [ ] Add admin-secret bootstrap through a service account or one-time setup job, not a reusable admin password.
- [ ] Add integration tests for duplicate requests, failure during each step, retry, and deprovision.

Relevant current surfaces:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/provisioning/docker_provisioner.py`

## 8. Package the Control Plane for Production (P1)

Value added: creates a deployable artifact instead of a local Python process.

- [x] Add a control-plane Dockerfile.
- [x] Run as a non-root user.
- [x] Use a non-reload ASGI server command, for example `uvicorn` workers behind a process manager or `gunicorn` with Uvicorn workers.
- [x] Add `/healthz` and `/readyz` endpoints with database and dependency checks.
- [x] Add environment-specific config validation that fails startup on dev defaults.
- [ ] Add dependency lock generation and vulnerability scanning.
- [x] Split runtime dependencies from test/dev dependencies.
- [ ] Add CI build, lint, type check, unit tests, and integration tests.
- [ ] Add SBOM generation and image signing if required by the deployment environment.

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
- [ ] Avoid root containers in production.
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
- [ ] Add tests against the actual Superset version in use.
- [ ] Document the supported Superset versions for the bridge.

Relevant current surfaces:

- `src/control_plane/app/services/superset_sync.py`
- `src/control_plane/app/services/superset_permission_sync.py`

## 11. Secure Data-Source and Asset Operations (P1)

Value added: prevents tenant admins from turning Superset into an SSRF or data
exfiltration path.

- [x] Validate database engines and optionally allowlist hosts for `sqlalchemy_uri`.
- [x] Reject localhost, link-local, and metadata service targets.
- [x] Reject internal control-plane targets unless explicitly allowed.
- [x] Store data-source credentials in Superset's encrypted metadata store and keep raw URIs out of control-plane audit payloads.
- [ ] Add managed secret-reference support for data-source credentials when a production secret backend and Superset resolver/plugin are selected.
- [x] Add policy checks for who can create databases, datasets, charts, and dashboards.
- [x] Add audit fields for created/updated Superset asset IDs.
- [x] Disable CTAS/CVAS/DML by default unless a tenant policy allows them.
- [x] Add tests for forbidden URI schemes and forbidden hosts.
- [x] Add tests for cross-tenant asset access.

Relevant current surfaces:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/integrations/superset_client.py`

## 12. Add Observability, Audit, and Alerting (P1)

Value added: lets operators detect failures and prove who changed what.

- [x] Emit structured logs to stdout for central log collection.
- [x] Add request IDs and propagate them to API responses and Superset calls.
- [x] Propagate request/correlation IDs into provisioning jobs.
- [x] Add metrics for API latency, errors, provisioning duration, lifecycle state counts, tenant count, and Superset health.
- [ ] Add traces for control-plane to Superset calls.
- [ ] Add alerting for failed provisioning, unhealthy instances, repeated auth failures, and secret access anomalies.
- [ ] Make audit events append-only from the application perspective.
- [x] Include actor, tenant, target, correlation ID, source IP, and user agent in audit events.
- [ ] Add retention policy for operational logs and audit events.

Relevant current surfaces:

- `src/control_plane/app/core/logging.py`
- `src/control_plane/app/services/audit.py`

## 13. Add Backup, Restore, and Disaster Recovery (P1)

Value added: protects customer dashboards, credentials, and control-plane state.

- [ ] Back up the control-plane database.
- [ ] Back up every tenant Superset metadata database.
- [ ] Back up external secret references and key metadata.
- [ ] Define RPO/RTO targets.
- [ ] Test restore into a separate environment.
- [ ] Add dashboard/dataset export strategy for tenant-level recovery.
- [ ] Add runbook for accidental tenant deletion.
- [ ] Add runbook for Superset `SECRET_KEY` loss or rotation.

## 14. Add Production Test Gates (P2)

Value added: prevents regressions as hardening changes land.

- [ ] Keep existing unit tests, but add PostgreSQL-backed integration tests.
- [ ] Add real Superset smoke tests for login, CSRF, role sync, user sync, asset list, and dashboard access.
- [ ] Add provisioning tests with concurrent requests.
- [ ] Add security tests for auth bypass, cross-tenant reads, bad URLs, and secret leakage.
- [ ] Add migration tests from empty DB and from a seeded previous version.
- [ ] Add browser tests for the admin portal's authenticated flows.
- [ ] Add static analysis and dependency vulnerability checks in CI.
- [ ] Add performance tests for list endpoints and provisioning queue throughput.

Relevant current surfaces:

- `tests/control_plane/`
- `/home/desktop/superset/tests/`

## 15. Improve Admin Portal for Production Operators (P2)

Value added: makes operator workflows safer and less error-prone.

- [x] Remove editable API key and actor ID fields from the UI.
- [x] Add authenticated user profile and active role/scope display.
- [x] Hide actions the actor cannot perform.
- [x] Add confirmation flows for destructive lifecycle operations.
- [x] Add async provisioning progress/status panels instead of blocking request/response flows.
- [x] Add pagination, filtering, and tenant-scoped table views.
- [x] Conceal generated one-time passwords by default and reveal only on explicit operator action.
- [x] Add accessible error handling and request correlation IDs in UI errors.

Relevant current surfaces:

- `src/control_plane/app/static/admin/`

## 16. Create Deployment and Operations Documentation (P2)

Value added: makes production support repeatable.

- [x] Document environment variables and mark secret vs non-secret values.
- [x] Document supported deployment modes and explicitly mark local Docker Compose as dev-only.
- [x] Document tenant provisioning, suspension, deprovisioning, and restore workflows.
- [x] Document Superset image build and version upgrade flow.
- [x] Document DB migration process and rollback policy.
- [x] Document incident response for secret leak, tenant data leak, failed provisioning, and Superset outage.
- [x] Document SLOs, alerts, dashboards, and escalation paths.
- [x] Keep stale local MVP docs separate from production docs.

## 17. Kubernetes/Helm Migration (P3, Last)

Value added: provides scalable and resilient runtime infrastructure after the
application, security model, and operational contracts are production-ready.

Do this last because Kubernetes will not solve weak auth, secret handling,
tenant isolation, incomplete migrations, or unsafe APIs. It will only make those
problems distributed.

- [ ] Build production control-plane image and Superset image first.
- [ ] Create Helm chart or Kustomize manifests for the control plane.
- [ ] Use the official Superset Helm chart as the starting point for Superset runtime.
- [ ] Decide whether each tenant is a Helm release, namespace, deployment group, or logical instance managed by an operator.
- [ ] Use managed PostgreSQL and Redis where possible, or production-grade in-cluster operators if required.
- [ ] Add Ingress/TLS routing for tenant hostnames or paths.
- [ ] Add Kubernetes Secrets or external-secrets integration.
- [ ] Add NetworkPolicies for control plane, Superset, Redis, metadata DB, and data-source egress.
- [ ] Add CPU/memory requests and limits for web, worker, beat, and init jobs.
- [ ] Add HPA/autoscaling only after baseline resource metrics exist.
- [ ] Add rolling update and migration sequencing.
- [ ] Add pod disruption budgets for critical services.
- [ ] Add backup jobs and restore jobs.
- [ ] Add per-environment values files for dev, staging, and production.
- [ ] Add cluster smoke tests to verify tenant provisioning and Superset access after deploy.

## Suggested Execution Order

- [ ] Phase 1: Items 1-5. Security and data correctness blockers.
- [ ] Phase 2: Items 6-11. Reliable tenant operation and production Superset behavior.
- [ ] Phase 3: Items 12-16. Observability, tests, operator experience, and runbooks.
- [ ] Phase 4: Item 17. Kubernetes/Helm migration after the system is already production-safe.
