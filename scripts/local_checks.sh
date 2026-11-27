#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash -n scripts/*.sh az.sh
python3 -m compileall -q supcloud scripts app.py
python3 -m unittest discover -s tests -q
