Superset Multitenancy Scaffold - Initial Build Plan
===================================================

Context
-------
You already have a local Apache Superset development environment at:
  /home/desktop/superset

This project directory is intended to hold the surrounding multitenancy control-plane scaffold, documentation, configuration, automation scripts, and future services that integrate with Apache Superset core without immediately forking or heavily modifying Superset.

Project directory:
  /home/desktop/superset-multitenancy-scaffold

Goal
----
Build a multitenant platform around Apache Superset where hierarchical users can create lower-level users, assign roles/credentials, provision Superset instances/workspaces, and monitor resources below them.

Example hierarchy:
  Super Admin -> Admin -> Manager -> User

Each higher level can:
  - Create users at the next permitted level.
  - Assign allowed roles and permissions.
  - Provision or approve Superset workspaces/instances.
  - Monitor Superset instances owned by subordinate users/tenants.
  - View audit logs and resource usage for their subtree.

Each lower level can:
  - Log in with assigned credentials.
  - Access only their tenant/workspace/instance.
  - Create dashboards, charts, datasets, and database connections within allowed limits.

Recommended Architecture
------------------------
Use a separate multitenancy control plane in front of Superset instead of deeply modifying Superset at first.

High-level components:

1. Control Plane API
   - Owns tenant hierarchy, user hierarchy, provisioning workflow, audit logs, quotas, and instance metadata.
   - Can be built in FastAPI, Flask, Django, NestJS, or similar.
   - Integrates with Superset through Superset REST APIs, CLI commands, config files, and database migrations where needed.

2. Identity and Access Management
   - Prefer external IAM such as Keycloak, Authentik, Zitadel, or an enterprise SSO provider.
   - Use OIDC/SAML for login.
   - Map external groups/claims to platform roles and Superset roles.
   - Keep Superset as an application relying on central identity, not as the only user authority.

3. Tenant Provisioning Service
   Responsible for creating one of the following isolation models:

   Option A: Superset instance per tenant
   - Strong isolation.
   - Each tenant gets its own Superset app process/container and metadata database/schema.
   - Easier to reason about security.
   - Higher infrastructure cost.
   - Best for enterprise tenants or cases requiring strict isolation.

   Option B: Shared Superset instance with tenant-aware security
   - Lower cost.
   - Use Superset roles, Row Level Security, database/schema separation, and custom security manager logic.
   - Harder to guarantee isolation.
   - Best for small tenants and internal departmental use.

   Option C: Hybrid
   - Shared instance for small tenants.
   - Dedicated instance for large or sensitive tenants.
   - Recommended long-term target.

4. Instance Registry
   Store metadata for every tenant/workspace/instance:
   - tenant_id
   - parent_tenant_id
   - owner_user_id
   - superset_instance_url
   - deployment type: shared/dedicated
   - status: requested/provisioning/active/suspended/deleted
   - database/schema names
   - resource limits
   - created_by
   - created_at
   - updated_at

5. Monitoring and Audit Layer
   - Collect instance health, user activity, dashboard counts, database connections, errors, and resource usage.
   - Use Prometheus/Grafana/OpenTelemetry where possible.
   - Store business audit events in the control-plane PostgreSQL database.
   - Higher-level users see only audit and monitoring data for descendants.

6. Admin Portal UI
   - Separate UI for tenant management and provisioning.
   - May embed Superset dashboards or link to Superset instances.
   - Features: user creation, role assignment, instance creation, approval queue, status page, usage reports, audit log viewer.

Role Model
----------
Platform roles should be separate from Superset's internal roles.

Suggested platform roles:

1. Super Admin
   - Full access to all tenants and instances.
   - Can create Admins.
   - Can configure global plans, quotas, role templates, and infrastructure settings.

2. Admin
   - Owns a top-level organization/tenant group.
   - Can create Managers and Users under their organization.
   - Can create or approve Superset instances for their subtree.
   - Can monitor child instances.

3. Manager
   - Manages a department/team/subtenant.
   - Can create Users if allowed by policy.
   - Can request or manage assigned Superset workspace/instance.
   - Can view monitoring for users/instances under them.

4. User
   - Uses assigned Superset workspace/instance.
   - Creates dashboards/charts/datasets according to Superset permissions.
   - Cannot manage higher roles.

Useful platform permissions:
   - user:create
   - user:update
   - user:disable
   - role:assign
   - tenant:create
   - tenant:update
   - instance:request
   - instance:create
   - instance:suspend
   - instance:delete
   - instance:view_metrics
   - audit:view
   - quota:update

Superset Role Mapping
---------------------
Create Superset role templates per tenant/workspace.

Example Superset-side roles:
   - TenantGammaAdmin
   - TenantGammaManager
   - TenantGammaExplorer
   - TenantGammaViewer

Map platform roles to Superset permissions carefully:
   - Super Admin should not automatically become Superset Admin inside every tenant unless explicitly needed.
   - Tenant Admin may map to Superset Admin/Alpha for that tenant only.
   - Manager may map to Alpha or custom dataset/dashboard creator role.
   - User may map to Gamma or Viewer-like roles.

Important Superset security areas to study:
   - Flask AppBuilder security manager
   - Superset roles and permissions
   - Row Level Security filters
   - Database connection permissions
   - Dataset ownership
   - Dashboard/chart ownership
   - Embedded dashboard security, guest tokens, if embedding is needed

Isolation Strategy
------------------
Recommended initial implementation: dedicated Superset instance per tenant or per organization.

Reason:
   - Easier security boundary.
   - Easier monitoring and suspension.
   - Less risk of data leakage through misconfigured Superset permissions.
   - Works well with containers and reverse proxy routing.

Initial local dev routing example:
   - control.localhost -> Control Plane UI/API
   - tenant-a.localhost -> Superset instance for Tenant A
   - tenant-b.localhost -> Superset instance for Tenant B

Production routing example:
   - app.example.com -> Control Plane
   - tenant-a.superset.example.com -> Tenant A Superset
   - tenant-b.superset.example.com -> Tenant B Superset

Provisioning Flow
-----------------
1. Super Admin creates Admin.
2. Admin logs into Control Plane.
3. Admin creates Manager/User accounts.
4. Admin or Manager requests a Superset instance/workspace.
5. Control Plane validates quota and permissions.
6. Provisioner creates resources:
   - Superset container/deployment
   - Metadata database or schema
   - Secret key and config
   - Admin/bootstrap user mapping
   - Network route/subdomain
7. Provisioner initializes Superset:
   - superset db upgrade
   - superset fab create-admin, or API/SSO-based bootstrap
   - superset init
   - import default roles/assets if needed
8. Registry marks instance active.
9. User receives login URL.
10. Monitoring starts collecting health and usage.

Suggested Repository Structure
------------------------------
superset-multitenancy-scaffold/
  README.txt                         This initial plan
  docs/
    architecture.md                   Future detailed architecture
    security-model.md                 Future IAM/RBAC/RLS details
    provisioning.md                   Future instance provisioning guide
    api-spec.md                       Future control-plane API specification
  src/
    control-plane-api/                Future API service
    admin-portal/                     Future frontend
    provisioner/                      Future worker/service
  infra/
    docker-compose/                   Future local multi-instance compose files
    k8s/                              Future Kubernetes manifests or Helm chart
    terraform/                        Future infrastructure-as-code
  scripts/
    create-tenant.sh                  Future local tenant creation script
    bootstrap-superset-instance.sh    Future Superset bootstrap script
  config/
    superset/                         Future tenant config templates
    iam/                              Future Keycloak/Auth config
  tests/
    integration/                      Future integration tests

Initial Milestones
------------------
Milestone 1: Discovery and Superset integration spike
   - Review your local /home/desktop/superset setup.
   - Confirm how Superset is run locally: docker compose, direct Flask, or Kubernetes.
   - Test creating Superset users/roles through CLI and REST API.
   - Test creating a second local Superset instance with a separate metadata DB.

Milestone 2: Control-plane data model
   - Create tables for users, tenants, hierarchy, roles, permissions, instances, audit events, and quotas.
   - Implement hierarchy checks: a user can only manage descendants.
   - Implement role assignment constraints.

Milestone 3: Authentication
   - Add Keycloak/Auth provider locally.
   - Configure Control Plane login via OIDC.
   - Configure Superset login via the same provider.
   - Pass tenant and role claims to both systems.

Milestone 4: Provisioning automation
   - Build a script or worker that creates a tenant Superset instance.
   - Generate tenant-specific superset_config.py.
   - Create metadata database/schema.
   - Run Superset migrations and init commands.
   - Register URL and status.

Milestone 5: Admin portal
   - Build UI for creating users and tenants.
   - Add instance creation/request screen.
   - Add list of child instances and statuses.

Milestone 6: Monitoring and audit
   - Add health checks for each Superset instance.
   - Add audit logs for user creation, role assignment, instance lifecycle, login, suspension.
   - Add dashboards for Super Admin/Admin/Manager.

Milestone 7: Security hardening
   - Verify tenant isolation.
   - Add secrets management.
   - Add rate limits and quotas.
   - Add backup and restore process.
   - Add tests for privilege escalation and cross-tenant access.

Key Superset Extension Points
-----------------------------
Study these in the Apache Superset codebase and documentation:

1. superset_config.py
   - Main configuration extension point.
   - Used for auth, feature flags, database settings, custom security manager, cache, Celery, etc.

2. Custom Security Manager
   - Superset uses Flask AppBuilder security.
   - A custom security manager can map external roles, customize login behavior, and enforce additional logic.

3. Superset REST API
   - Can automate users, roles, dashboards, datasets, databases, charts, and imports/exports.

4. Superset CLI
   - Useful for bootstrapping new instances.
   - Commands like db upgrade, init, fab create-admin, import/export assets.

5. Row Level Security
   - Critical if using shared Superset instances.
   - Allows filtering data by user/role/tenant.

6. Embedded dashboards / guest tokens
   - Useful if the Control Plane portal embeds Superset dashboards instead of redirecting users.

Data Model Draft
----------------
Core tables for the control plane:

users
   id, email, display_name, status, external_identity_id, created_by, created_at

tenants
   id, name, slug, parent_tenant_id, owner_user_id, status, created_by, created_at

platform_roles
   id, name, description, level_rank

permissions
   id, code, description

role_permissions
   role_id, permission_id

user_tenant_roles
   user_id, tenant_id, role_id, assigned_by, created_at

superset_instances
   id, tenant_id, owner_user_id, deployment_type, url, metadata_db_ref, status, version, created_at

instance_events
   id, instance_id, event_type, actor_user_id, payload_json, created_at

audit_events
   id, tenant_id, actor_user_id, action, target_type, target_id, payload_json, created_at

quotas
   id, tenant_id, max_users, max_instances, max_dashboards, max_databases, max_storage_gb

Security Rules
--------------
Minimum rules to enforce:
   - A user can only manage users in descendant tenants.
   - A user cannot assign a role equal to or higher than their own level unless explicitly allowed.
   - A user cannot move a tenant outside their subtree.
   - A user cannot access instance metadata outside their subtree.
   - Superset instance credentials/secrets must not be exposed in UI.
   - Every privileged action must create an audit event.
   - All tenant IDs must be server-side enforced, never trusted only from frontend input.

Local Development Approach
--------------------------
Use PostgreSQL locally for the control-plane database. The default database URL is:
   postgresql+psycopg://postgres:postgres@localhost:5432/superset_control_plane

Change credentials in .env to match your local PostgreSQL setup.

Since /home/desktop/superset already exists, do not modify Superset core immediately.

Recommended first local experiment:
   1. Keep /home/desktop/superset as upstream/dev Superset.
   2. Create a separate docker-compose file in this scaffold later.
   3. Start two Superset containers from the same source/image but with different configs and metadata DBs.
   4. Put a reverse proxy in front of them.
   5. Build a small API endpoint that registers and lists these instances.

Similar Projects / Codebases To Study
-------------------------------------
These projects are useful for learning patterns, even if they do not exactly match this use case.

1. Apache Superset
   Website: https://superset.apache.org/
   Code: https://github.com/apache/superset
   Study:
     - SECURITY.md and Superset security docs
     - superset_config.py examples
     - Flask AppBuilder integration
     - REST API and CLI
     - Embedded dashboards and guest tokens
     - Row Level Security

2. Preset
   Website: https://preset.io/
   Docs: https://docs.preset.io/
   Why study:
     - Preset is a hosted/commercial platform built around Apache Superset concepts.
     - Good reference for workspace-oriented Superset operations, RBAC, and managed BI workflows.
     - Source is not fully open, but documentation helps understand product patterns.

3. Helm chart for Apache Superset
   Code: https://github.com/apache/superset/tree/master/helm/superset
   Why study:
     - Shows production-style deployment of Superset on Kubernetes.
     - Useful for tenant-per-release or tenant-per-namespace provisioning.

4. Bitnami Superset container/chart
   Website: https://bitnami.com/stack/superset
   Code: https://github.com/bitnami/containers/tree/main/bitnami/superset
   Why study:
     - Containerization, configuration, environment variable patterns, and repeatable deployments.

5. Keycloak
   Website: https://www.keycloak.org/
   Code: https://github.com/keycloak/keycloak
   Docs: https://www.keycloak.org/documentation
   Why study:
     - Multi-tenant identity, realms, clients, groups, roles, OIDC/SAML.
     - Useful as the identity foundation for the control plane and Superset.

6. Authentik
   Website: https://goauthentik.io/
   Code: https://github.com/goauthentik/authentik
   Why study:
     - Open-source identity provider with strong app integration patterns.

7. Grafana Organizations and RBAC
   Website: https://grafana.com/docs/grafana/latest/administration/organization-management/
   Code: https://github.com/grafana/grafana
   Why study:
     - Mature example of org/workspace separation, admin hierarchy, folders, dashboards, and data-source permissions.

8. Metabase Enterprise embedding and permissions model
   Website: https://www.metabase.com/docs/
   Code: https://github.com/metabase/metabase
   Why study:
     - Useful BI permission model ideas: groups, collections, database permissions, embedding, row/column restrictions.

9. Lightdash
   Website: https://docs.lightdash.com/
   Code: https://github.com/lightdash/lightdash
   Why study:
     - Open-source BI platform with organizations/projects and modern app architecture.

10. Cube
   Website: https://cube.dev/docs
   Code: https://github.com/cube-js/cube
   Why study:
     - Multi-tenant analytics API patterns, semantic layer, security context, tenant-aware data access.

Major Risks
-----------
1. Cross-tenant data leakage
   Mitigation: start with dedicated instances or strict DB/schema separation; add automated tests.

2. Superset role complexity
   Mitigation: define role templates; avoid ad-hoc permission changes by tenant admins.

3. Operational overhead for many instances
   Mitigation: automate with containers/Kubernetes; use templates and monitoring.

4. Identity drift between Control Plane and Superset
   Mitigation: centralize identity with OIDC and automate role sync.

5. Upstream Superset changes
   Mitigation: minimize core patches; use configuration, API, CLI, and plugins where possible.

Immediate Next Actions
----------------------
1. Decide isolation model for MVP: recommended dedicated Superset instance per tenant.
2. Inspect /home/desktop/superset startup method.
3. Create docs/architecture.md with chosen deployment model.
4. Create a local docker-compose prototype for two tenants.
5. Create a small control-plane API with tenant and instance registry tables.
6. Integrate Keycloak or Authentik for login.
7. Add provisioning script that creates and initializes a tenant Superset instance.
