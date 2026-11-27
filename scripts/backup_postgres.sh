#!/usr/bin/env bash
set -euo pipefail
ENV_FILE="${SUPCLOUD_ENV_FILE:-/etc/supcloud/supcloud.env}"
BACKUP_DIR="${SUPCLOUD_BACKUP_DIR:-/var/backups/supcloud}"
RETENTION_DAYS="${SUPCLOUD_BACKUP_RETENTION_DAYS:-14}"
APP_DIR="/var/www/apps/supcloud"
[[ -r "$ENV_FILE" ]] || { echo "Missing readable environment file: $ENV_FILE" >&2; exit 1; }
PYTHON="$APP_DIR/venv/bin/python"
RUN_ENV="$APP_DIR/scripts/run_with_env.py"
[[ -x "$PYTHON" ]] || { echo "Missing SupCloud virtualenv Python: $PYTHON" >&2; exit 1; }
SUPCLOUD_DATABASE_URL="$("$PYTHON" - "$ENV_FILE" <<'PYENV'
from dotenv import dotenv_values
import sys
value=(dotenv_values(sys.argv[1]).get("SUPCLOUD_DATABASE_URL") or "").strip()
if not value:
    raise SystemExit("SUPCLOUD_DATABASE_URL is required")
print(value)
PYENV
)"
mkdir -p "$BACKUP_DIR"; chmod 750 "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"; TARGET="$BACKUP_DIR/supcloud_${STAMP}.dump"; TMP="${TARGET}.tmp"
pg_dump --dbname="$SUPCLOUD_DATABASE_URL" --format=custom --compress=9 --file="$TMP"
mv "$TMP" "$TARGET"; chmod 640 "$TARGET"
find "$BACKUP_DIR" -type f -name 'supcloud_*.dump' -mtime "+$RETENTION_DAYS" -delete
if [[ -x "$PYTHON" ]]; then
  cd "$APP_DIR"; "$PYTHON" "$RUN_ENV" "$ENV_FILE" "$PYTHON" -m supcloud.cli heartbeat backup --status ok >/dev/null 2>&1 || true
fi
echo "Backup created: $TARGET"
