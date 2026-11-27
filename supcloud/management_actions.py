from __future__ import annotations

from typing import Any

AUTH_FIELDS = {
    "site_url",
    "disable_signup",
    "jwt_exp",
    "mailer_autoconfirm",
    "mailer_allow_unverified_email_sign_ins",
}
REALTIME_FIELDS = {
    "private_only",
    "connection_pool",
    "postgres_changes_pool",
    "max_concurrent_users",
    "max_events_per_second",
    "max_bytes_per_second",
    "max_channels_per_client",
    "max_joins_per_second",
    "max_presence_events_per_second",
    "max_payload_size_in_kb",
    "suspend",
    "presence_enabled",
}
STORAGE_FIELDS = {"fileSizeLimit"}
EDGE_FIELDS = {"function_slug", "name", "verify_jwt"}

ALLOWED_FIELDS = {
    "update_auth_config": AUTH_FIELDS,
    "update_realtime_config": REALTIME_FIELDS,
    "update_storage_config": STORAGE_FIELDS,
    "update_edge_function_settings": EDGE_FIELDS,
}


def validate_management_payload(action_type: str, payload: Any) -> dict[str, Any]:
    if action_type not in ALLOWED_FIELDS:
        raise ValueError("Unsupported management action")
    if not isinstance(payload, dict) or not payload:
        raise ValueError("Management action payload must be a non-empty JSON object")
    allowed = ALLOWED_FIELDS[action_type]
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError(f"Unsupported fields for {action_type}: {', '.join(unknown)}")
    clean = {key: payload[key] for key in payload if key in allowed}
    if action_type == "update_edge_function_settings":
        slug = str(clean.get("function_slug") or "").strip()
        if not slug:
            raise ValueError("function_slug is required")
        clean["function_slug"] = slug
        if set(clean) == {"function_slug"}:
            raise ValueError("name or verify_jwt is required")
    return clean
