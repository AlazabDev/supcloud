from __future__ import annotations

from typing import Any

import requests


class SupabaseAuthAdminError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SupabaseAuthAdminClient:
    """Read-only Auth Admin client backed by a project secret/service-role key."""

    def __init__(
        self,
        project_url: str,
        secret_key: str,
        *,
        timeout_seconds: int = 30,
        session: requests.Session | None = None,
    ) -> None:
        self.project_url = project_url.rstrip("/")
        key = (secret_key or "").strip()
        if not self.project_url.startswith("https://"):
            raise ValueError("A valid HTTPS Supabase project URL is required")
        if not key:
            raise ValueError("A project secret/service-role key is required")
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()
        headers = {
            "apikey": key,
            "Accept": "application/json",
            "User-Agent": "SupCloud-Control-Plane/6",
        }
        # Legacy service_role keys are JWTs and Auth Admin historically expects the
        # bearer header. New sb_secret_ keys are API keys and must not be used as JWTs.
        if key.count(".") == 2:
            headers["Authorization"] = f"Bearer {key}"
        self.session.headers.update(headers)

    def list_users(self, *, per_page: int = 1000, max_pages: int = 100) -> list[dict[str, Any]]:
        users: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            try:
                response = self.session.get(
                    f"{self.project_url}/auth/v1/admin/users",
                    params={"page": page, "per_page": per_page},
                    timeout=self.timeout_seconds,
                )
            except requests.RequestException as exc:
                raise SupabaseAuthAdminError(f"Auth Admin request failed: {exc}") from exc
            if response.status_code < 200 or response.status_code >= 300:
                try:
                    payload = response.json()
                except ValueError:
                    payload = {}
                message = payload.get("message") or payload.get("msg") or payload.get("error") or f"HTTP {response.status_code}"
                raise SupabaseAuthAdminError(str(message), status_code=response.status_code)
            payload = response.json()
            page_users = payload.get("users", []) if isinstance(payload, dict) else []
            page_users = [row for row in page_users if isinstance(row, dict)]
            users.extend(page_users)
            if len(page_users) < per_page:
                break
        return users
