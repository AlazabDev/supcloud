from __future__ import annotations

import gzip
import json
import unittest

from supcloud.log_drain import decode_log_drain_body, normalize_log_drain_batch


class LogDrainTests(unittest.TestCase):
    def test_decodes_json_array(self):
        raw = json.dumps([{"timestamp": "2026-08-30T10:00:00Z", "event_message": "ok"}]).encode()
        rows = decode_log_drain_body(raw)
        self.assertEqual(len(rows), 1)

    def test_decodes_gzip(self):
        raw = gzip.compress(json.dumps([{"timestamp": "2026-08-30T10:00:00Z"}]).encode())
        rows = decode_log_drain_body(raw, content_encoding="gzip")
        self.assertEqual(len(rows), 1)

    def test_rejects_object_payload(self):
        with self.assertRaises(ValueError):
            decode_log_drain_body(b'{"timestamp":"x"}')

    def test_normalizes_metadata_shape(self):
        rows = normalize_log_drain_batch([
            {
                "id": "evt-1",
                "timestamp": "2026-08-30T10:00:00Z",
                "message": "boom",
                "source": "postgres_logs",
                "severity": "ERROR",
                "metadata": {"parsed.sql_state_code": "XX000"},
            }
        ])
        self.assertEqual(rows[0]["severity_text"], "ERROR")
        self.assertEqual(rows[0]["event_message"], "boom")
        self.assertEqual(rows[0]["log_attributes"]["parsed.sql_state_code"], "XX000")


if __name__ == "__main__":
    unittest.main()
