#!/usr/bin/env bash
set -euo pipefail

CONTROL_PLANE_URL="${CONTROL_PLANE_URL:-http://127.0.0.1:8080}"
INSTANCE_ID="${INSTANCE_ID:-1}"
USER_ID="${USER_ID:-2}"
PLATFORM_ROLE_ID="${PLATFORM_ROLE_ID:-3}"
SUPERSET_ADMIN_PASSWORD="${SUPERSET_ADMIN_PASSWORD:-admin}"
SUPERSET_PASSWORD="${SUPERSET_PASSWORD:-Manager123!}"

curl -sS -X POST "$CONTROL_PLANE_URL/api/v1/superset/sync-user" \
  -H 'content-type: application/json' \
  -d "{\"instance_id\":$INSTANCE_ID,\"user_id\":$USER_ID,\"platform_role_id\":$PLATFORM_ROLE_ID,\"superset_admin_password\":\"$SUPERSET_ADMIN_PASSWORD\",\"superset_password\":\"$SUPERSET_PASSWORD\",\"create_tenant_role\":true}"
echo
