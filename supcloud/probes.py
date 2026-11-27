from __future__ import annotations

import json
import logging
import socket
import ssl
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import get_settings
from .crypto import decrypt_secret
from .keys import is_elevated_key, is_jwt_key
from .validation import normalize_url, validate_table_name

logger = logging.getLogger(__name__)

PROBE_TYPES = {
    "auth_health",
    "rest_table",
    "rest_root",
    "rpc",
    "edge_function",
    "custom_http",
}

FAILURE_CATEGORIES = {
    "healthy",
    "authentication_error",
    "invalid_api_key",
    "rest_api_error",
    "database_error",
    "table_missing",
    "rls_blocked",
    "dns_error",
    "tls_error",
    "timeout",
    "rate_limited",
    "project_unreachable",
    "configuration_error",
    "http_error",
}


@dataclass(frozen=True)
class ProbeOutcome:
    status: str
    failure_category: str
    http_code: int | None
    duration_ms: int
    endpoint: str
    error: str | None
    details: dict[str, Any]

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def _session(method: str) -> requests.Session:
    allowed = frozenset({method.upper()}) if method.upper() in {"GET", "HEAD"} else frozenset()
    retry = Retry(
        total=1,
        connect=1,
        read=1,
        status=1,
        backoff_factor=0.4,
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=allowed,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=12, pool_maxsize=12)
    session = requests.Session()
    session.mount("https://", adapter)
    session.headers.update({
        "User-Agent": "SupCloud-Control-Plane/5.1",
        "Accept": "application/json",
    })
    return session


def _supabase_headers(api_key: str | None, *, schema: str | None = None) -> dict[str, str]:
    if not api_key:
        raise ValueError("API Key غير موجود للمشروع.")
    headers = {"apikey": api_key}
    # New sb_publishable_/sb_secret_ keys are opaque and must not be used as JWT bearer tokens.
    if is_jwt_key(api_key):
        headers["Authorization"] = f"Bearer {api_key}"
    if schema and schema != "public":
        headers["Accept-Profile"] = schema
        headers["Content-Profile"] = schema
    return headers


def _response_excerpt(response: requests.Response) -> tuple[str, dict[str, Any] | None]:
    text = (response.text or "")[:1600]
    try:
        payload = response.json()
        return text, payload if isinstance(payload, dict) else None
    except Exception:
        return text, None


def classify_http_failure(response: requests.Response, probe_type: str) -> tuple[str, str]:
    text, payload = _response_excerpt(response)
    low = text.lower()
    code = str((payload or {}).get("code") or "").upper()
    message = str((payload or {}).get("message") or text or f"HTTP {response.status_code}")[:1000]

    if response.status_code == 429:
        return "rate_limited", message
    if response.status_code == 401:
        if "invalid api key" in low or "invalid jwt" in low or "jwt" in low:
            return "invalid_api_key", message
        return "authentication_error", message
    if response.status_code == 403:
        if "row-level security" in low or "rls" in low or code in {"42501", "PGRST301"}:
            return "rls_blocked", message
        if "invalid api key" in low or "invalid jwt" in low:
            return "invalid_api_key", message
        return "authentication_error", message
    if response.status_code == 404:
        if probe_type == "auth_health":
            return "rest_api_error", message
        if probe_type == "rest_table" and (
            "could not find the table" in low
            or "relation" in low and "does not exist" in low
            or code in {"PGRST204", "PGRST205"}
        ):
            return "table_missing", message
        return "rest_api_error" if probe_type in {"rest_table", "rest_root", "rpc"} else "http_error", message
    if response.status_code >= 500:
        if probe_type == "auth_health":
            return "project_unreachable", message
        if probe_type in {"rest_table", "rest_root", "rpc"}:
            return "database_error", message
        return "project_unreachable", message
    if probe_type in {"auth_health", "rest_table", "rest_root", "rpc"}:
        return "rest_api_error", message
    return "http_error", message


def _build_request(account: dict[str, Any], probe: dict[str, Any]) -> tuple[str, str, dict[str, str], Any, set[int]]:
    base = normalize_url(str(account["project_url"]))
    probe_type = str(probe["probe_type"])
    config = dict(probe.get("config") or {})
    api_key = decrypt_secret(account.get("encrypted_api_key"))
    method = "GET"
    headers: dict[str, str] = {}
    body: Any = None
    expected = {200, 201, 202, 204, 206}

    if probe_type == "auth_health":
        endpoint = f"{base}/auth/v1/health"
        headers = _supabase_headers(api_key)
        expected = {200}
    elif probe_type == "rest_table":
        table = validate_table_name(str(config.get("table") or account.get("keepalive_table") or "supcloud_keepalive"))
        schema = str(config.get("schema") or "public").strip() or "public"
        column = str(config.get("select_column") or "id").strip() or "id"
        query = urlencode({"select": column, "limit": "1"})
        endpoint = f"{base}/rest/v1/{table}?{query}"
        headers = _supabase_headers(api_key, schema=schema)
        headers["Range"] = "0-0"
    elif probe_type == "rest_root":
        if not is_elevated_key(api_key):
            raise ValueError("REST API Root probe يحتاج sb_secret_ أو legacy service_role؛ استخدم Auth Health أو REST Table للمفتاح العام.")
        endpoint = f"{base}/rest/v1/"
        headers = _supabase_headers(api_key)
    elif probe_type == "rpc":
        function = validate_table_name(str(config.get("function") or ""))
        endpoint = f"{base}/rest/v1/rpc/{function}"
        method = "POST"
        headers = _supabase_headers(api_key, schema=str(config.get("schema") or "public"))
        headers["Content-Type"] = "application/json"
        body = config.get("args") if isinstance(config.get("args"), dict) else {}
        expected = {200, 201, 204}
    elif probe_type == "edge_function":
        function = str(config.get("function") or "").strip().strip("/")
        if not function:
            raise ValueError("اسم Edge Function مطلوب.")
        endpoint = f"{base}/functions/v1/{function}"
        method = str(config.get("method") or "GET").upper()
        if method not in {"GET", "POST", "HEAD"}:
            raise ValueError("Edge Function probe يدعم GET/POST/HEAD فقط.")
        headers = _supabase_headers(api_key)
        if method == "POST":
            headers["Content-Type"] = "application/json"
            body = config.get("body") if isinstance(config.get("body"), (dict, list)) else {}
    elif probe_type == "custom_http":
        raw = str(config.get("url") or config.get("path") or "").strip()
        if not raw:
            raise ValueError("Custom HTTP probe يحتاج URL أو path.")
        if raw.startswith("http://") or raw.startswith("https://"):
            endpoint = raw
        else:
            endpoint = urljoin(base.rstrip("/") + "/", raw.lstrip("/"))
        parsed = urlparse(endpoint)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("Custom HTTP endpoint يجب أن يكون HTTPS.")
        method = str(config.get("method") or "GET").upper()
        if method not in {"GET", "POST", "HEAD"}:
            raise ValueError("Custom HTTP probe يدعم GET/POST/HEAD فقط.")
        if bool(config.get("send_supabase_key")):
            headers = _supabase_headers(api_key)
        if method == "POST":
            headers["Content-Type"] = "application/json"
            body = config.get("body") if isinstance(config.get("body"), (dict, list)) else {}
        raw_expected = config.get("expected_status")
        if isinstance(raw_expected, int):
            expected = {raw_expected}
        elif isinstance(raw_expected, list):
            expected = {int(x) for x in raw_expected if str(x).isdigit()}
    else:
        raise ValueError(f"Probe type غير مدعوم: {probe_type}")

    return method, endpoint, headers, body, expected


def execute_probe(account: dict[str, Any], probe: dict[str, Any]) -> ProbeOutcome:
    settings = get_settings()
    started = time.monotonic()
    probe_type = str(probe.get("probe_type") or "")
    endpoint = str(account.get("project_url") or "")
    details: dict[str, Any] = {
        "probe_type": probe_type,
        "key_type": account.get("key_type") or "unknown",
        "required": bool(probe.get("required", True)),
    }
    try:
        method, endpoint, headers, body, expected = _build_request(account, probe)
        timeout = int((probe.get("config") or {}).get("timeout_seconds") or settings.ping_timeout_seconds)
        timeout = max(2, min(timeout, 120))
        details.update({"method": method, "expected_status": sorted(expected), "timeout_seconds": timeout})
        with _session(method) as session:
            response = session.request(
                method,
                endpoint,
                headers=headers,
                json=body if method == "POST" else None,
                timeout=timeout,
                allow_redirects=False,
            )
        duration_ms = int((time.monotonic() - started) * 1000)
        details["response_content_type"] = response.headers.get("Content-Type")
        if response.status_code in expected or (not expected and 200 <= response.status_code < 300):
            return ProbeOutcome("ok", "healthy", response.status_code, duration_ms, endpoint, None, details)
        category, message = classify_http_failure(response, probe_type)
        return ProbeOutcome("fail", category, response.status_code, duration_ms, endpoint, message, details)
    except requests.exceptions.SSLError as exc:
        category, message = "tls_error", str(exc)
    except requests.exceptions.ConnectTimeout as exc:
        category, message = "timeout", str(exc)
    except requests.exceptions.ReadTimeout as exc:
        category, message = "timeout", str(exc)
    except requests.exceptions.ConnectionError as exc:
        low = str(exc).lower()
        if any(term in low for term in ("name or service not known", "temporary failure in name resolution", "nodename nor servname")):
            category = "dns_error"
        elif "certificate" in low or "ssl" in low:
            category = "tls_error"
        else:
            category = "project_unreachable"
        message = str(exc)
    except (socket.gaierror,) as exc:
        category, message = "dns_error", str(exc)
    except ssl.SSLError as exc:
        category, message = "tls_error", str(exc)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        category, message = "configuration_error", str(exc)
    except Exception as exc:
        logger.exception("Unexpected probe error account=%s probe=%s", account.get("id"), probe.get("id"))
        category, message = "project_unreachable", str(exc)

    return ProbeOutcome(
        "fail",
        category,
        None,
        int((time.monotonic() - started) * 1000),
        endpoint,
        message[:1600],
        details,
    )


def default_probe_payload(account_payload: dict[str, Any]) -> dict[str, Any]:
    probe_type = str(account_payload.get("initial_probe_type") or "rest_table")
    if probe_type not in PROBE_TYPES:
        probe_type = "rest_table"
    config: dict[str, Any]
    if probe_type == "auth_health":
        config = {}
        name = "Auth & API Key"
    elif probe_type == "rest_table":
        config = {
            "table": account_payload.get("keepalive_table") or "supcloud_keepalive",
            "schema": account_payload.get("rest_schema") or "public",
            "select_column": account_payload.get("rest_select_column") or "id",
        }
        name = "Database REST"
    elif probe_type == "rest_root":
        config = {}
        name = "REST API Root"
    elif probe_type == "rpc":
        config = {"function": account_payload.get("rpc_function") or "supcloud_health", "args": {}}
        name = "Database RPC"
    elif probe_type == "edge_function":
        config = {"function": account_payload.get("edge_function") or "health", "method": "GET"}
        name = "Edge Function"
    else:
        config = {"path": account_payload.get("custom_path") or "/healthz", "method": "GET", "send_supabase_key": False}
        name = "Custom HTTPS"
    return {"name": name, "probe_type": probe_type, "required": True, "enabled": True, "config": config}


def probe_config_summary(probe: dict[str, Any]) -> str:
    config = dict(probe.get("config") or {})
    kind = str(probe.get("probe_type") or "")
    if kind == "auth_health":
        return "/auth/v1/health"
    if kind == "rest_table":
        return f"{config.get('schema', 'public')}.{config.get('table', 'supcloud_keepalive')}"
    if kind == "rpc":
        return str(config.get("function") or "—")
    if kind == "edge_function":
        return str(config.get("function") or "—")
    if kind == "custom_http":
        return str(config.get("url") or config.get("path") or "—")
    if kind == "rest_root":
        return "/rest/v1/"
    return "—"
