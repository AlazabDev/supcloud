#!/usr/bin/env bash
set -e
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"
PYTHON="python3"
if [[ -x "$APP_DIR/venv/bin/python" ]]; then
  PYTHON="$APP_DIR/venv/bin/python"
fi
"$PYTHON" -m compileall -q supcloud tests app.py launcher.py
"$PYTHON" -m unittest discover -s tests -v
"$PYTHON" - <<'PY'
from pathlib import Path
from jinja2 import Environment
for path in Path('templates').glob('*.html'):
    Environment().parse(path.read_text())
print('Jinja templates: OK')
PY
