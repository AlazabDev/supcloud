from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .database import check_database, db_connection

BACKUP_DIR = Path("/var/backups/supcloud")


def _systemctl_show(unit: str) -> dict[str, str]:
    try:
        proc = subprocess.run(
            ["systemctl", "show", unit, "--property=ActiveState,SubState,Result,NRestarts,ExecMainStartTimestamp,NextElapseUSecRealtime"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode != 0:
            return {"active": "unknown", "sub": "unknown"}
        values: dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key] = value
        return {
            "active": values.get("ActiveState", "unknown"),
            "sub": values.get("SubState", "unknown"),
            "result": values.get("Result", "unknown"),
            "restarts": values.get("NRestarts", "0"),
            "started_at": values.get("ExecMainStartTimestamp", ""),
            "next_run": values.get("NextElapseUSecRealtime", ""),
        }
    except Exception:
        return {"active": "unknown", "sub": "unknown"}


def _heartbeat(component: str) -> dict[str, Any] | None:
    try:
        with db_connection() as conn:
            row = conn.execute("SELECT * FROM runtime_heartbeats WHERE component = %s", (component,)).fetchone()
        return None if row is None else dict(row)
    except Exception:
        return None


def latest_backup() -> dict[str, Any]:
    try:
        files = sorted(BACKUP_DIR.glob("supcloud_*.dump"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            return {"status": "missing", "file": None, "created_at": None, "size_bytes": 0}
        p = files[0]
        return {
            "status": "ok",
            "file": p.name,
            "created_at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc),
            "size_bytes": p.stat().st_size,
        }
    except Exception as exc:
        return {"status": "unknown", "file": None, "created_at": None, "size_bytes": 0, "error": str(exc)}


def database_runtime() -> dict[str, Any]:
    if not check_database():
        return {"status": "down", "version": None}
    try:
        with db_connection() as conn:
            row = conn.execute("SELECT version() AS version, current_database() AS database, current_user AS db_user").fetchone()
        version = str(row["version"]).split(" on ", 1)[0]
        return {"status": "ok", "version": version, "database": row["database"], "user": row["db_user"]}
    except Exception as exc:
        return {"status": "degraded", "version": None, "error": str(exc)}


def runtime_snapshot() -> dict[str, Any]:
    return {
        "database": database_runtime(),
        "web": _systemctl_show("supcloud-web.service"),
        "worker": {**_systemctl_show("supcloud-worker.service"), "heartbeat": _heartbeat("worker")},
        "scheduler": {**_systemctl_show("supcloud-keepalive-enqueue.timer"), "heartbeat": _heartbeat("scheduler")},
        "alerts": {**_systemctl_show("supcloud-alerts.timer"), "heartbeat": _heartbeat("alerts")},
        "cleanup": {**_systemctl_show("supcloud-cleanup.timer"), "heartbeat": _heartbeat("cleanup")},
        "backup_timer": _systemctl_show("supcloud-backup.timer"),
        "backup": latest_backup(),
    }
