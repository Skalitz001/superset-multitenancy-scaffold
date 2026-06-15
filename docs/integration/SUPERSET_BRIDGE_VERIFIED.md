# Superset Bridge Verified

Status: verified locally.

The tenant Superset instance at `http://localhost:8088` is reachable from the control plane.

Verified bridge operations:

- Superset `/health` check through control plane
- Superset DB login through REST API
- Superset CSRF token retrieval
- Superset current-user lookup
- Superset roles list lookup
- Superset users list lookup
- Control-plane instance activation after health check
- Initial control-plane user to Superset user/role synchronization

Smoke test result:

```text
docs/integration/INTEGRATION_SMOKE_RESULT.txt
```

Run again:

```bash
# Terminal 1
cd /home/desktop/superset-multitenancy-scaffold
make run

# Terminal 2
cd /home/desktop/superset-multitenancy-scaffold
./scripts/integration_smoke.sh
```

Expected summary:

```text
{'user_count': 2, 'role_count': 6, 'me': 'admin'}
```

Next build steps:

1. Add stored encrypted Superset bootstrap credentials or service account credentials.
2. Add Superset role synchronization from platform roles.
3. Add Superset permission copying for tenant-specific roles.
4. Add custom SecurityManager and OIDC mapping.
5. Automate Superset CLI bootstrap fully.
