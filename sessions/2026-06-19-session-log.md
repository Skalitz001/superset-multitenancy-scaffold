# 2026-06-19 Session Log

## Context

Working directory:

```text
/home/desktop/superset-multitenancy-scaffold
```

Primary project:

```text
Superset multitenancy control-plane scaffold
```

## Archived Session Opened

The latest Codex archived session was identified as:

```text
/home/desktop/.codex/archived_sessions/rollout-2026-06-18T23-49-21-019edbf5-856c-7df2-bc82-0a45b1cb99bf.jsonl
```

Important state from that archive:

- Admin portal: `http://localhost:8080/admin`
- Tenant A Superset: `http://localhost:8089`
- Tenant B Superset: `http://localhost:8090`
- Launch Access flow was simplified so non-technical users only need person, organization, role, optional username, and optional password.
- Backend was updated to recover/store tenant admin credentials automatically when missing.
- Focused tests after the admin credential prompt fix passed with `11 passed`.

## Core Repo Files

The main logic rests in:

- `src/control_plane/app/api/routes.py`
- `src/control_plane/app/main.py`
- `src/control_plane/app/models/entities.py`
- `src/control_plane/app/schemas/entities.py`
- `src/control_plane/app/provisioning/docker_provisioner.py`
- `infra/docker/docker-compose.tenant.yml.j2`
- `infra/docker/tenant_superset_config.py.j2`
- `scripts/superset/docker_bootstrap_tenant_instance.sh`
- `src/control_plane/app/integrations/superset_client.py`
- `src/control_plane/app/services/superset_sync.py`
- `src/control_plane/app/services/superset_permission_sync.py`
- `src/control_plane/app/services/secrets.py`
- `src/control_plane/app/security/hierarchy.py`
- `src/control_plane/app/security/auth.py`
- `src/control_plane/app/static/admin/index.html`
- `src/control_plane/app/static/admin/app.js`
- `src/control_plane/app/static/admin/styles.css`

Suggested reading order:

1. `src/control_plane/app/static/admin/app.js`
2. `src/control_plane/app/api/routes.py`
3. `src/control_plane/app/provisioning/docker_provisioner.py`
4. `src/control_plane/app/services/superset_sync.py`
5. `src/control_plane/app/integrations/superset_client.py`
6. `infra/docker/*.j2`
7. `src/control_plane/app/models/entities.py`

## Server Commands

First-time setup:

```bash
cd /home/desktop/superset-multitenancy-scaffold
cp .env.example .env
make setup
./scripts/create_postgres_db.sh
make init-db
make migrate-db
```

Run the control-plane/admin server:

```bash
make run
```

Equivalent direct command:

```bash
. .venv/bin/activate
uvicorn src.control_plane.app.main:app --reload --host 0.0.0.0 --port 8080
```

If `uvicorn --reload` fails with `OS file watch limit reached`, run without reload:

```bash
cd /home/desktop/superset-multitenancy-scaffold
. .venv/bin/activate
uvicorn src.control_plane.app.main:app --host 0.0.0.0 --port 8080
```

Or keep reload but watch fewer directories:

```bash
cd /home/desktop/superset-multitenancy-scaffold
. .venv/bin/activate
uvicorn src.control_plane.app.main:app \
  --reload \
  --reload-dir src \
  --reload-dir scripts \
  --host 0.0.0.0 \
  --port 8080
```

Permanent Linux file-watch fix:

```bash
echo fs.inotify.max_user_watches=524288 | sudo tee /etc/sysctl.d/99-inotify.conf
sudo sysctl --system
```

Health check:

```bash
curl http://localhost:8080/api/v1/health
```

Admin UI:

```text
http://localhost:8080/admin
```

## Superset Runtime

Superset is needed when using actual tenant Superset access.

For only the admin/control-plane UI:

```bash
make run
```

For a shared/dev Superset instance, the expected URL is:

```text
http://localhost:8088
```

Health check:

```bash
curl http://localhost:8088/health
```

For tenant instances created by this repo, use the admin portal Launch Access flow. The backend provisions tenant Superset containers and returns tenant links such as:

```text
http://localhost:8089/login/
http://localhost:8090/login/
```

## Latest User Request

Archive this chat.

Action taken:

- Created this repo-local session archive at `sessions/2026-06-19-session-log.md`.
