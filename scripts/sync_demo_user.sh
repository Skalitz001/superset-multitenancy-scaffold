#!/usr/bin/env bash
set -euo pipefail

CONTROL_PLANE_URL="${CONTROL_PLANE_URL:-http://127.0.0.1:8080}"
INSTANCE_ID="${INSTANCE_ID:-1}"
USER_ID="${USER_ID:-2}"
PLATFORM_ROLE_ID="${PLATFORM_ROLE_ID:-3}"
SUPERSET_ADMIN_SECRET_ID="${SUPERSET_ADMIN_SECRET_ID:-}"
SUPERSET_ADMIN_PASSWORD="${SUPERSET_ADMIN_PASSWORD:-admin}"
SUPERSET_PASSWORD="${SUPERSET_PASSWORD:-Manager123!}"
CONTROL_PLANE_API_KEY="${CONTROL_PLANE_API_KEY:-dev-control-plane-key}"
ACTOR_USER_ID="${ACTOR_USER_ID:-1}"
AUTH_HEADERS=(-H "X-Control-Plane-API-Key: $CONTROL_PLANE_API_KEY" -H "X-Actor-User-Id: $ACTOR_USER_ID")

if [ -n "$SUPERSET_ADMIN_SECRET_ID" ]; then
  payload="{\"instance_id\":$INSTANCE_ID,\"user_id\":$USER_ID,\"platform_role_id\":$PLATFORM_ROLE_ID,\"superset_admin_secret_id\":$SUPERSET_ADMIN_SECRET_ID,\"superset_password\":\"$SUPERSET_PASSWORD\",\"create_tenant_role\":true}"
else
  payload="{\"instance_id\":$INSTANCE_ID,\"user_id\":$USER_ID,\"platform_role_id\":$PLATFORM_ROLE_ID,\"superset_admin_password\":\"$SUPERSET_ADMIN_PASSWORD\",\"superset_password\":\"$SUPERSET_PASSWORD\",\"create_tenant_role\":true}"
fi

curl -sS -X POST "${AUTH_HEADERS[@]}" "$CONTROL_PLANE_URL/api/v1/superset/sync-user" \
  -H 'content-type: application/json' \
  -d "$payload"
echo
