#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"
echo "===== SUPCLOUD PREFLIGHT ====="
test -s VERSION
test -s requirements.txt
test -s .env.example
test -s app.py
for f in scripts/*.sh az.sh; do bash -n "$f"; done
bash scripts/test.sh
find . -type d -name __pycache__ -prune -exec rm -rf {} +
echo "[OK] shell syntax"
echo "[OK] python compile + unit tests + templates"
echo "[OK] source layout"
echo "version=$(cat VERSION)"
