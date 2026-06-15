# Changelog

## 0.1.0 - Initial scaffold
- Added FastAPI control-plane skeleton.
- Added tenant/user/role/instance registry models.
- Added structured rotating file logging.
- Added project documentation and scripts.
- Switched default persistence to local PostgreSQL.
- Added role assignment endpoints.
- Added tenant hierarchy helper service.
- Added dry-run Superset provisioning abstraction and documentation.
- Added Superset REST client foundation.
- Added Superset health-check endpoint.
- Added tenant Superset config renderer and bootstrap helper script.
- Added Superset core integration guide.
- Added local Superset discovery script and snapshot.
- Added control-plane prepare-local provisioning endpoint.
- Added next-step guide for Superset core bridge testing.
- Verified local Superset bridge against running tenant instance.
- Added Superset admin probe for users and roles.
- Added instance activate-if-healthy endpoint.
- Added integration smoke test script and captured result.
- Added initial control-plane user to Superset user/role sync.
- Added demo sync script and verification documentation.
- Added local Superset role permission sync from base roles to tenant-specific roles.
- Verified copying Alpha permissions into TenantAManager.
