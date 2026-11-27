from __future__ import annotations

import gzip
import json
from typing import Any

MAX_DECOMPRESSED_BYTES = 5 * 1024 * 1024


def decode_log_drain_body(raw: bytes, *, content_encoding: str = "", max_bytes: int = MAX_DECOMPRESSED_BYTES) -> list[dict[str, Any]]:
    """Decode a Supabase custom HTTP log-drain batch.

    Supabase delivers JSON arrays and may gzip the HTTP body. We bound the
    decompressed payload to avoid accepting a compression bomb on this public
    ingestion endpoint.
    """
    body = raw
    if content_encoding.strip().lower() == "gzip":
        try:
            body = gzip.decompress(raw)
        except (OSError, EOFError) as exc:
            raise ValueError("Invalid gzip log-drain payload") from exc
    if len(body) > max_bytes:
        raise ValueError("Log-drain payload exceeds decompressed size limit")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Log-drain payload must be valid UTF-8 JSON") from exc
    if not isinstance(payload, list):
        raise ValueError("Log-drain payload must be a JSON array")
    if len(payload) > 1000:
        raise ValueError("Log-drain batch is unexpectedly large")
    return [item for item in payload if isinstance(item, dict)]


def normalize_log_drain_event(item: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize common hosted Log Drain fields into SupCloud's log schema."""
    timestamp = item.get("timestamp") or item.get("event_timestamp") or item.get("time")
    if not timestamp:
        return None

    attrs = item.get("log_attributes")
    if not isinstance(attrs, dict):
        attrs = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}

    severity = (
        item.get("severity_text")
        or item.get("severity")
        or attrs.get("severity_text")
        or attrs.get("level")
    )
    message = item.get("event_message") or item.get("message") or item.get("msg") or ""
    source = item.get("source") or attrs.get("source") or item.get("product")
    remote_id = item.get("id") or item.get("event_id") or item.get("uuid")

    return {
        "id": str(remote_id) if remote_id is not None else None,
        "timestamp": timestamp,
        "source": str(source) if source is not None else None,
        "severity_text": str(severity) if severity is not None else None,
        "event_message": str(message),
        "log_attributes": attrs,
    }


def normalize_log_drain_batch(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        normalized = normalize_log_drain_event(item)
        if normalized is not None:
            rows.append(normalized)
    return rows
