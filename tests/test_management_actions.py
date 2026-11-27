from __future__ import annotations

import unittest

from supcloud.management_actions import validate_management_payload


class ManagementActionValidationTests(unittest.TestCase):
    def test_allows_safe_auth_fields(self):
        payload = validate_management_payload("update_auth_config", {"disable_signup": True, "jwt_exp": 3600})
        self.assertEqual(payload["jwt_exp"], 3600)

    def test_rejects_secret_or_unknown_auth_fields(self):
        with self.assertRaises(ValueError):
            validate_management_payload("update_auth_config", {"smtp_pass": "do-not-store"})

    def test_edge_function_requires_slug_and_change(self):
        with self.assertRaises(ValueError):
            validate_management_payload("update_edge_function_settings", {"function_slug": "health"})
        payload = validate_management_payload(
            "update_edge_function_settings", {"function_slug": "health", "verify_jwt": False}
        )
        self.assertEqual(payload["function_slug"], "health")
        self.assertFalse(payload["verify_jwt"])


if __name__ == "__main__":
    unittest.main()
