# SupCloud Control Plane v5.1.0

SupCloud is a centralized operations and monitoring plane for a fleet of Supabase projects.
It is not a ping page. It schedules real project probes, stores operational history in its own PostgreSQL database, retries failed work, opens incidents with diagnostic categories, escalates age-based alerts, and exposes one control dashboard for the whole fleet.

## Architecture

```text
Systemd Scheduler
      ↓
check_jobs (PostgreSQL)
      ↓
SupCloud Worker
      ↓
Probe Engine
 ├─ Auth Health
 ├─ REST Table
 ├─ REST Root
 ├─ Postgres RPC
 ├─ Edge Function
 └─ Custom HTTPS
      ↓
probe_results + incidents + check_logs
      ↓
Dashboard / Alerts / Audit
```

## Probe semantics

A project can have multiple probes. A probe can be **Required** or **Optional**.
A full scheduled check succeeds only when all enabled Required probes succeed. Optional probe failures remain visible as incidents but do not mark the full keep-alive cycle as failed.

Supported probe types:

- `auth_health`: safe `/auth/v1/health` check for project reachability and API-key acceptance.
- `rest_table`: minimal `SELECT ... LIMIT 1` through Supabase Data API. Recommended default.
- `rest_root`: PostgREST/OpenAPI root. Restricted to `sb_secret_` / legacy `service_role` keys to avoid false failures from public-key 403 responses.
- `rpc`: calls a dedicated Postgres function. Configure a read-only/no-side-effect function.
- `edge_function`: checks a named Supabase Edge Function.
- `custom_http`: checks a specific HTTPS endpoint and expected status.

The engine classifies failures into operational categories such as:
`invalid_api_key`, `authentication_error`, `rls_blocked`, `table_missing`, `rest_api_error`, `database_error`, `dns_error`, `tls_error`, `timeout`, `rate_limited`, `project_unreachable`, and `configuration_error`.

## Database schema

Core tables:

- `accounts`: project registry and last full-cycle state.
- `account_probes`: per-project monitoring strategies.
- `check_jobs`: worker queue and retry state.
- `probe_results`: every individual probe result.
- `check_logs`: aggregated full-cycle history.
- `incidents`: immediate probe failures, automatically resolved by recovery.
- `alerts`: 48/72-hour protection escalation.
- `audit_logs`: operator actions.
- `runtime_heartbeats`: worker/scheduler/maintenance heartbeat state.
- `admin_users`: dashboard authentication.

Migration `3` upgrades v4 installations in-place and creates a default safe `Database REST` probe for existing projects. Migration `4` adds `auth_health` support and an optional `Auth & API Key` probe to existing projects.

## Supabase API key compatibility

- `sb_publishable_...` and `sb_secret_...`: sent using the `apikey` header.
- legacy `anon` / `service_role` JWT keys: sent as `apikey` and Bearer JWT.
- key type is detected and displayed per project.

## Safe database bootstrap

For the default DB-backed probe, run `scripts/supabase_keepalive_bootstrap.sql` once in the monitored Supabase project. It creates:

- `public.supcloud_keepalive`: one marker row, SELECT only.
- optional `public.supcloud_health()`: stable read-only RPC probe.

It does not write business data during monitoring.

## Production deployment

First deployment:

```bash
cd /var/www/apps/supcloud
bash scripts/deploy.sh
```

HTTP-only infrastructure test:

```bash
bash scripts/deploy.sh --no-tls
```

`--no-tls` is only for health validation. Production login uses Secure cookies and therefore requires HTTPS.

Upgrade an existing deployment without replacing `/etc/supcloud/supcloud.env`:

```bash
bash scripts/deploy.sh --upgrade
```

The deploy script:

1. installs system dependencies;
2. creates/repairs the `supcloud` OS user and protected directories;
3. prepares PostgreSQL role/database;
4. creates the Python virtual environment;
5. creates or preserves the production environment file;
6. detects the real local PostgreSQL port and normalizes a local DB URL to it;
7. synchronizes the PostgreSQL role password with the environment URL;
8. runs all migrations;
9. enables web/worker/timers, Nginx and TLS;
10. queues an initial fleet check and validates `/healthz`.

## Legacy SQLite migration

For a server that still has `data/supcloud.db`:

```bash
sudo -u supcloud bash -lc '
set -a
source /etc/supcloud/supcloud.env
set +a
cd /var/www/apps/supcloud
./venv/bin/python -m supcloud.cli import-sqlite --sqlite-path data/supcloud.db
'
```

Legacy custom/function URLs are **not** reactivated automatically. Imported projects receive a safe DB REST probe instead. This avoids invoking old endpoints that may have side effects.

## Operational commands

```bash
./az.sh status
./az.sh health
./az.sh migrate
./az.sh enqueue
./az.sh verify
./az.sh logs
```

Full verification:

```bash
bash scripts/verify_deployment.sh
```

## Web control center

Navigation:

- **Overview** — fleet KPIs, runtime services, health matrix, incidents, jobs, recent probes.
- **Projects** — searchable registry and project health cards.
- **Project Control** — probes, full check, Quick Diagnostics, single-probe test, pause/resume, key rotation, incidents, jobs, results, audit.
- **Audit Trail** — dedicated governance log for operator actions, diagnostics, and configuration changes.
- **Jobs** — pending/running/done/failed queue with failed-job retry.
- **Incidents** — open/resolved diagnostic incidents.
- **Activity** — raw probe results and full-cycle history.
- **System** — PostgreSQL, Worker, Scheduler, timers, backup and operational policy.

## Runtime services

- `supcloud-web.service`
- `supcloud-worker.service`
- `supcloud-keepalive-enqueue.timer`
- `supcloud-control-sync-enqueue.timer`
- `supcloud-alerts.timer`
- `supcloud-cleanup.timer`
- `supcloud-backup.timer`

The worker writes a heartbeat every ~20 seconds. Scheduler, alerts, cleanup and backups also write runtime heartbeats when they execute.

## SupCloud 6 control-plane direction

SupCloud now separates **management inventory** from **runtime monitoring**:

- **Supabase Connections:** encrypted PAT-based Management API connections.
- **Account Sync:** automatic Organizations and Projects discovery.
- **Project Inventory:** tables/columns/RLS plus constraints, indexes, functions, triggers, extensions, Realtime publications, Edge Functions and Storage Buckets.
- **Unified Observability:** current Management API log polling plus an optional authenticated Custom HTTP Log Drain receiver for near-real-time ingestion.
- **Incidents & Drift:** correlated log incidents and resource drift history across inventory snapshots.
- **Guarded Operations:** allow-listed and audited Auth/Realtime/Storage/Edge settings changes, disabled by default.
- **Health:** the existing probe/keep-alive system remains available as an operational health layer.

Management writes are opt-in with `SUPCLOUD_MANAGEMENT_WRITES_ENABLED=true`. Near-real-time HTTP drain ingestion is opt-in with `SUPCLOUD_LOG_DRAIN_TOKEN`; otherwise SupCloud uses Management API polling.



## Fresh installation (Ubuntu 24.04)

This release includes a clean deployment path; the previous `/var/www/apps/supcloud` directory is **not required**. Extract the release to `/root/supcloud-release`, then:

```bash
cd /root/supcloud-release/supcloud
bash scripts/install_fresh.sh
```

The installer provisions packages, PostgreSQL, an isolated virtualenv, environment settings, Nginx, systemd units, schema migrations, and an initial admin account if missing. Initial credentials are written to `/root/supcloud-admin-credentials.txt` (mode 0600). The domain must resolve to the server for Let's Encrypt issuance. If HTTPS cannot be provisioned, the script cannot be considered a complete public production deployment.

Before enabling it for users, run `bash /var/www/apps/supcloud/scripts/verify_deployment.sh`. The installer runs the unit tests plus `scripts/smoke_test.py`.
