from __future__ import annotations

import base64
import json


def _decode_jwt_payload(value: str) -> dict:
    try:
        parts = value.split(".")
        if len(parts) != 3:
            return {}
        raw = parts[1] + "=" * (-len(parts[1]) % 4)
        return json.loads(base64.urlsafe_b64decode(raw.encode()).decode())
    except Exception:
        return {}


def detect_key_type(value: str | None) -> str:
    if not value:
        return "none"
    value = value.strip()
    if value.startswith("sb_publishable_"):
        return "publishable"
    if value.startswith("sb_secret_"):
        return "secret"
    payload = _decode_jwt_payload(value)
    role = str(payload.get("role") or "").lower()
    if role == "anon":
        return "legacy_anon"
    if role == "service_role":
        return "legacy_service_role"
    if len(value.split(".")) == 3:
        return "jwt"
    return "unknown"


def is_jwt_key(value: str | None) -> bool:
    return detect_key_type(value) in {"legacy_anon", "legacy_service_role", "jwt"}


def is_elevated_key(value: str | None) -> bool:
    return detect_key_type(value) in {"secret", "legacy_service_role"}
