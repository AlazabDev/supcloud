from __future__ import annotations

import unittest

from supcloud.inventory_state import build_resource_map, diff_resource_maps, fingerprint_resource_map


class InventoryStateTests(unittest.TestCase):
    def test_detects_added_removed_and_changed_resources(self):
        previous = build_resource_map(
            [
                {"schema_name": "public", "table_name": "a", "rls_enabled": False},
                {"schema_name": "public", "table_name": "b", "rls_enabled": True},
            ],
            ("schema_name", "table_name"),
        )
        current = build_resource_map(
            [
                {"schema_name": "public", "table_name": "b", "rls_enabled": False},
                {"schema_name": "public", "table_name": "c", "rls_enabled": True},
            ],
            ("schema_name", "table_name"),
        )
        diff = diff_resource_maps(previous, current)
        self.assertEqual(diff["added_count"], 1)
        self.assertEqual(diff["removed_count"], 1)
        self.assertEqual(diff["changed_count"], 1)
        self.assertIn("public|c", diff["added"])
        self.assertIn("public|a", diff["removed"])
        self.assertIn("public|b", diff["changed"])

    def test_fingerprint_is_stable_across_input_order(self):
        rows1 = [{"id": "b", "v": 2}, {"id": "a", "v": 1}]
        rows2 = list(reversed(rows1))
        m1 = build_resource_map(rows1, ("id",))
        m2 = build_resource_map(rows2, ("id",))
        self.assertEqual(m1, m2)
        self.assertEqual(fingerprint_resource_map(m1), fingerprint_resource_map(m2))


if __name__ == "__main__":
    unittest.main()
