from __future__ import annotations

import unittest

from supcloud.sanitization import sanitize_config


class ControlPlaneSyncTests(unittest.TestCase):
    def test_sanitizes_nested_secrets(self):
        value = {
            "external_email_enabled": True,
            "smtp_password": "secret-value",
            "nested": {"access_token": "token", "safe": 3},
        }
        cleaned = sanitize_config(value)
        self.assertTrue(cleaned["external_email_enabled"])
        self.assertEqual(cleaned["smtp_password"], "[redacted]")
        self.assertEqual(cleaned["nested"]["access_token"], "[redacted]")
        self.assertEqual(cleaned["nested"]["safe"], 3)


if __name__ == "__main__":
    unittest.main()
