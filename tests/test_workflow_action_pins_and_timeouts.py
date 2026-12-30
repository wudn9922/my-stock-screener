"""Guard the reviewed third-party action pins and job finalization budgets."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

GITHUB = Path(__file__).resolve().parents[1] / ".github"
PINS = {
    "google-github-actions/auth": ("7c6bc770dae815cd3e89ee6cdf493a5fab2cc093", "v3.0.0"),
    "google-github-actions/setup-gcloud": ("aa5489c8933f4cc7a4f7d45035b3b1440c9c10db", "v3.0.1"),
    "denoland/setup-deno": ("22d081ff2d3a40755e97629de92e3bcbfa7cf2ed", "v2.0.5"),
    "supabase/setup-cli": ("689adcfb80d947100a1eab127289b97d1fb07b13", "v3.2.0"),
}
SHORT_JOBS = {
    "failure-notice-fallback.yml": ["fallback"],
    "market-calendar.yml": ["calendar"],
    "notify-failure.yml": ["notify"],
    "research-data.yml": ["publish", "publish-recollection"],
    "research-review.yml": ["lint"],
    "scheduled-slot-guard.yml": ["lookup"],
    "upstream-publication.yml": ["check"],
    "workflow-lint.yml": ["workflow-lint"],
}


def yaml_files(folder):
    yield from sorted(GITHUB.joinpath(folder).rglob("*.yml"))
    yield from sorted(GITHUB.joinpath(folder).rglob("*.yaml"))


class WorkflowActionsAndTimeoutsTest(unittest.TestCase):
    def test_target_actions_use_reviewed_full_commit_and_release_comment(self):
        used = set()
        action = re.compile(
            r"^[ \t]*(?:-[ \t]+)?uses:[ \t]*['\"]?([^@'\"]+)@([^'\s\"]+)['\"]?"
            r"[ \t]*(?:#[ \t]*(.*))?$",
            re.MULTILINE,
        )
        for path in [*yaml_files("workflows"), *yaml_files("actions")]:
            for name, ref, comment in action.findall(path.read_text(encoding="utf-8")):
                if name not in PINS:
                    continue
                with self.subTest(file=path.name, action=name):
                    self.assertEqual((ref, comment), PINS[name])
                used.add(name)
        self.assertEqual(used, set(PINS))

    def test_short_workflow_and_reusable_jobs_allow_time_for_cleanup(self):
        covered = set()
        for path in yaml_files("workflows"):
            document = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
            for name, job in document.get("jobs", {}).items():
                limit = job.get("timeout-minutes", "")
                with self.subTest(file=path.name, job=name):
                    if name in SHORT_JOBS.get(path.name, ()):
                        self.assertGreaterEqual(int(limit), 10)
                        covered.add((path.name, name))
                    elif limit.isdecimal():
                        self.assertGreater(int(limit), 5)
        self.assertEqual(covered, {(file, name) for file, names in SHORT_JOBS.items() for name in names})

    def test_checkout_timeout_retries_once_before_proceeding(self):
        for file, job in (("upstream-publication.yml", "check"), ("market-extras.yml", "refresh")):
            with self.subTest(file=file):
                workflow = yaml.safe_load((GITHUB / "workflows" / file).read_text())
                steps = workflow["jobs"][job]["steps"]
                checkouts = [s for s in steps if s.get("uses", "").startswith("actions/checkout@")]
                self.assertEqual(len(checkouts), 2)
                first, retry = checkouts
                self.assertEqual(steps[:2], checkouts)
                self.assertNotIn("if", first)
                self.assertIs(first.get("continue-on-error"), True)
                # Only the first error is soft: success skips the retry, while
                # a failed retry must stop the normal build/publication steps.
                self.assertEqual(retry["if"], "${{ !cancelled() && steps." + first["id"] + ".outcome == 'failure' }}")
                self.assertFalse(retry.get("continue-on-error", False))
                self.assertRegex(first["uses"], r"^actions/checkout@[0-9a-f]{40}$")
                self.assertEqual(retry["uses"], first["uses"])
                self.assertEqual(retry["with"], first["with"])
                self.assertEqual(first["with"]["ref"], "main")
                for attempt in checkouts:
                    self.assertEqual(attempt["timeout-minutes"], 3)
                if file == "market-extras.yml":
                    self.assertNotIn("sparse-checkout", first["with"])

    def test_sparse_upstream_entry_point_loads_without_the_rest_of_the_repo(self):
        workflow = yaml.safe_load((GITHUB / "workflows/upstream-publication.yml").read_text())
        options = workflow["jobs"]["check"]["steps"][0]["with"]
        self.assertEqual(options["fetch-depth"], 1)
        self.assertIs(options["sparse-checkout-cone-mode"], False)
        self.assertIs(options["persist-credentials"], False)
        with tempfile.TemporaryDirectory() as tmp:
            for pattern in options["sparse-checkout"].splitlines():
                self.assertRegex(pattern, r"^/scripts/\w+\.py$")
                relative = pattern[1:]
                target = Path(tmp) / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(GITHUB.parent / relative, target)
            # Import through the real CLI with no project PYTHONPATH or network.
            result = subprocess.run(
                [sys.executable, "-E", "-s", "scripts/upstream_publication.py", "--help"],
                cwd=tmp, check=True, capture_output=True, text=True,
            )
            self.assertIn("--require-verification", result.stdout)

    def test_named_workflow_jobs_have_explicit_budgets(self):
        for file, name, limit in (
            ("generated-squash.yml", "squash", 20),
            ("generated-pages.yml", "deploy", 35),
            ("research-data.yml", "plan", 10),
            ("kline-archive-backfill.yml", "initialize", 20),
            ("atlas-review.yml", "verify", 10),
            ("research-review.yml", "verify", 10),
            ("generated-verify.yml", "verify", 20),
            ("failure-notice-review.yml", "offline", 15),
        ):
            with self.subTest(file=file, job=name):
                doc = yaml.load((GITHUB / "workflows" / file).read_text(), Loader=yaml.BaseLoader)
                self.assertEqual(int(doc["jobs"][name]["timeout-minutes"]), limit)

    def test_site_shard_runner_has_headroom_after_bounded_browser_install(self):
        doc = yaml.load((GITHUB / "workflows/atlas-review.yml").read_text(), Loader=yaml.BaseLoader)
        site = doc["jobs"]["site-regressions"]
        self.assertEqual(site["timeout-minutes"], "45")
        self.assertEqual(site["strategy"]["matrix"]["shard"], ["1", "2", "3", "4", "5", "6"])
        install = next(step for step in site["steps"] if step.get("name") == "Install browsers")
        self.assertEqual(install["timeout-minutes"], "20")
        self.assertIn("install-playwright.sh chromium webkit", install["run"])
        regressions = next(step for step in site["steps"] if step.get("name") == "Desktop, phone and WebKit regressions")
        self.assertIn("site-ci.mjs required", regressions["run"])

    def test_scoped_timeout_change_does_not_raise_step_or_conservative_pe_limits(self):
        def jobs(file):
            return yaml.load((GITHUB / "workflows" / file).read_text(encoding="utf-8"),
                             Loader=yaml.BaseLoader)["jobs"]

        # The Universe step has its own deadline and is not an entire runner budget.
        universe_steps = [step for job in jobs("universe-full.yml").values() for step in job.get("steps", [])]
        self.assertTrue(any(step.get("timeout-minutes") == "5" for step in universe_steps))
        self.assertEqual(jobs("market-extras.yml")["refresh"]["timeout-minutes"], "8")
        self.assertEqual(jobs("conservative-pe-ai.yml")["refresh"]["timeout-minutes"], "270")
