"""Offline tests for failures occurring before any Actions job starts."""
import importlib.util
from pathlib import Path
import unittest

import yaml

from scripts.check_local_workflow_permissions import mismatches

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "failure_policy", ROOT / ".github/actions/notify-failure/run_policy.py"
)
POLICY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POLICY)


class StartupFailureTests(unittest.TestCase):
    def test_startup_failure_without_jobs_gives_a_notice_and_does_not_fetch_metadata(self):
        class NoNetwork:
            def open(self, *args, **kwargs):
                raise AssertionError("startup_failure requires no metadata request")

        verdict = POLICY.cancellation_decision(
            "", "", NoNetwork(), hint="startup_failure"
        )
        self.assertEqual(verdict, {"notify": True, "reason": "startup-failure"})
        self.assertEqual(POLICY.decide({"conclusion": "startup_failure"}, []), verdict)

    def test_scheduled_watchdog_is_the_only_startup_sender_and_uses_accepted_receipts(self):
        base = ROOT / ".github/workflows"
        fallback = yaml.safe_load((base / "failure-notice-fallback.yml").read_text())
        self.assertNotIn("startup_failure", fallback["jobs"]["fallback"]["if"])
        watch = yaml.safe_load((base / "startup-failure-watchdog.yml").read_text())
        self.assertIn("schedule", watch[True])  # PyYAML 1.1 reads 'on' as a bool
        self.assertEqual(watch["permissions"], {"actions": "read", "contents": "read"})
        self.assertFalse(watch["concurrency"]["cancel-in-progress"])
        self.assertIn("refs/heads/main", watch["jobs"]["scan"]["if"])
        self.assertIn("needs.scan.outputs.send", watch["jobs"]["notify"]["if"])
        self.assertIn("github.event_name == 'schedule'", watch["jobs"]["notify"]["if"])
        self.assertFalse(watch[True]["workflow_dispatch"]["inputs"]["delivery"]["default"])
        self.assertEqual(watch["jobs"]["scan"]["needs"], "delivery-slot")
        steps = watch["jobs"]["notify"]["steps"]
        notice = next(step for step in steps if step.get("id") == "notice")
        self.assertIn("工作流程未啟動", notice["with"]["title"])
        self.assertIn("steps.notice.outputs.delivered == 'true'", steps[-1]["if"])


class ReusablePermissionsTests(unittest.TestCase):
    def test_underscoped_actions_reader_is_rejected_by_static_checker(self):
        call = {"uses": "./.github/workflows/helper.yml"}
        files = {
            "producer.yml": {"jobs": {"call": call}, "permissions": {"contents": "write"}},
            "helper.yml": {
                "jobs": {"notify": {"runs-on": "ubuntu-latest"}},
                "permissions": {"actions": "read", "contents": "read"},
            },
        }
        self.assertEqual(mismatches(files), ["producer.yml/call: helper.yml requires actions: read"])
        files["producer.yml"]["permissions"]["actions"] = "read"
        self.assertEqual(mismatches(files), [])
        # At job scope permissions replace the entire mapping.
        call["permissions"] = {"actions": "read"}
        self.assertEqual(mismatches(files), ["producer.yml/call: helper.yml requires contents: read"])

    def test_nested_local_workflow_job_scope_cannot_exceed_outer_grant(self):
        leaf = "./.github/workflows/leaf.yml"
        files = {
            "producer.yml": {"jobs": {"call": {
                "uses": "./.github/workflows/helper.yml", "permissions": {"actions": "read"},
            }}},
            "helper.yml": {"jobs": {"assemble": {
                "uses": leaf, "permissions": {"actions": "write"},
            }}},
            "leaf.yml": {"jobs": {"final": {"permissions": {"actions": "write"}}}},
        }
        self.assertEqual(mismatches(files), ["producer.yml/call: helper.yml requires actions: write"])


if __name__ == "__main__":
    unittest.main()
