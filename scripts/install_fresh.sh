#!/usr/bin/env bash
# Fresh install / reprovision on Ubuntu 24.04, without requiring a previous SupCloud directory.
set -euo pipefail
if (( EUID != 0 )); then echo 'Run as root' >&2; exit 1; fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ -f "$ROOT/config/nginx/supcloud.alazab.com.bootstrap.nginx" ]] || { echo 'Incomplete release' >&2; exit 1; }
[[ -f "$ROOT/config/systemd/supcloud-web.service" ]] || { echo 'Missing systemd configuration' >&2; exit 1; }
cd "$ROOT"
bash scripts/deploy.sh "$@"
