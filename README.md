# Superset Multitenancy Control Plane

A lightweight FastAPI control plane and admin portal for running tenant-isolated Apache Superset workspaces on a local Docker-based Superset development stack.

## What Problem It Solves

A plain local Superset stack tends to run every app, worker, beat, nginx, and tenant container in the background. That wastes memory and CPU, and deleted or inactive tenant instances can keep consuming resources.

This scaffold keeps a registry of tenants, users, roles, credentials, and Superset instances. It starts only the shared base services required by tenant stacks, launches tenant containers on demand, and deprovisions Docker resources when an instance is deleted.

## Key Features

- Tenant and user hierarchy management.
- Platform role assignment and Superset credential issuing.
- Docker-backed tenant Superset instance provisioning.
- On-demand instance start/open flow from the admin portal.
- Automatic startup of only shared base `db` and `redis` services.
- Deleted Docker instances are deprovisioned and their secrets are removed.
- Tenant containers use `restart: "no"` to avoid boot-time resource spikes.

## Local Setup

Prerequisites:

- Python 3.12+
- Docker with Compose v2
- A local Apache Superset checkout at `/home/desktop/superset`

Install dependencies:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make setup
```

Initialize or migrate the control-plane database:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make migrate-db
```

Start the admin portal:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make run
```

Open:

```text
http://localhost:8080/admin
```

The scaffold automatically starts only these shared base services when needed:

```text
superset-db-1
superset-redis-1
```

Do not run `docker compose up -d` inside `/home/desktop/superset` for normal tenant launches. That starts the full base Superset stack and brings back background resource usage.

## Launch an Existing Instance

1. Run the portal:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make run
```

2. Open:

```text
http://localhost:8080/admin
```

3. In the Instances table, click `Open` for the tenant instance.

The portal activates that tenant through the lifecycle API, starts its Docker web and worker containers, then opens the Superset URL.

## Create a New Instance

1. Run the portal:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make run
```

2. Open:

```text
http://localhost:8080/admin
```

3. Go to `Launch Access`.
4. Select the user, organization, and platform role.
5. Check `Provision a new Superset instance for this launch`.
6. Click `Create Login & Launch Link`.
7. Use the returned login URL, username, and password.

The backend allocates a port, creates the tenant metadata database, renders Docker Compose and Superset config, starts only that tenant stack, validates admin login, syncs the user/role, and returns credentials.

## Useful Commands

Run tests:

```bash
cd /home/desktop/superset-multitenancy-scaffold
make test
```

Check running containers:

```bash
docker ps --format '{{.Names}}	{{.Status}}	{{.Ports}}'
```

Stop a tenant instance from the portal by setting lifecycle to `suspended` or `disabled`.

Delete a tenant instance from the portal or API to remove its Docker stack and stored Superset secrets.
