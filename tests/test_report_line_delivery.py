"""Offline sender contract: build, gated publish, stable keys and receipt."""
from datetime import datetime
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from uuid import UUID

from scripts import report_line_delivery as line

NOW = datetime.fromisoformat("2026-12-17T09:30:00+00:00")
DAY = "2026-12-17"


class ReportLineDeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.env = {
            "ATLAS_LINE_OUTBOX": directory.name, "GITHUB_REF": "refs/heads/main",
            "ATLAS_LINE_PUBLISHED": "true", "ATLAS_LINE_SLOT": "2026-12-17T08:47:00+00:00",
            "GITHUB_EVENT_NAME": "schedule", "LINE_USER_ID": "private-mock-owner",
            "LINE_ACCESS_TOKEN": "private-mock-token",
        }
        self.resolve = Mock(return_value="test-recipient")
        self.session = Mock()
        self.session.post.return_value = SimpleNamespace(status_code=200, headers={})
        self.latest = Path(directory.name) / "latest.fixture.json"
        self.write_dates("2026-12-16", "2026-12-16")
        line.record_baseline(self.env, self.latest)
        self.write_dates(DAY, "2026-12-16")

    def write_dates(self, tw, us):
        self.latest.write_text(json.dumps({"scanCoverage": {"TW": {"asOf": tw}, "US": {"asOf": us}},
                                           "reportDate": DAY, "generatedAt": NOW.isoformat()}))

    def run_sender(self, **env):
                return line.publish("daily", {**self.env, **env}, now=NOW, resolve=self.resolve,
                            session=self.session, report_path=self.latest)

    def test_no_publish_or_without_opt_in_is_preview_with_no_recipient_lookup(self):
        self.assertTrue(line.stage_daily(DAY, ["sample"], env=self.env))
        for changed in (
            {"ATLAS_LINE_PUBLISHED": "false"}, {"GITHUB_REF": "refs/heads/offline"},
            {"ATLAS_LINE_SLOT": "", "GITHUB_EVENT_NAME": "workflow_dispatch"},
            {"ATLAS_LINE_SLOT": "", "GITHUB_EVENT_NAME": "schedule", "ATLAS_LINE_EXPLICIT": "true"},
        ):
            self.assertEqual(self.run_sender(**changed), "skipped")
        self.session.post.assert_not_called()
        self.resolve.assert_not_called()

    def test_late_slot_is_labeled_taipei_intended_day_and_never_delivered_as_today(self):
        line.stage_daily(DAY, ["new"], env=self.env)
        yesterday = {"ATLAS_LINE_SLOT": "2026-12-16T08:47:00+00:00"}
        self.assertEqual(line.intended_day(yesterday, NOW).isoformat(), "2026-12-16")
        self.assertEqual(self.run_sender(**yesterday), "skipped")
        self.assertEqual(self.run_sender(**yesterday, GITHUB_EVENT_NAME="workflow_dispatch",
                                         ATLAS_LINE_EXPLICIT="true"), "skipped")
        self.session.post.assert_not_called()
        self.resolve.assert_not_called()

    def test_rebuilt_report_without_a_new_market_session_is_not_delivered(self):
        line.stage_daily(DAY, ["same sessions, newer render"], env=self.env)
        self.write_dates("2026-12-16", "2026-12-16")
        self.assertEqual(self.run_sender(), "skipped")
        self.write_dates("2026-12-15", DAY)
        self.assertEqual(self.run_sender(), "skipped")
        self.assertFalse(self.resolve.called)
        self.write_dates("2026-12-16", DAY)
        self.assertEqual(self.run_sender(), "accepted")

    def test_stable_accepted_retry_receipt_and_explicit_day_share_same_key(self):
        line.stage_daily(DAY, ["brief"], env=self.env)
        self.assertEqual(self.run_sender(), "accepted")
        first = self.session.post.call_args.kwargs
        key = first["headers"]["X-Line-Retry-Key"]
        self.assertEqual(UUID(key).version, 5)
        self.assertEqual(first["json"]["to"], "test-recipient")
        self.assertFalse(first["allow_redirects"])
        self.session.post.return_value = SimpleNamespace(
            status_code=409, headers={"x-line-accepted-request-id": "test-accepted-id"}
        )
        self.assertEqual(self.run_sender(ATLAS_LINE_SLOT="", ATLAS_LINE_EXPLICIT="true",
                                         GITHUB_EVENT_NAME="workflow_dispatch"), "accepted")
        self.assertEqual(self.session.post.call_args.kwargs["headers"]["X-Line-Retry-Key"], key)
        self.assertEqual(self.session.post.call_count, 2)
        staged = line.outbox("daily", self.env).read_text()
        for marker in ("private-mock-owner", "private-mock-token", "test-recipient"):
            self.assertNotIn(marker, staged)
        self.assertEqual(Path(line.outbox("daily", self.env)).stat().st_mode & 0o777, 0o600)

    def test_messages_batch_to_five_without_truncation_retry_receipt_is_authoritative(self):
        batch = [{"type": "text", "text": f"part {i}"} for i in range(7)]
        self.assertTrue(line.stage("daily", DAY, batch, env=self.env))
        self.assertEqual(self.run_sender(), "accepted")
        self.assertEqual([len(call.kwargs["json"]["messages"]) for call in self.session.post.call_args_list], [5, 2])
        keys = [call.kwargs["headers"]["X-Line-Retry-Key"] for call in self.session.post.call_args_list]
        self.assertEqual(len(set(keys)), 2)
        self.session.post.return_value = SimpleNamespace(status_code=409, headers={})
        self.assertEqual(self.run_sender(), "failed")


if __name__ == "__main__":
    unittest.main()
