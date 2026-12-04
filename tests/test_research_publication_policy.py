"""Exercise the real workflow commands offline. Never call GitHub or a data provider."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


def workflow(name):
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


class ResearchRecollectionTests(unittest.TestCase):
    def test_real_git_diff_distinguishes_missing_revision_changes_and_boring_commits(self):
        with TemporaryDirectory() as directory:
            repo = Path(directory)
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
            git("init", "-q")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "test")
            (repo / "scripts").mkdir()
            (repo / "scripts/build_research.py").write_text("original\n")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (repo / "README").touch()
            git("add", ".")
            git("commit", "-qm", "irrelevant")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            def guard(sha, window):
                out = repo / "out"
                out.write_text("")
                result = subprocess.run([sys.executable, str(ROOT / "scripts/research_publication_guard.py")],
                                        cwd=repo, env=dict(os.environ, SOURCE_SHA=sha, RETRY_WINDOW=window,
                                                           GITHUB_OUTPUT=str(out)), capture_output=True)
                return result.returncode, out.read_text()
            self.assertEqual(guard(base, "none"), (0, ""))
            bad, out = guard("nonexistent-sha", "none")
            self.assertNotIn(bad, (0, 75))
            self.assertEqual(out, "")
            (repo / "scripts/build_research.py").write_text("modified\n")
            git("add", "scripts")
            git("commit", "-qm", "implementation")
            git("update-ref", "refs/remotes/origin/main", "HEAD")
            self.assertEqual(guard(base, "none"), (75, "recollect=true\n"))
            for market in ("TW", "US", "all"):
                with self.subTest(market=market):
                    bad, out = guard(base, market)
                    self.assertNotIn(bad, (0, 75))
                    self.assertEqual(out, "")
                    self.assertEqual(guard(git("rev-parse", "HEAD"), market), (0, ""))

    def test_recollection_preserves_original_plan_and_only_dispatches_to_main(self):
        wf = workflow("research-data.yml")
        retry = wf["on"]["workflow_dispatch"]["inputs"]["retry_window"]
        self.assertEqual(retry["options"], ["none", "TW", "US", "all"])
        self.assertEqual(retry["default"], "none")
        self.assertNotIn("pull_request", wf["on"])
        jobs = wf["jobs"]
        for job in ("institutional", "refresh"):
            checkout = next(step for step in jobs[job]["steps"] if step.get("uses", "").startswith("actions/checkout@"))
            self.assertEqual(checkout["with"]["ref"], jobs["publish"]["env"]["SOURCE_SHA"])
        with TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            def plan(schedule, window):
                output.write_text("")
                subprocess.run(["bash", "-eu", "-c", jobs["plan"]["steps"][0]["run"]], check=True,
                               env=dict(os.environ, GITHUB_OUTPUT=str(output), SCHEDULE=schedule, RETRY_WINDOW=window))
                return output.read_text()
            for schedule, market in (("23 11 * * 1-5", "TW"), ("23 5 * * 2-6", "US"), ("", "all")):
                self.assertEqual(plan(schedule, "none"), plan("", market))
                self.assertIn(f"market={market}\n", output.read_text())

            dispatch = jobs["recollect"]["steps"][0]
            fake = Path(directory) / "gh"
            fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGV_LOG"\nexit "$MOCK_RC"\n')
            fake.chmod(0o755)
            env = dict(os.environ, REPO="test/repo", WINDOW="TW", DAYS="17", ARGV_LOG=str(output),
                       PATH=directory + os.pathsep + os.environ["PATH"])
            for rc in ("0", "1"):
                step = subprocess.run(["bash", "-c", dispatch["run"]], env=dict(env, MOCK_RC=rc),
                                      capture_output=True, text=True)
                self.assertEqual(step.returncode, int(rc))
                self.assertEqual("::warning::" in step.stdout, rc == "0")
                self.assertEqual(output.read_text().splitlines(), ["api", "--method", "POST",
                                 "repos/test/repo/actions/workflows/research-data.yml/dispatches", "-f",
                                 "ref=main", "-f", "inputs[retry_window]=TW", "-f", "inputs[days]=17"])
        self.assertEqual(jobs["recollect"]["permissions"], {"actions": "write"})
        self.assertIn("needs.publish.result == 'success'", jobs["recollect"]["if"])
        self.assertIn("needs.publish.outputs.recollect == 'true'", jobs["recollect"]["if"])
        self.assertIn("recollect", jobs["notify-system-failure"]["needs"])
        for step in jobs["publish"]["steps"]:
            if step.get("id") in ("records", "generated"):
                script = step["run"]
                self.assertLess(script.index('if [ "$guard" = 75 ]; then exit 0; fi'), script.index(" overlay "))
                self.assertLess(script.index('exit "$guard"'), script.index(" overlay "))


class ConservativePePublicationTests(unittest.TestCase):
    def test_quota_warning_only_after_completed_publications_and_successful_normal_analysis(self):
        steps = workflow("conservative-pe-ai.yml")["jobs"]["refresh"]["steps"]
        final = steps[-1]
        self.assertIn("steps.analyze.outcome == 'success'", final["if"])
        self.assertEqual([s.get("id") for s in steps[-3:-1]], ["reports", "stress"])
        for outcome, reports, stress, code in (
            ("ok", "success", "success", 0), ("quota-only", "success", "success", 0),
            ("failed", "success", "success", 1), ("", "success", "success", 1),
            ("quota-only", "failure", "success", 1), ("quota-only", "success", "failure", 1),
            ("quota-only", "skipped", "success", 1),
        ):
            with self.subTest(outcome=outcome, reports=reports, stress=stress):
                res = subprocess.run(["bash", "-c", final["run"]], capture_output=True, text=True,
                                     env=dict(os.environ, ANALYSIS_OUTCOME=outcome, REPORTS=reports, STRESS=stress))
                self.assertEqual(res.returncode, code)
                self.assertEqual("::warning::" in res.stdout, code == 0 and outcome == "quota-only")
