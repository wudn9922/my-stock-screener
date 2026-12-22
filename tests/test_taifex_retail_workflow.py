"""Offline contracts for the schedule, publishing scope and notification paths."""

import json
from pathlib import Path
import unittest

import yaml

from scripts.check_local_workflow_permissions import mismatches


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
FILENAME = "taifex-retail-positioning.yml"
REPORT = "docs/report/taifex-retail-positioning.json"


def workflow(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


class TaifexRetailWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.producer = workflow(FILENAME)

    def test_only_native_weekday_schedule_after_announced_publication(self):
        on = self.producer[True]  # PyYAML interprets the YAML 1.1 'on' key this way.
        self.assertEqual(on, {"schedule": [
            {"cron": "47 7 * * 1-5"},
            {"cron": "7 8 * * 1-5"},
            {"cron": "17 11 * * 1-5"},
        ]})
        self.assertFalse(self.producer["concurrency"]["cancel-in-progress"])
        collect = self.producer["jobs"]["collect"]
        self.assertIn("github.event_name == 'schedule'", collect["if"])
        self.assertIn("github.ref == 'refs/heads/main'", collect["if"])
        self.assertIn("vars.GENERATED_BRANCH_MODE == '1'", collect["if"])

    def test_only_validated_changes_are_published_to_generated(self):
        route = json.loads((ROOT / ".github/generated-paths.json").read_text(encoding="utf-8"))
        self.assertEqual(route["owners"]["taifexRetail"], [REPORT])
        self.assertNotIn("taifexRetail", route["records"])
        self.assertEqual(route["branch"], "generated")

        collect = self.producer["jobs"]["collect"]
        steps = collect["steps"]
        self.assertEqual(collect["permissions"], {"contents": "write"})
        restore = next(i for i, step in enumerate(steps) if step.get("run") == "python scripts/generated_branch.py restore")
        build = next(i for i, step in enumerate(steps) if step.get("id") == "collect")
        publish = next(i for i, step in enumerate(steps) if step.get("id") == "publish")
        self.assertLess(restore, build)
        self.assertLess(build, publish)
        self.assertEqual(steps[publish]["if"], "steps.collect.outputs.ready == 'true'")
        self.assertEqual(steps[build]["run"], 'python -u scripts/build_taifex_retail.py --github-output "$GITHUB_OUTPUT"')
        self.assertEqual(steps[publish]["run"], "python scripts/generated_branch.py publish taifexRetail")

    def test_no_extra_pages_run_or_notification(self):
        # Scheduled Pages assembly picks up generated without the producer
        # deploying or cancelling another workflow.
        self.assertEqual(set(self.producer["jobs"]), {"collect"})
        self.assertNotIn("secrets.", repr(self.producer))
        self.assertNotIn("notify-failure", repr(self.producer))
        pages = workflow("generated-pages.yml")
        fallback = workflow("failure-notice-fallback.yml")
        for data in (pages, fallback):
            self.assertNotIn(self.producer["name"], data[True]["workflow_run"]["workflows"])
        configs = {path.name: workflow(path.name) for path in WORKFLOWS.glob("*.yml")}
        self.assertEqual(mismatches(configs), [])
