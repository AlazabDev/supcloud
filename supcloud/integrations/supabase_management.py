from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests

MANAGEMENT_API_BASE = "https://api.supabase.com"


class SupabaseManagementError(RuntimeError):
    """Raised when the Supabase Management API returns an unusable response."""

    def __init__(self, message: str, *, status_code: int | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


@dataclass(frozen=True)
class ManagementResponse:
    status_code: int
    data: Any
    headers: dict[str, str]


class SupabaseManagementClient:
    """Small, explicit client for the Supabase Management API.

    The client intentionally starts read-only. Write operations can be added behind
    explicit audited actions after the inventory/control-plane layer is stable.
    """

    def __init__(
        self,
        access_token: str,
        *,
        base_url: str = MANAGEMENT_API_BASE,
        timeout_seconds: int = 30,
        session: requests.Session | None = None,
    ) -> None:
        token = (access_token or "").strip()
        if not token:
            raise ValueError("Supabase Management API access token is required")
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "SupCloud-Control-Plane/6",
            }
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> ManagementResponse:
        url = f"{self.base_url}{path}"
        try:
            response = self.session.request(method, url, timeout=self.timeout_seconds, **kwargs)
        except requests.RequestException as exc:
            raise SupabaseManagementError(f"Management API request failed: {exc}") from exc

        payload: Any
        if response.status_code == 204 or not response.content:
            payload = None
        else:
            try:
                payload = response.json()
            except ValueError:
                payload = response.text

        if response.status_code < 200 or response.status_code >= 300:
            message = self._error_message(payload) or f"Supabase Management API returned HTTP {response.status_code}"
            raise SupabaseManagementError(message, status_code=response.status_code, payload=payload)

        return ManagementResponse(
            status_code=response.status_code,
            data=payload,
            headers={str(k): str(v) for k, v in response.headers.items()},
        )

    @staticmethod
    def _error_message(payload: Any) -> str | None:
        if isinstance(payload, dict):
            for key in ("message", "error", "msg"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            nested = payload.get("error")
            if isinstance(nested, dict):
                for key in ("message", "description"):
                    value = nested.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
        if isinstance(payload, str) and payload.strip():
            return payload.strip()[:500]
        return None

    @staticmethod
    def rows(payload: Any) -> list[dict[str, Any]]:
        """Normalize generic Management API SQL/list responses into rows."""
        if payload is None:
            return []
        if isinstance(payload, list):
            return [row for row in payload if isinstance(row, dict)]
        if isinstance(payload, dict):
            for key in ("result", "data", "rows", "projects"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [row for row in value if isinstance(row, dict)]
            # Some read-only query responses are a single object.
            return [payload]
        return []

    @staticmethod
    def normalize_project(project: dict[str, Any], *, organization_slug: str | None = None) -> dict[str, Any]:
        item = dict(project)
        if organization_slug and not item.get("organization_slug"):
            item["organization_slug"] = organization_slug
        if not item.get("created_at") and item.get("inserted_at"):
            item["created_at"] = item.get("inserted_at")
        if not isinstance(item.get("database"), dict):
            databases = item.get("databases")
            if isinstance(databases, list):
                candidates = [row for row in databases if isinstance(row, dict)]
                primary = next((row for row in candidates if str(row.get("type") or "").upper() == "PRIMARY"), None)
                if primary or candidates:
                    item["database"] = dict(primary or candidates[0])
        return item

    def list_organizations(self) -> list[dict[str, Any]]:
        return self.rows(self._request("GET", "/v1/organizations").data)

    def list_projects(self) -> list[dict[str, Any]]:
        return self.rows(self._request("GET", "/v1/projects").data)

    def list_projects_for_organization(self, organization_slug: str, *, page_size: int = 100) -> list[dict[str, Any]]:
        offset = 0
        projects: list[dict[str, Any]] = []
        while True:
            response = self._request(
                "GET",
                f"/v1/organizations/{organization_slug}/projects",
                params={"offset": offset, "limit": page_size},
            )
            rows = self.rows(response.data)
            projects.extend(rows)
            if len(rows) < page_size:
                break
            offset += page_size
        return projects

    def read_only_query(self, project_ref: str, query: str, parameters: list[Any] | None = None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"query": query}
        if parameters:
            payload["parameters"] = parameters
        response = self._request(
            "POST",
            f"/v1/projects/{project_ref}/database/query/read-only",
            json=payload,
            headers={"Content-Type": "application/json"},
        )
        return self.rows(response.data)

    def list_project_api_keys(self, project_ref: str) -> list[dict[str, Any]]:
        rows = self.rows(self._request("GET", f"/v1/projects/{project_ref}/api-keys", params={"reveal": "false"}).data)
        clean: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            # Never persist a key value even if an API response unexpectedly includes one.
            item.pop("api_key", None)
            clean.append(item)
        return clean

    def get_auth_config(self, project_ref: str) -> dict[str, Any]:
        data = self._request("GET", f"/v1/projects/{project_ref}/config/auth").data
        return data if isinstance(data, dict) else {}

    def get_realtime_config(self, project_ref: str) -> dict[str, Any]:
        data = self._request("GET", f"/v1/projects/{project_ref}/config/realtime").data
        return data if isinstance(data, dict) else {}

    def get_storage_config(self, project_ref: str) -> dict[str, Any]:
        data = self._request("GET", f"/v1/projects/{project_ref}/config/storage").data
        return data if isinstance(data, dict) else {}

    def list_edge_functions(self, project_ref: str) -> list[dict[str, Any]]:
        return self.rows(self._request("GET", f"/v1/projects/{project_ref}/functions").data)

    def query_logs(
        self,
        project_ref: str,
        *,
        sql: str,
        iso_timestamp_start: str | None = None,
        iso_timestamp_end: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, str] = {"sql": sql}
        if iso_timestamp_start:
            params["iso_timestamp_start"] = iso_timestamp_start
        if iso_timestamp_end:
            params["iso_timestamp_end"] = iso_timestamp_end
        response = self._request(
            "GET",
            f"/v1/projects/{project_ref}/analytics/endpoints/logs",
            params=params,
        )
        if isinstance(response.data, dict) and response.data.get("error"):
            raise SupabaseManagementError(str(response.data.get("error")), status_code=response.status_code, payload=response.data)
        return self.rows(response.data)

    def list_storage_buckets(self, project_ref: str) -> list[dict[str, Any]]:
        return self.rows(self._request("GET", f"/v1/projects/{project_ref}/storage/buckets").data)

    def update_auth_config(self, project_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/v1/projects/{project_ref}/config/auth",
            json=payload,
            headers={"Content-Type": "application/json"},
        ).data
        return data if isinstance(data, dict) else {}

    def update_realtime_config(self, project_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/v1/projects/{project_ref}/config/realtime",
            json=payload,
            headers={"Content-Type": "application/json"},
        ).data
        return data if isinstance(data, dict) else {}

    def update_storage_config(self, project_ref: str, payload: dict[str, Any]) -> dict[str, Any]:
        data = self._request(
            "PATCH",
            f"/v1/projects/{project_ref}/config/storage",
            json=payload,
            headers={"Content-Type": "application/json"},
        ).data
        return data if isinstance(data, dict) else {}

    def update_edge_function_settings(
        self,
        project_ref: str,
        function_slug: str,
        *,
        name: str | None = None,
        verify_jwt: bool | None = None,
    ) -> dict[str, Any]:
        params: dict[str, str] = {}
        if name is not None:
            params["name"] = name
        if verify_jwt is not None:
            params["verify_jwt"] = "true" if verify_jwt else "false"
        if not params:
            raise ValueError("At least one Edge Function setting is required")
        data = self._request(
            "PATCH",
            f"/v1/projects/{project_ref}/functions/{function_slug}",
            params=params,
        ).data
        return data if isinstance(data, dict) else {}
