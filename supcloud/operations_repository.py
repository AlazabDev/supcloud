from __future__ import annotations

import hashlib
from typing import Any

from psycopg.types.json import Jsonb

from .database import db_connection
from .inventory_state import build_resource_map, diff_resource_maps, fingerprint_resource_map
from .log_incidents import classify_log_incident

RESOURCE_KEYS: dict[str, tuple[str, ...]] = {
    "tables": ("schema_name", "table_name"),
    "columns": ("schema_name", "table_name", "column_name"),
    "policies": ("schema_name", "table_name", "policy_name"),
    "realtime_tables": ("publication_name", "schema_name", "table_name"),
    "constraints": ("schema_name", "table_name", "constraint_name"),
    "indexes": ("schema_name", "index_name"),
    "db_functions": ("schema_name", "function_name", "identity_arguments"),
    "triggers": ("schema_name", "table_name", "trigger_name"),
    "extensions": ("extension_name",),
    "storage_buckets": ("id", "name"),
    "edge_functions": ("slug",),
    "service_configs": ("resource",),
}


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "t", "yes", "on"}
    return False


def _remote_timestamp(value: Any) -> Any:
    return value if isinstance(value, str) else None


def _record_resource_state(conn, account_id: int, resource_type: str, rows: list[dict[str, Any]]) -> dict[str, int]:
    key_fields = RESOURCE_KEYS[resource_type]
    current_map = build_resource_map(rows, key_fields)
    current_fingerprint = fingerprint_resource_map(current_map)
    previous = conn.execute(
        "SELECT fingerprint,resource_map FROM project_resource_state WHERE account_id=%s AND resource_type=%s",
        (account_id, resource_type),
    ).fetchone()
    diff = {"added_count": 0, "removed_count": 0, "changed_count": 0}
    if previous:
        previous_map = dict(previous.get("resource_map") or {})
        diff = diff_resource_maps(previous_map, current_map)
        if diff["added_count"] or diff["removed_count"] or diff["changed_count"]:
            conn.execute(
                """
                INSERT INTO project_drift_events(
                    account_id,resource_type,old_fingerprint,new_fingerprint,
                    added_count,removed_count,changed_count,details
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (
                    account_id,
                    resource_type,
                    previous.get("fingerprint"),
                    current_fingerprint,
                    diff["added_count"],
                    diff["removed_count"],
                    diff["changed_count"],
                    Jsonb(diff),
                ),
            )
    conn.execute(
        """
        INSERT INTO project_resource_state(account_id,resource_type,fingerprint,item_count,resource_map,last_synced_at)
        VALUES (%s,%s,%s,%s,%s,NOW())
        ON CONFLICT(account_id,resource_type) DO UPDATE SET
            fingerprint=EXCLUDED.fingerprint,
            item_count=EXCLUDED.item_count,
            resource_map=EXCLUDED.resource_map,
            last_synced_at=NOW()
        """,
        (account_id, resource_type, current_fingerprint, len(current_map), Jsonb(current_map)),
    )
    return {
        "added": int(diff.get("added_count", 0)),
        "removed": int(diff.get("removed_count", 0)),
        "changed": int(diff.get("changed_count", 0)),
    }


def replace_extended_inventory(
    account_id: int,
    *,
    constraints: list[dict[str, Any]],
    indexes: list[dict[str, Any]],
    db_functions: list[dict[str, Any]],
    triggers: list[dict[str, Any]],
    extensions: list[dict[str, Any]],
    storage_buckets: list[dict[str, Any]],
    drift_resources: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, int]]:
    drift: dict[str, dict[str, int]] = {}
    with db_connection() as conn:
        with conn.transaction():
            for resource_type, rows in drift_resources.items():
                if resource_type in RESOURCE_KEYS:
                    drift[resource_type] = _record_resource_state(conn, account_id, resource_type, rows)

            for table in (
                "project_constraints",
                "project_indexes",
                "project_db_functions",
                "project_triggers",
                "project_extensions",
                "project_storage_buckets",
            ):
                conn.execute(f"DELETE FROM {table} WHERE account_id=%s", (account_id,))

            for item in constraints:
                conn.execute(
                    """
                    INSERT INTO project_constraints(
                        account_id,schema_name,table_name,constraint_name,constraint_type,definition,
                        referenced_schema,referenced_table,validated,metadata
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,item.get("schema_name"),item.get("table_name"),item.get("constraint_name"),
                        item.get("constraint_type"),item.get("definition"),item.get("referenced_schema"),
                        item.get("referenced_table"),_truthy(item.get("validated")),Jsonb(item),
                    ),
                )

            for item in indexes:
                conn.execute(
                    """
                    INSERT INTO project_indexes(account_id,schema_name,table_name,index_name,is_unique,is_primary,definition,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,item.get("schema_name"),item.get("table_name"),item.get("index_name"),
                        _truthy(item.get("is_unique")),_truthy(item.get("is_primary")),item.get("definition"),Jsonb(item),
                    ),
                )

            for item in db_functions:
                conn.execute(
                    """
                    INSERT INTO project_db_functions(
                        account_id,schema_name,function_name,identity_arguments,result_type,language,
                        function_kind,volatility,security_definer,definition,metadata
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,item.get("schema_name"),item.get("function_name"),item.get("identity_arguments") or "",
                        item.get("result_type"),item.get("language"),item.get("function_kind"),item.get("volatility"),
                        _truthy(item.get("security_definer")),item.get("definition"),Jsonb(item),
                    ),
                )

            for item in triggers:
                conn.execute(
                    """
                    INSERT INTO project_triggers(account_id,schema_name,table_name,trigger_name,enabled,definition,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,item.get("schema_name"),item.get("table_name"),item.get("trigger_name"),
                        item.get("enabled"),item.get("definition"),Jsonb(item),
                    ),
                )

            for item in extensions:
                conn.execute(
                    """
                    INSERT INTO project_extensions(account_id,extension_name,schema_name,version,metadata)
                    VALUES (%s,%s,%s,%s,%s)
                    """,
                    (account_id,item.get("extension_name"),item.get("schema_name"),item.get("version"),Jsonb(item)),
                )

            for item in storage_buckets:
                bucket_id = str(item.get("id") or item.get("name") or "").strip()
                if not bucket_id:
                    continue
                conn.execute(
                    """
                    INSERT INTO project_storage_buckets(
                        account_id,bucket_id,name,owner,is_public,file_size_limit,allowed_mime_types,
                        created_at_remote,updated_at_remote,metadata
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,bucket_id,str(item.get("name") or bucket_id),item.get("owner"),
                        _truthy(item.get("public")),item.get("file_size_limit"),Jsonb(item.get("allowed_mime_types") or []),
                        _remote_timestamp(item.get("created_at")),_remote_timestamp(item.get("updated_at")),Jsonb(item),
                    ),
                )

            conn.execute(
                """
                UPDATE project_inventory_summary SET
                    constraint_count=%s,index_count=%s,db_function_count=%s,trigger_count=%s,
                    extension_count=%s,storage_bucket_count=%s,last_synced_at=NOW()
                WHERE account_id=%s
                """,
                (
                    len(constraints),len(indexes),len(db_functions),len(triggers),
                    len(extensions),len(storage_buckets),account_id,
                ),
            )
    return drift


def upsert_project_logs(account_id: int, rows: list[dict[str, Any]], *, quiet_minutes: int = 30) -> dict[str, int]:
    inserted = 0
    incidents = 0
    with db_connection() as conn:
        with conn.transaction():
            for row in rows:
                timestamp = row.get("timestamp")
                if not timestamp:
                    continue
                remote_id = str(row.get("id") or "").strip()
                if not remote_id:
                    remote_id = hashlib.sha256(
                        f"{timestamp}|{row.get('source')}|{row.get('event_message')}".encode("utf-8", "replace")
                    ).hexdigest()
                attrs = row.get("log_attributes") if isinstance(row.get("log_attributes"), dict) else {}
                saved = conn.execute(
                    """
                    INSERT INTO project_logs(account_id,remote_id,event_timestamp,source,severity,event_message,log_attributes)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(account_id,remote_id) DO UPDATE SET
                        event_timestamp=EXCLUDED.event_timestamp,source=EXCLUDED.source,severity=EXCLUDED.severity,
                        event_message=EXCLUDED.event_message,log_attributes=EXCLUDED.log_attributes,synced_at=NOW()
                    RETURNING (xmax = 0) AS was_inserted
                    """,
                    (
                        account_id,remote_id,timestamp,row.get("source"),row.get("severity_text"),
                        row.get("event_message"),Jsonb(attrs),
                    ),
                ).fetchone()
                if saved and saved.get("was_inserted"):
                    inserted += 1

                incident = classify_log_incident(row)
                if incident:
                    conn.execute(
                        """
                        INSERT INTO incidents(
                            account_id,probe_id,category,severity,status,summary,details,origin,fingerprint,source_event_id,
                            occurrence_count,first_detected_at,last_detected_at
                        ) VALUES (%s,NULL,%s,%s,'open',%s,%s,'log',%s,%s,1,%s,%s)
                        ON CONFLICT(account_id,fingerprint)
                        WHERE status='open' AND origin='log' AND fingerprint IS NOT NULL
                        DO UPDATE SET
                            severity=EXCLUDED.severity,
                            summary=EXCLUDED.summary,
                            details=EXCLUDED.details,
                            source_event_id=EXCLUDED.source_event_id,
                            occurrence_count=incidents.occurrence_count+1,
                            last_detected_at=GREATEST(incidents.last_detected_at,EXCLUDED.last_detected_at)
                        """,
                        (
                            account_id,incident["category"],incident["severity"],incident["summary"],
                            Jsonb({"source": row.get("source"), "severity": row.get("severity_text"), "attributes": attrs}),
                            incident["fingerprint"],remote_id,timestamp,timestamp,
                        ),
                    )
                    incidents += 1

            conn.execute(
                """
                UPDATE incidents SET status='resolved',resolved_at=NOW()
                WHERE account_id=%s AND origin='log' AND status='open'
                  AND last_detected_at < NOW()-(%s * INTERVAL '1 minute')
                """,
                (account_id, quiet_minutes),
            )
            count_row = conn.execute("SELECT COUNT(*)::int AS n FROM project_logs WHERE account_id=%s", (account_id,)).fetchone()
            conn.execute(
                "UPDATE project_inventory_summary SET log_count=%s WHERE account_id=%s",
                (int(count_row["n"]) if count_row else 0, account_id),
            )
    return {"received": len(rows), "inserted": inserted, "incident_matches": incidents}


def list_project_constraints(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_constraints WHERE account_id=%s ORDER BY schema_name,table_name,constraint_name", (account_id,)
        ).fetchall())


def list_project_indexes(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_indexes WHERE account_id=%s ORDER BY schema_name,table_name,index_name", (account_id,)
        ).fetchall())


def list_project_db_functions(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_db_functions WHERE account_id=%s ORDER BY schema_name,function_name,identity_arguments", (account_id,)
        ).fetchall())


def list_project_triggers(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_triggers WHERE account_id=%s ORDER BY schema_name,table_name,trigger_name", (account_id,)
        ).fetchall())


def list_project_extensions(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_extensions WHERE account_id=%s ORDER BY extension_name", (account_id,)
        ).fetchall())


def list_project_storage_buckets(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_storage_buckets WHERE account_id=%s ORDER BY name", (account_id,)
        ).fetchall())


def list_project_logs(account_id: int, *, limit: int = 250, source: str | None = None) -> list[dict[str, Any]]:
    with db_connection() as conn:
        if source:
            return list(conn.execute(
                "SELECT * FROM project_logs WHERE account_id=%s AND source=%s ORDER BY event_timestamp DESC LIMIT %s",
                (account_id, source, limit),
            ).fetchall())
        return list(conn.execute(
            "SELECT * FROM project_logs WHERE account_id=%s ORDER BY event_timestamp DESC LIMIT %s", (account_id, limit)
        ).fetchall())


def list_drift_events(account_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_drift_events WHERE account_id=%s ORDER BY detected_at DESC LIMIT %s", (account_id, limit)
        ).fetchall())


def create_management_action(
    *,
    connection_id: int,
    account_id: int,
    action_type: str,
    requested_by: str,
    payload: dict[str, Any],
) -> int:
    with db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO management_actions(connection_id,account_id,action_type,requested_by,payload)
            VALUES (%s,%s,%s,%s,%s) RETURNING id
            """,
            (connection_id, account_id, action_type, requested_by, Jsonb(payload)),
        ).fetchone()
    return int(row["id"])


def get_management_action(action_id: int) -> dict[str, Any] | None:
    with db_connection() as conn:
        row = conn.execute("SELECT * FROM management_actions WHERE id=%s", (action_id,)).fetchone()
    return dict(row) if row else None


def mark_management_action_running(action_id: int) -> bool:
    with db_connection() as conn:
        row = conn.execute(
            "UPDATE management_actions SET status='running',started_at=NOW(),error=NULL WHERE id=%s AND status IN ('pending','failed') RETURNING id",
            (action_id,),
        ).fetchone()
    return row is not None


def complete_management_action(action_id: int, result: dict[str, Any] | None = None) -> None:
    with db_connection() as conn:
        conn.execute(
            "UPDATE management_actions SET status='done',result=%s,error=NULL,finished_at=NOW() WHERE id=%s",
            (Jsonb(result or {}), action_id),
        )


def fail_management_action(action_id: int, error: str) -> None:
    with db_connection() as conn:
        conn.execute(
            "UPDATE management_actions SET status='failed',error=%s,finished_at=NOW() WHERE id=%s",
            (error[:4000], action_id),
        )


def list_management_actions(account_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM management_actions WHERE account_id=%s ORDER BY requested_at DESC LIMIT %s",
            (account_id, limit),
        ).fetchall())


def cleanup_control_plane_data(log_days: int, job_days: int, audit_days: int) -> dict[str, int]:
    with db_connection() as conn:
        logs = conn.execute(
            "DELETE FROM project_logs WHERE event_timestamp<NOW()-(%s*INTERVAL '1 day') RETURNING id", (log_days,)
        ).fetchall()
        jobs = conn.execute(
            "DELETE FROM sync_jobs WHERE status IN ('done','failed') AND finished_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (job_days,)
        ).fetchall()
        drift = conn.execute(
            "DELETE FROM project_drift_events WHERE detected_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (audit_days,)
        ).fetchall()
        actions = conn.execute(
            "DELETE FROM management_actions WHERE status IN ('done','failed','cancelled') AND finished_at<NOW()-(%s*INTERVAL '1 day') RETURNING id",
            (audit_days,),
        ).fetchall()
    return {
        "project_logs": len(logs),
        "sync_jobs": len(jobs),
        "drift_events": len(drift),
        "management_actions": len(actions),
    }


def list_fleet_project_logs(*, limit: int = 250) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            """
            SELECT l.*,a.name AS account_name,a.project_ref
            FROM project_logs l JOIN accounts a ON a.id=l.account_id
            ORDER BY l.event_timestamp DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall())


def list_fleet_drift_events(*, limit: int = 100) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            """
            SELECT d.*,a.name AS account_name,a.project_ref
            FROM project_drift_events d JOIN accounts a ON a.id=d.account_id
            ORDER BY d.detected_at DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall())
