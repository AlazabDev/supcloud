from __future__ import annotations

from typing import Any

_SENSITIVE_CONFIG_TERMS = ("secret", "password", "passwd", "api_key", "access_token", "refresh_token")


def sanitize_config(value: Any) -> Any:
    """Recursively redact secret-bearing service configuration fields."""
    if isinstance(value, dict):
        clean: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if any(term in key_text.lower() for term in _SENSITIVE_CONFIG_TERMS):
                clean[key_text] = "[redacted]"
            else:
                clean[key_text] = sanitize_config(item)
        return clean
    if isinstance(value, list):
        return [sanitize_config(item) for item in value]
    return value
