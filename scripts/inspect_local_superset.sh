#!/usr/bin/env bash
set -euo pipefail

SUPERSET_DIR="${SUPERSET_DIR:-/home/desktop/superset}"

if [ ! -d "$SUPERSET_DIR" ]; then
  echo "Superset directory not found: $SUPERSET_DIR" >&2
  exit 1
fi

cd "$SUPERSET_DIR"

echo "Superset directory: $SUPERSET_DIR"
echo "Git branch: $(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
echo "Git commit: $(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
echo

echo "Local modified files:"
git status --short 2>/dev/null || true
echo

echo "Superset CLI on PATH: $(command -v superset || echo not-found)"
echo

echo "Compose files:"
find . -maxdepth 2 \( -name '*compose*.yml' -o -name '*compose*.yaml' \) -print | sort
echo

echo "Superset docker config files:"
find docker -maxdepth 3 -type f \( -name '*superset_config*' -o -name '.env*' \) -print | sort || true
