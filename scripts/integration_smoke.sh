#!/usr/bin/env bash
set -euo pipefail

CONTROL_PLANE_URL="${CONTROL_PLANE_URL:-http://127.0.0.1:8080}"
SUPERSET_URL="${SUPERSET_URL:-http://localhost:8088}"
SUPERSET_USERNAME="${SUPERSET_USERNAME:-admin}"
SUPERSET_PASSWORD="${SUPERSET_PASSWORD:-admin}"
INSTANCE_ID="${INSTANCE_ID:-1}"
CONTROL_PLANE_API_KEY="${CONTROL_PLANE_API_KEY:-dev-control-plane-key}"
ACTOR_USER_ID="${ACTOR_USER_ID:-1}"
AUTH_HEADERS=(-H "X-Control-Plane-API-Key: $CONTROL_PLANE_API_KEY" -H "X-Actor-User-Id: $ACTOR_USER_ID")

echo "Control plane health:"
curl -sS "$CONTROL_PLANE_URL/api/v1/health"
echo

echo "Registered Superset instance health:"
curl -sS "${AUTH_HEADERS[@]}" "$CONTROL_PLANE_URL/api/v1/instances/$INSTANCE_ID/health"
echo

echo "Activate instance if healthy:"
curl -sS -X POST "${AUTH_HEADERS[@]}" "$CONTROL_PLANE_URL/api/v1/instances/$INSTANCE_ID/activate-if-healthy"
echo

echo "Superset login bridge probe:"
curl -sS -X POST "${AUTH_HEADERS[@]}" "$CONTROL_PLANE_URL/api/v1/superset/login-probe" \
  -H 'content-type: application/json' \
  -d "{\"base_url\":\"$SUPERSET_URL\",\"username\":\"$SUPERSET_USERNAME\",\"password\":\"$SUPERSET_PASSWORD\"}"
echo

echo "Superset admin bridge probe summary:"
curl -sS -X POST "${AUTH_HEADERS[@]}" "$CONTROL_PLANE_URL/api/v1/superset/admin-probe" \
  -H 'content-type: application/json' \
  -d "{\"base_url\":\"$SUPERSET_URL\",\"username\":\"$SUPERSET_USERNAME\",\"password\":\"$SUPERSET_PASSWORD\",\"include_users\":true,\"include_roles\":true}" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print({"user_count": d.get("users",{}).get("count"), "role_count": d.get("roles",{}).get("count"), "me": d.get("me",{}).get("result",{}).get("username")})'
