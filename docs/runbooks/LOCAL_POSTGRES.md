# Local PostgreSQL Runbook

## Create database

```bash
cd /home/desktop/superset-multitenancy-scaffold
./scripts/create_postgres_db.sh
```

If your PostgreSQL uses peer auth:

```bash
createdb superset_control_plane
```

## Initialize tables and default roles

```bash
make init-db
```

## Verify

```bash
psql -d superset_control_plane -c "select name, level_rank from platform_roles order by level_rank desc;"
```
