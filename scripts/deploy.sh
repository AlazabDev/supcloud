#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/var/www/apps/supcloud"
ENV_FILE="/etc/supcloud/supcloud.env"
BACKUP_DIR="/var/backups/supcloud"
APP_USER="supcloud"
DOMAIN="supcloud.alazab.com"
INTERNAL_PORT="8096"
UPGRADE=false
NO_TLS=false
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_DIR="$(dirname "$SCRIPT_DIR")"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
ok(){ echo -e "${GREEN}✓${NC} $*"; }
info(){ echo -e "${BLUE}ℹ${NC} $*"; }
warn(){ echo -e "${YELLOW}⚠${NC} $*"; }
die(){ echo -e "${RED}✗${NC} $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --upgrade) UPGRADE=true; shift ;;
    --no-tls) NO_TLS=true; shift ;;
    --domain) [[ $# -ge 2 ]] || die "--domain يحتاج قيمة"; DOMAIN="$2"; shift 2 ;;
    *) die "خيار غير معروف: $1" ;;
  esac
done

[[ ${EUID:-$(id -u)} -eq 0 ]] || die "شغّل كـ root"

echo "============================================================"
echo " SupCloud Control Plane — $(cat "$SOURCE_DIR/VERSION" 2>/dev/null || echo 5.1.0)"
echo " mode: $([ "$UPGRADE" = true ] && echo upgrade || echo deploy)"
echo " domain: $DOMAIN"
echo "============================================================"

info "[1/9] System packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
  python3 python3-venv python3-pip postgresql postgresql-client \
  nginx certbot python3-certbot-nginx rsync curl openssl >/dev/null
ok "packages ready"

info "[2/9] User and directories"
useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER" 2>/dev/null || true
mkdir -p "$APP_DIR" /etc/supcloud "$BACKUP_DIR"
chown root:"$APP_USER" /etc/supcloud
chmod 750 /etc/supcloud
chown -R "$APP_USER:$APP_USER" "$BACKUP_DIR"
chmod 750 "$BACKUP_DIR"
ok "directories ready"

info "[3/9] Application files"
if [[ "$(readlink -f "$SOURCE_DIR")" != "$(readlink -f "$APP_DIR")" ]]; then
  rsync -a \
    --exclude='.env' --exclude='.env.*' --exclude='*.db' --exclude='*.sqlite' --exclude='backup/' \
    --exclude='venv/' --exclude='__pycache__/' --exclude='.git/' \
    "$SOURCE_DIR/" "$APP_DIR/"
else
  info "SOURCE_DIR == APP_DIR; file copy skipped"
fi
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
cd "$APP_DIR"
chmod +x "$APP_DIR"/scripts/*.sh "$APP_DIR/az.sh" 2>/dev/null || true
ok "application files ready"

info "[4/9] PostgreSQL"
systemctl is-active --quiet postgresql || systemctl start postgresql
bash "$APP_DIR/scripts/01_prepare_postgres.sh"
PG_PORT="$(runuser -u postgres -- psql -Atqc 'SHOW port' postgres | head -n1)"
[[ "$PG_PORT" =~ ^[0-9]+$ ]] || die "تعذر اكتشاف PostgreSQL port"
ok "PostgreSQL ready on port $PG_PORT"

info "[5/9] Python environment"
[[ -d "$APP_DIR/venv" ]] || runuser -u "$APP_USER" -- python3 -m venv "$APP_DIR/venv"
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/pip" install --quiet --upgrade pip wheel
REQ_FILE="$APP_DIR/requirements.lock"
[[ -s "$REQ_FILE" ]] || REQ_FILE="$APP_DIR/requirements.txt"
[[ -s "$REQ_FILE" ]] || die "requirements file missing"
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/pip" install --quiet -r "$REQ_FILE"
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" -m pip check
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" -m compileall -q "$APP_DIR/supcloud" "$APP_DIR/app.py"
ok "Python dependencies ready"

info "[6/9] Environment"
if [[ ! -f "$ENV_FILE" ]]; then
  if [[ -s "$SOURCE_DIR/.env" ]]; then
    install -o root -g "$APP_USER" -m 0640 "$SOURCE_DIR/.env" "$ENV_FILE"
    ok "original supplied environment restored byte-for-byte"
  else
    cp "$APP_DIR/.env.example" "$ENV_FILE"
    SECRET_KEY="$(openssl rand -hex 48)"
  METRICS_TOKEN="$(openssl rand -hex 32)"
  DB_PASS="$(openssl rand -hex 20)"
  FERNET_KEY="$(runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" -m supcloud.cli generate-encryption-key)"
  sed -i \
    -e "s|CHANGE_ME_openssl_rand_hex_48|$SECRET_KEY|g" \
    -e "s|CHANGE_ME_openssl_rand_hex_32|$METRICS_TOKEN|g" \
    -e "s|CHANGE_ME_Fernet_generate_key|$FERNET_KEY|g" \
    -e "s|CHANGE_ME_DB_PASSWORD|$DB_PASS|g" \
    "$ENV_FILE"
    ok "new environment generated"
  fi
else
  ok "existing environment preserved"
fi

# Normalize local SupCloud DB port to the actual PostgreSQL cluster port.
python3 - "$ENV_FILE" "$PG_PORT" <<'PY'
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import sys
p=Path(sys.argv[1]); port=int(sys.argv[2]); lines=p.read_text().splitlines(); out=[]
for line in lines:
    if line.startswith('SUPCLOUD_DATABASE_URL='):
        raw=line.split('=',1)[1].strip().strip('"').strip("'")
        u=urlsplit(raw)
        if (u.hostname or '') in {'127.0.0.1','localhost'} and (u.username or '')=='supcloud':
            auth=''
            if u.username:
                auth=u.username
                if u.password is not None: auth += ':' + u.password
                auth += '@'
            host=u.hostname or '127.0.0.1'
            netloc=f'{auth}{host}:{port}'
            raw=urlunsplit((u.scheme,netloc,u.path,u.query,u.fragment))
            line='SUPCLOUD_DATABASE_URL='+raw
    out.append(line)
p.write_text('\n'.join(out)+'\n')
PY

chown root:"$APP_USER" "$ENV_FILE"
chmod 640 "$ENV_FILE"
runuser -u "$APP_USER" -- test -r "$ENV_FILE" || die "$APP_USER cannot read $ENV_FILE"

# Synchronize local PostgreSQL role password with the URL stored in the environment.
DB_INFO="$(python3 - "$ENV_FILE" <<'PY'
from pathlib import Path
from urllib.parse import urlsplit, unquote
import sys
for raw in Path(sys.argv[1]).read_text().splitlines():
    if raw.startswith('SUPCLOUD_DATABASE_URL='):
        value=raw.split('=',1)[1].strip().strip('"').strip("'")
        u=urlsplit(value)
        print(u.hostname or '')
        print(unquote(u.username or ''))
        print(unquote(u.password or ''))
        print((u.path or '').lstrip('/'))
        break
else:
    raise SystemExit(1)
PY
)" || die "SUPCLOUD_DATABASE_URL invalid"
mapfile -t DB_PARTS <<<"$DB_INFO"
if [[ "${DB_PARTS[0]:-}" =~ ^(127\.0\.0\.1|localhost)$ ]] && [[ "${DB_PARTS[1]:-}" == "supcloud" ]] && [[ "${DB_PARTS[3]:-}" == "supcloud" ]] && [[ -n "${DB_PARTS[2]:-}" ]]; then
  runuser -u postgres -- psql --set=ON_ERROR_STOP=1 --dbname=postgres --set=db_password="${DB_PARTS[2]}" <<'SQL'
ALTER ROLE supcloud PASSWORD :'db_password';
SQL
fi
unset DB_INFO DB_PARTS
ok "environment and database credentials synchronized"

info "[7/9] Migrations"
ENV_RUN="$APP_DIR/scripts/run_with_env.py"
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c "cd '$APP_DIR' && exec ./venv/bin/python -m supcloud.cli migrate"
ADMIN_COUNT="$(runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c 'psql "$SUPCLOUD_DATABASE_URL" -Atqc "SELECT COUNT(*) FROM admin_users"' 2>/dev/null || echo 0)"
if [[ "$ADMIN_COUNT" == "0" ]]; then
  info "Creating initial administrator with supplied environment credentials"
  ADMIN_EMAIL="$(runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" - "$ENV_FILE" <<'PYADMIN'
import sys
from dotenv import dotenv_values
print(dotenv_values(sys.argv[1]).get('SUPCLOUD_ADMIN_EMAIL') or 'admin@alazab.com')
PYADMIN
)"
  ADMIN_PASS="$(runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" - "$ENV_FILE" <<'PYPASS'
import sys
from dotenv import dotenv_values
print(dotenv_values(sys.argv[1]).get('SUPCLOUD_ADMIN_PASSWORD') or '')
PYPASS
)"
  CREDS_FILE="/root/supcloud-admin-credentials.txt"
  if [[ -z "$ADMIN_PASS" ]]; then
    ADMIN_PASS="$(openssl rand -base64 36 | tr -d '\n')"
    info "No supplied administrator password; generated a new one"
  fi
  printf '%s' "$ADMIN_PASS" | runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c 'cd "$1"; exec ./venv/bin/python -m supcloud.cli bootstrap-admin --email "$2" --password-stdin' _ "$APP_DIR" "$ADMIN_EMAIL"
  ( umask 077; printf 'SupCloud initial administrator\nURL: https://%s/login\nEmail: %s\nPassword: %s\n' "$DOMAIN" "$ADMIN_EMAIL" "$ADMIN_PASS" > "$CREDS_FILE" )
  chmod 600 "$CREDS_FILE"
  unset ADMIN_PASS
  ok "administrator created using supplied credentials if available"
else
  ok "administrator already exists"
fi
# Restore account identifiers and legacy API keys from the supplied SQLite snapshot.
LEGACY_DB="$SOURCE_DIR/data/supcloud.db"
if [[ -s "$LEGACY_DB" ]]; then
  LEGACY_COUNT="$(runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c 'psql "$SUPCLOUD_DATABASE_URL" -Atqc "SELECT COUNT(*) FROM accounts"' 2>/dev/null || echo unavailable)"
  if [[ "$LEGACY_COUNT" == "0" ]]; then
    info "Importing supplied legacy SQLite accounts"
    install -o "$APP_USER" -g "$APP_USER" -m 0600 "$LEGACY_DB" "$APP_DIR/data/legacy-import.db"
    runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c 'cd "$1"; exec ./venv/bin/python -m supcloud.cli import-sqlite --sqlite-path "$2"' _ "$APP_DIR" "$APP_DIR/data/legacy-import.db"
    rm -f "$APP_DIR/data/legacy-import.db"
    ok "Legacy account import finished"
  else
    info "Account table non-empty or unavailable; automatic legacy import skipped"
  fi
fi
ok "migrations ready"

info "[8/9] systemd and Nginx"
cp "$APP_DIR/config/systemd/"* /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now supcloud-web.service supcloud-worker.service \
  supcloud-keepalive-enqueue.timer supcloud-control-sync-enqueue.timer supcloud-alerts.timer supcloud-cleanup.timer supcloud-backup.timer >/dev/null
cp "$APP_DIR/config/nginx/supcloud-limits.conf" /etc/nginx/conf.d/supcloud-limits.conf
NGINX_TARGET="/etc/nginx/sites-available/$DOMAIN"
if [[ "$NO_TLS" == true ]] || [[ ! -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]]; then
  sed "s/supcloud\.alazab\.com/$DOMAIN/g" "$APP_DIR/config/nginx/supcloud.alazab.com.bootstrap.nginx" > "$NGINX_TARGET"
else
  sed "s/supcloud\.alazab\.com/$DOMAIN/g" "$APP_DIR/config/nginx/supcloud.alazab.com.nginx" > "$NGINX_TARGET"
fi
ln -sfn "$NGINX_TARGET" "/etc/nginx/sites-enabled/$DOMAIN"
nginx -t
systemctl reload nginx

if [[ "$NO_TLS" == false ]]; then
  if [[ ! -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]]; then
    certbot certonly --nginx -d "$DOMAIN" --non-interactive --agree-tos --email admin@alazab.com || warn "Certbot failed; DNS may not be ready"
  fi
  if [[ -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]]; then
    sed "s/supcloud\.alazab\.com/$DOMAIN/g" "$APP_DIR/config/nginx/supcloud.alazab.com.nginx" > "$NGINX_TARGET"
    nginx -t && systemctl reload nginx
    ok "TLS active"
  fi
else
  warn "--no-tls mode: health checks work, but Secure login cookie requires HTTPS"
fi
ok "services enabled"

info "[9/9] Initial queue and validation"
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c "cd '$APP_DIR' && exec ./venv/bin/python -m supcloud.cli enqueue-all --source deploy" || true
sleep 2
HEALTH="$(curl -fsS "http://127.0.0.1:$INTERNAL_PORT/healthz" 2>/dev/null || true)"
echo "healthz: ${HEALTH:-FAILED}"
[[ "$HEALTH" == *'"ok":true'* || "$HEALTH" == *'"ok": true'* ]] || die "SupCloud health check failed. journalctl -u supcloud-web -n 80"

# Verify template endpoint contract and that unauthenticated page rendering does not return HTTP 500.
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c 'cd "$1" && exec ./venv/bin/python -m unittest discover -s tests -q' _ "$APP_DIR"
runuser -u "$APP_USER" -- "$APP_DIR/venv/bin/python" "$ENV_RUN" "$ENV_FILE" bash -c 'cd "$1" && exec ./venv/bin/python scripts/smoke_test.py' _ "$APP_DIR"
ok "SupCloud Control Plane deployment completed"
echo "verify: bash $APP_DIR/scripts/verify_deployment.sh"
