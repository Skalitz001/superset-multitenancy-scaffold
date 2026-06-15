# Superset Provisioning Plan

The first implementation contains a dry-run provisioner that generates a tenant-specific plan.

Future real provisioning will:

1. Create tenant metadata PostgreSQL database/schema.
2. Render tenant `superset_config.py` from `config/superset_config_template.py`.
3. Start a dedicated Superset process/container.
4. Run:
   - `superset db upgrade`
   - `superset init`
5. Register the instance URL in the control-plane database.
6. Emit audit events and health checks.

Dry-run endpoint to add next:

```text
POST /api/v1/provisioning/dry-run/{tenant_slug}
```
