from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class PagesDebounceTest(unittest.TestCase):
    def test_automatic_triggers_wait_before_assembling(self):
        doc = yaml.load((ROOT / ".github/workflows/generated-pages.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(doc["concurrency"]["cancel-in-progress"], "true")
        steps = doc["jobs"]["deploy"]["steps"]
        first = steps[0]
        self.assertEqual(first["run"], "sleep 90")
        self.assertIn("workflow_run", first["if"])
        self.assertIn("push", first["if"])
        self.assertNotIn("workflow_dispatch", first["if"])
        self.assertTrue(steps[1]["uses"].startswith("actions/checkout@"))


    def test_a_nightly_status_write_after_the_direct_deployment_gets_its_own_current_snapshot(self):
        def workflow(name):
            return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)

        daily, universe, nightly, status, pages = map(workflow, (
            "schedule.yml", "universe-full.yml", "nightly-market-slices.yml", "data-status.yml", "generated-pages.yml",
        ))
        # GitHub will only deliver three workflow_run hops. Nightly → Pages is
        # still within that budget, but the corresponding status path is not.
        for source, target in ((daily, universe), (universe, nightly), (nightly, status),
                               (nightly, pages), (status, pages)):
            self.assertIn(source["name"], target["on"]["workflow_run"]["workflows"])
        self.assertLessEqual(len((daily, universe, nightly, pages)) - 1, 3)
        self.assertGreater(len((daily, universe, nightly, status, pages)) - 1, 3)

        publish = status["jobs"]["build"]
        deploy = status["jobs"]["deploy-nightly-status"]
        self.assertEqual(deploy["needs"], ["build"])
        self.assertEqual(deploy["uses"], "./.github/workflows/generated-pages.yml")
        # Reusable jobs cannot increase the caller's permissions; conditional
        # skips do not remove their requirements during workflow validation.
        nested_read = pages["jobs"]["notify-system-failure"]["permissions"]
        self.assertEqual(nested_read, {"contents": "read", "actions": "read"})
        self.assertEqual(deploy["permissions"], pages["permissions"] | nested_read)
        self.assertNotIn("secrets", deploy)
        self.assertIn("github.event_name == 'workflow_run'", deploy["if"])
        self.assertIn("github.event.workflow_run.name == 'Refresh nightly market indicators'", deploy["if"])
        self.assertIn("github.event.workflow_run.head_branch == 'main'", deploy["if"])
        self.assertIn("github.event.workflow_run.head_repository.full_name == github.repository", deploy["if"])
        self.assertIn("needs.build.outputs.status_published == 'true'", deploy["if"])
        self.assertEqual(publish["outputs"]["status_published"],
                         "${{ steps.status.outcome == 'success' && steps.publish_status.outcome == 'success' }}")
        push = next(step for step in publish["steps"] if step.get("id") == "publish_status")
        self.assertIn("python scripts/generated_branch.py publish status", push["run"])

        steps = pages["jobs"]["deploy"]["steps"]
        delay = int(steps[0]["run"].split()[1])
        pin = next(step for step in steps if step.get("name") == "Pin latest storage and main snapshots")
        self.assertEqual(pin["run"], "bash scripts/pages_fetch.sh")
        fetch = (ROOT / "scripts/pages_fetch.sh").read_text()
        self.assertIn("git fetch --atomic --no-tags origin", fetch)
        self.assertIn("+refs/heads/main:refs/remotes/origin/main +refs/heads/generated:refs/remotes/origin/generated", fetch)
        self.assertGreater(steps.index(pin), 0)
        # Deterministic counterexample: the status push takes 210 seconds.
        # The independent nightly event pins at +90; this job starts only
        # after the push and pins the generated branch after its own debounce.
        status_push_at = 210
        first_pin, after_status_pin = delay, status_push_at + delay
        revisions = [(0, "market slices"), (status_push_at, "market slices + data status")]
        def at(when):
            return next(state for published, state in reversed(revisions) if published <= when)
        self.assertEqual(at(first_pin), "market slices")
        self.assertEqual(at(after_status_pin), "market slices + data status")

        self.assertEqual(deploy["with"]["suppress_failure_notice"], "true")
        self.assertEqual(pages["on"]["workflow_call"]["inputs"]["suppress_failure_notice"]["default"], "false")
        self.assertIn("!inputs.suppress_failure_notice", pages["jobs"]["notify-system-failure"]["if"])
        self.assertIn("deploy-nightly-status", status["jobs"]["notify-system-failure"]["needs"])


if __name__ == "__main__":
    unittest.main()
