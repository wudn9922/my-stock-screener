"""Fail-closed authentication tests for the Cloud Run /run endpoint."""

import json
import os
import unittest
from importlib import import_module
from unittest.mock import patch

monitor_app = import_module("breakout_alert.app")


class RunAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.client = monitor_app.app.test_client()

    def test_missing_token_configuration_returns_503_without_running(self):
        with patch.dict(os.environ):
            os.environ.pop("RUN_TOKEN", None)
            with patch.object(monitor_app, "run_breakout_monitor") as runner:
                result = self.client.post("/run")
                self.assertEqual(result.status_code, 503)
                self.assertEqual(result.get_json()["status"], "unavailable")
                self.assertIn("RUN_TOKEN", result.get_json()["message"])
                runner.assert_not_called()

    def test_blank_configuration_returns_503_even_if_header_present(self):
        with patch.dict(os.environ, {"RUN_TOKEN": "   "}):
            with patch.object(monitor_app, "run_breakout_monitor") as runner:
                result = self.client.post("/run", headers={"X-Run-Token": "anything"})
                self.assertEqual(result.status_code, 503)
                runner.assert_not_called()

    def test_missing_or_wrong_header_returns_401_with_token_configured(self):
        with patch.dict(os.environ, {"RUN_TOKEN": "test-run-token"}):
            with patch.object(monitor_app, "run_breakout_monitor") as runner:
                for headers in ({}, {"X-Run-Token": "wrong"}):
                    with self.subTest(headers=headers):
                        result = self.client.post("/run", headers=headers)
                        self.assertEqual(result.status_code, 401)
                runner.assert_not_called()

    def test_matching_header_is_allowed(self):
        with patch.dict(os.environ, {"RUN_TOKEN": "test-run-token"}):
            with patch.object(monitor_app, "run_breakout_monitor") as runner:
                result = self.client.post("/run", headers={"X-Run-Token": "test-run-token"})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.get_json()["status"], "success")
                runner.assert_called_once_with()


    def test_partial_run_has_explicit_status_and_no_private_counts(self):
        with patch.dict(os.environ, {"RUN_TOKEN": "test-run-token"}):
            with patch.object(monitor_app, "run_breakout_monitor", return_value={"partial": True, "private": "ignored"}):
                result = self.client.post("/run", headers={"X-Run-Token": "test-run-token"})
        self.assertEqual(result.status_code, 207)
        self.assertEqual(result.get_json()["status"], "partial")
        self.assertNotIn("private", result.get_json())

    def test_storage_grant_outage_is_a_5xx_not_a_successful_run(self):
        import requests
        from types import SimpleNamespace
        runner = import_module("breakout_alert.runner")

        owner = "U" + "1" * 32
        environment = {"RUN_TOKEN": "test-run-token", "SUPABASE_URL": "https://offline.invalid",
                       "SUPABASE_SERVICE_ROLE_KEY": "offline-test-only", "SUPABASE_USER_ID": owner}
        for status, storage, expected in ((503, {"code": "PGRST002"}, 500), (200, [], 200)):
            reply = requests.Response()
            reply.status_code, reply._content = status, json.dumps(storage).encode()
            decision = SimpleNamespace(market="TW", session_type="regular", should_run=True, reason="x",
                                       session_date="2026-12-22")
            with self.subTest(status=status), patch.dict(os.environ, environment), \
                 patch("requests.Session.request", return_value=reply), \
                 patch.object(runner, "get_market_decisions", return_value={"TW": decision}), \
                 patch.object(monitor_app, "run_breakout_monitor", runner.main):
                result = self.client.post("/run", headers={"X-Run-Token": "test-run-token"})
            self.assertEqual(result.status_code, expected)
            self.assertNotIn(owner, result.get_data(as_text=True))

    def test_hard_failure_keeps_raw_upstream_message_and_untrusted_trace_out(self):
        with patch.dict(os.environ, {"RUN_TOKEN": "test-run-token"}):
            with patch.object(monitor_app, "run_breakout_monitor", side_effect=RuntimeError("inert-fake-error")):
                with self.assertLogs("breakout_alert", level="ERROR") as kept:
                    result = self.client.post("/run", headers={
                        "X-Run-Token": "test-run-token", "X-Cloud-Trace-Context": "untrusted-trace-fixture",
                    })
        self.assertEqual(result.status_code, 500)
        self.assertEqual(result.get_json()["status"], "error")
        self.assertIn("RuntimeError", str(kept.output))
        self.assertNotIn("RuntimeError", result.get_data(as_text=True))
        for marker in ("inert-fake-error", "untrusted-trace-fixture"):
            self.assertNotIn(marker, result.get_data(as_text=True))
            self.assertNotIn(marker, str(kept.output))


if __name__ == "__main__":
    unittest.main()
