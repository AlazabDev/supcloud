from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb

from .config import get_settings
from .crypto import encrypt_secret
from .database import db_connection
from .keys import detect_key_type
from .probes import default_probe_payload, probe_config_summary
from .protection import calculate_health_score, hours_since_success, latency_rating, next_due_at, protection_state
from .validation import extract_project_ref


def _enrich_probe(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["config_summary"] = probe_config_summary(item)
    return item


def _enrich_account(row: dict[str, Any], recent_logs_map: dict[int, list[str]] | None = None) -> dict[str, Any]:
    settings = get_settings()
    item = dict(row)
    state = protection_state(
        item,
        warning_after_hours=settings.warning_after_hours,
        critical_after_hours=settings.critical_after_hours,
    )
    item["protection_state"] = state
    item["hours_since_success"] = hours_since_success(item)
    item["next_keepalive_due_at"] = next_due_at(item, default_interval_hours=settings.keepalive_interval_hours)
    item["health_score"] = calculate_health_score(item, state)
    item["latency_info"] = latency_rating(item.get("last_keepalive_duration_ms"))
    item["recent_history"] = (recent_logs_map or {}).get(int(item["id"]), [])
    probe_count = int(item.get("probe_count") or 0)
    required_count = int(item.get("required_probe_count") or 0)
    item["probe_count"] = probe_count
    item["required_probe_count"] = required_count
    if probe_count:
        item["probe_summary"] = f"{int(item.get('last_probe_success_count') or 0)}/{int(item.get('last_probe_count') or probe_count)}"
    else:
        item["probe_summary"] = "0/0"
    return item


def list_accounts() -> list[dict[str, Any]]:
    with db_connection() as conn:
        rows = conn.execute(
            """
            SELECT a.*,
                   (a.encrypted_api_key IS NOT NULL) AS has_api_key,
                   COALESCE((SELECT COUNT(*) FROM check_logs l WHERE l.account_id = a.id), 0) AS log_count,
                   COALESCE((SELECT COUNT(*) FROM account_probes p WHERE p.account_id = a.id AND p.enabled = TRUE), 0) AS probe_count,
                   COALESCE((SELECT COUNT(*) FROM account_probes p WHERE p.account_id = a.id AND p.enabled = TRUE AND p.required = TRUE), 0) AS required_probe_count,
                   COALESCE((SELECT COUNT(*) FROM incidents i WHERE i.account_id = a.id AND i.status='open'), 0) AS open_incident_count
            FROM accounts a
            ORDER BY a.name
            """
        ).fetchall()
        history_rows = conn.execute(
            """
            SELECT account_id, status
            FROM (
                SELECT account_id, status,
                       ROW_NUMBER() OVER (PARTITION BY account_id ORDER BY checked_at DESC, id DESC) AS rn
                FROM check_logs
            ) t
            WHERE rn <= 5
            ORDER BY account_id, rn
            """
        ).fetchall()
    recent_map: dict[int, list[str]] = {}
    for row in history_rows:
        recent_map.setdefault(int(row["account_id"]), []).append(str(row["status"]))
    return [_enrich_account(dict(row), recent_map) for row in rows]


def get_account(account_id: int) -> dict[str, Any] | None:
    with db_connection() as conn:
        row = conn.execute(
            """
            SELECT a.*, (a.encrypted_api_key IS NOT NULL) AS has_api_key,
                   COALESCE((SELECT COUNT(*) FROM account_probes p WHERE p.account_id=a.id AND p.enabled=TRUE),0) AS probe_count,
                   COALESCE((SELECT COUNT(*) FROM account_probes p WHERE p.account_id=a.id AND p.enabled=TRUE AND p.required=TRUE),0) AS required_probe_count,
                   COALESCE((SELECT COUNT(*) FROM incidents i WHERE i.account_id=a.id AND i.status='open'),0) AS open_incident_count
            FROM accounts a WHERE a.id=%s
            """,
            (account_id,),
        ).fetchone()
    return None if row is None else _enrich_account(dict(row))


def create_account(payload: dict[str, Any]) -> int:
    api_key = payload.get("api_key")
    project_url = payload["project_url"]
    project_ref = payload.get("project_ref") or extract_project_ref(project_url)
    key_type = detect_key_type(api_key)
    with db_connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                INSERT INTO accounts(
                    name, project_url, project_ref, keepalive_table, keepalive_interval_hours,
                    encrypted_api_key, key_type, is_active, notes
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                RETURNING id
                """,
                (
                    payload["name"], project_url, project_ref, payload.get("keepalive_table") or "supcloud_keepalive",
                    payload["keepalive_interval_hours"], encrypt_secret(api_key), key_type,
                    payload.get("is_active", True), payload.get("notes"),
                ),
            ).fetchone()
            account_id = int(row["id"])
            probe = default_probe_payload(payload)
            conn.execute(
                """
                INSERT INTO account_probes(account_id,name,probe_type,enabled,required,config,sort_order)
                VALUES (%s,%s,%s,%s,%s,%s,10)
                """,
                (account_id, probe["name"], probe["probe_type"], probe["enabled"], probe["required"], Jsonb(probe["config"])),
            )
            if probe["probe_type"] != "auth_health":
                conn.execute(
                    """
                    INSERT INTO account_probes(account_id,name,probe_type,enabled,required,config,sort_order)
                    VALUES (%s,'Auth & API Key','auth_health',TRUE,FALSE,'{}'::jsonb,5)
                    ON CONFLICT(account_id,name) DO NOTHING
                    """,
                    (account_id,),
                )
    return account_id


def update_account(account_id: int, payload: dict[str, Any]) -> bool:
    api_key = payload.get("api_key")
    clear_api_key = bool(payload.get("clear_api_key"))
    project_url = payload["project_url"]
    project_ref = payload.get("project_ref") or extract_project_ref(project_url)
    with db_connection() as conn:
        if clear_api_key:
            row = conn.execute(
                """
                UPDATE accounts SET name=%s, project_url=%s, project_ref=%s, keepalive_interval_hours=%s,
                    encrypted_api_key=NULL, key_type='none', is_active=%s, notes=%s, updated_at=NOW()
                WHERE id=%s RETURNING id
                """,
                (payload["name"], project_url, project_ref, payload["keepalive_interval_hours"], payload.get("is_active", True), payload.get("notes"), account_id),
            ).fetchone()
        elif api_key:
            row = conn.execute(
                """
                UPDATE accounts SET name=%s, project_url=%s, project_ref=%s, keepalive_interval_hours=%s,
                    encrypted_api_key=%s, key_type=%s, is_active=%s, notes=%s, updated_at=NOW()
                WHERE id=%s RETURNING id
                """,
                (payload["name"], project_url, project_ref, payload["keepalive_interval_hours"], encrypt_secret(api_key), detect_key_type(api_key), payload.get("is_active", True), payload.get("notes"), account_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                UPDATE accounts SET name=%s, project_url=%s, project_ref=%s, keepalive_interval_hours=%s,
                    is_active=%s, notes=%s, updated_at=NOW()
                WHERE id=%s RETURNING id
                """,
                (payload["name"], project_url, project_ref, payload["keepalive_interval_hours"], payload.get("is_active", True), payload.get("notes"), account_id),
            ).fetchone()
    return row is not None


def delete_account(account_id: int) -> bool:
    with db_connection() as conn:
        return conn.execute("DELETE FROM accounts WHERE id=%s RETURNING id", (account_id,)).fetchone() is not None


def toggle_account(account_id: int) -> bool | None:
    with db_connection() as conn:
        row = conn.execute(
            "UPDATE accounts SET is_active=NOT is_active, updated_at=NOW() WHERE id=%s RETURNING is_active",
            (account_id,),
        ).fetchone()
    return None if row is None else bool(row["is_active"])


def list_probes(account_id: int, *, enabled_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM account_probes WHERE account_id=%s"
    params: list[Any] = [account_id]
    if enabled_only:
        sql += " AND enabled=TRUE"
    sql += " ORDER BY sort_order,id"
    with db_connection() as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    return [_enrich_probe(dict(row)) for row in rows]


def get_probe(probe_id: int, account_id: int | None = None) -> dict[str, Any] | None:
    with db_connection() as conn:
        if account_id is None:
            row = conn.execute("SELECT * FROM account_probes WHERE id=%s", (probe_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM account_probes WHERE id=%s AND account_id=%s", (probe_id, account_id)).fetchone()
    return None if row is None else _enrich_probe(dict(row))


def create_probe(account_id: int, payload: dict[str, Any]) -> int:
    with db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO account_probes(account_id,name,probe_type,enabled,required,config,sort_order)
            VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id
            """,
            (account_id, payload["name"], payload["probe_type"], payload.get("enabled", True), payload.get("required", True), Jsonb(payload.get("config") or {}), payload.get("sort_order", 100)),
        ).fetchone()
    return int(row["id"])


def update_probe(probe_id: int, account_id: int, payload: dict[str, Any]) -> bool:
    with db_connection() as conn:
        row = conn.execute(
            """
            UPDATE account_probes SET name=%s, probe_type=%s, enabled=%s, required=%s, config=%s, sort_order=%s, updated_at=NOW()
            WHERE id=%s AND account_id=%s RETURNING id
            """,
            (payload["name"], payload["probe_type"], payload.get("enabled", True), payload.get("required", True), Jsonb(payload.get("config") or {}), payload.get("sort_order", 100), probe_id, account_id),
        ).fetchone()
    return row is not None


def delete_probe(probe_id: int, account_id: int) -> bool:
    with db_connection() as conn:
        row = conn.execute("DELETE FROM account_probes WHERE id=%s AND account_id=%s RETURNING id", (probe_id, account_id)).fetchone()
    return row is not None


def toggle_probe(probe_id: int, account_id: int) -> bool | None:
    with db_connection() as conn:
        row = conn.execute(
            "UPDATE account_probes SET enabled=NOT enabled, updated_at=NOW() WHERE id=%s AND account_id=%s RETURNING enabled",
            (probe_id, account_id),
        ).fetchone()
    return None if row is None else bool(row["enabled"])


def find_admin(email: str) -> dict[str, Any] | None:
    with db_connection() as conn:
        return conn.execute("SELECT * FROM admin_users WHERE lower(email)=lower(%s)", (email,)).fetchone()


def mark_admin_login(admin_id: int) -> None:
    with db_connection() as conn:
        conn.execute("UPDATE admin_users SET last_login_at=NOW(), updated_at=NOW() WHERE id=%s", (admin_id,))


def upsert_admin(email: str, password_hash: str) -> None:
    with db_connection() as conn:
        conn.execute(
            """
            INSERT INTO admin_users(email,password_hash) VALUES (%s,%s)
            ON CONFLICT(email) DO UPDATE SET password_hash=EXCLUDED.password_hash,is_active=TRUE,updated_at=NOW()
            """,
            (email.strip().lower(), password_hash),
        )


def add_audit(actor_email: str, action: str, entity_type: str, entity_id: int | None, details: dict[str, Any] | None = None) -> None:
    with db_connection() as conn:
        conn.execute(
            "INSERT INTO audit_logs(actor_email,action,entity_type,entity_id,details) VALUES (%s,%s,%s,%s,%s)",
            (actor_email, action, entity_type, entity_id, Jsonb(details or {})),
        )


def list_audit(account_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    with db_connection() as conn:
        if account_id is None:
            return list(conn.execute("SELECT * FROM audit_logs ORDER BY created_at DESC,id DESC LIMIT %s", (limit,)).fetchall())
        return list(conn.execute(
            "SELECT * FROM audit_logs WHERE entity_type IN ('account','probe') AND (entity_id=%s OR details->>'account_id'=%s) ORDER BY created_at DESC,id DESC LIMIT %s",
            (account_id, str(account_id), limit),
        ).fetchall())


def enqueue_account(account_id: int, trigger_source: str, max_attempts: int | None = None) -> bool:
    attempts = max_attempts or get_settings().max_attempts
    with db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO check_jobs(account_id,job_type,trigger_source,max_attempts)
            SELECT id,'keepalive',%s,%s FROM accounts WHERE id=%s AND is_active=TRUE
            ON CONFLICT DO NOTHING RETURNING id
            """,
            (trigger_source, attempts, account_id),
        ).fetchone()
    return row is not None


def enqueue_probe(account_id: int, probe_id: int, trigger_source: str = "manual_probe") -> bool:
    attempts = get_settings().max_attempts
    with db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO check_jobs(account_id,job_type,trigger_source,max_attempts,requested_probe_id)
            SELECT a.id,'probe',%s,%s,p.id
            FROM accounts a JOIN account_probes p ON p.account_id=a.id
            WHERE a.id=%s AND p.id=%s AND a.is_active=TRUE AND p.enabled=TRUE
            ON CONFLICT DO NOTHING RETURNING id
            """,
            (trigger_source, attempts, account_id, probe_id),
        ).fetchone()
    return row is not None


def enqueue_all(trigger_source: str) -> int:
    attempts = get_settings().max_attempts
    with db_connection() as conn:
        rows = conn.execute(
            """
            INSERT INTO check_jobs(account_id,job_type,trigger_source,max_attempts)
            SELECT id,'keepalive',%s,%s FROM accounts WHERE is_active=TRUE
            ON CONFLICT DO NOTHING RETURNING id
            """,
            (trigger_source, attempts),
        ).fetchall()
    return len(rows)


def enqueue_due_keepalives(trigger_source: str = "scheduler") -> int:
    settings = get_settings()
    with db_connection() as conn:
        rows = conn.execute(
            """
            INSERT INTO check_jobs(account_id,job_type,trigger_source,max_attempts)
            SELECT a.id,'keepalive',%s,%s FROM accounts a
            WHERE a.is_active=TRUE
              AND EXISTS (SELECT 1 FROM account_probes p WHERE p.account_id=a.id AND p.enabled=TRUE)
              AND (a.last_keepalive_success_at IS NULL OR a.last_keepalive_success_at <= NOW()-(a.keepalive_interval_hours*INTERVAL '1 hour'))
              AND (a.last_keepalive_checked_at IS NULL OR a.last_keepalive_checked_at <= NOW()-(%s*INTERVAL '1 hour') OR a.last_keepalive_checked_at <= a.last_keepalive_success_at)
            ON CONFLICT DO NOTHING RETURNING id
            """,
            (trigger_source, settings.max_attempts, settings.failure_requeue_hours),
        ).fetchall()
    return len(rows)


def claim_next_job() -> dict[str, Any] | None:
    with db_connection() as conn:
        with conn.transaction():
            row = conn.execute(
                """
                WITH next_job AS (
                    SELECT id FROM check_jobs
                    WHERE status='pending' AND next_attempt_at<=NOW()
                    ORDER BY next_attempt_at,requested_at,id
                    FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE check_jobs j SET status='running',started_at=NOW(),attempt_count=attempt_count+1
                FROM next_job WHERE j.id=next_job.id RETURNING j.*
                """
            ).fetchone()
    return None if row is None else dict(row)


def complete_job(job_id: int) -> None:
    with db_connection() as conn:
        conn.execute("UPDATE check_jobs SET status='done',error=NULL,finished_at=NOW() WHERE id=%s", (job_id,))


def retry_or_fail_job(job_id: int, *, error: str, retry_delay_minutes: int) -> str:
    with db_connection() as conn:
        row = conn.execute(
            """
            UPDATE check_jobs
            SET status=CASE WHEN attempt_count<max_attempts THEN 'pending' ELSE 'failed' END,
                error=%s,
                next_attempt_at=CASE WHEN attempt_count<max_attempts THEN NOW()+(%s*INTERVAL '1 minute') ELSE next_attempt_at END,
                finished_at=CASE WHEN attempt_count<max_attempts THEN NULL ELSE NOW() END
            WHERE id=%s RETURNING status
            """,
            ((error or "")[:1600], retry_delay_minutes, job_id),
        ).fetchone()
    return str(row["status"]) if row else "failed"


def retry_failed_job(job_id: int) -> bool:
    with db_connection() as conn:
        row = conn.execute(
            """
            UPDATE check_jobs SET status='pending',attempt_count=0,error=NULL,next_attempt_at=NOW(),started_at=NULL,finished_at=NULL
            WHERE id=%s AND status='failed' RETURNING id
            """,
            (job_id,),
        ).fetchone()
    return row is not None


def record_probe_result(account: dict[str, Any], probe: dict[str, Any], job_id: int | None, outcome: Any) -> None:
    error = (outcome.error or "")[:1600] or None
    probe_id = int(probe["id"])
    account_id = int(account["id"])
    with db_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO probe_results(account_id,probe_id,job_id,status,failure_category,http_code,duration_ms,endpoint,error,details)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (account_id, probe_id, job_id, outcome.status, outcome.failure_category, outcome.http_code, outcome.duration_ms, outcome.endpoint, error, Jsonb(outcome.details)),
            )
            if outcome.ok:
                conn.execute(
                    """
                    UPDATE account_probes SET last_status='ok',last_http_code=%s,last_duration_ms=%s,last_checked_at=NOW(),last_success_at=NOW(),last_error=NULL,last_failure_category=NULL,updated_at=NOW()
                    WHERE id=%s
                    """,
                    (outcome.http_code, outcome.duration_ms, probe_id),
                )
                conn.execute(
                    """
                    UPDATE incidents SET status='resolved',resolved_at=NOW(),last_detected_at=NOW()
                    WHERE account_id=%s AND probe_id=%s AND status='open'
                    """,
                    (account_id, probe_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE account_probes SET last_status='fail',last_http_code=%s,last_duration_ms=%s,last_checked_at=NOW(),last_error=%s,last_failure_category=%s,updated_at=NOW()
                    WHERE id=%s
                    """,
                    (outcome.http_code, outcome.duration_ms, error, outcome.failure_category, probe_id),
                )
                severity = "critical" if outcome.failure_category in {"invalid_api_key","database_error","tls_error","dns_error","project_unreachable","configuration_error"} else "warning"
                summary = f"{probe['name']}: {outcome.failure_category}"
                conn.execute(
                    """
                    INSERT INTO incidents(account_id,probe_id,category,severity,summary,details)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (account_id,probe_id,category) WHERE status='open' AND probe_id IS NOT NULL
                    DO UPDATE SET severity=EXCLUDED.severity,summary=EXCLUDED.summary,details=EXCLUDED.details,
                                  occurrence_count=incidents.occurrence_count+1,last_detected_at=NOW()
                    """,
                    (account_id, probe_id, outcome.failure_category, severity, summary, Jsonb({"error": error, "http_code": outcome.http_code, "endpoint": outcome.endpoint})),
                )


def save_run_summary(*, account_id: int, job_id: int, trigger_source: str, outcomes: list[tuple[dict[str, Any], Any]]) -> None:
    required = [(p, o) for p, o in outcomes if bool(p.get("required", True))]
    effective = required or outcomes
    success_count = sum(1 for _, outcome in outcomes if outcome.ok)
    overall_ok = bool(effective) and all(outcome.ok for _, outcome in effective)
    duration_ms = sum(outcome.duration_ms for _, outcome in outcomes)
    primary_failure = next((outcome for probe, outcome in effective if not outcome.ok), None)
    last_http = primary_failure.http_code if primary_failure else next((outcome.http_code for _, outcome in outcomes if outcome.http_code is not None), None)
    error = (primary_failure.error if primary_failure else None)
    category = (primary_failure.failure_category if primary_failure else None)
    checked_url = outcomes[0][1].endpoint if outcomes else "probe://none"
    with db_connection() as conn:
        with conn.transaction():
            conn.execute(
                """
                INSERT INTO check_logs(account_id,job_id,check_type,status,http_code,duration_ms,checked_url,trigger_source,error,failure_category,probe_count,probe_success_count)
                VALUES (%s,%s,'keepalive',%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                (account_id, job_id, "ok" if overall_ok else "fail", last_http, duration_ms, checked_url, trigger_source, (error or "")[:1600] or None, category, len(outcomes), success_count),
            )
            if overall_ok:
                conn.execute(
                    """
                    UPDATE accounts SET last_status='ok',last_http_code=%s,last_duration_ms=%s,last_checked_at=NOW(),last_success_at=NOW(),last_error=NULL,
                        last_keepalive_status='ok',last_keepalive_http_code=%s,last_keepalive_duration_ms=%s,last_keepalive_checked_at=NOW(),last_keepalive_success_at=NOW(),last_keepalive_error=NULL,
                        last_failure_category=NULL,last_failure_summary=NULL,last_probe_count=%s,last_probe_success_count=%s,updated_at=NOW()
                    WHERE id=%s
                    """,
                    (last_http, duration_ms, last_http, duration_ms, len(outcomes), success_count, account_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE accounts SET last_status='fail',last_http_code=%s,last_duration_ms=%s,last_checked_at=NOW(),last_error=%s,
                        last_keepalive_status='fail',last_keepalive_http_code=%s,last_keepalive_duration_ms=%s,last_keepalive_checked_at=NOW(),last_keepalive_error=%s,
                        last_failure_category=%s,last_failure_summary=%s,last_probe_count=%s,last_probe_success_count=%s,updated_at=NOW()
                    WHERE id=%s
                    """,
                    (last_http, duration_ms, error, last_http, duration_ms, error, category, (error or "")[:500] or category, len(outcomes), success_count, account_id),
                )


def get_recent_logs(account_id: int | None = None, limit: int = 120) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    with db_connection() as conn:
        if account_id is None:
            return list(conn.execute(
                "SELECT l.*,a.name AS account_name FROM check_logs l JOIN accounts a ON a.id=l.account_id ORDER BY l.checked_at DESC,l.id DESC LIMIT %s",
                (limit,),
            ).fetchall())
        return list(conn.execute(
            "SELECT l.*,a.name AS account_name FROM check_logs l JOIN accounts a ON a.id=l.account_id WHERE l.account_id=%s ORDER BY l.checked_at DESC,l.id DESC LIMIT %s",
            (account_id, limit),
        ).fetchall())


def list_probe_results(account_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 500))
    with db_connection() as conn:
        if account_id is None:
            return list(conn.execute(
                """
                SELECT r.*,a.name AS account_name,COALESCE(p.name,'Deleted probe') AS probe_name,p.probe_type
                FROM probe_results r JOIN accounts a ON a.id=r.account_id LEFT JOIN account_probes p ON p.id=r.probe_id
                ORDER BY r.checked_at DESC,r.id DESC LIMIT %s
                """,
                (limit,),
            ).fetchall())
        return list(conn.execute(
            """
            SELECT r.*,a.name AS account_name,COALESCE(p.name,'Deleted probe') AS probe_name,p.probe_type
            FROM probe_results r JOIN accounts a ON a.id=r.account_id LEFT JOIN account_probes p ON p.id=r.probe_id
            WHERE r.account_id=%s ORDER BY r.checked_at DESC,r.id DESC LIMIT %s
            """,
            (account_id, limit),
        ).fetchall())


def list_jobs(account_id: int | None = None, *, status: str | None = None, limit: int = 120) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if account_id is not None:
        clauses.append("j.account_id=%s")
        params.append(account_id)
    if status:
        clauses.append("j.status=%s")
        params.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(max(1, min(limit, 500)))
    with db_connection() as conn:
        return list(conn.execute(
            f"""
            SELECT j.*,a.name AS account_name,p.name AS probe_name
            FROM check_jobs j JOIN accounts a ON a.id=j.account_id LEFT JOIN account_probes p ON p.id=j.requested_probe_id
            {where} ORDER BY j.requested_at DESC,j.id DESC LIMIT %s
            """,
            tuple(params),
        ).fetchall())


def list_incidents(account_id: int | None = None, *, status: str | None = None, limit: int = 120) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if account_id is not None:
        clauses.append("i.account_id=%s")
        params.append(account_id)
    if status:
        clauses.append("i.status=%s")
        params.append(status)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(max(1, min(limit, 500)))
    with db_connection() as conn:
        return list(conn.execute(
            f"""
            SELECT i.*,a.name AS account_name,p.name AS probe_name
            FROM incidents i JOIN accounts a ON a.id=i.account_id LEFT JOIN account_probes p ON p.id=i.probe_id
            {where}
            ORDER BY CASE i.status WHEN 'open' THEN 0 ELSE 1 END, CASE i.severity WHEN 'critical' THEN 0 ELSE 1 END, i.last_detected_at DESC
            LIMIT %s
            """,
            tuple(params),
        ).fetchall())



def resolve_incident(incident_id: int) -> bool:
    with db_connection() as conn:
        row = conn.execute(
            "UPDATE incidents SET status='resolved', resolved_at=NOW(), last_detected_at=NOW() WHERE id=%s AND status='open' RETURNING id",
            (incident_id,),
        ).fetchone()
    return row is not None

def dashboard_metrics() -> dict[str, Any]:
    accounts = list_accounts()
    metrics = {
        "total": len(accounts), "active": 0, "safe": 0, "retrying": 0, "warning": 0,
        "critical": 0, "pending": 0, "disabled": 0, "queued": 0, "running": 0,
        "failed_jobs": 0, "open_incidents": 0, "critical_incidents": 0,
        "avg_health_score": 100, "avg_latency_ms": 0,
    }
    total_health = 0
    total_latency = 0
    latency_count = 0
    for account in accounts:
        if account["is_active"]:
            metrics["active"] += 1
        metrics[account["protection_state"]] += 1
        total_health += account.get("health_score", 0)
        dur = account.get("last_keepalive_duration_ms")
        if dur is not None:
            total_latency += dur
            latency_count += 1
    if accounts:
        metrics["avg_health_score"] = round(total_health / len(accounts))
    if latency_count:
        metrics["avg_latency_ms"] = round(total_latency / latency_count)
    with db_connection() as conn:
        row = conn.execute(
            """
            SELECT
              COUNT(*) FILTER (WHERE status='pending')::int AS queued,
              COUNT(*) FILTER (WHERE status='running')::int AS running,
              COUNT(*) FILTER (WHERE status='failed' AND finished_at>NOW()-INTERVAL '24 hours')::int AS failed_jobs
            FROM check_jobs
            """
        ).fetchone()
        inc = conn.execute(
            """
            SELECT COUNT(*)::int AS open_incidents,
                   COUNT(*) FILTER (WHERE severity='critical')::int AS critical_incidents
            FROM incidents WHERE status='open'
            """
        ).fetchone()
    metrics.update(dict(row))
    metrics.update(dict(inc))
    return metrics


def list_open_alerts() -> list[dict[str, Any]]:
    with db_connection() as conn:
        return list(conn.execute(
            """
            SELECT al.*,a.name AS account_name FROM alerts al JOIN accounts a ON a.id=al.account_id
            WHERE al.status='open' ORDER BY CASE al.severity WHEN 'critical' THEN 0 ELSE 1 END,al.last_detected_at DESC
            """
        ).fetchall())


def sync_alerts() -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for account in list_accounts():
        account_id = int(account["id"])
        state = str(account["protection_state"])
        with db_connection() as conn:
            open_alert = conn.execute("SELECT * FROM alerts WHERE account_id=%s AND status='open'", (account_id,)).fetchone()
            if state in {"warning", "critical"}:
                hours = account.get("hours_since_success")
                age_text = "لا يوجد نجاح مسجل" if hours is None else f"آخر نجاح منذ {hours} ساعة"
                category = account.get("last_failure_category") or "unknown"
                message = f"{account['name']}: {age_text}. الحالة: {state}. آخر تشخيص: {category}."
                if open_alert is None:
                    row = conn.execute("INSERT INTO alerts(account_id,severity,message) VALUES (%s,%s,%s) RETURNING *", (account_id, state, message)).fetchone()
                    events.append({"event": "opened", "account_name": account["name"], **dict(row)})
                elif open_alert["severity"] != state:
                    row = conn.execute(
                        "UPDATE alerts SET severity=%s,message=%s,last_detected_at=NOW(),notified_at=NULL,notification_error=NULL WHERE id=%s RETURNING *",
                        (state, message, open_alert["id"]),
                    ).fetchone()
                    events.append({"event": "escalated", "account_name": account["name"], **dict(row)})
                else:
                    conn.execute("UPDATE alerts SET message=%s,last_detected_at=NOW() WHERE id=%s", (message, open_alert["id"]))
            elif open_alert is not None:
                row = conn.execute("UPDATE alerts SET status='resolved',resolved_at=NOW(),last_detected_at=NOW() WHERE id=%s RETURNING *", (open_alert["id"],)).fetchone()
                events.append({"event": "resolved", "account_name": account["name"], **dict(row)})
    return events


def mark_alert_notification(alert_id: int, *, success: bool, error: str | None = None) -> None:
    with db_connection() as conn:
        conn.execute(
            "UPDATE alerts SET notified_at=CASE WHEN %s THEN NOW() ELSE notified_at END,notification_error=%s WHERE id=%s",
            (success, (error or "")[:1200] or None, alert_id),
        )


def protection_report() -> list[dict[str, Any]]:
    return [{
        "id": int(row["id"]), "name": row["name"], "state": row["protection_state"],
        "hours_since_success": row["hours_since_success"], "last_success_at": row.get("last_keepalive_success_at"),
        "last_checked_at": row.get("last_keepalive_checked_at"), "next_due_at": row["next_keepalive_due_at"],
        "failure_category": row.get("last_failure_category"), "probe_summary": row.get("probe_summary"),
    } for row in list_accounts()]


def touch_heartbeat(component: str, status: str = "ok", details: dict[str, Any] | None = None) -> None:
    with db_connection() as conn:
        conn.execute(
            """
            INSERT INTO runtime_heartbeats(component,status,details,last_seen_at) VALUES (%s,%s,%s,NOW())
            ON CONFLICT(component) DO UPDATE SET status=EXCLUDED.status,details=EXCLUDED.details,last_seen_at=NOW()
            """,
            (component, status, Jsonb(details or {})),
        )


def cleanup_old_data(log_days: int, job_days: int, audit_days: int) -> dict[str, int]:
    with db_connection() as conn:
        logs = conn.execute("DELETE FROM check_logs WHERE checked_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (log_days,)).fetchall()
        probe_results = conn.execute("DELETE FROM probe_results WHERE checked_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (log_days,)).fetchall()
        jobs = conn.execute("DELETE FROM check_jobs WHERE status IN ('done','failed') AND finished_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (job_days,)).fetchall()
        audits = conn.execute("DELETE FROM audit_logs WHERE created_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (audit_days,)).fetchall()
        alerts = conn.execute("DELETE FROM alerts WHERE status='resolved' AND resolved_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (audit_days,)).fetchall()
        incidents = conn.execute("DELETE FROM incidents WHERE status='resolved' AND resolved_at<NOW()-(%s*INTERVAL '1 day') RETURNING id", (audit_days,)).fetchall()
    return {"check_logs": len(logs), "probe_results": len(probe_results), "check_jobs": len(jobs), "audit_logs": len(audits), "alerts": len(alerts), "incidents": len(incidents)}
