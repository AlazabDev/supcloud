#!/usr/bin/env bash
set -euo pipefail
APP_DIR="/var/www/apps/supcloud"; ENV_FILE="/etc/supcloud/supcloud.env"
cli(){ runuser -u supcloud -- bash -c "set -a; source '$ENV_FILE'; set +a; cd '$APP_DIR'; ./venv/bin/python -m supcloud.cli $*"; }
case "${1:-help}" in
 start) systemctl enable --now supcloud-web supcloud-worker supcloud-keepalive-enqueue.timer supcloud-alerts.timer supcloud-cleanup.timer supcloud-backup.timer ;;
 stop) systemctl stop supcloud-web supcloud-worker ;;
 restart) systemctl restart supcloud-web supcloud-worker ;;
 status) systemctl --no-pager --full status supcloud-web supcloud-worker || true; systemctl list-timers --all --no-pager | grep supcloud || true ;;
 logs) journalctl -u supcloud-web -u supcloud-worker -f ;;
 health) cli health; curl -fsS http://127.0.0.1:8096/healthz; echo ;;
 migrate) cli migrate ;;
 enqueue) cli "enqueue-all --source az-cli" ;;
 verify) bash "$APP_DIR/scripts/verify_deployment.sh" ;;
 *) echo "Usage: ./az.sh {start|stop|restart|status|logs|health|migrate|enqueue|verify}" ;;
esac
