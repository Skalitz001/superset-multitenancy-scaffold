#!/usr/bin/env bash
set -euo pipefail

CONTROL_PLANE_URL="${CONTROL_PLANE_URL:-http://127.0.0.1:8080}"
INSTANCE_ID="${INSTANCE_ID:-1}"
SOURCE_ROLE_NAME="${SOURCE_ROLE_NAME:-Alpha}"
TARGET_ROLE_NAME="${TARGET_ROLE_NAME:-TenantAManager}"
CONTROL_PLANE_API_KEY="${CONTROL_PLANE_API_KEY:-dev-control-plane-key}"
ACTOR_USER_ID="${ACTOR_USER_ID:-1}"
AUTH_HEADERS=(-H "X-Control-Plane-API-Key: $CONTROL_PLANE_API_KEY" -H "X-Actor-User-Id: $ACTOR_USER_ID")

curl -sS -X POST "${AUTH_HEADERS[@]}" "$CONTROL_PLANE_URL/api/v1/superset/sync-role-permissions-local" \
  -H 'content-type: application/json' \
  -d "{\"instance_id\":$INSTANCE_ID,\"source_role_name\":\"$SOURCE_ROLE_NAME\",\"target_role_name\":\"$TARGET_ROLE_NAME\"}"
echo
