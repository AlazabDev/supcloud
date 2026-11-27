from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def fingerprint_value(value: Any) -> str:
    return hashlib.sha256(_stable_json(value).encode("utf-8")).hexdigest()


def resource_key(row: dict[str, Any], key_fields: Iterable[str]) -> str:
    values = [str(row.get(field) or "") for field in key_fields]
    return "|".join(values)


def build_resource_map(rows: list[dict[str, Any]], key_fields: Iterable[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for row in rows:
        key = resource_key(row, key_fields)
        if not key.strip("|"):
            continue
        result[key] = fingerprint_value(row)
    return dict(sorted(result.items()))


def fingerprint_resource_map(resource_map: dict[str, str]) -> str:
    return fingerprint_value(resource_map)


def diff_resource_maps(previous: dict[str, str], current: dict[str, str], *, sample_limit: int = 100) -> dict[str, Any]:
    old_keys = set(previous)
    new_keys = set(current)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    changed = sorted(key for key in old_keys & new_keys if previous[key] != current[key])
    return {
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "added": added[:sample_limit],
        "removed": removed[:sample_limit],
        "changed": changed[:sample_limit],
        "truncated": len(added) > sample_limit or len(removed) > sample_limit or len(changed) > sample_limit,
    }
