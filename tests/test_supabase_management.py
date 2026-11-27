from __future__ import annotations

import unittest
from unittest.mock import Mock

from supcloud.integrations.supabase_management import SupabaseManagementClient, SupabaseManagementError


class SupabaseManagementClientTests(unittest.TestCase):
    def _session(self, status: int, payload):
        response = Mock()
        response.status_code = status
        response.headers = {"x-test": "1"}
        response.content = b"{}" if payload is not None else b""
        response.json.return_value = payload
        session = Mock()
        session.headers = {}
        session.request.return_value = response
        return session

    def test_lists_organizations(self):
        session = self._session(200, [{"id": "o1", "slug": "main", "name": "Main"}])
        client = SupabaseManagementClient("token", session=session)
        rows = client.list_organizations()
        self.assertEqual(rows[0]["slug"], "main")
        session.request.assert_called_once()
        self.assertEqual(session.headers["Authorization"], "Bearer token")

    def test_normalizes_result_rows(self):
        self.assertEqual(SupabaseManagementClient.rows({"result": [{"a": 1}]}), [{"a": 1}])
        self.assertEqual(SupabaseManagementClient.rows({"data": [{"a": 2}]}), [{"a": 2}])

    def test_normalizes_organization_project_shape(self):
        project = SupabaseManagementClient.normalize_project(
            {
                "ref": "abc",
                "inserted_at": "2026-08-30T00:00:00Z",
                "databases": [
                    {"type": "READ_REPLICA", "identifier": "replica"},
                    {"type": "PRIMARY", "identifier": "primary"},
                ],
            },
            organization_slug="org-slug",
        )
        self.assertEqual(project["organization_slug"], "org-slug")
        self.assertEqual(project["created_at"], "2026-08-30T00:00:00Z")
        self.assertEqual(project["database"]["identifier"], "primary")

    def test_normalizes_organization_projects_object(self):
        self.assertEqual(
            SupabaseManagementClient.rows({"projects": [{"ref": "abc"}], "pagination": {"count": 1}}),
            [{"ref": "abc"}],
        )

    def test_read_only_query_uses_management_endpoint(self):
        session = self._session(201, [{"schema_name": "public", "table_name": "items"}])
        client = SupabaseManagementClient("token", session=session)
        rows = client.read_only_query("abcdefghijklmnopqrst", "select 1")
        self.assertEqual(rows[0]["table_name"], "items")
        args, kwargs = session.request.call_args
        self.assertEqual(args[0], "POST")
        self.assertIn("/database/query/read-only", args[1])
        self.assertEqual(kwargs["json"]["query"], "select 1")


    def test_lists_projects_for_organization_with_pagination(self):
        first = Mock()
        first.status_code = 200
        first.headers = {}
        first.content = b"[]"
        first.json.return_value = [{"ref": f"p{i}"} for i in range(2)]
        second = Mock()
        second.status_code = 200
        second.headers = {}
        second.content = b"[]"
        second.json.return_value = [{"ref": "p2"}]
        session = Mock()
        session.headers = {}
        session.request.side_effect = [first, second]
        client = SupabaseManagementClient("token", session=session)
        rows = client.list_projects_for_organization("org", page_size=2)
        self.assertEqual([r["ref"] for r in rows], ["p0", "p1", "p2"])
        self.assertEqual(session.request.call_count, 2)

    def test_raises_structured_error(self):
        session = self._session(403, {"message": "forbidden"})
        client = SupabaseManagementClient("token", session=session)
        with self.assertRaises(SupabaseManagementError) as ctx:
            client.list_projects()
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("forbidden", str(ctx.exception))

    def test_queries_unified_logs_endpoint(self):
        session = self._session(200, {"result": [{"id": "l1", "source": "postgres_logs"}], "error": None})
        client = SupabaseManagementClient("token", session=session)
        rows = client.query_logs(
            "abcdefghijklmnopqrst",
            sql="select id,source from logs limit 10",
            iso_timestamp_start="2026-08-30T00:00:00Z",
            iso_timestamp_end="2026-08-30T00:10:00Z",
        )
        self.assertEqual(rows[0]["source"], "postgres_logs")
        args, kwargs = session.request.call_args
        self.assertEqual(args[0], "GET")
        self.assertIn("/analytics/endpoints/logs", args[1])
        self.assertIn("iso_timestamp_start", kwargs["params"])

    def test_lists_storage_buckets(self):
        session = self._session(200, [{"id": "media", "name": "media", "public": False}])
        client = SupabaseManagementClient("token", session=session)
        rows = client.list_storage_buckets("abcdefghijklmnopqrst")
        self.assertEqual(rows[0]["name"], "media")
        args, _ = session.request.call_args
        self.assertIn("/storage/buckets", args[1])

    def test_rejects_log_payload_error_even_on_http_200(self):
        session = self._session(200, {"result": [], "error": "bad clickhouse query"})
        client = SupabaseManagementClient("token", session=session)
        with self.assertRaises(SupabaseManagementError):
            client.query_logs("abcdefghijklmnopqrst", sql="bad")

    def test_updates_realtime_config_with_patch(self):
        session = self._session(204, None)
        client = SupabaseManagementClient("token", session=session)
        client.update_realtime_config("abcdefghijklmnopqrst", {"suspend": True})
        args, kwargs = session.request.call_args
        self.assertEqual(args[0], "PATCH")
        self.assertIn("/config/realtime", args[1])
        self.assertEqual(kwargs["json"], {"suspend": True})


if __name__ == "__main__":
    unittest.main()
