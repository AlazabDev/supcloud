from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .config import get_settings
from .control_plane_repository import (
    complete_sync_job,
    connection_id_for_account,
    enqueue_sync_job,
    get_connection,
    get_project_control_plane,
    list_managed_projects,
    mark_connection_sync,
    project_runtime_credential,
    replace_project_inventory,
    retry_or_fail_sync_job,
    sync_connection_catalog,
)
from .integrations.supabase_auth_admin import SupabaseAuthAdminClient, SupabaseAuthAdminError
from .integrations.supabase_management import SupabaseManagementClient, SupabaseManagementError
from .management_actions import validate_management_payload
from .operations_repository import (
    complete_management_action,
    fail_management_action,
    get_management_action,
    mark_management_action_running,
    replace_extended_inventory,
    upsert_project_logs,
)
from .sanitization import sanitize_config

logger = logging.getLogger(__name__)

TABLES_SQL = """
SELECT
  n.nspname AS schema_name,
  c.relname AS table_name,
  c.relkind::text AS relation_kind,
  GREATEST(c.reltuples::bigint,0) AS estimated_rows,
  CASE WHEN c.relkind='v' THEN 0 ELSE pg_total_relation_size(c.oid)::bigint END AS total_bytes,
  c.relrowsecurity AS rls_enabled
FROM pg_class c
JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE c.relkind IN ('r','p','v','m')
  AND n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
  AND n.nspname NOT LIKE 'pg_temp_%'
ORDER BY n.nspname,c.relname
""".strip()

COLUMNS_SQL = """
SELECT
  table_schema AS schema_name,
  table_name,
  column_name,
  data_type,
  is_nullable,
  column_default,
  ordinal_position
FROM information_schema.columns
WHERE table_schema NOT IN ('pg_catalog','information_schema')
ORDER BY table_schema,table_name,ordinal_position
""".strip()

REALTIME_TABLES_SQL = """
SELECT
  pubname AS publication_name,
  schemaname AS schema_name,
  tablename AS table_name
FROM pg_publication_tables
ORDER BY pubname,schemaname,tablename
""".strip()

POLICIES_SQL = """
SELECT
  schemaname AS schema_name,
  tablename AS table_name,
  policyname AS policy_name,
  permissive,
  roles,
  cmd AS command,
  qual AS using_expression,
  with_check AS check_expression
FROM pg_policies
ORDER BY schemaname,tablename,policyname
""".strip()

CONSTRAINTS_SQL = """
SELECT
  n.nspname AS schema_name,
  c.relname AS table_name,
  con.conname AS constraint_name,
  CASE con.contype
    WHEN 'p' THEN 'PRIMARY KEY'
    WHEN 'f' THEN 'FOREIGN KEY'
    WHEN 'u' THEN 'UNIQUE'
    WHEN 'c' THEN 'CHECK'
    WHEN 'x' THEN 'EXCLUSION'
    ELSE con.contype::text
  END AS constraint_type,
  pg_get_constraintdef(con.oid, true) AS definition,
  rn.nspname AS referenced_schema,
  rc.relname AS referenced_table,
  con.convalidated AS validated
FROM pg_constraint con
JOIN pg_class c ON c.oid=con.conrelid
JOIN pg_namespace n ON n.oid=c.relnamespace
LEFT JOIN pg_class rc ON rc.oid=con.confrelid
LEFT JOIN pg_namespace rn ON rn.oid=rc.relnamespace
WHERE n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
ORDER BY n.nspname,c.relname,con.conname
""".strip()

INDEXES_SQL = """
SELECT
  ns.nspname AS schema_name,
  tbl.relname AS table_name,
  idx.relname AS index_name,
  i.indisunique AS is_unique,
  i.indisprimary AS is_primary,
  pg_get_indexdef(i.indexrelid) AS definition
FROM pg_index i
JOIN pg_class idx ON idx.oid=i.indexrelid
JOIN pg_class tbl ON tbl.oid=i.indrelid
JOIN pg_namespace ns ON ns.oid=tbl.relnamespace
WHERE ns.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
ORDER BY ns.nspname,tbl.relname,idx.relname
""".strip()

FUNCTIONS_SQL = """
SELECT
  n.nspname AS schema_name,
  p.proname AS function_name,
  pg_get_function_identity_arguments(p.oid) AS identity_arguments,
  pg_get_function_result(p.oid) AS result_type,
  l.lanname AS language,
  CASE p.prokind WHEN 'a' THEN 'aggregate' WHEN 'p' THEN 'procedure' WHEN 'w' THEN 'window' ELSE 'function' END AS function_kind,
  CASE p.provolatile WHEN 'i' THEN 'immutable' WHEN 's' THEN 'stable' ELSE 'volatile' END AS volatility,
  p.prosecdef AS security_definer,
  CASE WHEN p.prokind='a' THEN NULL ELSE pg_get_functiondef(p.oid) END AS definition
FROM pg_proc p
JOIN pg_namespace n ON n.oid=p.pronamespace
JOIN pg_language l ON l.oid=p.prolang
WHERE n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
  AND n.nspname NOT LIKE 'pg_temp_%'
ORDER BY n.nspname,p.proname,identity_arguments
""".strip()

TRIGGERS_SQL = """
SELECT
  n.nspname AS schema_name,
  c.relname AS table_name,
  t.tgname AS trigger_name,
  t.tgenabled::text AS enabled,
  pg_get_triggerdef(t.oid, true) AS definition
FROM pg_trigger t
JOIN pg_class c ON c.oid=t.tgrelid
JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE NOT t.tgisinternal
  AND n.nspname NOT IN ('pg_catalog','information_schema','pg_toast')
ORDER BY n.nspname,c.relname,t.tgname
""".strip()

EXTENSIONS_SQL = """
SELECT
  e.extname AS extension_name,
  n.nspname AS schema_name,
  e.extversion AS version
FROM pg_extension e
LEFT JOIN pg_namespace n ON n.oid=e.extnamespace
ORDER BY e.extname
""".strip()

LOGS_SQL_TEMPLATE = """
SELECT id,timestamp,event_message,severity_text,source,log_attributes
FROM logs
ORDER BY timestamp DESC
LIMIT {limit}
""".strip()


def _optional(label: str, fn: Callable[[], Any], default: Any) -> Any:
    try:
        return fn()
    except SupabaseManagementError as exc:
        logger.warning("Optional Supabase inventory section %s failed: %s", label, exc)
        if isinstance(default, dict):
            return {"_sync_error": str(exc), "_http_status": exc.status_code}
        return default


def _client_for_connection(connection_id: int) -> SupabaseManagementClient:
    connection = get_connection(connection_id, include_secret=True)
    if not connection or not connection.get("access_token"):
        raise RuntimeError("Supabase connection or access token is missing")
    return SupabaseManagementClient(str(connection["access_token"]))


def sync_connection(connection_id: int) -> dict[str, Any]:
    client = _client_for_connection(connection_id)
    try:
        organizations = client.list_organizations()
        project_map: dict[str, dict[str, Any]] = {}
        for raw_project in client.list_projects():
            project = client.normalize_project(raw_project)
            ref = str(project.get("ref") or "")
            if ref:
                project_map[ref] = project
        for organization in organizations:
            slug = str(organization.get("slug") or "").strip()
            if not slug:
                continue
            try:
                for raw_project in client.list_projects_for_organization(slug):
                    project = client.normalize_project(raw_project, organization_slug=slug)
                    ref = str(project.get("ref") or "")
                    if ref:
                        project_map[ref] = {**project, **project_map.get(ref, {})}
                        project_map[ref]["organization_slug"] = project.get("organization_slug") or project_map[ref].get("organization_slug")
            except SupabaseManagementError as exc:
                logger.warning("Organization project discovery failed for %s: %s", slug, exc)
        result = sync_connection_catalog(connection_id, organizations, list(project_map.values()))
        queued_inventory = 0
        for project in list_managed_projects(connection_id):
            if enqueue_sync_job(
                "project_inventory",
                connection_id=connection_id,
                account_id=int(project["id"]),
                trigger_source="account_sync",
            ):
                queued_inventory += 1
        result["inventory_jobs_queued"] = queued_inventory
        return result
    except Exception as exc:
        mark_connection_sync(connection_id, status="fail", error=str(exc)[:4000])
        raise


def sync_project_inventory(account_id: int) -> dict[str, Any]:
    project = get_project_control_plane(account_id)
    if not project:
        raise RuntimeError(f"Project account {account_id} not found")
    ref = str(project.get("project_ref") or "").strip()
    if not ref:
        raise RuntimeError("Project ref is missing")
    connection_id = connection_id_for_account(account_id)
    if connection_id is None:
        raise RuntimeError("Project is not linked to a Supabase account connection")
    client = _client_for_connection(connection_id)

    tables = client.read_only_query(ref, TABLES_SQL)
    columns = client.read_only_query(ref, COLUMNS_SQL)
    policies = client.read_only_query(ref, POLICIES_SQL)
    realtime_tables = _optional("realtime_publications", lambda: client.read_only_query(ref, REALTIME_TABLES_SQL), [])
    constraints = _optional("constraints", lambda: client.read_only_query(ref, CONSTRAINTS_SQL), [])
    indexes = _optional("indexes", lambda: client.read_only_query(ref, INDEXES_SQL), [])
    db_functions = _optional("db_functions", lambda: client.read_only_query(ref, FUNCTIONS_SQL), [])
    triggers = _optional("triggers", lambda: client.read_only_query(ref, TRIGGERS_SQL), [])
    extensions = _optional("extensions", lambda: client.read_only_query(ref, EXTENSIONS_SQL), [])

    edge_functions = _optional("edge_functions", lambda: client.list_edge_functions(ref), [])
    api_keys = _optional("api_keys", lambda: client.list_project_api_keys(ref), [])
    storage_buckets = _optional("storage_buckets", lambda: client.list_storage_buckets(ref), [])
    auth_config = sanitize_config(_optional("auth_config", lambda: client.get_auth_config(ref), {}))
    realtime_config = sanitize_config(_optional("realtime_config", lambda: client.get_realtime_config(ref), {}))
    storage_config = sanitize_config(_optional("storage_config", lambda: client.get_storage_config(ref), {}))

    auth_users: list[dict[str, Any]] = []
    runtime_credential = project_runtime_credential(account_id)
    if runtime_credential and runtime_credential.get("secret_key"):
        try:
            auth_users = SupabaseAuthAdminClient(
                str(runtime_credential["project_url"]),
                str(runtime_credential["secret_key"]),
            ).list_users()
        except SupabaseAuthAdminError as exc:
            auth_config["_user_sync_error"] = str(exc)
    else:
        auth_config["_user_sync_error"] = "No project secret/service-role key stored in SupCloud"

    replace_project_inventory(
        account_id,
        tables=tables,
        columns=columns,
        policies=policies,
        realtime_tables=realtime_tables,
        auth_users=auth_users,
        api_keys=api_keys,
        edge_functions=edge_functions,
        auth_config=auth_config,
        realtime_config=realtime_config,
        storage_config=storage_config,
    )

    service_config_state = [{
        "resource": "service_configs",
        "auth_config": auth_config,
        "realtime_config": realtime_config,
        "storage_config": storage_config,
    }]
    drift = replace_extended_inventory(
        account_id,
        constraints=constraints,
        indexes=indexes,
        db_functions=db_functions,
        triggers=triggers,
        extensions=extensions,
        storage_buckets=storage_buckets,
        drift_resources={
            "tables": tables,
            "columns": columns,
            "policies": policies,
            "realtime_tables": realtime_tables,
            "constraints": constraints,
            "indexes": indexes,
            "db_functions": db_functions,
            "triggers": triggers,
            "extensions": extensions,
            "storage_buckets": storage_buckets,
            "edge_functions": edge_functions,
            "service_configs": service_config_state,
        },
    )

    logs_queued = enqueue_sync_job(
        "project_logs",
        connection_id=connection_id,
        account_id=account_id,
        trigger_source="inventory_sync",
    )
    drift_changes = sum(v.get("added", 0) + v.get("removed", 0) + v.get("changed", 0) for v in drift.values())
    return {
        "tables": len(tables),
        "columns": len(columns),
        "policies": len(policies),
        "realtime_tables": len(realtime_tables),
        "constraints": len(constraints),
        "indexes": len(indexes),
        "db_functions": len(db_functions),
        "triggers": len(triggers),
        "extensions": len(extensions),
        "storage_buckets": len(storage_buckets),
        "auth_users": len(auth_users),
        "api_keys": len(api_keys),
        "edge_functions": len(edge_functions),
        "drift_changes": drift_changes,
        "logs_queued": logs_queued,
    }


def sync_project_logs(account_id: int) -> dict[str, int]:
    settings = get_settings()
    project = get_project_control_plane(account_id)
    if not project:
        raise RuntimeError(f"Project account {account_id} not found")
    ref = str(project.get("project_ref") or "").strip()
    if not ref:
        raise RuntimeError("Project ref is missing")
    connection_id = connection_id_for_account(account_id)
    if connection_id is None:
        raise RuntimeError("Project is not linked to a Supabase account connection")
    client = _client_for_connection(connection_id)
    end = datetime.now(timezone.utc).replace(microsecond=0)
    start = end - timedelta(minutes=settings.logs_lookback_minutes)
    rows = client.query_logs(
        ref,
        sql=LOGS_SQL_TEMPLATE.format(limit=settings.logs_limit),
        iso_timestamp_start=start.isoformat().replace("+00:00", "Z"),
        iso_timestamp_end=end.isoformat().replace("+00:00", "Z"),
    )
    return upsert_project_logs(account_id, rows, quiet_minutes=settings.log_incident_quiet_minutes)


def execute_management_action(action_id: int) -> dict[str, Any]:
    settings = get_settings()
    if not settings.management_writes_enabled:
        raise RuntimeError("Management write actions are disabled by SUPCLOUD_MANAGEMENT_WRITES_ENABLED")
    action = get_management_action(action_id)
    if not action:
        raise RuntimeError("Management action not found")
    if action.get("status") == "done":
        return dict(action.get("result") or {})
    if not mark_management_action_running(action_id):
        raise RuntimeError("Management action is not executable in its current state")

    project = get_project_control_plane(int(action["account_id"]))
    if not project or not project.get("project_ref"):
        fail_management_action(action_id, "Project ref is missing")
        raise RuntimeError("Project ref is missing")
    ref = str(project["project_ref"])
    client = _client_for_connection(int(action["connection_id"]))
    action_type = str(action["action_type"])
    payload = validate_management_payload(action_type, dict(action.get("payload") or {}))
    try:
        if action_type == "update_auth_config":
            result = client.update_auth_config(ref, payload)
        elif action_type == "update_realtime_config":
            result = client.update_realtime_config(ref, payload)
        elif action_type == "update_storage_config":
            result = client.update_storage_config(ref, payload)
        elif action_type == "update_edge_function_settings":
            slug = str(payload.pop("function_slug"))
            result = client.update_edge_function_settings(
                ref,
                slug,
                name=payload.get("name"),
                verify_jwt=payload.get("verify_jwt"),
            )
        else:
            raise RuntimeError(f"Unsupported management action: {action_type}")
        complete_management_action(action_id, sanitize_config(result))
        enqueue_sync_job(
            "project_inventory",
            connection_id=int(action["connection_id"]),
            account_id=int(action["account_id"]),
            trigger_source="management_action",
        )
        return sanitize_config(result)
    except Exception as exc:
        fail_management_action(action_id, str(exc))
        raise


def process_sync_job(job: dict[str, Any]) -> None:
    job_id = int(job["id"])
    try:
        if job["job_type"] == "account_sync":
            result = sync_connection(int(job["connection_id"]))
        elif job["job_type"] == "project_inventory":
            result = sync_project_inventory(int(job["account_id"]))
        elif job["job_type"] == "project_logs":
            result = sync_project_logs(int(job["account_id"]))
        elif job["job_type"] == "management_action":
            payload = dict(job.get("payload") or {})
            action_id = int(payload.get("action_id") or 0)
            if not action_id:
                raise RuntimeError("management_action sync job requires action_id")
            result = execute_management_action(action_id)
        else:
            raise RuntimeError(f"Unsupported sync job type: {job['job_type']}")
        complete_sync_job(job_id)
        logger.info("Sync job %s completed: %s", job_id, result)
    except Exception as exc:
        logger.exception("Sync job %s failed", job_id)
        state = retry_or_fail_sync_job(job_id, str(exc), delay_minutes=5)
        logger.info("Sync job %s moved to %s", job_id, state)
