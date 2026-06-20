#!/usr/bin/env bash
set -euo pipefail

TENANT_SLUG="${1:?Usage: docker_bootstrap_tenant_instance.sh TENANT_SLUG [SERVICE] [--execute]}"
SERVICE="${2:-superset}"
EXECUTE="${3:-}"
DB_NAME="superset_${TENANT_SLUG//-/_}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SUPERSET_DIR="${SUPERSET_DIR:-/home/desktop/superset}"
CONFIG_PATH="$ROOT_DIR/config/superset/$TENANT_SLUG/superset_config.py"
CONTAINER_CONFIG_PATH="${CONTAINER_CONFIG_PATH:-/app/pythonpath/superset_config.py}"
ADMIN_USERNAME="${SUPERSET_ADMIN_USERNAME:-admin}"
ADMIN_PASSWORD="${SUPERSET_ADMIN_PASSWORD:-admin}"
ADMIN_EMAIL="${SUPERSET_ADMIN_EMAIL:-admin@$TENANT_SLUG.local}"

"$ROOT_DIR/scripts/superset/render_tenant_config.py" "$TENANT_SLUG" >/dev/null

commands=(
  "export SUPERSET_CONFIG_PATH='$CONTAINER_CONFIG_PATH' && superset db upgrade"
  "export SUPERSET_CONFIG_PATH='$CONTAINER_CONFIG_PATH' && superset fab create-admin --username '$ADMIN_USERNAME' --firstname Tenant --lastname Admin --email '$ADMIN_EMAIL' --password '$ADMIN_PASSWORD' || true"
  "export SUPERSET_CONFIG_PATH='$CONTAINER_CONFIG_PATH' && superset init"
)

cat <<MSG
Docker-aware Superset tenant bootstrap plan

Tenant: $TENANT_SLUG
Host config: $CONFIG_PATH
Expected container config path: $CONTAINER_CONFIG_PATH
Superset compose directory: $SUPERSET_DIR
Compose service: $SERVICE
Metadata database hint: $DB_NAME

Before executing, mount or copy the host config into the Superset container at:
$CONTAINER_CONFIG_PATH

Commands:
MSG

for command in "${commands[@]}"; do
  printf 'docker compose exec %s bash -lc %q\n' "$SERVICE" "$command"
done

if [ "$EXECUTE" = "--execute" ]; then
  cd "$SUPERSET_DIR"
  for command in "${commands[@]}"; do
    docker compose exec "$SERVICE" bash -lc "$command"
  done
fi
