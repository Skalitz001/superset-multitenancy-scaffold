# Environment Reference

This file separates production-sensitive configuration from local development
defaults. Values marked secret must come from a managed secret backend and be
delivered as short-lived files or references. Docker Compose YAML, environment
variables, image layers, and generated tenant directories are not secret stores.

## Control Plane

| Variable | Secret | Purpose | Production requirement |
| --- | --- | --- | --- |
| `APP_ENV` | No | Runtime mode. | Use `production` or `prod` for production. |
| `MAX_REQUEST_BODY_BYTES` | No | Maximum declared or streamed HTTP request body size. | Defaults to `1048576` (1 MiB); set the reverse proxy to the same or a lower limit. |
| `RATE_LIMIT_WINDOW_SECONDS` | No | Fixed window used by production process-local rate limits; source buckets use the direct peer unless a trusted proxy supplies a client chain. | Defaults to `60`; keep aligned with the external proxy policy. |
| `RATE_LIMIT_AUTH_REQUESTS` | No | Authentication/probe requests allowed per source per window. | Defaults to `20`; apply a stricter shared edge limit for internet-facing traffic. |
| `RATE_LIMIT_CREDENTIALS_REQUESTS` | No | Credential issue/launch requests allowed per source per window. | Defaults to `10`; tune from measured operator workflows. |
| `RATE_LIMIT_PROVISIONING_REQUESTS` | No | Provisioning requests allowed per source per window. | Defaults to `5`; keep low because provisioning is resource-intensive. |
| `DATABASE_URL` | Yes | SQLAlchemy URL for the control-plane database. | Use `postgresql+psycopg` with managed or hardened PostgreSQL. Do not use local peer auth or default credentials. |
| `DATABASE_POOL_SIZE` | No | Persistent control-plane database connections per process. | Size against the database connection budget; defaults to `10`. |
| `DATABASE_MAX_OVERFLOW` | No | Temporary connections above the persistent pool per process. | Keep bounded; defaults to `10`. |
| `DATABASE_POOL_TIMEOUT_SECONDS` | No | Maximum wait for a pooled connection. | Defaults to `30`; requests fail instead of waiting indefinitely. |
| `DATABASE_POOL_RECYCLE_SECONDS` | No | Maximum pooled connection age before replacement. | Defaults to `1800`; set below infrastructure idle-connection limits. |
| `DATABASE_CONNECT_TIMEOUT_SECONDS` | No | PostgreSQL connection establishment timeout. | Defaults to `10`. |
| `DATABASE_STATEMENT_TIMEOUT_MS` | No | PostgreSQL server-side timeout applied to each connection. | Defaults to `30000`; tune from measured production queries. |
| `CONTROL_PLANE_API_KEY` | Yes | Legacy local API-key shim. | Development only; production browser requests require an OIDC-backed session. Never use `dev-control-plane-key` outside local development. |
| `CONTROL_PLANE_JWT_KEYS` | Yes | Comma-separated `key-id:secret` HS256 key ring for control-plane browser sessions and accepted human bearer tokens. The first entry signs new sessions; retain prior keys during rollover. | Required in production; each secret must be at least 32 bytes and must be delivered as a secret. |
| `CONTROL_PLANE_JWT_ISSUER` | No | Required `iss` claim for control-plane-issued sessions and accepted human bearer tokens. | Required in production; use the stable control-plane identity namespace. |
| `CONTROL_PLANE_JWT_AUDIENCE` | No | Required `aud` value for control-plane access. | Required in production; reject tokens minted for another service. |
| `OIDC_ENABLED` | No | Enables browser authorization-code login. | Must be `true` in production. |
| `OIDC_ISSUER_URL` | No | Exact OIDC issuer used for discovery and ID-token verification. | Required non-local HTTPS URL. Discovery authorization, token, and JWKS endpoints must remain on this origin. |
| `OIDC_CLIENT_ID` | No | Confidential OIDC client identifier. | Required in production and registered for the exact callback URL. |
| `OIDC_CLIENT_SECRET` | Yes | Confidential OIDC client secret. | Required in production, at least 16 characters, and delivered from the managed secret backend. |
| `OIDC_REDIRECT_URI` | No | Browser callback registered at the identity provider. | Required HTTPS URL with path `/api/v1/auth/oidc/callback`; query strings and fragments are rejected. |
| `OIDC_SCOPES` | No | Space-separated authorization scopes. | Must include `openid`; defaults to `openid profile email`. |
| `OIDC_HTTP_TIMEOUT_SECONDS` | No | Timeout for discovery, token, and JWKS requests. | Defaults to `5` and is bounded to 1–30 seconds. |
| `OIDC_SESSION_TTL_SECONDS` | No | Maximum lifetime of a control-plane browser session. | Defaults to `3600`; the issued session never outlives the verified ID token. |
| `CONTROL_PLANE_SERVICE_JWT_KEYS` | Yes | Separate comma-separated `key-id:secret` HS256 key ring for service-only bearer tokens. | Required in production; never reuse the human JWT key ring. |
| `CONTROL_PLANE_SERVICE_API_KEY` | Yes | Legacy service API-key compatibility shim. | Leave unset in production; service routes require a registered, signed service bearer token instead. |
| `CONTROL_PLANE_SERVICE_JWT_ISSUER` | No | Required service-token `iss` claim. | Required in production and must match the service identity issuer. |
| `CONTROL_PLANE_SERVICE_JWT_AUDIENCE` | No | Required service-token `aud` value. | Defaults to `control-plane-service`; service callers must also send `tenant_slug` and positive integer `instance_id` claims. |
| `CONTROL_PLANE_SERVICE_TOKEN_TTL_SECONDS` | No | Lifetime of newly issued per-instance service bearer tokens. | Defaults to `900`; production rejects values over one hour. Keep the first `CONTROL_PLANE_SERVICE_JWT_KEYS` entry as the active signing key and retain prior entries during rollover. |
| `SECRET_BACKEND` | No | Secret storage provider. | Must be `vault` in production; `local` is development/legacy-only. |
| `SECRET_ENCRYPTION_KEY` | Yes | Development-only legacy encryption input. | Never use as the production secret store; migrate legacy rows before enabling Vault-only production. |
| `VAULT_ADDR` | No | HTTPS address of the Vault server. | Required in production; query strings and fragments are rejected. |
| `VAULT_TOKEN` | Yes | Short-lived Vault authentication token delivered to the process. | Required in production; use a narrowly scoped policy and do not place it in Compose YAML or command arguments. |
| `VAULT_MOUNT` | No | Vault KV v2 mount name. | Defaults to `secret`; use only the approved mount. |
| `VAULT_NAMESPACE` | No | Optional Vault Enterprise namespace. | Set only when the deployment uses Vault namespaces. |
| `VAULT_TIMEOUT_SECONDS` | No | Vault client request timeout. | Defaults to `5`; keep bounded. |
| `LOG_LEVEL` | No | Application log level. | Prefer `INFO`; use structured stdout collection. |
| `LOG_DIR` | No | Local file log directory. | Prefer stdout in containers; file logs are local-dev only. |
| `TRUSTED_PROXY_CIDRS` | No | CIDR networks whose direct peers may supply forwarded client addresses for request identity and rate-limit buckets. | Required in production; list only the reverse-proxy networks and verify the list whenever ingress topology changes. |
| `ALLOWED_DATA_SOURCE_HOSTS` | No | Comma-separated host allowlist for Superset data-source creation. | Set explicitly for production data-source egress policy; startup rejects missing values and DNS resolution fails closed before Superset receives the URI. |
| `ALLOWED_SUPERSET_HOSTS` | No | Exact hosts or leading-wildcard suffixes allowed for outbound Superset calls. | Required in production, for example `*.superset.example.com`. |
| `ALLOWED_PRIVATE_SUPERSET_HOSTS` | No | Allowed-host patterns that may resolve to private or loopback addresses. | Keep empty unless private internal Superset routing is intentional and protected by egress policy. |
| `ALLOWED_SUPERSET_PORTS` | No | Comma-separated destination ports for Superset calls. | Defaults to `443`; list every intentionally exposed production port. |
| `BLOCKED_DATA_SOURCE_HOSTS` | No | Extra comma-separated data-source hosts to block. | Include internal control-plane/service hosts not derived from `DATABASE_URL`. |

## Tenant Superset Runtime

| Variable | Secret | Purpose | Production requirement |
| --- | --- | --- | --- |
| `TENANT_SUPERSET_IMAGE` | No | Image used for tenant Superset containers. | In production, use a full `@sha256:<64-hex>` digest; tags and `latest` are rejected. |
| `TENANT_SUPERSET_VERSION` | No | Superset application version recorded on provisioned instances. | Required in production and must match the built image release evidence. |
| `SUPERSET_APP_ENV` | No | Tenant Superset config mode. | Use `production` for production instances. |
| `SUPERSET_SECRET_KEY` | Yes | Superset metadata secret encryption/signing key. | Strong, per environment/tenant as appropriate, stored in secret backend. |
| `PREVIOUS_SECRET_KEY` | Yes | Prior Superset key during rotation. | Required during `superset re-encrypt-secrets` rotation. |
| `GUEST_TOKEN_JWT_SECRET` | Yes | Guest token signing secret if guest embedding is enabled. | Strong secret from secret backend, or unset if feature disabled. |
| `CONTROL_PLANE_URL` | No | Control-plane base URL used by the Superset integration. | Use the private service URL in production. |
| `CONTROL_PLANE_TENANT_SLUG` | No | Tenant slug requested by the Superset integration. | Must match the registered tenant. |
| `CONTROL_PLANE_INSTANCE_ID` | No | Registered Superset instance identifier bound into the service token. | Required with `CONTROL_PLANE_SERVICE_TOKEN` in production. |
| `CONTROL_PLANE_SERVICE_TOKEN` | Yes | Short-lived per-instance Bearer credential issued by the control plane. | Deliver through the managed secret path; never put it in Compose YAML, source control, or command-line arguments. |
| `CONTROL_PLANE_CONTEXT_CACHE_SECONDS` | No | Maximum age of the Superset bridge security context before refresh. | Defaults to `30`; production bounds it to 1–300 seconds and fails closed if refresh fails. |
| `SUPERSET_METADATA_DATABASE_URI` | Yes | Per-instance PostgreSQL URI consumed by the Superset app and worker. | Must name the registered metadata database and use a non-default per-instance username/password; never reuse the provisioning account. |
| `TENANT_DATABASE_HOST` | No | Metadata DB host for tenant Superset. | Use production PostgreSQL endpoint. |
| `TENANT_DATABASE_PORT` | No | Metadata DB port. | Usually `5432`. |
| `TENANT_DATABASE_USER` | Yes | Least-privilege provisioning account used to create tenant metadata databases. | Required in production and must not be `superset` or `postgres`; it is not the runtime tenant user. |
| `TENANT_DATABASE_PASSWORD` | Yes | Password for the metadata-database provisioning account. | Secret-manager value; never `superset` or `postgres`, and never reuse it in a tenant runtime URI. |
| `TENANT_SECRET_ENV_DIR` | No | Absolute host directory containing per-tenant runtime env files delivered by the secret system. | Required for production Docker provisioning; keep outside the source checkout and do not generate it from the control plane. |
| `TENANT_REDIS_HOST` | No | Redis/cache host. | Use production Redis or managed equivalent. |
| `TENANT_REDIS_PORT` | No | Redis/cache port. | Usually `6379`. |
| `BASE_SUPERSET_AUTO_START` | No | Local helper for starting shared Superset services. | Must be disabled in production. |

## Local-Only Variables

`TENANT_SUPERSET_DEV_ROOT`, `BASE_SUPERSET_COMPOSE_DIR`, `BASE_SUPERSET_COMPOSE_FILE`, and `BASE_SUPERSET_SERVICES` are for local Docker Compose workflows. They should not be required by production deployment manifests.

Production mode returns `404` for local preparation, direct local permission sync,
arbitrary Superset probes, provisioning dry runs, and raw container inspection.
It also disables recovery of admin passwords from rendered Compose files.

## Production Docker Configuration Contract

The hardened Docker deployment requires the following settings or equivalent
structured configuration. Agent socket and token settings are startup-validated
in production and consumed by the production Compose mount and worker path.

| Setting | Secret | Purpose |
| --- | --- | --- |
| `CONTROL_PLANE_EXTERNAL_URL` | No | Canonical TLS URL used by operators and generated links. |
| `TENANT_BASE_DOMAIN` | No | Public DNS suffix for stable tenant hostnames; configure wildcard DNS to the TLS proxy. |
| `TENANT_PROXY_CONTAINER` | No | Stable Docker container name of the TLS proxy; production provisioning attaches only this proxy to each tenant-private network. |
| `CONTROL_PLANE_INTERNAL_URL` | No | Internal service URL reachable only from approved management networks. |
| `TRUSTED_PROXY_CIDRS` | No | Networks allowed to supply forwarded client and scheme headers, including rate-limit source identity. |
| `PROVISIONING_AGENT_SOCKET` | No | Absolute Unix-socket path shared read-only with the control-plane process. Required in production; the parent directory must be private and the socket must be owned by the restricted agent service. |
| `PROVISIONING_AGENT_TOKEN` | Yes | Bearer token accepted only by the restricted provisioning agent. Required in production; at least 32 characters, delivered outside the repository, and rotated with the agent deployment. |
| `PROVISIONING_AGENT_TIMEOUT_SECONDS` | No | Bounded control-plane wait for an agent operation. Defaults to 20 seconds; keep it within the validated 1–120 second range. |
| `TENANT_RUNTIME_ROOT` | No | Dedicated host path for generated non-secret runtime state, outside the source checkout. |
| `TENANT_SUPERSET_IMAGE_DIGEST` | No | Immutable production Superset image digest. |
| `TENANT_METADATA_CREDENTIAL_REF` | Yes | Per-tenant metadata database credential reference. |
| `MAX_TENANT_INSTANCES` | No | Hard cap on non-deleted tenant Superset instances placed on this host; defaults to 10. |
| `TENANT_MEMORY_LIMIT` | No | Per-container production memory quota for each tenant init, web, and worker service; bounded to 128m–64g and defaults to 2g. |
| `TENANT_INIT_CPU_LIMIT` | No | CPU quota for the one-shot tenant init service; bounded to 0.1–8.0 CPUs and defaults to 1.0. |
| `TENANT_CPU_LIMIT` | No | CPU quota for each tenant web and worker service; bounded to 0.1–8.0 CPUs and defaults to 2.0. |
| `TENANT_PIDS_LIMIT` | No | Maximum process count for each production tenant service; bounded to 64–4096 and defaults to 512. |
| `TENANT_REDIS_CREDENTIAL_REF` | Yes | Per-tenant Redis and Celery credential/routing reference. |
| `SUPERSET_FRAME_ANCESTORS` | No | Explicit production embedding origins used by CSP. |

Docker secret files may be used as a delivery mechanism, but the source of truth
must remain a managed backend with rotation, access audit, and recovery controls.

Before deploying the production Compose bundle, run
`scripts/validate_production_images.py` with `CONTROL_PLANE_IMAGE`, `PROXY_IMAGE`,
and `TENANT_SUPERSET_IMAGE` set to full digest references. This preflight is
deliberately separate from secret delivery so image validation never requires
loading the protected environment file into a shell.
