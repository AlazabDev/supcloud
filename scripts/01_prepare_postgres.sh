#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${SUPCLOUD_APP_DIR:-/var/www/apps/supcloud}"
ROLE_SQL="$APP_DIR/scripts/01_prepare_postgres_role.sql"
GRANT_SQL="$APP_DIR/scripts/02_grant_postgres_database.sql"

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script with sudo or as root." >&2
  exit 1
fi

if [[ ! -r "$ROLE_SQL" || ! -r "$GRANT_SQL" ]]; then
  echo "Missing PostgreSQL SQL files under $APP_DIR/scripts" >&2
  exit 1
fi

runuser -u postgres -- psql --set=ON_ERROR_STOP=1 --dbname=postgres --file="$ROLE_SQL"

if ! runuser -u postgres -- psql --tuples-only --no-align --dbname=postgres --command="SELECT 1 FROM pg_database WHERE datname = 'supcloud'" | grep -qx '1'; then
  runuser -u postgres -- createdb --owner=supcloud supcloud
fi

runuser -u postgres -- psql --set=ON_ERROR_STOP=1 --dbname=postgres --file="$GRANT_SQL"

echo "PostgreSQL role and database are ready: database=supcloud owner=supcloud"
