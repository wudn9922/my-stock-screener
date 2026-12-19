from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import upstream_publication as upstream  # noqa: E402

PUBLISH = "Publish owned outputs to generated and durable records to main"


def job(*steps):
    return {"name": "build", "steps": [{"name": name, "conclusion": conclusion} for name, conclusion in steps]}


class UpstreamPublicationTest(unittest.TestCase):
    def run_main(self, jobs=None, error=None, *, workflow="Daily Stock Screener", verification=False):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            env = {"GITHUB_REPOSITORY": "owner/repo", "GH_TOKEN": "t", "GITHUB_OUTPUT": str(output)}
            fetch = lambda path: (_ for _ in ()).throw(error) if error else {"jobs": jobs}
            with patch.dict(os.environ, env), patch.object(upstream, "github_request", return_value=fetch), \
                    redirect_stdout(io.StringIO()) as printed:
                args = ["--workflow", workflow, "--run-id", "7", "--attempt", "2"]
                self.status = upstream.main([*args, "--require-verification"] if verification else args)
            return (output.read_text() if output.exists() else None), printed.getvalue()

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
        self.assertEqual(set(upstream.PUBLISHERS),
                         {"Daily Stock Screener", "Financial Statement History", "Full-Market Universe"})

    def test_breadth_automatic_calibration_requires_its_exact_universe_publication(self):
        call = {"workflow": "Full-Market Universe", "verification": True}
        self.assertEqual(self.run_main([job((PUBLISH, "success"))], **call)[0], "published=true\n")
        self.assertEqual(self.run_main([job((PUBLISH, "skipped"))], **call)[0], "published=false\n")
        self.assertIsNone(self.run_main(error=OSError("unavailable"), **call)[0])
        self.assertEqual(self.status, 1)

    def test_fundamentals_follows_only_verified_main_financials_publication(self):
        call = {"workflow": "Financial Statement History", "verification": True}
        self.assertEqual(self.run_main([job((PUBLISH, "success"))], **call)[0], "published=true\n")
        self.assertEqual(self.run_main([job((PUBLISH, "skipped"))], **call)[0], "published=false\n")
        out, printed = self.run_main(error=OSError("sensitive provider text"), **call)
        self.assertIsNone(out)
        self.assertEqual(self.status, 1)
        self.assertIn("Cannot verify upstream publication (OSError)", printed)
        self.assertNotIn("sensitive provider text", printed)
        doc = yaml.load((ROOT / ".github/workflows/fundamentals.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(doc["on"]["workflow_run"]["branches"], ["main"])
        gate = doc["jobs"]["upstream"]
        self.assertEqual(gate["with"]["require-verification"], "true")
        self.assertIn("workflow_run.head_repository.full_name == github.repository", gate["if"])
        self.assertIn("workflow_run.conclusion == 'success'", gate["if"])
        run = doc["jobs"]["build"]
        self.assertIn("needs.upstream.outputs.published == 'true'", run["if"])
        self.assertIn("github.event_name != 'workflow_run' && needs.upstream.result == 'skipped'", run["if"])
        self.assertEqual(run["needs"], ["delivery-slot", "upstream"])


if __name__ == "__main__":
    unittest.main()
