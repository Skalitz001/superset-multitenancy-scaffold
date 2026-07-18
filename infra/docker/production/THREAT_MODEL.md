# Production Threat Model and Architecture Decisions

This record defines the initial production boundary for the hardened Docker
deployment. It is a decision aid and acceptance contract, not evidence that a
control has been exercised in staging. The platform owner must approve the
open items before external production exposure.

## Scope and Assumptions

- The initial target is one hardened Docker host running the control-plane
  image and a TLS reverse proxy. PostgreSQL, Redis, Vault, telemetry, and
  backups are managed or separately hardened services.
- Tenant Superset instances share the Docker host, but each tenant receives a
  dedicated Superset metadata database and database credential. Generated configs
  now use tenant-specific Celery queues and broker/result Redis key prefixes; the
  Redis DB index is still a placement hint, not a security boundary, so dedicated
  Redis ACLs, network policy, or clusters remain required for higher-risk tenants.
- The internet-facing control plane must never receive the raw Docker socket.
  The repository now provides a restricted Unix-socket agent with a narrow
  operation allowlist and bearer-token authentication; production deployment
  still requires a dedicated non-root service account and host-level review.
- The browser admin portal uses OIDC authorization code with PKCE and a
  revocable control-plane session. API-key and actor headers remain local-only;
  the external provider integration still requires staging acceptance evidence.

## Trust Boundaries

| Boundary | Assets crossing it | Required control |
| --- | --- | --- |
| Public client to Caddy | HTTP requests, credentials, cookies | TLS, hostname routing, request limits, security headers, authenticated session before production exposure |
| Caddy to control plane | Authenticated API traffic and request metadata | Private network, health-gated routing, trusted proxy CIDRs, forwarded-header policy |
| Host interface to tenant Superset ports | Tenant web traffic | Production tenant Compose binds ports to loopback only; expose tenants through the TLS reverse proxy and host firewall policy |
| Control plane to PostgreSQL | Users, tenant membership, lifecycle state, audit records, idempotency records | Managed PostgreSQL, least-privilege role, migrations, encrypted transport, backups |
| Control plane to Vault | Secret references and secret values at use time | Short-lived identity, least-privilege Vault policy, access audit, no values in logs or generated Compose files |
| Superset service to control plane | Tenant security context and service calls | Audience-bound signed service bearer token with tenant and instance claims; reject legacy shared API keys in production |
| Tenant runtime to metadata/Redis/data sources | Tenant data and job traffic | Per-instance private Docker network, per-instance metadata URI credentials validated against the registered database, tenant-specific Celery queues and Redis key prefixes, explicit network/egress policy, tenant allowlists, no metadata-service access |
| Provisioning agent to Docker | Instance lifecycle commands and generated runtime files | Internal-only agent, allowlisted operations/resources, scoped credential, audit trail, no public socket |
| Docker host to operators | Images, volumes, secrets, logs, backups | Hardened host, restricted SSH/Docker administration, encrypted storage, centralized audit and recovery |

## Authority and Data Ownership

- The control-plane PostgreSQL database is authoritative for users, tenant
  membership, platform roles, instance lifecycle, service credentials, and
  access revocation.
- Superset roles and users are a tenant-local projection. Synchronization must
  be retryable and must remove access when the control-plane assignment is
  revoked; final-role removal now creates a durable worker event that disables
  the external user, while direct FAB-table writes remain a migration risk until
  replaced.
- Superset metadata databases are authoritative for tenant-local dashboards,
  datasets, charts, and Superset configuration state. The control plane stores
  references and policy metadata, not tenant metadata contents.
- Vault is authoritative for production secret material. The control plane may
  retain only versioned references and audit metadata.

## Operation Classes

| Class | Examples | Required identity |
| --- | --- | --- |
| Platform-only | Create root tenants, assign platform roles, rotate keys, deprovision hosts | Authenticated platform operator with explicit policy |
| Tenant-admin | Manage users and instances within an allowed tenant scope | Authenticated tenant administrator with tenant claim and scope check |
| Service-only | Read tenant security context, report health, exchange service credentials | Audience-bound service identity with tenant and instance claims; no browser actor headers |
| Local-development-only | Render local files, inspect containers, run dry runs, use host-gateway shortcuts | Development environment guard; unavailable in production |

## Threats, Controls, and Residual Risk

| Threat | Current control/evidence | Residual action |
| --- | --- | --- |
| Browser impersonates an actor by changing a header | Production ignores actor headers and requires a signed session created from a verified OIDC code flow; the external subject must map to an active user | Exercise the real provider, session rollover, inactive-user rejection, and logout revocation in staging |
| Cross-site browser submits a state-changing control-plane request | Secure HttpOnly SameSite session cookies, same-origin Origin/Referer enforcement, and a matching CSRF header/cookie on unsafe browser writes | Complete browser acceptance tests through the production reverse proxy, including Host preservation |
| Forwarded headers bypass or collapse rate-limit source buckets | Rate limits trust X-Forwarded-For only from configured proxy CIDRs and walk the chain right-to-left; untrusted peers are keyed directly | Keep shared edge/Redis enforcement and verify proxy CIDRs in staging after ingress changes |
| Service token is replayed by another tenant instance | Security context requires a registered JTI, matching tenant and instance claims, active tenant/instance state, and unexpired non-revoked credentials | Deliver the issued token through the managed tenant secret path, update the adjacent Superset consumer, and complete staging rotation/revocation drills |
| Control-plane access removal leaves an external Superset account active | Final-role deletion and user/tenant suspension or disablement queue password-free per-instance revoke events; the worker rechecks active user, active tenant, and role state before external calls | Add staging failure/retry drills and verify runtime stop/egress behavior for suspended tenants |
| Tenant reads another tenant's metadata or secrets | Tenant-scoped queries, dedicated production env files, per-tenant private Docker networks, tenant-specific Celery/Redis namespaces, secret deletion tests | Add concurrent cross-tenant integration tests and enforce host-level egress/default-deny policy |
| Internet request reaches Docker daemon | Production bundle has no Docker socket; the control-plane receives only a read-only agent socket, and the agent validates bearer tokens, operation names, slugs, ports, and Redis DB bounds | Run the agent under a dedicated non-root account, verify Docker permissions and host firewall policy, and complete staging lifecycle drills |
| SSRF reaches control-plane or cloud metadata services | Host allowlists, private/link-local/metadata rejection, DNS resolution checks | Enforce matching host/network egress policy on the Docker host |
| Retry creates duplicate tenant instances | Actor-scoped idempotency records with payload fingerprints, a unique database constraint, and PostgreSQL transaction-scoped allocator locking | Move work to a durable queue and add explicit resource reservation records for non-PostgreSQL or externally managed resources |
| Secret appears in generated files or logs | Production external env files, redaction, private file permissions, audit payload filtering | Add runtime leak scanning and rotate credentials after incident drills |
| Host loss destroys service state | Managed-state target and Caddy volume requirements documented | Execute backup/restore and timed host-rebuild drills |
| Backup artifact is incomplete or exposes database credentials | Repository backup utility uses PGSERVICE without passwords in argv, private artifact permissions, pg_restore TOC verification, checksums, and partial-artifact cleanup | Schedule the utility, verify remote retention, and execute isolated restore drills |
| Compromised tenant container attacks neighbors | Read-only rootfs, tmpfs, dropped capabilities, no-new-privileges, validated per-container CPU/memory/PID quotas, one private Docker network per instance, and only the reverse proxy dynamically attached | Verify non-root Superset images, add storage quotas, and enforce default-deny host/egress policy |
| Production tenant starts without control-plane authorization enforcement | Production tenant config requires the security-manager module and fails closed if it is missing or disabled | Package the maintained module in the immutable image and run real Superset smoke tests |
| Tenant Superset continues using stale authorization after control-plane revocation | The packaged bridge refreshes a tenant/instance-bound service context and fails closed on production refresh errors | Exercise token revocation, context outage, and image smoke tests in staging |

## Initial Docker Capacity and Recovery Envelope

These are proposed gates for the first staging exercise, not claims about
current capacity:

- One host, one control-plane replica, and at most 10 active tenant web/worker
  service groups until measured load tests establish a higher density.
- The control plane enforces MAX_TENANT_INSTANCES and fails closed when Redis
  namespace allocation is exhausted; these are placement guards, not proof that
  the host is safe beyond measured CPU, memory, disk, and network envelopes.
- Reserve 30 percent of host CPU, memory, and disk for Docker, PostgreSQL/Redis
  client burst, migrations, and incident response. Stop placement before that
  reserve is consumed.
- Target RPO of 1 hour for managed databases and target RTO of 4 hours for a
  replacement-host restore. Record measured values after the first drill.
- Planned maintenance uses a 30-minute operator window with proxy drain,
  migration/readiness verification, and rollback to the prior immutable image
  digests.

## Kubernetes or Scheduler Migration Triggers

Re-evaluate the single-host target when any one of these is true:

- A required availability target cannot be met without host-level failover.
- Measured tenant density exceeds the reserved host capacity or requires
  multi-host placement.
- Maintenance requires zero-downtime rolling updates or automated rescheduling.
- Recovery testing cannot meet the approved RTO on a replacement host.
- Provisioning, network policy, or tenant placement requires cluster-level
  isolation that the restricted Docker agent cannot provide.

## Version Compatibility Contract

Every promoted release records the control-plane image digest, Compose model,
Alembic migration head, tenant Superset image digest, and
`TENANT_SUPERSET_VERSION`. A tenant image is supported only when its config,
security bridge, metadata migrations, and control-plane integration tests pass
against the declared version. A version change requires a staging upgrade and
rollback decision before promotion.

## Approval Record

The platform owner must approve the isolation model, capacity envelope, RPO/RTO,
and scheduler triggers. The security owner must approve the identity boundary,
provisioning-agent design, and residual shared-host risk. Until those approvals
and staging evidence exist, the controls in this record remain pending approval.
