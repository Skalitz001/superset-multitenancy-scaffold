#!/usr/bin/env bash
set -euo pipefail

DB_NAME="${DB_NAME:-superset_control_plane}"
DB_USER="${DB_USER:-}"
DB_HOST="${DB_HOST:-}"
DB_PORT="${DB_PORT:-5432}"

PSQL_ARGS=()
CREATEDB_ARGS=()
if [ -n "$DB_HOST" ]; then
  PSQL_ARGS+=("-h" "$DB_HOST" "-p" "$DB_PORT")
  CREATEDB_ARGS+=("-h" "$DB_HOST" "-p" "$DB_PORT")
fi
if [ -n "$DB_USER" ]; then
  PSQL_ARGS+=("-U" "$DB_USER")
  CREATEDB_ARGS+=("-U" "$DB_USER")
fi

if psql "${PSQL_ARGS[@]}" -lqt | cut -d '|' -f 1 | grep -qw "$DB_NAME"; then
  echo "Database '$DB_NAME' already exists."
else
  createdb "${CREATEDB_ARGS[@]}" "$DB_NAME"
  echo "Created database '$DB_NAME'."
fi
