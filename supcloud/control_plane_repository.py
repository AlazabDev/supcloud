from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from .crypto import decrypt_secret, encrypt_secret
from .database import db_connection


def list_connections() -> list[dict[str, Any]]:
    with db_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.*,
                   COUNT(DISTINCT o.id)::int AS organization_count,
                   COUNT(DISTINCT a.id)::int AS project_count,
                   COUNT(DISTINCT CASE WHEN a.management_status='ACTIVE_HEALTHY' THEN a.id END)::int AS healthy_project_count
            FROM supabase_connections c
            LEFT JOIN supabase_organizations o ON o.connection_id=c.id
            LEFT JOIN accounts a ON a.connection_id=c.id
            GROUP BY c.id
            ORDER BY c.name
            """
        ).fetchall()
    result: list[dict[str, Any]] = []
    for raw in rows:
        row = dict(raw)
        row["has_access_token"] = bool(row.get("encrypted_access_token"))
        row["token_mask"] = "••••••••" if row["has_access_token"] else "—"
        row.pop("encrypted_access_token", None)
        result.append(row)
    return result


def get_connection(connection_id: int, *, include_secret: bool = False) -> dict[str, Any] | None:
    with db_connection() as conn:
        row = conn.execute("SELECT * FROM supabase_connections WHERE id=%s", (connection_id,)).fetchone()
    if not row:
        return None
    data = dict(row)
    encrypted = data.get("encrypted_access_token")
    data["has_access_token"] = bool(encrypted)
    if include_secret:
        data["access_token"] = decrypt_secret(encrypted)
    data["token_mask"] = "••••••••" if encrypted else "—"
    data.pop("encrypted_access_token", None)
    return data


def create_connection(name: str, access_token: str, *, token_type: str = "pat", notes: str | None = None) -> int:
    encrypted = encrypt_secret(access_token.strip())
    with db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO supabase_connections(name,token_type,encrypted_access_token,notes)
            VALUES (%s,%s,%s,%s)
            RETURNING id
            """,
            (name.strip(), token_type, encrypted, notes),
        ).fetchone()
    return int(row["id"])


def update_connection_token(connection_id: int, access_token: str) -> bool:
    encrypted = encrypt_secret(access_token.strip())
    with db_connection() as conn:
        row = conn.execute(
            "UPDATE supabase_connections SET encrypted_access_token=%s,updated_at=NOW() WHERE id=%s RETURNING id",
            (encrypted, connection_id),
        ).fetchone()
    return row is not None


def delete_connection(connection_id: int) -> bool:
    with db_connection() as conn:
        row = conn.execute("DELETE FROM supabase_connections WHERE id=%s RETURNING id", (connection_id,)).fetchone()
    return row is not None


def list_organizations(connection_id: int | None = None) -> list[dict[str, Any]]:
    params: tuple[Any, ...] = ()
    where = ""
    if connection_id is not None:
        where = "WHERE o.connection_id=%s"
        params = (connection_id,)
    with db_connection() as conn:
        return list(
            conn.execute(
                f"""
                SELECT o.*,c.name AS connection_name,COUNT(a.id)::int AS project_count
                FROM supabase_organizations o
                JOIN supabase_connections c ON c.id=o.connection_id
                LEFT JOIN accounts a ON a.organization_id=o.id
                {where}
                GROUP BY o.id,c.name
                ORDER BY o.name
                """,
                params,
            ).fetchall()
        )


def list_managed_projects(connection_id: int | None = None) -> list[dict[str, Any]]:
    params: tuple[Any, ...] = ()
    where = "WHERE a.connection_id IS NOT NULL"
    if connection_id is not None:
        where += " AND a.connection_id=%s"
        params = (connection_id,)
    with db_connection() as conn:
        return list(
            conn.execute(
                f"""
                SELECT a.id,a.name,a.project_ref,a.project_url,a.region,a.management_status,
                       a.database_version,a.database_engine,a.release_channel,a.management_synced_at,
                       a.last_inventory_sync_at,o.name AS organization_name,o.slug AS organization_slug,
                       c.name AS connection_name,
                       COALESCE(s.table_count,0)::int AS table_count,
                       COALESCE(s.rls_table_count,0)::int AS rls_table_count,
                       COALESCE(s.policy_count,0)::int AS policy_count,
                       COALESCE(s.realtime_table_count,0)::int AS realtime_table_count,
                       COALESCE(s.auth_user_count,0)::int AS auth_user_count,
                       COALESCE(s.api_key_count,0)::int AS api_key_count,
                       COALESCE(s.edge_function_count,0)::int AS edge_function_count,
                       COALESCE(s.constraint_count,0)::int AS constraint_count,
                       COALESCE(s.index_count,0)::int AS index_count,
                       COALESCE(s.db_function_count,0)::int AS db_function_count,
                       COALESCE(s.trigger_count,0)::int AS trigger_count,
                       COALESCE(s.extension_count,0)::int AS extension_count,
                       COALESCE(s.storage_bucket_count,0)::int AS storage_bucket_count,
                       COALESCE(s.log_count,0)::int AS log_count
                FROM accounts a
                JOIN supabase_connections c ON c.id=a.connection_id
                LEFT JOIN supabase_organizations o ON o.id=a.organization_id
                LEFT JOIN project_inventory_summary s ON s.account_id=a.id
                {where}
                ORDER BY o.name NULLS LAST,a.name
                """,
                params,
            ).fetchall()
        )


def get_managed_project_by_ref(project_ref: str) -> dict[str, Any] | None:
    with db_connection() as conn:
        row = conn.execute(
            """
            SELECT a.id,a.name,a.project_ref,a.connection_id,a.organization_id,a.is_active
            FROM accounts a
            WHERE a.project_ref=%s AND a.connection_id IS NOT NULL
            ORDER BY a.id
            LIMIT 1
            """,
            (project_ref,),
        ).fetchone()
    return dict(row) if row else None


def get_project_control_plane(account_id: int) -> dict[str, Any] | None:
    with db_connection() as conn:
        row = conn.execute(
            """
            SELECT a.*,c.name AS connection_name,o.name AS organization_name,o.slug AS organization_slug,
                   COALESCE(s.table_count,0)::int AS table_count,
                   COALESCE(s.rls_table_count,0)::int AS rls_table_count,
                   COALESCE(s.policy_count,0)::int AS policy_count,
                   COALESCE(s.column_count,0)::int AS column_count,
                   COALESCE(s.realtime_table_count,0)::int AS realtime_table_count,
                   COALESCE(s.auth_user_count,0)::int AS auth_user_count,
                   COALESCE(s.api_key_count,0)::int AS api_key_count,
                   COALESCE(s.edge_function_count,0)::int AS edge_function_count,
                   COALESCE(s.constraint_count,0)::int AS constraint_count,
                   COALESCE(s.index_count,0)::int AS index_count,
                   COALESCE(s.db_function_count,0)::int AS db_function_count,
                   COALESCE(s.trigger_count,0)::int AS trigger_count,
                   COALESCE(s.extension_count,0)::int AS extension_count,
                   COALESCE(s.storage_bucket_count,0)::int AS storage_bucket_count,
                   COALESCE(s.log_count,0)::int AS log_count,
                   s.last_synced_at AS inventory_summary_synced_at
            FROM accounts a
            LEFT JOIN supabase_connections c ON c.id=a.connection_id
            LEFT JOIN supabase_organizations o ON o.id=a.organization_id
            LEFT JOIN project_inventory_summary s ON s.account_id=a.id
            WHERE a.id=%s
            """,
            (account_id,),
        ).fetchone()
    return dict(row) if row else None


def fleet_metrics() -> dict[str, int]:
    with db_connection() as conn:
        row = conn.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM supabase_connections)::int AS connections,
              (SELECT COUNT(*) FROM supabase_organizations)::int AS organizations,
              (SELECT COUNT(*) FROM accounts WHERE connection_id IS NOT NULL)::int AS managed_projects,
              (SELECT COUNT(*) FROM accounts)::int AS total_projects,
              (SELECT COUNT(*) FROM accounts WHERE connection_id IS NULL)::int AS legacy_projects,
              (SELECT COUNT(*) FROM project_tables)::int AS tables,
              (SELECT COUNT(*) FROM project_tables WHERE rls_enabled)::int AS rls_tables,
              (SELECT COUNT(*) FROM project_policies)::int AS policies,
              (SELECT COUNT(*) FROM project_realtime_tables)::int AS realtime_tables,
              (SELECT COUNT(*) FROM project_auth_users)::int AS auth_users,
              (SELECT COUNT(*) FROM project_api_keys)::int AS api_keys,
              (SELECT COUNT(*) FROM project_edge_functions)::int AS edge_functions,
              (SELECT COUNT(*) FROM project_constraints)::int AS constraints,
              (SELECT COUNT(*) FROM project_indexes)::int AS indexes,
              (SELECT COUNT(*) FROM project_db_functions)::int AS db_functions,
              (SELECT COUNT(*) FROM project_triggers)::int AS triggers,
              (SELECT COUNT(*) FROM project_storage_buckets)::int AS storage_buckets,
              (SELECT COUNT(*) FROM project_logs)::int AS project_logs,
              (SELECT COUNT(*) FROM project_drift_events WHERE detected_at>NOW()-INTERVAL '24 hours')::int AS drift_events_24h,
              (SELECT COUNT(*) FROM sync_jobs WHERE status='pending')::int AS sync_queued,
              (SELECT COUNT(*) FROM sync_jobs WHERE status='running')::int AS sync_running,
              (SELECT COUNT(*) FROM sync_jobs WHERE status='failed' AND finished_at>NOW()-INTERVAL '24 hours')::int AS sync_failed_24h
            """
        ).fetchone()
    return dict(row)


def enqueue_sync_job(
    job_type: str,
    *,
    connection_id: int | None = None,
    account_id: int | None = None,
    trigger_source: str = "manual",
    payload: dict[str, Any] | None = None,
) -> bool:
    with db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO sync_jobs(connection_id,account_id,job_type,trigger_source,payload)
            SELECT %s,%s,%s,%s,%s
            WHERE NOT EXISTS (
                SELECT 1 FROM sync_jobs
                WHERE status IN ('pending','running')
                  AND job_type=%s
                  AND connection_id IS NOT DISTINCT FROM %s
                  AND account_id IS NOT DISTINCT FROM %s
            )
            RETURNING id
            """,
            (connection_id, account_id, job_type, trigger_source, Jsonb(payload or {}), job_type, connection_id, account_id),
        ).fetchone()
    return row is not None


def claim_next_sync_job() -> dict[str, Any] | None:
    with db_connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                SELECT * FROM sync_jobs
                WHERE status='pending' AND next_attempt_at<=NOW()
                ORDER BY requested_at,id
                FOR UPDATE SKIP LOCKED
                LIMIT 1
                """
            ).fetchone()
            if not row:
                return None
            updated = conn.execute(
                """
                UPDATE sync_jobs
                SET status='running',started_at=COALESCE(started_at,NOW()),attempt_count=attempt_count+1
                WHERE id=%s
                RETURNING *
                """,
                (row["id"],),
            ).fetchone()
    return dict(updated) if updated else None


def complete_sync_job(job_id: int) -> None:
    with db_connection() as conn:
        conn.execute("UPDATE sync_jobs SET status='done',finished_at=NOW(),error=NULL WHERE id=%s", (job_id,))


def retry_or_fail_sync_job(job_id: int, error: str, delay_minutes: int = 5) -> str:
    with db_connection() as conn:
        row = conn.execute("SELECT attempt_count,max_attempts FROM sync_jobs WHERE id=%s", (job_id,)).fetchone()
        if not row:
            return "missing"
        if int(row["attempt_count"]) >= int(row["max_attempts"]):
            conn.execute("UPDATE sync_jobs SET status='failed',error=%s,finished_at=NOW() WHERE id=%s", (error[:4000], job_id))
            return "failed"
        conn.execute(
            """
            UPDATE sync_jobs
            SET status='pending',error=%s,next_attempt_at=NOW()+(%s * INTERVAL '1 minute')
            WHERE id=%s
            """,
            (error[:4000], delay_minutes, job_id),
        )
        return "pending"


def list_sync_jobs(limit: int = 100, connection_id: int | None = None, account_id: int | None = None) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if connection_id is not None:
        clauses.append("j.connection_id=%s")
        params.append(connection_id)
    if account_id is not None:
        clauses.append("j.account_id=%s")
        params.append(account_id)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(limit)
    with db_connection() as conn:
        return list(
            conn.execute(
                f"""
                SELECT j.*,c.name AS connection_name,a.name AS account_name
                FROM sync_jobs j
                LEFT JOIN supabase_connections c ON c.id=j.connection_id
                LEFT JOIN accounts a ON a.id=j.account_id
                {where}
                ORDER BY j.requested_at DESC
                LIMIT %s
                """,
                tuple(params),
            ).fetchall()
        )


def replace_project_inventory(
    account_id: int,
    *,
    tables: list[dict[str, Any]],
    columns: list[dict[str, Any]],
    policies: list[dict[str, Any]],
    realtime_tables: list[dict[str, Any]],
    auth_users: list[dict[str, Any]],
    api_keys: list[dict[str, Any]],
    edge_functions: list[dict[str, Any]],
    auth_config: dict[str, Any],
    realtime_config: dict[str, Any],
    storage_config: dict[str, Any],
) -> None:
    with db_connection() as conn:
        with conn.transaction():
            conn.execute("DELETE FROM project_columns WHERE account_id=%s", (account_id,))
            conn.execute("DELETE FROM project_policies WHERE account_id=%s", (account_id,))
            conn.execute("DELETE FROM project_tables WHERE account_id=%s", (account_id,))
            conn.execute("DELETE FROM project_realtime_tables WHERE account_id=%s", (account_id,))
            conn.execute("DELETE FROM project_auth_users WHERE account_id=%s", (account_id,))
            conn.execute("DELETE FROM project_api_keys WHERE account_id=%s", (account_id,))
            conn.execute("DELETE FROM project_edge_functions WHERE account_id=%s", (account_id,))

            for table in tables:
                conn.execute(
                    """
                    INSERT INTO project_tables(account_id,schema_name,table_name,relation_kind,estimated_rows,total_bytes,rls_enabled,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,
                        table.get("schema_name"),
                        table.get("table_name"),
                        table.get("relation_kind") or table.get("relkind"),
                        table.get("estimated_rows"),
                        table.get("total_bytes"),
                        _truthy(table.get("rls_enabled")),
                        Jsonb(table),
                    ),
                )
            for column in columns:
                conn.execute(
                    """
                    INSERT INTO project_columns(account_id,schema_name,table_name,column_name,data_type,is_nullable,column_default,ordinal_position,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,
                        column.get("schema_name"),
                        column.get("table_name"),
                        column.get("column_name"),
                        column.get("data_type"),
                        str(column.get("is_nullable", "")).upper() == "YES",
                        column.get("column_default"),
                        column.get("ordinal_position"),
                        Jsonb(column),
                    ),
                )
            for policy in policies:
                conn.execute(
                    """
                    INSERT INTO project_policies(account_id,schema_name,table_name,policy_name,command,roles,using_expression,check_expression,permissive,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,
                        policy.get("schema_name"),
                        policy.get("table_name"),
                        policy.get("policy_name") or policy.get("policyname"),
                        policy.get("command") or policy.get("cmd"),
                        Jsonb(policy.get("roles") or []),
                        policy.get("using_expression") or policy.get("qual"),
                        policy.get("check_expression") or policy.get("with_check"),
                        str(policy.get("permissive", "PERMISSIVE")).upper() == "PERMISSIVE",
                        Jsonb(policy),
                    ),
                )
            for item in realtime_tables:
                conn.execute(
                    """
                    INSERT INTO project_realtime_tables(account_id,publication_name,schema_name,table_name,metadata)
                    VALUES (%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,
                        item.get("publication_name") or item.get("pubname") or "supabase_realtime",
                        item.get("schema_name") or item.get("schemaname"),
                        item.get("table_name") or item.get("tablename"),
                        Jsonb(item),
                    ),
                )

            for user in auth_users:
                user_id = user.get("id")
                if not user_id:
                    continue
                conn.execute(
                    """
                    INSERT INTO project_auth_users(
                        account_id,user_id,email,phone,role,is_anonymous,email_confirmed_at,phone_confirmed_at,
                        last_sign_in_at,created_at_remote,updated_at_remote,metadata
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,user_id,user.get("email"),user.get("phone"),user.get("role"),
                        _truthy(user.get("is_anonymous")),user.get("email_confirmed_at"),user.get("phone_confirmed_at"),
                        user.get("last_sign_in_at"),user.get("created_at"),user.get("updated_at"),
                        Jsonb({"aud": user.get("aud"), "banned_until": user.get("banned_until")}),
                    ),
                )

            for api_key in api_keys:
                key_id = str(api_key.get("id") or "").strip()
                if not key_id:
                    continue
                conn.execute(
                    """
                    INSERT INTO project_api_keys(
                        account_id,key_id,key_type,prefix,name,description,key_hash,inserted_at_remote,updated_at_remote,metadata
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,key_id,api_key.get("type"),api_key.get("prefix"),api_key.get("name"),
                        api_key.get("description"),api_key.get("hash"),api_key.get("inserted_at"),api_key.get("updated_at"),
                        Jsonb(api_key),
                    ),
                )

            for fn in edge_functions:
                conn.execute(
                    """
                    INSERT INTO project_edge_functions(account_id,function_id,slug,name,status,version,verify_jwt,created_at_remote,updated_at_remote,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        account_id,
                        str(fn.get("id") or fn.get("slug") or ""),
                        fn.get("slug"),
                        fn.get("name"),
                        fn.get("status"),
                        fn.get("version"),
                        fn.get("verify_jwt"),
                        _coerce_remote_timestamp(fn.get("created_at")),
                        _coerce_remote_timestamp(fn.get("updated_at")),
                        Jsonb(fn),
                    ),
                )

            conn.execute(
                """
                INSERT INTO project_service_configs(account_id,auth_config,realtime_config,storage_config,last_synced_at)
                VALUES (%s,%s,%s,%s,NOW())
                ON CONFLICT(account_id) DO UPDATE SET
                    auth_config=EXCLUDED.auth_config,
                    realtime_config=EXCLUDED.realtime_config,
                    storage_config=EXCLUDED.storage_config,
                    last_synced_at=NOW()
                """,
                (account_id, Jsonb(auth_config), Jsonb(realtime_config), Jsonb(storage_config)),
            )
            conn.execute(
                """
                INSERT INTO project_inventory_summary(account_id,table_count,rls_table_count,column_count,policy_count,realtime_table_count,auth_user_count,api_key_count,edge_function_count,last_synced_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                ON CONFLICT(account_id) DO UPDATE SET
                    table_count=EXCLUDED.table_count,
                    rls_table_count=EXCLUDED.rls_table_count,
                    column_count=EXCLUDED.column_count,
                    policy_count=EXCLUDED.policy_count,
                    realtime_table_count=EXCLUDED.realtime_table_count,
                    auth_user_count=EXCLUDED.auth_user_count,
                    api_key_count=EXCLUDED.api_key_count,
                    edge_function_count=EXCLUDED.edge_function_count,
                    last_synced_at=NOW()
                """,
                (
                    account_id,
                    len(tables),
                    sum(1 for row in tables if _truthy(row.get("rls_enabled"))),
                    len(columns),
                    len(policies),
                    len(realtime_tables),
                    len(auth_users),
                    len(api_keys),
                    len(edge_functions),
                ),
            )
            conn.execute("UPDATE accounts SET last_inventory_sync_at=NOW(),updated_at=NOW() WHERE id=%s", (account_id,))



def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "t", "yes", "on"}
    return False

def _coerce_remote_timestamp(value: Any) -> Any:
    # psycopg can accept ISO strings for timestamptz. Millisecond epoch values from
    # legacy function responses are intentionally kept only in metadata.
    if isinstance(value, str):
        return value
    return None


def project_inventory_tables(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_tables WHERE account_id=%s ORDER BY schema_name,table_name",
            (account_id,),
        ).fetchall())


def project_inventory_policies(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_policies WHERE account_id=%s ORDER BY schema_name,table_name,policy_name",
            (account_id,),
        ).fetchall())


def project_realtime_tables(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_realtime_tables WHERE account_id=%s ORDER BY publication_name,schema_name,table_name",
            (account_id,),
        ).fetchall())


def project_auth_users(account_id: int, limit: int = 250) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_auth_users WHERE account_id=%s ORDER BY created_at_remote DESC NULLS LAST,user_id LIMIT %s",
            (account_id,limit),
        ).fetchall())


def project_api_keys(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_api_keys WHERE account_id=%s ORDER BY key_type,name,key_id",
            (account_id,),
        ).fetchall())


def project_inventory_edge_functions(account_id: int) -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            "SELECT * FROM project_edge_functions WHERE account_id=%s ORDER BY name,slug",
            (account_id,),
        ).fetchall())


def project_service_configs(account_id: int) -> dict[str, Any]:
    with db_connection() as conn:
        row = conn.execute("SELECT * FROM project_service_configs WHERE account_id=%s", (account_id,)).fetchone()
    return dict(row) if row else {"auth_config": {}, "realtime_config": {}, "storage_config": {}}


def mark_connection_sync(connection_id: int, *, status: str, error: str | None = None) -> None:
    with db_connection() as conn:
        conn.execute(
            """
            UPDATE supabase_connections
            SET last_status=%s,last_error=%s,
                last_sync_at=CASE WHEN %s='ok' THEN NOW() ELSE last_sync_at END,
                updated_at=NOW()
            WHERE id=%s
            """,
            (status, error, status, connection_id),
        )


def sync_connection_catalog(connection_id: int, organizations: list[dict[str, Any]], projects: list[dict[str, Any]]) -> dict[str, Any]:
    org_count = 0
    created_projects = 0
    updated_projects = 0
    account_ids: list[int] = []
    with db_connection() as conn:
        with conn.transaction():
            for org in organizations:
                slug = str(org.get("slug") or "").strip()
                if not slug:
                    continue
                conn.execute(
                    """
                    INSERT INTO supabase_organizations(connection_id,supabase_id,slug,name,plan,metadata,last_synced_at)
                    VALUES (%s,%s,%s,%s,%s,%s,NOW())
                    ON CONFLICT(connection_id,slug) DO UPDATE SET
                        supabase_id=EXCLUDED.supabase_id,
                        name=EXCLUDED.name,
                        plan=EXCLUDED.plan,
                        metadata=EXCLUDED.metadata,
                        last_synced_at=NOW(),
                        updated_at=NOW()
                    """,
                    (
                        connection_id,
                        str(org.get("id") or "") or None,
                        slug,
                        str(org.get("name") or slug),
                        org.get("plan"),
                        Jsonb(org),
                    ),
                )
                org_count += 1

            for project in projects:
                ref = str(project.get("ref") or "").strip()
                if not ref:
                    continue
                org_slug = str(project.get("organization_slug") or "").strip()
                org_row = None
                if org_slug:
                    org_row = conn.execute(
                        "SELECT id FROM supabase_organizations WHERE connection_id=%s AND slug=%s",
                        (connection_id, org_slug),
                    ).fetchone()
                organization_id = int(org_row["id"]) if org_row else None
                existing = conn.execute("SELECT id,name FROM accounts WHERE project_ref=%s ORDER BY id LIMIT 1", (ref,)).fetchone()
                database = project.get("database") if isinstance(project.get("database"), dict) else {}
                name = str(project.get("name") or ref).strip()
                project_url = f"https://{ref}.supabase.co"
                if existing:
                    conn.execute(
                        """
                        UPDATE accounts SET
                            connection_id=%s,organization_id=%s,project_url=%s,
                            region=%s,management_status=%s,supabase_created_at=%s,
                            database_version=%s,database_engine=%s,release_channel=%s,
                            project_metadata=%s,management_synced_at=NOW(),updated_at=NOW()
                        WHERE id=%s
                        """,
                        (
                            connection_id,organization_id,project_url,project.get("region"),project.get("status"),
                            project.get("created_at"),database.get("version"),database.get("postgres_engine"),
                            database.get("release_channel"),Jsonb(project),int(existing["id"]),
                        ),
                    )
                    account_ids.append(int(existing["id"]))
                    updated_projects += 1
                else:
                    collision = conn.execute("SELECT 1 FROM accounts WHERE lower(name)=lower(%s) LIMIT 1", (name,)).fetchone()
                    display_name = name if not collision else f"{name}-{ref[:6]}"
                    inserted = conn.execute(
                        """
                        INSERT INTO accounts(
                            name,project_url,project_ref,key_type,is_active,notes,
                            connection_id,organization_id,region,management_status,supabase_created_at,
                            database_version,database_engine,release_channel,project_metadata,management_synced_at
                        ) VALUES (
                            %s,%s,%s,'management',FALSE,%s,
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()
                        )
                        RETURNING id
                        """,
                        (
                            display_name,project_url,ref,"Discovered by SupCloud Management API",
                            connection_id,organization_id,project.get("region"),project.get("status"),project.get("created_at"),
                            database.get("version"),database.get("postgres_engine"),database.get("release_channel"),Jsonb(project),
                        ),
                    ).fetchone()
                    if inserted:
                        account_ids.append(int(inserted["id"]))
                    created_projects += 1

            conn.execute(
                "UPDATE supabase_connections SET last_status='ok',last_error=NULL,last_sync_at=NOW(),updated_at=NOW() WHERE id=%s",
                (connection_id,),
            )
    return {"organizations": org_count, "created_projects": created_projects, "updated_projects": updated_projects, "account_ids": account_ids}


def connection_id_for_account(account_id: int) -> int | None:
    with db_connection() as conn:
        row = conn.execute("SELECT connection_id FROM accounts WHERE id=%s", (account_id,)).fetchone()
    if not row or row["connection_id"] is None:
        return None
    return int(row["connection_id"])


def project_runtime_credential(account_id: int) -> dict[str, Any] | None:
    with db_connection() as conn:
        row = conn.execute(
            "SELECT project_url,key_type,encrypted_api_key FROM accounts WHERE id=%s",
            (account_id,),
        ).fetchone()
    if not row or not row.get("encrypted_api_key"):
        return None
    return {
        "project_url": row["project_url"],
        "key_type": row.get("key_type"),
        "secret_key": decrypt_secret(row["encrypted_api_key"]),
    }



def enqueue_due_control_plane(*, inventory_hours: int = 24, trigger_source: str = "control_scheduler") -> dict[str, int]:
    with db_connection() as conn:
        rows = conn.execute(
            """
            SELECT id,connection_id,
                   (last_inventory_sync_at IS NULL OR last_inventory_sync_at < NOW()-(%s * INTERVAL '1 hour')) AS due_inventory
            FROM accounts
            WHERE connection_id IS NOT NULL
            ORDER BY id
            """,
            (inventory_hours,),
        ).fetchall()
    inventory = 0
    logs = 0
    for row in rows:
        account_id = int(row["id"])
        connection_id = int(row["connection_id"])
        if bool(row.get("due_inventory")) and enqueue_sync_job(
            "project_inventory",
            connection_id=connection_id,
            account_id=account_id,
            trigger_source=trigger_source,
        ):
            inventory += 1
        if enqueue_sync_job(
            "project_logs",
            connection_id=connection_id,
            account_id=account_id,
            trigger_source=trigger_source,
        ):
            logs += 1
    return {"inventory": inventory, "logs": logs}
