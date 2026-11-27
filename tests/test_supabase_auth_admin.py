from __future__ import annotations

import unittest
from unittest.mock import Mock

from supcloud.integrations.supabase_auth_admin import SupabaseAuthAdminClient, SupabaseAuthAdminError


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class SupabaseAuthAdminClientTests(unittest.TestCase):
    def test_legacy_jwt_sets_authorization_header(self):
        session = Mock()
        session.headers = {}
        key = "aaa.bbb.ccc"
        SupabaseAuthAdminClient("https://example.supabase.co", key, session=session)
        self.assertEqual(session.headers["apikey"], key)
        self.assertEqual(session.headers["Authorization"], f"Bearer {key}")

    def test_secret_key_is_not_used_as_bearer(self):
        session = Mock()
        session.headers = {}
        key = "sb_secret_example"
        SupabaseAuthAdminClient("https://example.supabase.co", key, session=session)
        self.assertEqual(session.headers["apikey"], key)
        self.assertNotIn("Authorization", session.headers)

    def test_list_users_paginates_until_short_page(self):
        session = Mock()
        session.headers = {}
        session.get.side_effect = [
            FakeResponse(payload={"users": [{"id": "1"}, {"id": "2"}]}),
            FakeResponse(payload={"users": [{"id": "3"}]}),
        ]
        client = SupabaseAuthAdminClient("https://example.supabase.co", "sb_secret_example", session=session)
        users = client.list_users(per_page=2, max_pages=5)
        self.assertEqual([u["id"] for u in users], ["1", "2", "3"])
        self.assertEqual(session.get.call_count, 2)

    def test_list_users_raises_structured_error(self):
        session = Mock()
        session.headers = {}
        session.get.return_value = FakeResponse(status_code=403, payload={"message": "forbidden"})
        client = SupabaseAuthAdminClient("https://example.supabase.co", "sb_secret_example", session=session)
        with self.assertRaises(SupabaseAuthAdminError) as ctx:
            client.list_users()
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("forbidden", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
