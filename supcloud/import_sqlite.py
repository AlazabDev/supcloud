from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from psycopg.types.json import Jsonb

from .crypto import encrypt_secret
from .database import db_connection
from .keys import detect_key_type
from .validation import extract_project_ref


def _parse_legacy_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def import_sqlite(sqlite_path: str) -> dict[str, int]:
    source = Path(sqlite_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"SQLite file not found: {source}")
    sqlite_conn = sqlite3.connect(source)
    sqlite_conn.row_factory = sqlite3.Row
    rows = sqlite_conn.execute("SELECT * FROM accounts ORDER BY id").fetchall()
    sqlite_conn.close()
    imported = 0
    updated = 0
    probes_created = 0
    auth_probes_created = 0
    with db_connection() as conn:
        for raw in rows:
            record: dict[str, Any] = dict(raw)
            api_key = record.get("api_key")
            encrypted_api_key = encrypt_secret(api_key)
            legacy_note = f"Imported from legacy SupCloud. Previous check_type={record.get('check_type') or 'unknown'}."
            row = conn.execute(
                """
                INSERT INTO accounts(
                    name, project_url, project_ref, keepalive_table, keepalive_interval_hours,
                    encrypted_api_key, key_type, is_active, notes, created_at, updated_at
                ) VALUES (%s,%s,%s,'supcloud_keepalive',24,%s,%s,TRUE,%s,COALESCE(%s,NOW()),NOW())
                ON CONFLICT(name) DO UPDATE
                SET project_url=EXCLUDED.project_url,
                    project_ref=COALESCE(accounts.project_ref,EXCLUDED.project_ref),
                    encrypted_api_key=EXCLUDED.encrypted_api_key,
                    key_type=EXCLUDED.key_type,
                    notes=COALESCE(accounts.notes,EXCLUDED.notes),
                    updated_at=NOW()
                RETURNING id,(xmax=0) AS inserted
                """,
                (
                    record["name"], record["project_url"], extract_project_ref(record["project_url"]), encrypted_api_key,
                    detect_key_type(api_key), legacy_note, _parse_legacy_datetime(record.get("created_at")),
                ),
            ).fetchone()
            account_id = int(row["id"])
            if row["inserted"]:
                imported += 1
            else:
                updated += 1
            probe = conn.execute("SELECT id FROM account_probes WHERE account_id=%s LIMIT 1", (account_id,)).fetchone()
            if probe is None:
                conn.execute(
                    """
                    INSERT INTO account_probes(account_id,name,probe_type,enabled,required,config,sort_order)
                    VALUES (%s,'Database REST','rest_table',TRUE,TRUE,%s,10)
                    """,
                    (account_id, Jsonb({"table": "supcloud_keepalive", "schema": "public", "select_column": "id"})),
                )
                probes_created += 1
            auth_probe = conn.execute(
                "SELECT id FROM account_probes WHERE account_id=%s AND probe_type='auth_health' LIMIT 1",
                (account_id,),
            ).fetchone()
            if auth_probe is None:
                conn.execute(
                    """
                    INSERT INTO account_probes(account_id,name,probe_type,enabled,required,config,sort_order)
                    VALUES (%s,'Auth & API Key','auth_health',TRUE,FALSE,'{}'::jsonb,5)
                    ON CONFLICT(account_id,name) DO NOTHING
                    """,
                    (account_id,),
                )
                auth_probes_created += 1
    return {
        "imported": imported,
        "updated": updated,
        "probes_created": probes_created,
        "auth_probes_created": auth_probes_created,
        "total": len(rows),
    }
