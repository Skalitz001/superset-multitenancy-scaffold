#!/usr/bin/env bash
set -euo pipefail

TENANT_SLUG="${1:?Usage: bootstrap_tenant_instance.sh TENANT_SLUG [PORT]}"
PORT="${2:-8088}"
DB_NAME="superset_${TENANT_SLUG//-/_}"
METADATA_URI="${TENANT_SUPERSET_METADATA_URI:-postgresql+psycopg2:///$DB_NAME}"

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONFIG_PATH="$ROOT_DIR/config/superset/$TENANT_SLUG/superset_config.py"

"$ROOT_DIR/scripts/superset/render_tenant_config.py" "$TENANT_SLUG" --port "$PORT" >/dev/null

if ! psql -lqt | cut -d '|' -f 1 | grep -qw "$DB_NAME"; then
  createdb "$DB_NAME"
fi

cat <<MSG
Tenant bootstrap files prepared.

Tenant: $TENANT_SLUG
Metadata DB: $DB_NAME
Config: $CONFIG_PATH

Next manual Superset-core commands from /home/desktop/superset or your Superset venv/container:

export SUPERSET_CONFIG_PATH="$CONFIG_PATH"
export SUPERSET_SECRET_KEY="change-me-$TENANT_SLUG"
export SUPERSET_METADATA_DATABASE_URI="$METADATA_URI"
export SUPERSET_WEBSERVER_PORT="$PORT"
superset db upgrade
superset fab create-admin --username admin --firstname Tenant --lastname Admin --email admin@$TENANT_SLUG.local --password admin
superset init
superset run -p "$PORT" --with-threads --reload --debugger
MSG
