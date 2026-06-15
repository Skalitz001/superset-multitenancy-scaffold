# Next Superset Core Steps

We are now close to Superset-core integration. The remaining bridge work is mostly execution and authentication.

## Step 1: Start control plane

```bash
cd /home/desktop/superset-multitenancy-scaffold
make setup
./scripts/create_postgres_db.sh
make init-db
make run
```

## Step 2: Create tenant in control plane

```bash
curl -X POST http://localhost:8080/api/v1/tenants \
  -H 'content-type: application/json' \
  -d '{"name":"Tenant A","slug":"tenant-a"}'
```

## Step 3: Prepare tenant Superset files

```bash
curl -X POST http://localhost:8080/api/v1/provisioning/prepare-local \
  -H 'content-type: application/json' \
  -d '{"tenant_id":1,"port":8088,"deployment_type":"dedicated"}'
```

This creates:

```text
config/superset/tenant-a/superset_config.py
```

and registers the intended Superset URL in the control-plane DB.

## Step 4: Bootstrap Superset tenant instance

```bash
./scripts/superset/bootstrap_tenant_instance.sh tenant-a 8088
```

Then run the printed Superset commands from your Superset environment. On this machine the generated metadata URI uses local peer auth:

```text
postgresql+psycopg2:///superset_tenant_a
```

## Step 5: Verify bridge

```bash
curl -X POST http://localhost:8080/api/v1/superset/health \
  -H 'content-type: application/json' \
  -d '{"base_url":"http://localhost:8088"}'
```

## Step 6: Implement next

- Add Superset API login endpoint in control plane using stored/bootstrap admin credentials.
- Add CSRF token method to `SupersetClient`.
- Add methods to create Superset roles/users.
- Add tenant-aware `CUSTOM_SECURITY_MANAGER`.
- Add Keycloak/Auth OIDC and role claims.
- Automate the CLI bootstrap instead of printing commands.
