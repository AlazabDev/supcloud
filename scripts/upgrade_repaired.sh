#!/usr/bin/env bash
# Deploy the reviewed release on the existing SupCloud host with a backup and health checks.
set -euo pipefail
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR=/var/www/apps/supcloud
BACKUP_ROOT=/var/backups/supcloud/source-releases
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$BACKUP_ROOT/$STAMP"
if (( EUID != 0 )); then echo 'Run as root' >&2; exit 1; fi
[[ -f /etc/supcloud/supcloud.env ]] || { echo 'Missing production environment file' >&2; exit 1; }
[[ -x "$APP_DIR/venv/bin/python" ]] || { echo 'Missing production virtual environment' >&2; exit 1; }
[[ "$(readlink -f "$SOURCE_DIR")" != "$(readlink -f "$APP_DIR")" ]] || { echo 'Release must be extracted outside production directory' >&2; exit 1; }
for cmd in rsync systemctl curl; do command -v "$cmd" >/dev/null || { echo "Missing command: $cmd" >&2; exit 1; }; done
mkdir -p "$BACKUP"
rsync -a --exclude=venv --exclude=.git --exclude=.env --exclude='*.db' --exclude=data --exclude=backup --exclude=__pycache__ \
  "$APP_DIR/" "$BACKUP/"
echo "Backup: $BACKUP"
rollback() {
  code=$?
  trap - ERR
  echo "Upgrade failed (exit $code); restoring previous code from $BACKUP" >&2
  rsync -a "$BACKUP/" "$APP_DIR/" || true
  systemctl restart supcloud-web supcloud-worker || true
  exit "$code"
}
trap rollback ERR
# Do not modify protected production settings or delete unknown files.
rsync -a --exclude=.env --exclude='.env.*' --exclude='*.db' --exclude=data --exclude=backup --exclude=venv --exclude=.git --exclude=__pycache__ \
  "$SOURCE_DIR/" "$APP_DIR/"
chown -R supcloud:supcloud "$APP_DIR/supcloud" "$APP_DIR/templates" "$APP_DIR/static" "$APP_DIR/scripts"
cd "$APP_DIR"
./venv/bin/python -m compileall -q supcloud app.py tests
./venv/bin/python -m unittest discover -s tests -v
./venv/bin/python -m pip check
./venv/bin/python -m pip install -r requirements.lock
# Flask route registration and Jinja contract, using the deployed runtime.
./venv/bin/python - <<'PY'
from app import app
required={'connections','add_connection','connection_detail','project_resources','api_fleet','dashboard'}
actual={rule.endpoint for rule in app.url_map.iter_rules()}
missing=required-actual
if missing: raise RuntimeError(f'Missing Flask endpoints: {sorted(missing)}')
print('Flask registered endpoints: OK')
PY
# Pre-existing database and encrypted secrets are kept intact.
runuser -u supcloud -- bash -c 'set -a; source /etc/supcloud/supcloud.env; set +a; cd /var/www/apps/supcloud; ./venv/bin/python -m supcloud.cli migrate'
systemctl daemon-reload
systemctl restart supcloud-web supcloud-worker
systemctl is-active --quiet supcloud-web
systemctl is-active --quiet supcloud-worker
curl -fsS --max-time 20 http://127.0.0.1:8096/healthz
printf '\nUpgrade and health checks passed. Backup: %s\n' "$BACKUP"
trap - ERR
