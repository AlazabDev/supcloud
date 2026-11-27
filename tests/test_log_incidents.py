from __future__ import annotations

import unittest

from supcloud.log_incidents import classify_log_incident


class LogIncidentClassificationTests(unittest.TestCase):
    def test_postgres_fatal_is_critical(self):
        result = classify_log_incident(
            {
                "source": "postgres_logs",
                "severity_text": "FATAL",
                "event_message": "database system is shutting down",
                "log_attributes": {"parsed.sql_state_code": "57P01"},
            }
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "postgres_error")
        self.assertEqual(result["severity"], "critical")

    def test_http_503_is_critical(self):
        result = classify_log_incident(
            {
                "source": "edge_logs",
                "severity_text": "",
                "event_message": "upstream unavailable",
                "log_attributes": {"response.status_code": "503", "request.path": "/rest/v1/items"},
            }
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["category"], "edge_logs_5xx")
        self.assertEqual(result["severity"], "critical")

    def test_info_log_does_not_open_incident(self):
        result = classify_log_incident(
            {"source": "realtime_logs", "severity_text": "INFO", "event_message": "connected", "log_attributes": {}}
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
