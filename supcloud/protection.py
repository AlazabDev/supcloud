from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

PROTECTION_STATES = {"safe", "retrying", "warning", "critical", "pending", "disabled"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def protection_state(
    account: dict[str, Any],
    *,
    warning_after_hours: int,
    critical_after_hours: int,
    now: datetime | None = None,
) -> str:
    if not account.get("is_active", True):
        return "disabled"
    current = _aware(now) or utc_now()
    last_success = _aware(account.get("last_keepalive_success_at"))
    last_checked = _aware(account.get("last_keepalive_checked_at"))
    created_at = _aware(account.get("created_at")) or current
    baseline = last_success or created_at
    age = current - baseline
    if age >= timedelta(hours=critical_after_hours):
        return "critical"
    if age >= timedelta(hours=warning_after_hours):
        return "warning"
    if last_success is None and last_checked is None:
        return "pending"
    if account.get("last_keepalive_status") == "fail":
        return "retrying"
    return "safe"


def hours_since_success(account: dict[str, Any], *, now: datetime | None = None) -> int | None:
    last_success = _aware(account.get("last_keepalive_success_at"))
    if last_success is None:
        return None
    current = _aware(now) or utc_now()
    return max(0, int((current - last_success).total_seconds() // 3600))


def next_due_at(account: dict[str, Any], *, default_interval_hours: int) -> datetime:
    interval = int(account.get("keepalive_interval_hours") or default_interval_hours)
    baseline = _aware(account.get("last_keepalive_success_at")) or _aware(account.get("created_at")) or utc_now()
    return baseline + timedelta(hours=interval)


def retry_delay_minutes(attempt_count: int, *, base_minutes: int) -> int:
    exponent = max(0, int(attempt_count) - 1)
    return min(base_minutes * (2**exponent), 12 * 60)


def calculate_health_score(account: dict[str, Any], state: str) -> int:
    if state == "disabled" or not account.get("is_active", True):
        return 0
    
    base_scores = {
        "safe": 100,
        "retrying": 75,
        "pending": 60,
        "warning": 40,
        "critical": 10,
        "disabled": 0,
    }
    score = base_scores.get(state, 50)
    
    # Latency penalty
    duration = account.get("last_keepalive_duration_ms") or account.get("last_duration_ms")
    if duration is not None:
        if duration > 1000:
            score -= 10
        elif duration > 500:
            score -= 5
            
    # API key present check
    if not account.get("has_api_key", True) and not account.get("encrypted_api_key"):
        score -= 30

    # Optional probe incidents can degrade health without making the full check fail.
    incidents = int(account.get("open_incident_count") or 0)
    if incidents:
        score -= min(30, incidents * 10)

    return max(0, min(100, score))


def latency_rating(duration_ms: int | None) -> dict[str, str]:
    if duration_ms is None:
        return {"label": "—", "class": "unknown"}
    if duration_ms < 300:
        return {"label": "سريع جداً", "class": "fast"}
    if duration_ms <= 750:
        return {"label": "جيد", "class": "normal"}
    return {"label": "بطيء", "class": "slow"}

