from __future__ import annotations

import hashlib
import re
from typing import Any


def _log_fingerprint(source: str, category: str, dimension: str) -> str:
    raw = f"{source}|{category}|{dimension}".encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()[:64]


def _normalize_message(value: Any) -> str:
    message = str(value or "").strip()
    message = re.sub(r"\b\d{3,}\b", "#", message)
    message = re.sub(r"[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}", "<uuid>", message)
    return message[:220]


def classify_log_incident(row: dict[str, Any]) -> dict[str, str] | None:
    source = str(row.get("source") or "unknown").strip() or "unknown"
    severity_text = str(row.get("severity_text") or "").upper()
    attrs = row.get("log_attributes") if isinstance(row.get("log_attributes"), dict) else {}
    event_message = str(row.get("event_message") or "")
    status_raw = (
        attrs.get("response.status_code")
        or attrs.get("res.statusCode")
        or attrs.get("status_code")
        or "0"
    )
    try:
        status_code = int(str(status_raw))
    except (TypeError, ValueError):
        status_code = 0
    sqlstate = str(attrs.get("parsed.sql_state_code") or "").strip()
    error_severity = str(attrs.get("parsed.error_severity") or "").upper()

    category: str | None = None
    severity = "warning"
    if source == "postgres_logs" and (
        severity_text in {"ERROR", "FATAL", "PANIC"}
        or error_severity in {"ERROR", "FATAL", "PANIC"}
        or sqlstate
    ):
        category = "postgres_error"
        if (
            severity_text in {"FATAL", "PANIC"}
            or error_severity in {"FATAL", "PANIC"}
            or sqlstate.startswith(("53", "57", "XX"))
        ):
            severity = "critical"
    elif status_code >= 500:
        category = f"{source}_5xx"
        severity = "critical" if status_code in {502, 503, 504} else "warning"
    elif severity_text in {"ERROR", "FATAL", "PANIC"}:
        category = f"{source}_error"
        severity = "critical" if severity_text in {"FATAL", "PANIC"} else "warning"

    if not category:
        return None

    dimension = (
        sqlstate
        or str(
            attrs.get("request.path")
            or attrs.get("path")
            or attrs.get("function_id")
            or attrs.get("function_slug")
            or ""
        )
        or _normalize_message(event_message)
    )
    fingerprint = _log_fingerprint(source, category, dimension)
    summary = _normalize_message(event_message) or f"{source}: {category}"
    return {"category": category, "severity": severity, "fingerprint": fingerprint, "summary": summary}
