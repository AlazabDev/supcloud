from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from typing import Any

from cryptography.fernet import Fernet
from werkzeug.security import generate_password_hash

from .config import get_settings
from .database import check_database, close_pool
from .control_plane_repository import enqueue_due_control_plane, enqueue_sync_job, fleet_metrics, list_connections, list_managed_projects
from .import_sqlite import import_sqlite
from .migrations import apply_migrations
from .notifications import deliver_alert_events
from .operations_repository import cleanup_control_plane_data
from .repositories import (
    cleanup_old_data,
    enqueue_all,
    enqueue_due_keepalives,
    protection_report,
    sync_alerts,
    touch_heartbeat,
    upsert_admin,
)


def _json_default(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Cannot JSON serialize {type(value)!r}")


def _print(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, default=_json_default))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="SupCloud Control Plane CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate-encryption-key")
    sub.add_parser("migrate")
    admin = sub.add_parser("bootstrap-admin")
    admin.add_argument("--email", required=True)
    group = admin.add_mutually_exclusive_group(required=True)
    group.add_argument("--password")
    group.add_argument("--password-stdin", action="store_true")
    legacy = sub.add_parser("import-sqlite")
    legacy.add_argument("--sqlite-path", required=True)
    enqueue_all_parser = sub.add_parser("enqueue-all")
    enqueue_all_parser.add_argument("--source", default="manual")
    enqueue_due = sub.add_parser("enqueue-due")
    enqueue_due.add_argument("--source", default="scheduler")
    heartbeat = sub.add_parser("heartbeat")
    heartbeat.add_argument("component")
    heartbeat.add_argument("--status", default="ok")
    sub.add_parser("evaluate-alerts")
    sub.add_parser("protection-report")
    sub.add_parser("cleanup")
    sub.add_parser("health")
    sub.add_parser("fleet-report")
    sub.add_parser("connections")
    account_sync = sub.add_parser("enqueue-account-sync")
    account_sync.add_argument("--connection-id", type=int, required=True)
    inventory = sub.add_parser("enqueue-project-inventory")
    inventory.add_argument("--account-id", type=int, required=True)
    project_logs = sub.add_parser("enqueue-project-logs")
    project_logs.add_argument("--account-id", type=int, required=True)
    control_due = sub.add_parser("enqueue-control-sync")
    control_due.add_argument("--inventory-hours", type=int, default=24)
    control_due.add_argument("--source", default="control_scheduler")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "generate-encryption-key":
        print(Fernet.generate_key().decode("utf-8"))
        return 0
    try:
        get_settings()
        if args.command == "migrate":
            _print({"ok": True, "applied_versions": apply_migrations()})
        elif args.command == "bootstrap-admin":
            password = sys.stdin.read().rstrip("\n") if args.password_stdin else args.password
            if not password:
                raise RuntimeError("Admin password cannot be empty")
            upsert_admin(args.email, generate_password_hash(password, method="scrypt"))
            _print({"ok": True, "admin_email": args.email.lower()})
        elif args.command == "import-sqlite":
            _print({"ok": True, **import_sqlite(args.sqlite_path)})
        elif args.command == "enqueue-all":
            _print({"ok": True, "queued": enqueue_all(args.source)})
        elif args.command == "enqueue-due":
            queued = enqueue_due_keepalives(args.source)
            touch_heartbeat("scheduler", "ok", {"queued": queued})
            _print({"ok": True, "queued": queued})
        elif args.command == "evaluate-alerts":
            events = sync_alerts()
            result = deliver_alert_events(events)
            touch_heartbeat("alerts", "ok", {"events": len(events), **result})
            _print({"ok": True, "alerts": len(events), **result})
        elif args.command == "protection-report":
            _print({"ok": True, "projects": protection_report()})
        elif args.command == "cleanup":
            settings = get_settings()
            result = cleanup_old_data(settings.log_retention_days, settings.job_retention_days, settings.audit_retention_days)
            result.update(cleanup_control_plane_data(settings.log_retention_days, settings.job_retention_days, settings.audit_retention_days))
            touch_heartbeat("cleanup", "ok", result)
            _print({"ok": True, **result})
        elif args.command == "heartbeat":
            touch_heartbeat(args.component, args.status)
            _print({"ok": True, "component": args.component, "status": args.status})
        elif args.command == "health":
            ok = check_database()
            _print({"ok": ok})
            return 0 if ok else 1
        elif args.command == "fleet-report":
            _print({"ok": True, "metrics": fleet_metrics(), "projects": list_managed_projects()})
        elif args.command == "connections":
            _print({"ok": True, "connections": list_connections()})
        elif args.command == "enqueue-account-sync":
            queued = enqueue_sync_job("account_sync", connection_id=args.connection_id, trigger_source="cli")
            _print({"ok": True, "queued": queued, "connection_id": args.connection_id})
        elif args.command == "enqueue-project-inventory":
            projects = {int(row["id"]): row for row in list_managed_projects()}
            project = projects.get(args.account_id)
            if not project:
                raise RuntimeError("Managed project not found")
            queued = enqueue_sync_job(
                "project_inventory",
                connection_id=project.get("connection_id"),
                account_id=args.account_id,
                trigger_source="cli",
            )
            _print({"ok": True, "queued": queued, "account_id": args.account_id})
        elif args.command == "enqueue-project-logs":
            projects = {int(row["id"]): row for row in list_managed_projects()}
            project = projects.get(args.account_id)
            if not project:
                raise RuntimeError("Managed project not found")
            queued = enqueue_sync_job(
                "project_logs",
                connection_id=project.get("connection_id"),
                account_id=args.account_id,
                trigger_source="cli",
            )
            _print({"ok": True, "queued": queued, "account_id": args.account_id})
        elif args.command == "enqueue-control-sync":
            if not 1 <= args.inventory_hours <= 168:
                raise RuntimeError("inventory-hours must be between 1 and 168")
            result = enqueue_due_control_plane(inventory_hours=args.inventory_hours, trigger_source=args.source)
            touch_heartbeat("control_scheduler", "ok", result)
            _print({"ok": True, **result})
        else:
            return 2
        return 0
    finally:
        close_pool()


if __name__ == "__main__":
    raise SystemExit(main())
