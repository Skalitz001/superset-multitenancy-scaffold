# Development Guide

## Setup

```bash
cd /home/desktop/superset-multitenancy-scaffold
cp .env.example .env
# Edit .env with your local PostgreSQL username/password if needed.
make setup
./scripts/create_postgres_db.sh
make init-db
make run
```

API docs will be available at:

- http://localhost:8080/docs
- http://localhost:8080/api/v1/health

## PostgreSQL

Default example database URL:

```text
postgresql+psycopg://postgres:postgres@localhost:5432/superset_control_plane
```

This machine is currently using local peer auth successfully with:

```text
postgresql+psycopg:///superset_control_plane
```

If your local PostgreSQL uses peer auth or a different password, update `.env`.

Create the database manually:

```bash
createdb superset_control_plane
```

Or use:

```bash
./scripts/create_postgres_db.sh
```

## Logs

Runtime logs are written to `logs/`:

- `logs/control-plane.log` - application logs in JSON format with rotation
- `logs/audit.log` - privileged/business audit events in JSON format with rotation

Log files are ignored by git. Keep only documentation and templates under version control.

## Version control

Initialize and commit:

```bash
git init
git add .
git commit -m "Initial Superset multitenancy control-plane scaffold"
```

Use small commits with clear messages:

- `docs: add security model`
- `api: add tenant hierarchy endpoints`
- `infra: add local compose stack`
- `security: enforce descendant tenant access`
