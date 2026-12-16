from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import upstream_publication as upstream  # noqa: E402

PUBLISH = "Publish owned outputs to generated and durable records to main"


def job(*steps):
    return {"name": "build", "steps": [{"name": name, "conclusion": conclusion} for name, conclusion in steps]}


class UpstreamPublicationTest(unittest.TestCase):
    def run_main(self, jobs=None, error=None):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            env = {"GITHUB_REPOSITORY": "owner/repo", "GH_TOKEN": "t", "GITHUB_OUTPUT": str(output)}
            fetch = lambda path: (_ for _ in ()).throw(error) if error else {"jobs": jobs}
            with patch.dict(os.environ, env), patch.object(upstream, "github_request", return_value=fetch), \
                    redirect_stdout(io.StringIO()) as printed:
                upstream.main(["--workflow", "Daily Stock Screener", "--run-id", "7", "--attempt", "2"])
            return output.read_text(), printed.getvalue()

    def test_guard_skipped_daily_run_has_nothing_to_follow(self):
        out, printed = self.run_main([job(("Check publication for this delivery slot", "success"),
                                          (PUBLISH, "skipped"), ("Commit and Push changes", "skipped"))])
        self.assertEqual(out, "published=false\n")
        self.assertIn("skipped publication", printed)

    def test_generated_or_legacy_publication_is_followed(self):
        self.assertEqual(self.run_main([job((PUBLISH, "success"))])[0], "published=true\n")
        self.assertEqual(self.run_main([job(("Commit and Push changes", "success"))])[0], "published=true\n")
        # A failed publisher is not a publication.
        self.assertEqual(self.run_main([job((PUBLISH, "failure"))])[0], "published=false\n")

    def test_unreadable_actions_keeps_the_previous_chained_behavior(self):
        out, printed = self.run_main(error=OSError("down"))
        self.assertEqual(out, "published=true\n")
        self.assertIn("::warning::", printed)

    def test_followers_require_the_exact_upstream_publication(self):
        for name, build in (("atlas", "build-and-deploy"), ("financials", "build"),
                            ("themes-tw", "build"), ("universe-full", "build")):
            doc = yaml.load((ROOT / f".github/workflows/{name}.yml").read_text(), Loader=yaml.BaseLoader)
            gate = doc["jobs"]["upstream"]
            self.assertEqual(gate["uses"], "./.github/workflows/upstream-publication.yml", name)
            self.assertIn("github.event.workflow_run.conclusion == 'success'", gate["if"], name)
            job_if = doc["jobs"][build]["if"]
            self.assertIn("needs.upstream.outputs.published == 'true'", job_if, name)
            self.assertNotIn("github.event.workflow_run.conclusion", job_if, name)
            self.assertIn("upstream", doc["jobs"][build]["needs"], name)
        helper = yaml.load((ROOT / ".github/workflows/upstream-publication.yml").read_text(), Loader=yaml.BaseLoader)
        step = helper["jobs"]["check"]["steps"][-1]
        self.assertIn("github.event.workflow_run.run_attempt", step["env"]["UPSTREAM_ATTEMPT"])
        self.assertEqual(set(upstream.PUBLISHERS), {"Daily Stock Screener"})

    def test_daily_followers_still_need_the_upstream_run(self):
        with redirect_stdout(io.StringIO()), patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            upstream.main(["--workflow", "Daily Stock Screener", "--idle"])


def jobs(*rows):
    return [{"name": name, "status": "completed", "conclusion": conclusion} for name, conclusion in rows]


class SlotFollowerTest(unittest.TestCase):
    """ModelScope fill after Conservative PE AI: Gemini first, whatever its outcome."""

    def test_follows_each_delivery_slot_that_ran_whatever_its_outcome(self):
        for outcome in ("success", "failure", "cancelled", "timed_out"):
            for event in ("schedule", "workflow_dispatch"):  # cron or opted-in delivery
                listing = jobs(("delivery-slot / lookup", "success"), ("verify", "skipped"),
                               ("comparison", "skipped"), ("refresh", outcome))
                self.assertTrue(upstream.slot_ran(event, listing, "refresh"), (outcome, event))

    def test_never_follows_manual_comparison_guard_skipped_or_failed_guard_runs(self):
        cases = (
            ("schedule", jobs(("delivery-slot / lookup", "success"), ("refresh", "skipped"))),  # slot already delivered
            ("workflow_dispatch", jobs(("delivery-slot", "skipped"), ("refresh", "success"))),  # manual normal run
            ("workflow_dispatch", jobs(("delivery-slot", "skipped"), ("comparison", "success"), ("refresh", "skipped"))),
            ("workflow_dispatch", jobs(("delivery-slot", "skipped"), ("refresh", "skipped"))),  # unknown manual run
            ("schedule", jobs(("delivery-slot / lookup", "failure"), ("refresh", "skipped"))),
        )
        for event, listing in cases:
            self.assertFalse(upstream.slot_ran(event, listing, "refresh"), listing)

    def test_a_scheduled_run_switched_off_by_variables_has_nothing_to_go_first(self):
        listing = jobs(("delivery-slot", "skipped"), ("verify", "skipped"), ("comparison", "skipped"), ("refresh", "skipped"))
        self.assertTrue(upstream.slot_ran("schedule", listing, "refresh"))

    def run_main(self, args, fetch):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            env = {"GITHUB_REPOSITORY": "owner/repo", "GH_TOKEN": "t", "GITHUB_OUTPUT": str(output)}
            with patch.dict(os.environ, env), patch.object(upstream, "github_request", return_value=fetch), \
                    redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(upstream.main(["--workflow", "Conservative PE AI", *args]), 0)
            return output.read_text(), printed.getvalue()

    def test_chained_run_reads_the_exact_upstream_attempt(self):
        seen = []

        def fetch(path):
            seen.append(path)
            if path == "actions/runs/7":
                return {"event": "schedule"}
            return {"jobs": jobs(("delivery-slot / lookup", "success"), ("refresh", "failure"))}
        out, _ = self.run_main(["--run-id", "7", "--attempt", "2"], fetch)
        self.assertEqual(out, "follow=true\n")
        self.assertTrue(seen[1].startswith("actions/runs/7/attempts/2/jobs?"))

    def test_unreadable_actions_fails_closed_for_slot_followers(self):
        out, printed = self.run_main(["--run-id", "7", "--attempt", "1"], Mock(side_effect=OSError("down")))
        self.assertEqual(out, "follow=false\n")
        self.assertIn("::warning::", printed)
        out, _ = self.run_main([], Mock())  # No upstream run given.
        self.assertEqual(out, "follow=false\n")

    def test_fallback_runs_only_while_no_daily_run_is_queued_or_running_on_main(self):
        def fetch_with(active):
            def fetch(path):
                status = path.split("status=")[1].split("&")[0]
                self.assertTrue(path.startswith("actions/workflows/conservative-pe-ai.yml/runs?"))
                self.assertIn("branch=main", path)
                return {"workflow_runs": active.get(status, [])}
            return fetch
        pr = {"head_branch": "main", "event": "pull_request"}
        self.assertEqual(self.run_main(["--idle"], fetch_with({"queued": [pr]}))[0], "follow=true\n")
        for status in upstream.ACTIVE:
            run = {"head_branch": "main", "event": "schedule"}
            self.assertEqual(self.run_main(["--idle"], fetch_with({status: [run]}))[0], "follow=false\n", status)
        self.assertEqual(self.run_main(["--idle"], Mock(side_effect=OSError("down")))[0], "follow=false\n")


if __name__ == "__main__":
    unittest.main()
