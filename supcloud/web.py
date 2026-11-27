from __future__ import annotations

import hmac
import json
import logging
from datetime import timedelta
from functools import wraps
from typing import Any

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from psycopg.errors import UniqueViolation
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash

from . import __version__
from .config import get_settings
from .database import check_database
from .control_plane_repository import (
    create_connection,
    enqueue_sync_job,
    fleet_metrics,
    get_connection,
    get_managed_project_by_ref,
    get_project_control_plane,
    list_connections,
    list_managed_projects,
    list_organizations,
    list_sync_jobs,
    project_inventory_edge_functions,
    project_auth_users,
    project_api_keys,
    project_inventory_policies,
    project_inventory_tables,
    project_realtime_tables,
    project_service_configs,
)
from .integrations.supabase_management import SupabaseManagementClient, SupabaseManagementError
from .log_drain import decode_log_drain_body, normalize_log_drain_batch
from .management_actions import validate_management_payload
from .operations_repository import (
    create_management_action,
    list_drift_events,
    list_fleet_project_logs,
    list_fleet_drift_events,
    list_management_actions,
    list_project_constraints,
    list_project_db_functions,
    list_project_extensions,
    list_project_indexes,
    list_project_logs,
    upsert_project_logs,
    list_project_storage_buckets,
    list_project_triggers,
)
from .probes import PROBE_TYPES, execute_probe
from .repositories import (
    add_audit,
    create_account,
    create_probe,
    dashboard_metrics,
    delete_account,
    delete_probe,
    enqueue_account,
    enqueue_all,
    enqueue_probe,
    find_admin,
    get_account,
    get_probe,
    get_recent_logs,
    list_accounts,
    list_audit,
    list_incidents,
    list_jobs,
    list_open_alerts,
    list_probe_results,
    list_probes,
    mark_admin_login,
    retry_failed_job,
    resolve_incident,
    toggle_account,
    toggle_probe,
    update_account,
    update_probe,
)
from .runtime import runtime_snapshot
from .security import csrf_protected, csrf_token, safe_next_url
from .validation import extract_project_ref, is_valid_https_url, normalize_url, validate_identifier, validate_table_name

logger = logging.getLogger(__name__)

PROBE_LABELS = {
    "auth_health": "Auth & API Key Health",
    "rest_table": "Database REST Table",
    "rest_root": "REST API Root",
    "rpc": "Postgres RPC",
    "edge_function": "Edge Function",
    "custom_http": "Custom HTTPS",
}

FAILURE_LABELS = {
    "healthy": "سليم",
    "authentication_error": "خطأ مصادقة",
    "invalid_api_key": "API Key غير صالح",
    "rest_api_error": "خطأ REST API",
    "database_error": "خطأ قاعدة البيانات",
    "table_missing": "الجدول غير موجود",
    "rls_blocked": "RLS يمنع الوصول",
    "dns_error": "خطأ DNS",
    "tls_error": "خطأ TLS",
    "timeout": "انتهاء مهلة",
    "rate_limited": "Rate Limited",
    "project_unreachable": "المشروع غير متاح",
    "configuration_error": "خطأ إعداد",
    "http_error": "خطأ HTTP",
}


def _is_json_request() -> bool:
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or "json" in request.headers.get("Accept", "")


def _project_payload_from_form(*, existing_has_key: bool = False) -> dict[str, Any]:
    settings = get_settings()
    name = request.form.get("name", "").strip()
    project_url = normalize_url(request.form.get("project_url", ""))
    api_key = request.form.get("api_key", "").strip() or None
    clear_api_key = request.form.get("clear_api_key") == "1"
    project_ref = request.form.get("project_ref", "").strip() or extract_project_ref(project_url)
    if not name:
        raise ValueError("اسم المشروع مطلوب.")
    if not is_valid_https_url(project_url):
        raise ValueError("رابط المشروع يجب أن يكون HTTPS صالحًا.")
    is_active = request.form.get("is_active", "1") == "1"
    if clear_api_key and is_active:
        raise ValueError("أوقف المراقبة أولًا إذا كنت تريد حذف API Key.")
    if not api_key and not existing_has_key and not clear_api_key:
        raise ValueError("API Key مطلوب لمراقبة Supabase APIs.")
    try:
        interval = int(request.form.get("keepalive_interval_hours", settings.keepalive_interval_hours))
    except ValueError as exc:
        raise ValueError("دورية الفحص غير صالحة.") from exc
    if not 1 <= interval <= 168:
        raise ValueError("دورية الفحص يجب أن تكون بين 1 و168 ساعة.")
    probe_type = request.form.get("initial_probe_type", "rest_table").strip()
    if probe_type not in PROBE_TYPES:
        raise ValueError("نوع Probe غير مدعوم.")
    keepalive_table = validate_table_name(request.form.get("keepalive_table", "supcloud_keepalive"))
    rest_schema = validate_identifier(request.form.get("rest_schema", "public") or "public", label="Schema")
    rest_select_column = validate_identifier(request.form.get("rest_select_column", "id") or "id", label="عمود الفحص")
    return {
        "name": name,
        "project_url": project_url,
        "project_ref": project_ref,
        "keepalive_interval_hours": interval,
        "api_key": api_key,
        "clear_api_key": clear_api_key,
        "is_active": is_active,
        "notes": request.form.get("notes", "").strip() or None,
        "initial_probe_type": probe_type,
        "keepalive_table": keepalive_table,
        "rest_schema": rest_schema,
        "rest_select_column": rest_select_column,
        "rpc_function": request.form.get("rpc_function", "supcloud_health").strip(),
        "edge_function": request.form.get("edge_function", "health").strip(),
        "custom_path": request.form.get("custom_path", "/healthz").strip(),
    }


def _probe_payload_from_form() -> dict[str, Any]:
    name = request.form.get("name", "").strip()
    probe_type = request.form.get("probe_type", "rest_table").strip()
    if not name:
        raise ValueError("اسم Probe مطلوب.")
    if probe_type not in PROBE_TYPES:
        raise ValueError("نوع Probe غير مدعوم.")
    required = request.form.get("required", "1") == "1"
    enabled = request.form.get("enabled", "1") == "1"
    config: dict[str, Any] = {}
    if probe_type == "rest_table":
        config = {
            "table": validate_table_name(request.form.get("table", "supcloud_keepalive")),
            "schema": validate_identifier(request.form.get("rest_probe_schema", "public") or "public", label="Schema"),
            "select_column": validate_identifier(request.form.get("select_column", "id") or "id", label="عمود الفحص"),
        }
    elif probe_type == "rpc":
        config = {
            "function": validate_identifier(request.form.get("rpc_probe_function", ""), label="اسم RPC"),
            "schema": validate_identifier(request.form.get("rpc_probe_schema", "public") or "public", label="Schema"),
            "args": {},
        }
    elif probe_type == "edge_function":
        function = request.form.get("edge_probe_function", "").strip().strip("/")
        if not function:
            raise ValueError("اسم Edge Function مطلوب.")
        config = {"function": function, "method": request.form.get("edge_probe_method", "GET").upper()}
    elif probe_type == "custom_http":
        path = request.form.get("custom_probe_path", "").strip()
        if not path:
            raise ValueError("Custom HTTP يحتاج path أو URL.")
        config = {
            "path": path,
            "method": request.form.get("custom_probe_method", "GET").upper(),
            "send_supabase_key": request.form.get("custom_send_supabase_key") == "1",
        }
        expected = request.form.get("custom_expected_status", "200").strip()
        if expected.isdigit():
            config["expected_status"] = int(expected)
    try:
        timeout = int(request.form.get("timeout_seconds", get_settings().ping_timeout_seconds))
    except ValueError as exc:
        raise ValueError("Timeout غير صالح.") from exc
    config["timeout_seconds"] = max(2, min(timeout, 120))
    return {"name": name, "probe_type": probe_type, "required": required, "enabled": enabled, "config": config, "sort_order": 100}


def create_app() -> Flask:
    settings = get_settings()
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config.update(
        SECRET_KEY=settings.secret_key,
        SESSION_COOKIE_NAME="supcloud_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=settings.force_https_cookies,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=settings.session_hours),
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,
    )

    @app.after_request
    def security_headers(response):
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'",
        )
        h["Server"] = "supcloud"
        return response

    @app.context_processor
    def inject_globals():
        return {
            "app_name": settings.app_name,
            "app_version": __version__,
            "csrf_token": csrf_token,
            "probe_labels": PROBE_LABELS,
            "failure_labels": FAILURE_LABELS,
        }

    def login_required(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if not session.get("admin_id"):
                return redirect(url_for("login", next=request.path))
            return view_func(*args, **kwargs)
        return wrapped

    def actor_email() -> str:
        return str(session.get("admin_email") or "system")

    def _diagnostic_outcome(account: dict[str, Any], mode: str) -> tuple[bool, str, list[dict[str, Any]]]:
        probes = list_probes(int(account["id"]), enabled_only=True)
        if mode == "credentials":
            selected = [{
                "id": 0, "account_id": account["id"], "name": "Auth & API Key",
                "probe_type": "auth_health", "enabled": True, "required": False, "config": {},
            }]
        elif mode == "rest":
            selected = [p for p in probes if p["probe_type"] == "rest_table"]
            if not selected:
                selected = [{
                    "id": 0, "account_id": account["id"], "name": "Database REST",
                    "probe_type": "rest_table", "enabled": True, "required": True,
                    "config": {"table": account.get("keepalive_table") or "supcloud_keepalive", "schema": "public", "select_column": "id"},
                }]
            selected = selected[:1]
        elif mode == "database":
            selected = [p for p in probes if p["probe_type"] in {"rest_table", "rpc"}]
            if not selected:
                return False, "لا يوجد Database Probe مفعّل. أضف REST Table أو RPC Probe أولًا.", []
        else:
            raise ValueError("Diagnostic mode غير مدعوم.")

        rows: list[dict[str, Any]] = []
        for probe in selected:
            outcome = execute_probe(account, probe)
            rows.append({
                "probe": probe.get("name") or probe.get("probe_type"),
                "ok": outcome.ok,
                "category": outcome.failure_category,
                "http_code": outcome.http_code,
                "duration_ms": outcome.duration_ms,
                "endpoint": outcome.endpoint,
                "error": outcome.error,
            })
        ok = bool(rows) and all(row["ok"] for row in rows)
        if ok:
            label = " · ".join(f"{row['probe']}: OK ({row['duration_ms']}ms)" for row in rows)
            return True, label, rows
        failed = next(row for row in rows if not row["ok"])
        label = FAILURE_LABELS.get(str(failed["category"]), str(failed["category"]))
        detail = (failed.get("error") or "")[:220]
        return False, f"{failed['probe']}: {label}" + (f" — {detail}" if detail else ""), rows

    @app.get("/healthz")
    def healthz():
        database_ok = check_database()
        payload = {"ok": database_ok, "service": "supcloud", "version": __version__, "database": database_ok}
        return payload, 200 if database_ok else 503

    @app.get("/readyz")
    def readyz():
        return healthz()

    @app.post("/api/log-drain/<project_ref>")
    def receive_log_drain(project_ref: str):
        """Receive near-real-time Supabase Custom HTTP Log Drain batches.

        This endpoint is intentionally outside session/CSRF auth because Supabase
        calls it server-to-server. Authentication is an explicit shared header.
        """
        if not settings.log_drain_token:
            return {"ok": False, "error": "log drain receiver is not configured"}, 503
        supplied = request.headers.get("X-SupCloud-Drain-Token", "").strip()
        if not supplied or not hmac.compare_digest(supplied, settings.log_drain_token):
            abort(401)
        project = get_managed_project_by_ref(project_ref.strip())
        if not project or not project.get("is_active"):
            abort(404)
        try:
            items = decode_log_drain_body(
                request.get_data(cache=False),
                content_encoding=request.headers.get("Content-Encoding", ""),
            )
            rows = normalize_log_drain_batch(items)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}, 400
        outcome = upsert_project_logs(
            int(project["id"]),
            rows,
            quiet_minutes=settings.log_incident_quiet_minutes,
        )
        return {"ok": True, "project_ref": project_ref, **outcome}, 202

    @app.get("/metrics")
    def metrics():
        supplied = request.headers.get("Authorization", "").removeprefix("Bearer ").strip() or request.headers.get("X-Metrics-Token", "").strip()
        if not supplied or not hmac.compare_digest(supplied, settings.metrics_token):
            abort(401)
        values = dashboard_metrics()
        lines = [
            "# TYPE supcloud_accounts_total gauge", f"supcloud_accounts_total {values['total']}",
            "# TYPE supcloud_accounts_safe gauge", f"supcloud_accounts_safe {values['safe']}",
            "# TYPE supcloud_accounts_critical gauge", f"supcloud_accounts_critical {values['critical']}",
            "# TYPE supcloud_jobs_queued gauge", f"supcloud_jobs_queued {values['queued']}",
            "# TYPE supcloud_incidents_open gauge", f"supcloud_incidents_open {values['open_incidents']}",
        ]
        return "\n".join(lines) + "\n", 200, {"Content-Type": "text/plain; version=0.0.4; charset=utf-8"}

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if session.get("admin_id"):
            return redirect(url_for("dashboard"))
        if request.method == "POST":
            from .security import validate_csrf
            validate_csrf()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            admin = find_admin(email)
            if admin and admin["is_active"] and check_password_hash(admin["password_hash"], password):
                session.clear()
                session.permanent = True
                session["admin_id"] = int(admin["id"])
                session["admin_email"] = admin["email"]
                csrf_token()
                mark_admin_login(int(admin["id"]))
                add_audit(admin["email"], "login", "admin_user", int(admin["id"]))
                return redirect(safe_next_url(request.args.get("next"), url_for("dashboard")))
            flash("بيانات الدخول غير صحيحة.", "error")
        return render_template("login.html")

    @app.post("/logout")
    @login_required
    @csrf_protected
    def logout():
        add_audit(actor_email(), "logout", "admin_user", int(session.get("admin_id", 0)))
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def root():
        return redirect(url_for("dashboard"))

    @app.get("/monitoring")
    @login_required
    def dashboard():
        return render_template(
            "dashboard.html",
            metrics=dashboard_metrics(),
            fleet=fleet_metrics(),
            runtime=runtime_snapshot(),
            accounts=list_accounts(),
            connections=list_connections(),
            incidents=list_incidents(status="open", limit=8),
            jobs=list_jobs(limit=10),
            results=list_probe_results(limit=10),
            alerts=list_open_alerts(),
        )

    @app.get("/connections")
    @login_required
    def connections():
        return render_template(
            "connections.html",
            connections=list_connections(),
            organizations=list_organizations(),
            projects=list_managed_projects(),
            sync_jobs=list_sync_jobs(limit=40),
            fleet=fleet_metrics(),
        )

    @app.route("/connections/add", methods=["GET", "POST"])
    @login_required
    def add_connection():
        if request.method == "POST":
            from .security import validate_csrf
            validate_csrf()
            name = request.form.get("name", "").strip()
            token = request.form.get("access_token", "").strip()
            notes = request.form.get("notes", "").strip() or None
            if not name or not token:
                flash("اسم الاتصال وSupabase Personal Access Token مطلوبان.", "error")
                return render_template("connection_form.html")
            try:
                # Validate before persistence. The token is never written to audit logs.
                client = SupabaseManagementClient(token)
                orgs = client.list_organizations()
                connection_id = create_connection(name, token, token_type="pat", notes=notes)
                enqueue_sync_job("account_sync", connection_id=connection_id, trigger_source="connection_created")
                add_audit(actor_email(), "create_connection", "supabase_connection", connection_id, {"name": name, "organizations_visible": len(orgs)})
                flash("تم ربط حساب Supabase والتحقق من PAT. تمت إضافة مزامنة الحساب إلى Queue.", "success")
                return redirect(url_for("connection_detail", connection_id=connection_id))
            except UniqueViolation:
                flash("يوجد اتصال بهذا الاسم بالفعل.", "error")
            except (ValueError, SupabaseManagementError) as exc:
                flash(f"تعذر التحقق من اتصال Supabase: {exc}", "error")
        return render_template("connection_form.html")

    @app.get("/connections/<int:connection_id>")
    @login_required
    def connection_detail(connection_id: int):
        connection = get_connection(connection_id)
        if not connection:
            abort(404)
        return render_template(
            "connection_detail.html",
            connection=connection,
            organizations=list_organizations(connection_id),
            projects=list_managed_projects(connection_id),
            sync_jobs=list_sync_jobs(limit=60, connection_id=connection_id),
        )

    @app.post("/connections/<int:connection_id>/sync")
    @login_required
    @csrf_protected
    def sync_connection_route(connection_id: int):
        if not get_connection(connection_id):
            abort(404)
        queued = enqueue_sync_job("account_sync", connection_id=connection_id, trigger_source="manual_account_sync")
        add_audit(actor_email(), "enqueue_account_sync", "supabase_connection", connection_id, {"queued": queued})
        msg = "تمت إضافة مزامنة الحساب إلى Queue." if queued else "توجد مزامنة لهذا الحساب قيد التنفيذ بالفعل."
        if _is_json_request():
            return {"ok": True, "queued": queued, "message": msg}
        flash(msg, "success")
        return redirect(request.referrer or url_for("connection_detail", connection_id=connection_id))

    @app.get("/projects/<int:account_id>/resources")
    @login_required
    def project_resources(account_id: int):
        project = get_project_control_plane(account_id)
        if not project:
            abort(404)
        return render_template(
            "project_resources.html",
            project=project,
            tables=project_inventory_tables(account_id),
            policies=project_inventory_policies(account_id),
            realtime_tables=project_realtime_tables(account_id),
            auth_users=project_auth_users(account_id),
            api_keys=project_api_keys(account_id),
            edge_functions=project_inventory_edge_functions(account_id),
            service_configs=project_service_configs(account_id),
            constraints=list_project_constraints(account_id),
            indexes=list_project_indexes(account_id),
            db_functions=list_project_db_functions(account_id),
            triggers=list_project_triggers(account_id),
            extensions=list_project_extensions(account_id),
            storage_buckets=list_project_storage_buckets(account_id),
            unified_logs=list_project_logs(account_id, limit=120),
            drift_events=list_drift_events(account_id, limit=80),
            management_actions=list_management_actions(account_id, limit=40),
            management_writes_enabled=get_settings().management_writes_enabled,
            log_drain_enabled=bool(get_settings().log_drain_token),
            log_drain_path=url_for("receive_log_drain", project_ref=project.get("project_ref")) if project.get("project_ref") else None,
            sync_jobs=list_sync_jobs(limit=30, account_id=account_id),
        )

    @app.post("/projects/<int:account_id>/inventory/sync")
    @login_required
    @csrf_protected
    def sync_project_inventory_route(account_id: int):
        project = get_project_control_plane(account_id)
        if not project or not project.get("connection_id"):
            abort(404)
        queued = enqueue_sync_job("project_inventory", account_id=account_id, connection_id=int(project["connection_id"]), trigger_source="manual_inventory_sync")
        add_audit(actor_email(), "enqueue_project_inventory", "account", account_id, {"queued": queued})
        msg = "تمت إضافة مزامنة Inventory إلى Queue." if queued else "Inventory Sync لهذا المشروع قيد التنفيذ بالفعل."
        if _is_json_request():
            return {"ok": True, "queued": queued, "message": msg}
        flash(msg, "success")
        return redirect(request.referrer or url_for("project_resources", account_id=account_id))

    @app.post("/projects/<int:account_id>/logs/sync")
    @login_required
    @csrf_protected
    def sync_project_logs_route(account_id: int):
        project = get_project_control_plane(account_id)
        if not project or not project.get("connection_id"):
            abort(404)
        queued = enqueue_sync_job(
            "project_logs",
            account_id=account_id,
            connection_id=int(project["connection_id"]),
            trigger_source="manual_logs_sync",
        )
        add_audit(actor_email(), "enqueue_project_logs", "account", account_id, {"queued": queued})
        msg = "تمت إضافة مزامنة Unified Logs إلى Queue." if queued else "Log Sync لهذا المشروع قيد التنفيذ بالفعل."
        if _is_json_request():
            return {"ok": True, "queued": queued, "message": msg}
        flash(msg, "success")
        return redirect(request.referrer or url_for("project_resources", account_id=account_id))

    @app.post("/projects/<int:account_id>/management-actions")
    @login_required
    @csrf_protected
    def create_management_action_route(account_id: int):
        settings = get_settings()
        if not settings.management_writes_enabled:
            abort(403, description="Supabase management write actions are disabled")
        project = get_project_control_plane(account_id)
        if not project or not project.get("connection_id") or not project.get("project_ref"):
            abort(404)
        confirmation = request.form.get("confirm_ref", "").strip()
        if confirmation != str(project["project_ref"]):
            flash("لم يتم إنشاء الإجراء: اكتب Project Ref حرفيًا للتأكيد.", "error")
            return redirect(url_for("project_resources", account_id=account_id))
        action_type = request.form.get("action_type", "").strip()
        raw_payload = request.form.get("payload_json", "{}").strip() or "{}"
        try:
            parsed = json.loads(raw_payload)
            payload = validate_management_payload(action_type, parsed)
        except (ValueError, json.JSONDecodeError) as exc:
            flash(f"Management Action غير صالح: {exc}", "error")
            return redirect(url_for("project_resources", account_id=account_id))
        action_id = create_management_action(
            connection_id=int(project["connection_id"]),
            account_id=account_id,
            action_type=action_type,
            requested_by=actor_email(),
            payload=payload,
        )
        queued = enqueue_sync_job(
            "management_action",
            connection_id=int(project["connection_id"]),
            account_id=account_id,
            trigger_source="web_management_action",
            payload={"action_id": action_id},
        )
        add_audit(
            actor_email(), "create_management_action", "management_action", action_id,
            {"account_id": account_id, "action_type": action_type, "queued": queued, "fields": sorted(payload)},
        )
        flash("تم تسجيل Management Action وإضافته إلى Queue." if queued else "تم تسجيل الإجراء لكن لم تتم إضافته إلى Queue.", "success" if queued else "error")
        return redirect(url_for("project_resources", account_id=account_id))

    @app.get("/api/fleet")
    @login_required
    def api_fleet():
        return {
            "metrics": fleet_metrics(),
            "connections": list_connections(),
            "projects": list_managed_projects(),
        }

    @app.get("/projects")
    @login_required
    def projects():
        managed_rows = list_managed_projects()
        return render_template(
            "projects.html",
            accounts=list_accounts(),
            metrics=dashboard_metrics(),
            fleet=fleet_metrics(),
            managed_projects={int(row["id"]): row for row in managed_rows},
        )

    @app.get("/projects/<int:account_id>")
    @login_required
    def project_detail(account_id: int):
        account = get_account(account_id)
        if not account:
            abort(404)
        return render_template(
            "project_detail.html",
            account=account,
            probes=list_probes(account_id),
            jobs=list_jobs(account_id, limit=20),
            results=list_probe_results(account_id, limit=30),
            incidents=list_incidents(account_id, limit=20),
            audits=list_audit(account_id, limit=20),
        )

    @app.get("/jobs")
    @login_required
    def jobs():
        status = request.args.get("status") or None
        return render_template("jobs.html", jobs=list_jobs(status=status, limit=250), selected_status=status)

    @app.get("/incidents")
    @login_required
    def incidents():
        status = request.args.get("status") or None
        return render_template("incidents.html", incidents=list_incidents(status=status, limit=250), selected_status=status, alerts=list_open_alerts())

    @app.get("/logs")
    @login_required
    def logs():
        return render_template(
            "logs.html",
            recent_logs=get_recent_logs(limit=100),
            probe_results=list_probe_results(limit=100),
            unified_logs=list_fleet_project_logs(limit=250),
            drift_events=list_fleet_drift_events(limit=100),
            audits=list_audit(limit=100),
        )

    @app.get("/audit")
    @login_required
    def audit_trail():
        return render_template("audit.html", entries=list_audit(limit=300))

    @app.get("/settings")
    @login_required
    def settings_page():
        return render_template("settings.html", settings=settings, runtime=runtime_snapshot())

    @app.get("/guide")
    @login_required
    def guide():
        return render_template("guide.html")

    @app.get("/api/accounts/health")
    @login_required
    def api_accounts_health():
        accounts = list_accounts()
        return {
            "metrics": dashboard_metrics(),
            "accounts": [{
                "id": a["id"], "name": a["name"], "project_url": a["project_url"], "project_ref": a.get("project_ref"),
                "key_type": a.get("key_type"), "protection_state": a["protection_state"], "health_score": a["health_score"],
                "latency_info": a["latency_info"], "last_keepalive_duration_ms": a.get("last_keepalive_duration_ms"),
                "hours_since_success": a.get("hours_since_success"), "last_keepalive_success_at": a.get("last_keepalive_success_at"),
                "next_keepalive_due_at": a.get("next_keepalive_due_at"), "last_keepalive_http_code": a.get("last_keepalive_http_code"),
                "last_failure_category": a.get("last_failure_category"), "last_failure_summary": a.get("last_failure_summary"),
                "is_active": a["is_active"], "has_api_key": a["has_api_key"], "recent_history": a.get("recent_history", []),
                "probe_count": a.get("probe_count", 0), "probe_summary": a.get("probe_summary", "0/0"), "open_incident_count": a.get("open_incident_count", 0),
            } for a in accounts],
        }

    @app.get("/api/overview")
    @login_required
    def api_overview():
        return {"metrics": dashboard_metrics(), "runtime": runtime_snapshot()}

    @app.route("/accounts/add", methods=["GET", "POST"])
    @login_required
    def add_account():
        if request.method == "POST":
            from .security import validate_csrf
            validate_csrf()
            try:
                payload = _project_payload_from_form()
                account_id = create_account(payload)
                add_audit(actor_email(), "create", "account", account_id, {"name": payload["name"]})
                enqueue_account(account_id, "account_created")
                flash("تمت إضافة المشروع وإنشاء أول Probe وإدراج فحص كامل.", "success")
                return redirect(url_for("project_detail", account_id=account_id))
            except UniqueViolation:
                flash("اسم المشروع أو Probe موجود بالفعل.", "error")
            except ValueError as exc:
                flash(str(exc), "error")
        return render_template("add_account.html")

    @app.route("/accounts/<int:account_id>/edit", methods=["GET", "POST"])
    @login_required
    def edit_account(account_id: int):
        account = get_account(account_id)
        if not account:
            abort(404)
        if request.method == "POST":
            from .security import validate_csrf
            validate_csrf()
            try:
                payload = _project_payload_from_form(existing_has_key=bool(account["has_api_key"]))
                update_account(account_id, payload)
                add_audit(actor_email(), "update", "account", account_id, {"name": payload["name"]})
                flash("تم تحديث إعدادات المشروع.", "success")
                return redirect(url_for("project_detail", account_id=account_id))
            except UniqueViolation:
                flash("اسم المشروع موجود بالفعل.", "error")
            except ValueError as exc:
                flash(str(exc), "error")
        return render_template("account_form.html", account=account)

    @app.post("/accounts/<int:account_id>/delete")
    @login_required
    @csrf_protected
    def remove_account(account_id: int):
        account = get_account(account_id)
        if not account:
            abort(404)
        delete_account(account_id)
        add_audit(actor_email(), "delete", "account", account_id, {"name": account["name"]})
        flash("تم حذف المشروع وكل سجلاته التشغيلية.", "success")
        return redirect(url_for("projects"))

    @app.post("/accounts/<int:account_id>/toggle")
    @login_required
    @csrf_protected
    def toggle(account_id: int):
        active = toggle_account(account_id)
        if active is None:
            abort(404)
        add_audit(actor_email(), "toggle", "account", account_id, {"is_active": active})
        message = "تم تشغيل المراقبة." if active else "تم إيقاف المراقبة."
        if _is_json_request():
            return {"ok": True, "is_active": active, "message": message}
        flash(message, "success")
        return redirect(request.referrer or url_for("projects"))

    @app.post("/accounts/<int:account_id>/check")
    @login_required
    @csrf_protected
    def check_one(account_id: int):
        if not get_account(account_id):
            abort(404)
        queued = enqueue_account(account_id, "manual")
        add_audit(actor_email(), "enqueue_full_check", "account", account_id, {"queued": queued})
        msg = "تم إدراج فحص كامل لكل Probes." if queued else "يوجد فحص كامل قيد التنفيذ بالفعل."
        if _is_json_request():
            return {"ok": True, "queued": queued, "message": msg}
        flash(msg, "success")
        return redirect(request.referrer or url_for("project_detail", account_id=account_id))

    @app.post("/accounts/check-all")
    @login_required
    @csrf_protected
    def check_all():
        queued = enqueue_all("manual_all")
        add_audit(actor_email(), "enqueue_all", "account", None, {"queued": queued})
        msg = f"تم إدراج {queued} مشروع للفحص الكامل."
        if _is_json_request():
            return {"ok": True, "queued": queued, "message": msg}
        flash(msg, "success")
        return redirect(request.referrer or url_for("dashboard"))

    @app.post("/projects/<int:account_id>/diagnostics/<mode>")
    @login_required
    @csrf_protected
    def project_diagnostic(account_id: int, mode: str):
        account = get_account(account_id)
        if not account:
            abort(404)
        if mode not in {"credentials", "rest", "database"}:
            abort(404)
        ok, message, results = _diagnostic_outcome(account, mode)
        add_audit(actor_email(), f"diagnostic_{mode}", "account", account_id, {
            "ok": ok,
            "results": [
                {
                    "probe": row["probe"],
                    "category": row["category"],
                    "http_code": row["http_code"],
                    "duration_ms": row["duration_ms"],
                } for row in results
            ],
        })
        payload = {"ok": ok, "message": message, "results": results}
        if _is_json_request():
            return payload, 200
        flash(message, "success" if ok else "error")
        return redirect(url_for("project_detail", account_id=account_id))

    @app.route("/projects/<int:account_id>/probes/add", methods=["GET", "POST"])
    @login_required
    def add_probe(account_id: int):
        account = get_account(account_id)
        if not account:
            abort(404)
        if request.method == "POST":
            from .security import validate_csrf
            validate_csrf()
            try:
                payload = _probe_payload_from_form()
                probe_id = create_probe(account_id, payload)
                add_audit(actor_email(), "create_probe", "probe", probe_id, {"account_id": account_id, "name": payload["name"]})
                flash("تمت إضافة Probe.", "success")
                return redirect(url_for("project_detail", account_id=account_id))
            except (ValueError, UniqueViolation) as exc:
                flash(str(exc), "error")
        return render_template("probe_form.html", account=account, probe=None)

    @app.route("/projects/<int:account_id>/probes/<int:probe_id>/edit", methods=["GET", "POST"])
    @login_required
    def edit_probe(account_id: int, probe_id: int):
        account = get_account(account_id)
        probe = get_probe(probe_id, account_id)
        if not account or not probe:
            abort(404)
        if request.method == "POST":
            from .security import validate_csrf
            validate_csrf()
            try:
                payload = _probe_payload_from_form()
                update_probe(probe_id, account_id, payload)
                add_audit(actor_email(), "update_probe", "probe", probe_id, {"account_id": account_id, "name": payload["name"]})
                flash("تم تحديث Probe.", "success")
                return redirect(url_for("project_detail", account_id=account_id))
            except (ValueError, UniqueViolation) as exc:
                flash(str(exc), "error")
        return render_template("probe_form.html", account=account, probe=probe)

    @app.post("/projects/<int:account_id>/probes/<int:probe_id>/check")
    @login_required
    @csrf_protected
    def check_probe(account_id: int, probe_id: int):
        if not get_probe(probe_id, account_id):
            abort(404)
        queued = enqueue_probe(account_id, probe_id)
        add_audit(actor_email(), "enqueue_probe", "probe", probe_id, {"account_id": account_id, "queued": queued})
        msg = "تم إدراج Probe للاختبار." if queued else "هذه Probe قيد الاختبار بالفعل."
        if _is_json_request():
            return {"ok": True, "queued": queued, "message": msg}
        flash(msg, "success")
        return redirect(url_for("project_detail", account_id=account_id))

    @app.post("/projects/<int:account_id>/probes/<int:probe_id>/toggle")
    @login_required
    @csrf_protected
    def toggle_probe_route(account_id: int, probe_id: int):
        enabled = toggle_probe(probe_id, account_id)
        if enabled is None:
            abort(404)
        add_audit(actor_email(), "toggle_probe", "probe", probe_id, {"account_id": account_id, "enabled": enabled})
        flash("تم تحديث حالة Probe.", "success")
        return redirect(url_for("project_detail", account_id=account_id))

    @app.post("/projects/<int:account_id>/probes/<int:probe_id>/delete")
    @login_required
    @csrf_protected
    def delete_probe_route(account_id: int, probe_id: int):
        probe = get_probe(probe_id, account_id)
        if not probe:
            abort(404)
        delete_probe(probe_id, account_id)
        add_audit(actor_email(), "delete_probe", "probe", probe_id, {"account_id": account_id, "name": probe["name"]})
        flash("تم حذف Probe.", "success")
        return redirect(url_for("project_detail", account_id=account_id))

    @app.post("/incidents/<int:incident_id>/resolve")
    @login_required
    @csrf_protected
    def resolve_incident_route(incident_id: int):
        resolved = resolve_incident(incident_id)
        add_audit(actor_email(), "resolve_incident", "incident", incident_id, {"resolved": resolved})
        flash("تم إغلاق الحادث يدويًا." if resolved else "الحادث مغلق بالفعل.", "success")
        return redirect(request.referrer or url_for("incidents"))

    @app.post("/jobs/<int:job_id>/retry")
    @login_required
    @csrf_protected
    def retry_job_route(job_id: int):
        retried = retry_failed_job(job_id)
        add_audit(actor_email(), "retry_job", "job", job_id, {"retried": retried})
        flash("تمت إعادة المهمة إلى Queue." if retried else "المهمة ليست في حالة Failed.", "success" if retried else "error")
        return redirect(request.referrer or url_for("jobs"))

    @app.errorhandler(400)
    def bad_request(error):
        logger.warning("SupCloud 400: %s — %s", request.path, error)
        return render_template("error.html", code=400, message="طلب غير صالح."), 400

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", code=404, message="الصفحة غير موجودة."), 404

    @app.errorhandler(500)
    def internal_error(error):
        logger.exception("SupCloud 500: %s", error)
        return render_template("error.html", code=500, message="حدث خطأ داخلي غير متوقع."), 500

    return app
