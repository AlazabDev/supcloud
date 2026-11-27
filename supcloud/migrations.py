from __future__ import annotations

from collections.abc import Iterable

from .database import db_connection

MIGRATIONS: list[tuple[int, str, Iterable[str]]] = [
    (
        1,
        "initial production schema",
        [
            """
            CREATE TABLE IF NOT EXISTS admin_users (
                id BIGSERIAL PRIMARY KEY,
                email VARCHAR(255) NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                last_login_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id BIGSERIAL PRIMARY KEY,
                name VARCHAR(160) NOT NULL UNIQUE,
                project_url TEXT NOT NULL,
                encrypted_api_key TEXT,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                notes TEXT,
                last_status VARCHAR(32),
                last_http_code INTEGER,
                last_duration_ms INTEGER,
                last_checked_at TIMESTAMPTZ,
                last_success_at TIMESTAMPTZ,
                last_error TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT accounts_last_status_chk CHECK (last_status IS NULL OR last_status IN ('ok', 'fail'))
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS check_jobs (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                status VARCHAR(32) NOT NULL DEFAULT 'pending',
                trigger_source VARCHAR(32) NOT NULL DEFAULT 'manual',
                error TEXT,
                requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                started_at TIMESTAMPTZ,
                finished_at TIMESTAMPTZ,
                CONSTRAINT check_jobs_status_chk CHECK (status IN ('pending', 'running', 'done', 'failed'))
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS check_logs (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                job_id BIGINT REFERENCES check_jobs(id) ON DELETE SET NULL,
                status VARCHAR(32) NOT NULL,
                http_code INTEGER,
                duration_ms INTEGER,
                checked_url TEXT NOT NULL,
                trigger_source VARCHAR(32) NOT NULL,
                error TEXT,
                checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT check_logs_status_chk CHECK (status IN ('ok', 'fail'))
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id BIGSERIAL PRIMARY KEY,
                actor_email VARCHAR(255) NOT NULL,
                action VARCHAR(120) NOT NULL,
                entity_type VARCHAR(64) NOT NULL,
                entity_id BIGINT,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
        ],
    ),
    (
        2,
        "database-backed keepalive orchestration",
        [
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS keepalive_table VARCHAR(63) NOT NULL DEFAULT 'supcloud_keepalive'",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS keepalive_interval_hours INTEGER NOT NULL DEFAULT 24",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_keepalive_status VARCHAR(32)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_keepalive_http_code INTEGER",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_keepalive_duration_ms INTEGER",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_keepalive_checked_at TIMESTAMPTZ",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_keepalive_success_at TIMESTAMPTZ",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_keepalive_error TEXT",
            "ALTER TABLE accounts DROP CONSTRAINT IF EXISTS accounts_keepalive_interval_chk",
            "ALTER TABLE accounts ADD CONSTRAINT accounts_keepalive_interval_chk CHECK (keepalive_interval_hours BETWEEN 1 AND 168)",
            "ALTER TABLE accounts DROP CONSTRAINT IF EXISTS accounts_last_keepalive_status_chk",
            "ALTER TABLE accounts ADD CONSTRAINT accounts_last_keepalive_status_chk CHECK (last_keepalive_status IS NULL OR last_keepalive_status IN ('ok', 'fail'))",
            "ALTER TABLE check_jobs ADD COLUMN IF NOT EXISTS job_type VARCHAR(32) NOT NULL DEFAULT 'keepalive'",
            "ALTER TABLE check_jobs ADD COLUMN IF NOT EXISTS attempt_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE check_jobs ADD COLUMN IF NOT EXISTS max_attempts INTEGER NOT NULL DEFAULT 3",
            "ALTER TABLE check_jobs ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW()",
            "ALTER TABLE check_jobs DROP CONSTRAINT IF EXISTS check_jobs_type_chk",
            "ALTER TABLE check_jobs ADD CONSTRAINT check_jobs_type_chk CHECK (job_type IN ('keepalive'))",
            "ALTER TABLE check_jobs DROP CONSTRAINT IF EXISTS check_jobs_attempt_count_chk",
            "ALTER TABLE check_jobs ADD CONSTRAINT check_jobs_attempt_count_chk CHECK (attempt_count >= 0 AND max_attempts >= 1)",
            "ALTER TABLE check_logs ADD COLUMN IF NOT EXISTS check_type VARCHAR(32) NOT NULL DEFAULT 'keepalive'",
            "ALTER TABLE check_logs DROP CONSTRAINT IF EXISTS check_logs_type_chk",
            "ALTER TABLE check_logs ADD CONSTRAINT check_logs_type_chk CHECK (check_type IN ('keepalive'))",
            "DROP INDEX IF EXISTS uq_check_jobs_active_account",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_check_jobs_active_account_type ON check_jobs(account_id, job_type) WHERE status IN ('pending', 'running')",
            "CREATE INDEX IF NOT EXISTS idx_accounts_active ON accounts(is_active)",
            "CREATE INDEX IF NOT EXISTS idx_accounts_keepalive_success ON accounts(last_keepalive_success_at)",
            "CREATE INDEX IF NOT EXISTS idx_check_jobs_ready ON check_jobs(status, next_attempt_at, requested_at)",
            "CREATE INDEX IF NOT EXISTS idx_check_logs_account_checked ON check_logs(account_id, checked_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS alerts (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                severity VARCHAR(32) NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'open',
                message TEXT NOT NULL,
                first_detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                resolved_at TIMESTAMPTZ,
                notified_at TIMESTAMPTZ,
                notification_error TEXT,
                CONSTRAINT alerts_severity_chk CHECK (severity IN ('warning', 'critical')),
                CONSTRAINT alerts_status_chk CHECK (status IN ('open', 'resolved'))
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_alerts_open_account ON alerts(account_id) WHERE status = 'open'",
            "CREATE INDEX IF NOT EXISTS idx_alerts_open ON alerts(status, severity, last_detected_at DESC)",
        ],
    ),
    (
        3,
        "multi-probe control plane and incidents",
        [
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS project_ref VARCHAR(80)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS key_type VARCHAR(32) NOT NULL DEFAULT 'unknown'",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_failure_category VARCHAR(64)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_failure_summary TEXT",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_probe_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_probe_success_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE check_jobs DROP CONSTRAINT IF EXISTS check_jobs_type_chk",
            "ALTER TABLE check_jobs ADD CONSTRAINT check_jobs_type_chk CHECK (job_type IN ('keepalive', 'probe'))",
            """
            CREATE TABLE IF NOT EXISTS account_probes (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                name VARCHAR(120) NOT NULL,
                probe_type VARCHAR(32) NOT NULL,
                enabled BOOLEAN NOT NULL DEFAULT TRUE,
                required BOOLEAN NOT NULL DEFAULT TRUE,
                config JSONB NOT NULL DEFAULT '{}'::jsonb,
                sort_order INTEGER NOT NULL DEFAULT 100,
                last_status VARCHAR(32),
                last_http_code INTEGER,
                last_duration_ms INTEGER,
                last_checked_at TIMESTAMPTZ,
                last_success_at TIMESTAMPTZ,
                last_error TEXT,
                last_failure_category VARCHAR(64),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT account_probes_type_chk CHECK (probe_type IN ('rest_table','rest_root','rpc','edge_function','custom_http')),
                CONSTRAINT account_probes_status_chk CHECK (last_status IS NULL OR last_status IN ('ok','fail')),
                UNIQUE(account_id, name)
            )
            """,
            "ALTER TABLE check_jobs ADD COLUMN IF NOT EXISTS requested_probe_id BIGINT REFERENCES account_probes(id) ON DELETE SET NULL",
            "DROP INDEX IF EXISTS uq_check_jobs_active_account_type",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_check_jobs_active_keepalive ON check_jobs(account_id) WHERE status IN ('pending','running') AND job_type='keepalive'",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_check_jobs_active_probe ON check_jobs(account_id, requested_probe_id) WHERE status IN ('pending','running') AND job_type='probe'",
            """
            CREATE TABLE IF NOT EXISTS probe_results (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                probe_id BIGINT REFERENCES account_probes(id) ON DELETE SET NULL,
                job_id BIGINT REFERENCES check_jobs(id) ON DELETE SET NULL,
                status VARCHAR(32) NOT NULL,
                failure_category VARCHAR(64) NOT NULL,
                http_code INTEGER,
                duration_ms INTEGER NOT NULL,
                endpoint TEXT NOT NULL,
                error TEXT,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT probe_results_status_chk CHECK (status IN ('ok','fail'))
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_probe_results_account_checked ON probe_results(account_id, checked_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_probe_results_probe_checked ON probe_results(probe_id, checked_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS incidents (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                probe_id BIGINT REFERENCES account_probes(id) ON DELETE SET NULL,
                category VARCHAR(64) NOT NULL,
                severity VARCHAR(32) NOT NULL DEFAULT 'warning',
                status VARCHAR(32) NOT NULL DEFAULT 'open',
                summary TEXT NOT NULL,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                occurrence_count INTEGER NOT NULL DEFAULT 1,
                first_detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                resolved_at TIMESTAMPTZ,
                CONSTRAINT incidents_severity_chk CHECK (severity IN ('warning','critical')),
                CONSTRAINT incidents_status_chk CHECK (status IN ('open','resolved'))
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_incident_open_probe_category ON incidents(account_id, probe_id, category) WHERE status='open' AND probe_id IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_incidents_open ON incidents(status, severity, last_detected_at DESC)",
            "ALTER TABLE check_logs ADD COLUMN IF NOT EXISTS failure_category VARCHAR(64)",
            "ALTER TABLE check_logs ADD COLUMN IF NOT EXISTS probe_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE check_logs ADD COLUMN IF NOT EXISTS probe_success_count INTEGER NOT NULL DEFAULT 0",
            """
            CREATE TABLE IF NOT EXISTS runtime_heartbeats (
                component VARCHAR(64) PRIMARY KEY,
                status VARCHAR(32) NOT NULL DEFAULT 'ok',
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            INSERT INTO account_probes(account_id, name, probe_type, enabled, required, config, sort_order)
            SELECT a.id, 'Database REST', 'rest_table', TRUE, TRUE,
                   jsonb_build_object('table', a.keepalive_table, 'schema', 'public', 'select_column', 'id'), 10
            FROM accounts a
            WHERE NOT EXISTS (SELECT 1 FROM account_probes p WHERE p.account_id = a.id)
            """,
            "CREATE INDEX IF NOT EXISTS idx_account_probes_account ON account_probes(account_id, enabled, sort_order)",
        ],
    ),
    (
        4,
        "auth health probes and production diagnostics",
        [
            "ALTER TABLE account_probes DROP CONSTRAINT IF EXISTS account_probes_type_chk",
            "ALTER TABLE account_probes ADD CONSTRAINT account_probes_type_chk CHECK (probe_type IN ('auth_health','rest_table','rest_root','rpc','edge_function','custom_http'))",
            """
            INSERT INTO account_probes(account_id,name,probe_type,enabled,required,config,sort_order)
            SELECT a.id,'Auth & API Key','auth_health',TRUE,FALSE,'{}'::jsonb,5
            FROM accounts a
            WHERE NOT EXISTS (
                SELECT 1 FROM account_probes p
                WHERE p.account_id=a.id AND p.probe_type='auth_health'
            )
            ON CONFLICT(account_id,name) DO NOTHING
            """,
        ],
    ),
    (
        5,
        "multi-account management and inventory control plane",
        [
            """
            CREATE TABLE IF NOT EXISTS supabase_connections (
                id BIGSERIAL PRIMARY KEY,
                name VARCHAR(160) NOT NULL UNIQUE,
                token_type VARCHAR(32) NOT NULL DEFAULT 'pat',
                encrypted_access_token TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                notes TEXT,
                last_status VARCHAR(32),
                last_error TEXT,
                last_sync_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT supabase_connections_token_type_chk CHECK (token_type IN ('pat','oauth')),
                CONSTRAINT supabase_connections_status_chk CHECK (last_status IS NULL OR last_status IN ('ok','fail'))
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS supabase_organizations (
                id BIGSERIAL PRIMARY KEY,
                connection_id BIGINT NOT NULL REFERENCES supabase_connections(id) ON DELETE CASCADE,
                supabase_id VARCHAR(160),
                slug VARCHAR(160) NOT NULL,
                name VARCHAR(255) NOT NULL,
                plan VARCHAR(80),
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(connection_id,slug)
            )
            """,
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS connection_id BIGINT REFERENCES supabase_connections(id) ON DELETE SET NULL",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS organization_id BIGINT REFERENCES supabase_organizations(id) ON DELETE SET NULL",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS region VARCHAR(120)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS management_status VARCHAR(80)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS supabase_created_at TIMESTAMPTZ",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS database_version VARCHAR(120)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS database_engine VARCHAR(120)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS release_channel VARCHAR(80)",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS project_metadata JSONB NOT NULL DEFAULT '{}'::jsonb",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS management_synced_at TIMESTAMPTZ",
            "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_inventory_sync_at TIMESTAMPTZ",
            "CREATE INDEX IF NOT EXISTS idx_accounts_project_ref ON accounts(project_ref) WHERE project_ref IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_accounts_connection ON accounts(connection_id,organization_id)",
            """
            CREATE TABLE IF NOT EXISTS sync_jobs (
                id BIGSERIAL PRIMARY KEY,
                connection_id BIGINT REFERENCES supabase_connections(id) ON DELETE CASCADE,
                account_id BIGINT REFERENCES accounts(id) ON DELETE CASCADE,
                job_type VARCHAR(64) NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'pending',
                trigger_source VARCHAR(64) NOT NULL DEFAULT 'manual',
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                error TEXT,
                attempt_count INTEGER NOT NULL DEFAULT 0,
                max_attempts INTEGER NOT NULL DEFAULT 3,
                requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                started_at TIMESTAMPTZ,
                finished_at TIMESTAMPTZ,
                CONSTRAINT sync_jobs_type_chk CHECK (job_type IN ('account_sync','project_inventory')),
                CONSTRAINT sync_jobs_status_chk CHECK (status IN ('pending','running','done','failed')),
                CONSTRAINT sync_jobs_target_chk CHECK (connection_id IS NOT NULL OR account_id IS NOT NULL),
                CONSTRAINT sync_jobs_attempt_chk CHECK (attempt_count >= 0 AND max_attempts >= 1)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_sync_jobs_ready ON sync_jobs(status,next_attempt_at,requested_at)",
            "CREATE INDEX IF NOT EXISTS idx_sync_jobs_connection ON sync_jobs(connection_id,requested_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_sync_jobs_account ON sync_jobs(account_id,requested_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS project_tables (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                relation_kind VARCHAR(16),
                estimated_rows BIGINT,
                total_bytes BIGINT,
                rls_enabled BOOLEAN NOT NULL DEFAULT FALSE,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,table_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_columns (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                column_name VARCHAR(255) NOT NULL,
                data_type TEXT,
                is_nullable BOOLEAN NOT NULL DEFAULT FALSE,
                column_default TEXT,
                ordinal_position INTEGER,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,table_name,column_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_policies (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                policy_name VARCHAR(255) NOT NULL,
                command VARCHAR(32),
                roles JSONB NOT NULL DEFAULT '[]'::jsonb,
                using_expression TEXT,
                check_expression TEXT,
                permissive BOOLEAN NOT NULL DEFAULT TRUE,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,table_name,policy_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_realtime_tables (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                publication_name VARCHAR(255) NOT NULL,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,publication_name,schema_name,table_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_api_keys (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                key_id VARCHAR(255) NOT NULL,
                key_type VARCHAR(80),
                prefix VARCHAR(120),
                name VARCHAR(255),
                description TEXT,
                key_hash TEXT,
                inserted_at_remote TIMESTAMPTZ,
                updated_at_remote TIMESTAMPTZ,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,key_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_auth_users (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                user_id UUID NOT NULL,
                email TEXT,
                phone TEXT,
                role VARCHAR(120),
                is_anonymous BOOLEAN NOT NULL DEFAULT FALSE,
                email_confirmed_at TIMESTAMPTZ,
                phone_confirmed_at TIMESTAMPTZ,
                last_sign_in_at TIMESTAMPTZ,
                created_at_remote TIMESTAMPTZ,
                updated_at_remote TIMESTAMPTZ,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,user_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_edge_functions (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                function_id VARCHAR(255),
                slug VARCHAR(255) NOT NULL,
                name VARCHAR(255),
                status VARCHAR(80),
                version BIGINT,
                verify_jwt BOOLEAN,
                created_at_remote TIMESTAMPTZ,
                updated_at_remote TIMESTAMPTZ,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,slug)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_service_configs (
                account_id BIGINT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                auth_config JSONB NOT NULL DEFAULT '{}'::jsonb,
                realtime_config JSONB NOT NULL DEFAULT '{}'::jsonb,
                storage_config JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_inventory_summary (
                account_id BIGINT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
                table_count INTEGER NOT NULL DEFAULT 0,
                rls_table_count INTEGER NOT NULL DEFAULT 0,
                column_count INTEGER NOT NULL DEFAULT 0,
                policy_count INTEGER NOT NULL DEFAULT 0,
                realtime_table_count INTEGER NOT NULL DEFAULT 0,
                auth_user_count INTEGER NOT NULL DEFAULT 0,
                api_key_count INTEGER NOT NULL DEFAULT 0,
                edge_function_count INTEGER NOT NULL DEFAULT 0,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_project_tables_account_schema ON project_tables(account_id,schema_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_policies_account_table ON project_policies(account_id,schema_name,table_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_realtime_tables_account ON project_realtime_tables(account_id,publication_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_auth_users_account ON project_auth_users(account_id,created_at_remote DESC)",
            "CREATE INDEX IF NOT EXISTS idx_project_api_keys_account ON project_api_keys(account_id,key_type)",
            "CREATE INDEX IF NOT EXISTS idx_project_edge_functions_account ON project_edge_functions(account_id,status)",
        ],
    ),
    (
        6,
        "operations inventory, unified logs, drift history, and guarded management actions",
        [
            "ALTER TABLE sync_jobs DROP CONSTRAINT IF EXISTS sync_jobs_type_chk",
            "ALTER TABLE sync_jobs ADD CONSTRAINT sync_jobs_type_chk CHECK (job_type IN ('account_sync','project_inventory','project_logs','management_action'))",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS constraint_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS index_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS db_function_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS trigger_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS extension_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS storage_bucket_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE project_inventory_summary ADD COLUMN IF NOT EXISTS log_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE incidents ADD COLUMN IF NOT EXISTS origin VARCHAR(32) NOT NULL DEFAULT 'probe'",
            "ALTER TABLE incidents ADD COLUMN IF NOT EXISTS fingerprint VARCHAR(128)",
            "ALTER TABLE incidents ADD COLUMN IF NOT EXISTS source_event_id TEXT",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_incident_open_log_fingerprint ON incidents(account_id,fingerprint) WHERE status='open' AND origin='log' AND fingerprint IS NOT NULL",
            "CREATE INDEX IF NOT EXISTS idx_incidents_origin_detected ON incidents(origin,last_detected_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS project_constraints (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                constraint_name VARCHAR(255) NOT NULL,
                constraint_type VARCHAR(64),
                definition TEXT,
                referenced_schema VARCHAR(160),
                referenced_table VARCHAR(255),
                validated BOOLEAN,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,table_name,constraint_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_indexes (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                index_name VARCHAR(255) NOT NULL,
                is_unique BOOLEAN NOT NULL DEFAULT FALSE,
                is_primary BOOLEAN NOT NULL DEFAULT FALSE,
                definition TEXT,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,index_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_db_functions (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                function_name VARCHAR(255) NOT NULL,
                identity_arguments TEXT NOT NULL DEFAULT '',
                result_type TEXT,
                language VARCHAR(80),
                function_kind VARCHAR(32),
                volatility VARCHAR(32),
                security_definer BOOLEAN NOT NULL DEFAULT FALSE,
                definition TEXT,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,function_name,identity_arguments)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_triggers (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                schema_name VARCHAR(160) NOT NULL,
                table_name VARCHAR(255) NOT NULL,
                trigger_name VARCHAR(255) NOT NULL,
                enabled VARCHAR(16),
                definition TEXT,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,schema_name,table_name,trigger_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_extensions (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                extension_name VARCHAR(255) NOT NULL,
                schema_name VARCHAR(160),
                version VARCHAR(160),
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,extension_name)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_storage_buckets (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                bucket_id TEXT NOT NULL,
                name TEXT NOT NULL,
                owner TEXT,
                is_public BOOLEAN NOT NULL DEFAULT FALSE,
                file_size_limit BIGINT,
                allowed_mime_types JSONB NOT NULL DEFAULT '[]'::jsonb,
                created_at_remote TIMESTAMPTZ,
                updated_at_remote TIMESTAMPTZ,
                metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,bucket_id)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_logs (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                remote_id TEXT NOT NULL,
                event_timestamp TIMESTAMPTZ NOT NULL,
                source VARCHAR(120),
                severity VARCHAR(80),
                event_message TEXT,
                log_attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
                synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(account_id,remote_id)
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_project_logs_account_time ON project_logs(account_id,event_timestamp DESC)",
            "CREATE INDEX IF NOT EXISTS idx_project_logs_source_time ON project_logs(account_id,source,event_timestamp DESC)",
            """
            CREATE TABLE IF NOT EXISTS project_resource_state (
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                resource_type VARCHAR(80) NOT NULL,
                fingerprint VARCHAR(64) NOT NULL,
                item_count INTEGER NOT NULL DEFAULT 0,
                resource_map JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_synced_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY(account_id,resource_type)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_drift_events (
                id BIGSERIAL PRIMARY KEY,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                resource_type VARCHAR(80) NOT NULL,
                old_fingerprint VARCHAR(64),
                new_fingerprint VARCHAR(64) NOT NULL,
                added_count INTEGER NOT NULL DEFAULT 0,
                removed_count INTEGER NOT NULL DEFAULT 0,
                changed_count INTEGER NOT NULL DEFAULT 0,
                details JSONB NOT NULL DEFAULT '{}'::jsonb,
                detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_project_drift_account_time ON project_drift_events(account_id,detected_at DESC)",
            """
            CREATE TABLE IF NOT EXISTS management_actions (
                id BIGSERIAL PRIMARY KEY,
                connection_id BIGINT NOT NULL REFERENCES supabase_connections(id) ON DELETE CASCADE,
                account_id BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                action_type VARCHAR(80) NOT NULL,
                status VARCHAR(32) NOT NULL DEFAULT 'pending',
                requested_by TEXT NOT NULL,
                payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                result JSONB NOT NULL DEFAULT '{}'::jsonb,
                error TEXT,
                requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                started_at TIMESTAMPTZ,
                finished_at TIMESTAMPTZ,
                CONSTRAINT management_actions_type_chk CHECK (action_type IN ('update_auth_config','update_realtime_config','update_storage_config','update_edge_function_settings')),
                CONSTRAINT management_actions_status_chk CHECK (status IN ('pending','running','done','failed','cancelled'))
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_management_actions_account_time ON management_actions(account_id,requested_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_management_actions_status ON management_actions(status,requested_at)",
            "CREATE INDEX IF NOT EXISTS idx_project_constraints_account_table ON project_constraints(account_id,schema_name,table_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_indexes_account_table ON project_indexes(account_id,schema_name,table_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_db_functions_account_schema ON project_db_functions(account_id,schema_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_triggers_account_table ON project_triggers(account_id,schema_name,table_name)",
            "CREATE INDEX IF NOT EXISTS idx_project_storage_buckets_account ON project_storage_buckets(account_id,is_public)",
        ],
    ),
]


def apply_migrations() -> list[int]:
    applied_now: list[int] = []
    with db_connection() as conn:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(9120260605)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
            for version, description, statements in MIGRATIONS:
                if version in applied:
                    continue
                for statement in statements:
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, description) VALUES (%s, %s)",
                    (version, description),
                )
                applied_now.append(version)
    return applied_now
