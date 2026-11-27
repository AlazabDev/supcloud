from __future__ import annotations

import re
from urllib.parse import urlencode, urlparse, urlunparse

IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
PROJECT_REF_RE = re.compile(r"^[a-z0-9-]{3,80}$")


def normalize_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if "://" not in value:
        value = f"https://{value}"
    parsed = urlparse(value)
    clean_path = parsed.path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), clean_path, "", "", ""))


def is_valid_https_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc) and not parsed.username and not parsed.password


def validate_identifier(value: str, *, label: str = "المعرّف") -> str:
    item = value.strip()
    if not IDENTIFIER_RE.fullmatch(item):
        raise ValueError(f"{label} غير صالح. استخدم حروفًا وأرقامًا وشرطة سفلية فقط.")
    return item


def validate_table_name(value: str) -> str:
    return validate_identifier(value.strip() or "supcloud_keepalive", label="اسم الجدول")


def extract_project_ref(project_url: str) -> str | None:
    parsed = urlparse(normalize_url(project_url))
    host = (parsed.hostname or "").lower()
    if host.endswith(".supabase.co"):
        ref = host.removesuffix(".supabase.co")
        return ref if PROJECT_REF_RE.fullmatch(ref) else None
    return None


def build_keepalive_url(project_url: str, table_name: str = "supcloud_keepalive") -> str:
    base = normalize_url(project_url)
    if not is_valid_https_url(base):
        raise ValueError("رابط المشروع يجب أن يكون HTTPS صالحًا.")
    table = validate_table_name(table_name)
    query = urlencode({"select": "id", "limit": "1"})
    return f"{base}/rest/v1/{table}?{query}"
