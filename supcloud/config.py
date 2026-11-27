from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def _as_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(name: str, default: int, minimum: int = 1, maximum: int = 10000) -> int:
    raw = os.getenv(name, str(default)).strip()
    value = int(raw)
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


@dataclass(frozen=True)
class Settings:
    app_name: str
    app_env: str
    secret_key: str
    database_url: str
    encryption_key: str
    metrics_token: str
    session_hours: int
    ping_timeout_seconds: int
    worker_poll_seconds: int
    db_pool_min_size: int
    db_pool_max_size: int
    log_retention_days: int
    job_retention_days: int
    audit_retention_days: int
    keepalive_interval_hours: int
    warning_after_hours: int
    critical_after_hours: int
    failure_requeue_hours: int
    max_attempts: int
    retry_base_minutes: int
    alert_webhook_url: str | None
    alert_webhook_token: str | None
    whatsapp_token: str | None
    whatsapp_phone_id: str | None
    whatsapp_recipient: str | None
    force_https_cookies: bool
    management_writes_enabled: bool
    logs_lookback_minutes: int
    logs_limit: int
    log_incident_quiet_minutes: int
    log_drain_token: str | None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    interval = _as_int("SUPCLOUD_KEEPALIVE_INTERVAL_HOURS", 24, 1, 168)
    warning = _as_int("SUPCLOUD_WARNING_AFTER_HOURS", 48, interval, 720)
    critical = _as_int("SUPCLOUD_CRITICAL_AFTER_HOURS", 72, warning + 1, 1440)
    return Settings(
        app_name=os.getenv("SUPCLOUD_APP_NAME", "SupCloud Control Plane").strip(),
        app_env=os.getenv("SUPCLOUD_ENV", "production").strip().lower(),
        secret_key=_required("SUPCLOUD_SECRET_KEY"),
        database_url=_required("SUPCLOUD_DATABASE_URL"),
        encryption_key=_required("SUPCLOUD_ENCRYPTION_KEY"),
        metrics_token=_required("SUPCLOUD_METRICS_TOKEN"),
        session_hours=_as_int("SUPCLOUD_SESSION_HOURS", 12, 1, 168),
        ping_timeout_seconds=_as_int("SUPCLOUD_PING_TIMEOUT", 20, 2, 120),
        worker_poll_seconds=_as_int("SUPCLOUD_WORKER_POLL_SECONDS", 5, 1, 300),
        db_pool_min_size=_as_int("SUPCLOUD_DB_POOL_MIN_SIZE", 1, 1, 20),
        db_pool_max_size=_as_int("SUPCLOUD_DB_POOL_MAX_SIZE", 8, 1, 50),
        log_retention_days=_as_int("SUPCLOUD_LOG_RETENTION_DAYS", 180, 7, 3650),
        job_retention_days=_as_int("SUPCLOUD_JOB_RETENTION_DAYS", 45, 7, 3650),
        audit_retention_days=_as_int("SUPCLOUD_AUDIT_RETENTION_DAYS", 365, 30, 3650),
        keepalive_interval_hours=interval,
        warning_after_hours=warning,
        critical_after_hours=critical,
        failure_requeue_hours=_as_int("SUPCLOUD_FAILURE_REQUEUE_HOURS", 6, 1, 48),
        max_attempts=_as_int("SUPCLOUD_MAX_ATTEMPTS", 3, 1, 10),
        retry_base_minutes=_as_int("SUPCLOUD_RETRY_BASE_MINUTES", 15, 1, 720),
        alert_webhook_url=os.getenv("SUPCLOUD_ALERT_WEBHOOK_URL", "").strip() or None,
        alert_webhook_token=os.getenv("SUPCLOUD_ALERT_WEBHOOK_TOKEN", "").strip() or None,
        whatsapp_token=os.getenv("SUPCLOUD_WHATSAPP_TOKEN", "").strip() or None,
        whatsapp_phone_id=os.getenv("SUPCLOUD_WHATSAPP_PHONE_ID", "").strip() or None,
        whatsapp_recipient=os.getenv("SUPCLOUD_WHATSAPP_RECIPIENT", "").strip() or None,
        force_https_cookies=_as_bool("SUPCLOUD_FORCE_HTTPS_COOKIES", True),
        management_writes_enabled=_as_bool("SUPCLOUD_MANAGEMENT_WRITES_ENABLED", False),
        logs_lookback_minutes=_as_int("SUPCLOUD_LOGS_LOOKBACK_MINUTES", 30, 1, 1440),
        logs_limit=_as_int("SUPCLOUD_LOGS_LIMIT", 500, 10, 5000),
        log_incident_quiet_minutes=_as_int("SUPCLOUD_LOG_INCIDENT_QUIET_MINUTES", 30, 5, 1440),
        log_drain_token=os.getenv("SUPCLOUD_LOG_DRAIN_TOKEN", "").strip() or None,
    )
