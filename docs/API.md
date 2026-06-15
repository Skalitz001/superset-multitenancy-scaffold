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
- `POST /provisioning/prepare-local`
- `POST /superset/health`

Example dry-run request:

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/dry-run \
  -H 'content-type: application/json' \
  -d '{"tenant_slug":"tenant-a","deployment_type":"dedicated"}'
```

Prepare local tenant Superset config and register an instance:

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/prepare-local \
  -H 'content-type: application/json' \
  -d '{"tenant_id":1,"port":8088,"deployment_type":"dedicated"}'
```

Superset health check example:

```bash
curl -X POST http://localhost:8080/api/v1/superset/health \
  -H 'content-type: application/json' \
  -d '{"base_url":"http://localhost:8088"}'
```

This is an initial registry API. Real authentication, authorization enforcement, live Superset provisioning, and SSO integration are the next implementation steps.
