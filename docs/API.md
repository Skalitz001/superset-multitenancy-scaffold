# Initial Control Plane API

Base path: `/api/v1`

Implemented endpoints:

- `GET /health`
- `POST /users`
- `GET /users`
- `POST /tenants`
- `GET /tenants`
- `POST /instances`
- `GET /instances`
- `GET /roles`
- `POST /role-assignments`
- `GET /role-assignments`
- `POST /provisioning/dry-run`

Example dry-run request:

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/dry-run \
  -H 'content-type: application/json' \
  -d '{"tenant_slug":"tenant-a","deployment_type":"dedicated"}'
```

This is an initial registry API. Real authentication, authorization enforcement, live Superset provisioning, and SSO integration are the next implementation steps.
