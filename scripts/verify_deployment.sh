#!/usr/bin/env bash
set -euo pipefail
DOMAIN="${1:-supcloud.alazab.com}"
PORT="${2:-8096}"
APP_DIR="/var/www/apps/supcloud"
ENV_FILE="/etc/supcloud/supcloud.env"
PYTHON="$APP_DIR/venv/bin/python"
RUN_ENV="$APP_DIR/scripts/run_with_env.py"

echo "===== POSTGRES ====="; pg_lsclusters || true
echo; echo "===== SERVICES ====="; systemctl --no-pager --full status supcloud-web.service supcloud-worker.service || true
echo; echo "===== TIMERS ====="; systemctl list-timers --all --no-pager | grep -E 'supcloud|NEXT|LEFT' || true
echo; echo "===== CONTROL SYNC TIMER ====="; systemctl --no-pager --full status supcloud-control-sync-enqueue.timer || true
echo; echo "===== INTERNAL PORT ====="; ss -ltnp | grep -E ":${PORT}[[:space:]]" || true
echo; echo "===== LOCAL HEALTH ====="; curl -fsS "http://127.0.0.1:${PORT}/healthz"; echo

echo; echo "===== DATABASE + CONTROL PLANE ====="
runuser -u supcloud -- "$PYTHON" "$RUN_ENV" "$ENV_FILE" "$PYTHON" - <<'PY'
from supcloud.database import db_connection
from supcloud.migrations import apply_migrations

print("migrations_applied_now=", apply_migrations())
with db_connection() as conn:
    version = conn.execute("SELECT COALESCE(MAX(version),0) AS version FROM schema_migrations").fetchone()["version"]
    print("schema_version=", version)
    queries = {
        "projects": "SELECT COUNT(*) AS n FROM accounts",
        "connections": "SELECT COUNT(*) AS n FROM supabase_connections",
        "organizations": "SELECT COUNT(*) AS n FROM supabase_organizations",
        "managed_projects": "SELECT COUNT(*) AS n FROM accounts WHERE connection_id IS NOT NULL",
        "sync_pending": "SELECT COUNT(*) AS n FROM sync_jobs WHERE status='pending'",
        "inventory_tables": "SELECT COUNT(*) AS n FROM project_tables",
        "inventory_policies": "SELECT COUNT(*) AS n FROM project_policies",
        "inventory_constraints": "SELECT COUNT(*) AS n FROM project_constraints",
        "inventory_indexes": "SELECT COUNT(*) AS n FROM project_indexes",
        "inventory_db_functions": "SELECT COUNT(*) AS n FROM project_db_functions",
        "inventory_triggers": "SELECT COUNT(*) AS n FROM project_triggers",
        "inventory_extensions": "SELECT COUNT(*) AS n FROM project_extensions",
        "auth_users": "SELECT COUNT(*) AS n FROM project_auth_users",
        "edge_functions": "SELECT COUNT(*) AS n FROM project_edge_functions",
        "storage_buckets": "SELECT COUNT(*) AS n FROM project_storage_buckets",
        "unified_logs": "SELECT COUNT(*) AS n FROM project_logs",
        "drift_events": "SELECT COUNT(*) AS n FROM project_drift_events",
        "management_actions": "SELECT COUNT(*) AS n FROM management_actions",
        "open_incidents": "SELECT COUNT(*) AS n FROM incidents WHERE status='open'",
        "open_log_incidents": "SELECT COUNT(*) AS n FROM incidents WHERE status='open' AND origin='log'",
    }
    for label, sql in queries.items():
        print(f"{label}=", conn.execute(sql).fetchone()["n"])
PY

echo; echo "===== NGINX ====="; nginx -t
if [[ -f "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" ]]; then
  echo; echo "===== PUBLIC HTTPS ====="; curl -fsS "https://${DOMAIN}/healthz"; echo
else
  echo; echo "[INFO] TLS certificate not present; public HTTPS check skipped"
fi

echo; echo "===== RECENT WEB LOG ====="; journalctl -u supcloud-web --no-pager -n 20
echo; echo "===== RECENT WORKER LOG ====="; journalctl -u supcloud-worker --no-pager -n 40
