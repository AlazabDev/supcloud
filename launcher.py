"""Compatibility launcher.

Production uses systemd units under config/systemd. This module is kept only for
manual recovery and starts the web and worker processes without duplicating the
systemd scheduler timers.
"""
from __future__ import annotations

import signal
import subprocess
import sys

BASE_DIR = "/var/www/apps/supcloud"
PYTHON = f"{BASE_DIR}/venv/bin/python"
GUNICORN = f"{BASE_DIR}/venv/bin/gunicorn"


def main() -> int:
    web = subprocess.Popen([GUNICORN, "--workers", "2", "--threads", "4", "--timeout", "60", "--bind", "127.0.0.1:8096", "app:app"], cwd=BASE_DIR)
    worker = subprocess.Popen([PYTHON, "-m", "supcloud.worker"], cwd=BASE_DIR)

    def stop(_signum, _frame):
        web.terminate(); worker.terminate()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    code = web.wait()
    worker.terminate()
    worker.wait(timeout=20)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
