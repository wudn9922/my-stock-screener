from pathlib import Path
from unittest import TestCase

import yaml

from scripts.status_refresh_gate import ANCILLARY, TRIGGERS, refresh_plan, timestamp

REPO = "wudn9922/my-stock-screener"
PATH = Path(__file__).resolve().parents[1] / ".github/workflows/data-status.yml"


def completion(name="Taiwan Theme Rotation", **changes):
    site = {"full_name": REPO}
    return {"action": "completed", "workflow_run": {
        "name": name, "status": "completed", "conclusion": "success", "event": "schedule",
        "head_branch": "main", "repository": site, "head_repository": site,
        "updated_at": "2026-12-15T09:36:18Z", **changes,
    }}


class TestStatusRefreshGate(TestCase):
    def test_old_triggers_remain_and_new_completions_use_registered_workflow_names(self):
        workflow = yaml.safe_load(PATH.read_text())
        triggers = workflow[True]
        self.assertEqual(set(triggers["workflow_run"]["workflows"]), TRIGGERS)
        self.assertNotIn(workflow["name"], TRIGGERS)
        self.assertEqual(triggers["workflow_run"]["types"], ["completed"])
        self.assertEqual(triggers["workflow_run"]["branches"], ["main"])
        self.assertEqual({row["cron"] for row in triggers["schedule"]},
                         {"35 0 * * *", "35 10 * * *", "35 15 * * *"})
        self.assertIn("workflow_dispatch", triggers)
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        for name in TRIGGERS:
            with self.subTest(name=name):
                self.assertEqual(refresh_plan(completion(name), REPO, timestamp("2026-12-15T09:36:45Z"), {}),
                                 (True, name in ANCILLARY, 15))

    def test_late_snapshot_same_minute_and_next_minute(self):
        current = {"version": 1, "generatedAt": "2026-12-15T09:37:01Z"}
        now = timestamp("2026-12-15T09:37:03Z")
        self.assertEqual(refresh_plan(completion(), REPO, now, current), (False, False, 0))
        # Retain a pre-existing auxiliary build even if inventory already saw this minute.
        self.assertEqual(refresh_plan(completion("Daily Stock Screener"), REPO, now, current), (False, True, 0))
        self.assertEqual(refresh_plan(completion(updated_at="2026-12-15T09:37:02Z"), REPO, now, current),
                         (True, False, 57))

    def test_disallowed_events_cannot_use_privileged_status_producer(self):
        now = timestamp("2026-12-15T09:37:03Z")
        self.assertEqual(refresh_plan(completion("Data status"), REPO, now, {}), (False, False, 0))
        for changes in ({"head_repository": {"full_name": "fork/repository"}},
                        {"head_branch": "feature"}, {"event": "pull_request"},
                        {"status": "in_progress"}):
            with self.subTest(changes=changes):
                self.assertEqual(refresh_plan(completion(**changes), REPO, now, {}),
                                 (False, False, 0))

    def test_failed_upstream_completion_updates_failure_inventory(self):
        self.assertEqual(refresh_plan(completion(conclusion="failure"), REPO,
                                      timestamp("2026-12-15T09:37:03Z"), {}), (True, False, 0))
