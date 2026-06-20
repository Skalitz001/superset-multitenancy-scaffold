# Superset Multitenancy Control Plane — Step-by-Step Setup & Usage Guide

> This guide walks you through setting up the platform from scratch, creating
> organizations and users, launching Superset instances, and syncing everything
> together. Written for operators who may not be deeply technical.

---

## Prerequisites

| Requirement | How to check |
|-------------|-------------|
| PostgreSQL running | `pg_isready` should print "accepting connections" |
| Python 3.12+ | `python3 --version` |
| The scaffold repo | Located at `/home/desktop/superset-multitenancy-scaffold` |
| A running Superset instance | `curl http://localhost:8088/health` should return `OK` |

---

## Phase 1: Initial Setup (One Time)

### Step 1 — Create the Python virtual environment

```bash
cd /home/desktop/superset-multitenancy-scaffold
make setup
```

This creates a `.venv/` directory and installs all Python dependencies (FastAPI,
SQLAlchemy, httpx, etc.).

### Step 2 — Create the control plane database

```bash
bash scripts/create_postgres_db.sh
```

This creates a PostgreSQL database called `superset_control_plane` if it doesn't
already exist. The database stores all organizations, users, roles, instances,
credentials, and audit logs.

### Step 3 — Initialize tables and seed demo data

```bash
make seed-demo
```

This does three things:
1. Creates all database tables (users, tenants, platform_roles, etc.)
2. Seeds 4 platform roles: **Super Admin** (rank 100), **Admin** (80),
   **Manager** (50), **User** (10)
3. Creates demo data:
   - A Super Admin user (`superadmin@example.local`, user ID 1)
   - A Manager user (`manager.tenant.a@example.local`, user ID 2)
   - An organization called "Tenant A" (slug: `tenant-a`)
   - A Superset instance registered at `http://localhost:8088`
   - A rendered config file at `config/superset/tenant-a/superset_config.py`

### Step 4 — Start the Control Plane API server

```bash
make run
```

The API starts on **http://localhost:8080**. You can verify it's running:

```bash
curl http://localhost:8080/api/v1/health
# → {"status":"ok"}
```

### Step 5 — Open the Admin Portal

Open your browser and go to:

```
http://localhost:8080/admin
```

You'll see the dashboard with live counts of organizations, people, instances,
and credentials. The sidebar on the left lets you navigate between sections.

**First-time setup in the portal:**
1. The API Key field (bottom of sidebar) defaults to `dev-control-plane-key` —
   leave it as-is for local development.
2. The Actor User ID defaults to `1` (the Super Admin) — leave it as-is.
3. Click **Save & Reconnect** to load all data.

---

## Phase 2: Creating a New User and Syncing to Superset

This is the core workflow — creating someone in the control plane and giving
them access to a Superset instance.

### Step 6 — Store Superset admin credentials

Before you can sync users or manage assets, the control plane needs admin access
to the Superset instance. You store these credentials once (encrypted).

**Via the Admin Portal:**
1. Go to **Credentials** in the sidebar
2. Click **+ Store Credentials**
3. Select the Superset instance, enter `admin` / `admin`, click **Save Credentials**

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/secrets/superset-admin \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"username":"admin","password":"admin","provider":"db"}'
```

Note the returned `id` (e.g. `2`) — you'll use this as `superset_admin_secret_id`
in later steps.

### Step 7 — Create a new user

**Via the Admin Portal:**
1. Go to **People & Roles** in the sidebar
2. Click **+ New Person**
3. Fill in: Email = `analyst@tenant-a.local`, Name = `Tenant A Analyst`
4. Click **Create Person**

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/users \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"email":"analyst@tenant-a.local","display_name":"Tenant A Analyst"}'
```

Note the returned user ID (e.g. `3`).

### Step 8 — Assign a role to the user

This determines what the user can do in the platform.

**Via the Admin Portal:**
1. Still on **People & Roles**, click **+ Assign Role**
2. Select: Person = `Tenant A Analyst`, Organization = `Tenant A`, Role = `User`
3. Click **Assign Role**

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/role-assignments \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"user_id":3,"tenant_id":1,"role_id":4}'
```

Role ID reference: 1 = Super Admin, 2 = Admin, 3 = Manager, 4 = User.

### Step 9 — Sync the user into Superset

This is the magic step: the control plane logs into Superset as admin, creates
a tenant-specific role (e.g. `TenantAUser`), and creates the user account inside
Superset with that role.

**Via the Admin Portal:**
1. Go to **Sync to Superset** in the sidebar
2. In the **Sync a Person** card:
   - Superset Instance: pick your instance
   - Person to Sync: `Tenant A Analyst`
   - Platform Role: `User`
   - Saved Admin Credentials: pick the one you stored in Step 6
   - Password for New Superset User: `Analyst123!` (this will be their login password)
3. Click **Sync Person →**

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/superset/sync-user \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{
    "instance_id": 1,
    "user_id": 3,
    "platform_role_id": 4,
    "superset_admin_secret_id": 2,
    "superset_password": "Analyst123!",
    "create_tenant_role": true
  }'
```

Expected response:
```json
{
  "instance_id": 1,
  "user_id": 3,
  "superset_user_id": 5,
  "superset_role_id": 9,
  "superset_role_name": "TenantAUser",
  "created_user": true,
  "created_role": true
}
```

### Step 10 — Verify: the new user can log into Superset

Open your browser and go to:

```
http://localhost:8088/login/
```

Log in with:
- **Username:** `analyst`
- **Password:** `Analyst123!`

The user will see Superset with the permissions of the `TenantAUser` role. They
can view dashboards and datasets that their role permits.

---

## Phase 3: Monitoring & Management

### Run a health check

**Via the Admin Portal:**
1. Go to **Superset Instances**, select an instance in the Instance Controls
2. Click **🩺 Run Health Check**
3. The result appears in the Health Check History table below

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/instances/1/health-checks \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1'
```

### View Superset assets (databases, datasets, charts)

**Via the Admin Portal:**
1. Go to **Data & Charts**
2. Select an instance and credentials, click **Load Assets**
3. You'll see counts and tables of all databases, datasets, and charts

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/superset/assets \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"instance_id":1,"superset_admin_secret_id":2}'
```

### Change instance lifecycle status

Status options: `requested` → `provisioning` → `active` → `suspended` → `disabled` → `deleted`

```bash
curl -X POST http://localhost:8080/api/v1/instances/1/lifecycle \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"status":"active"}'
```

---

## Phase 4: Adding a New Organization (Tenant)

### Step A — Create the organization

**Via the Admin Portal:**
1. Go to **Organizations**, click **+ New Organization**
2. Fill in: Name = `Finance Team`, Identifier = `finance-team`
3. Click **Create Organization**

**Via curl:**
```bash
curl -X POST http://localhost:8080/api/v1/tenants \
  -H 'X-Control-Plane-API-Key: dev-control-plane-key' \
  -H 'X-Actor-User-Id: 1' \
  -H 'content-type: application/json' \
  -d '{"name":"Finance Team","slug":"finance-team","parent_tenant_id":1}'
```

### Step B — Set up a Superset instance for it

**Via the Admin Portal:**
1. Go to **Superset Instances**, click **⚡ Quick Setup (Local)**
2. Select `Finance Team`, set port to `8089`
3. Click **Set Up Instance**

This generates a config file and registers the instance. You then need to
manually start Superset on that port:

```bash
cd /home/desktop/superset
export SUPERSET_CONFIG_PATH="/home/desktop/superset-multitenancy-scaffold/config/superset/finance-team/superset_config.py"
export SUPERSET_SECRET_KEY="change-me-finance-team"
export SUPERSET_METADATA_DATABASE_URI="postgresql+psycopg2:///superset_finance_team"
export SUPERSET_WEBSERVER_PORT="8089"
createdb superset_finance_team
superset db upgrade
superset fab create-admin --username admin --firstname Finance --lastname Admin --email admin@finance-team.local --password admin
superset init
superset run -p 8089 --with-threads --reload --debugger
```

---

## Quick Reference

### API Authentication Headers

Every API call (except `/health`) needs these headers:

```
X-Control-Plane-API-Key: dev-control-plane-key
X-Actor-User-Id: 1
```

### Important URLs

| Service | URL |
|---------|-----|
| Control Plane API | http://localhost:8080/api/v1/ |
| Admin Portal | http://localhost:8080/admin |
| Superset (Tenant A) | http://localhost:8088 |
| FastAPI Docs (auto-generated) | http://localhost:8080/docs |

### Default Accounts

| Who | Email | Superset Login | Password |
|-----|-------|---------------|----------|
| Super Admin | superadmin@example.local | admin | admin |
| Manager | manager.tenant.a@example.local | — (not synced yet) | — |
| Analyst | analyst@tenant-a.local | analyst | Analyst123! |

### Platform Roles → Superset Roles Mapping

| Platform Role | Rank | Maps to Superset Base Role | Tenant Role Example |
|---------------|------|---------------------------|-------------------|
| Super Admin | 100 | Admin | TenantASuperAdmin |
| Admin | 80 | Admin | TenantAAdmin |
| Manager | 50 | Alpha | TenantAManager |
| User | 10 | Gamma | TenantAUser |

### Make Commands

```bash
make setup          # Create venv + install dependencies
make run            # Start the control plane server
make test           # Run all tests
make init-db        # Create tables + seed roles only
make seed-demo      # Create tables + seed full demo data
make health-checks  # Run batch health checks on all instances
```
