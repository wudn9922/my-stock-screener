"""Exercise the real workflow commands offline. Never call GitHub or a data provider."""
import json
import os
import shutil
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.research_refresh_module import command, recollect_public

import yaml

ROOT = Path(__file__).resolve().parents[1]


def workflow(name):
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


def assert_final_publication_receipt(case, steps, publication):
    case.assertEqual(steps[-2]["id"], publication)
    receipt = steps[-1]
    case.assertTrue(receipt["name"].startswith("Scheduled delivery receipt "))
    case.assertIn(f"steps.{publication}.outcome == 'success'", receipt["if"])
    case.assertEqual(receipt["run"], "echo 'Scheduled delivery publication was verified.'")


class ResearchRecollectionTests(unittest.TestCase):
    def test_real_publication_stale_recollection_second_change_bad_sha_and_publisher_failure(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "repo"
            repo.mkdir()
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
            git("init", "-qb", "main")
            git("config", "user.email", "test@example.invalid")
            git("config", "user.name", "test")
            (repo / "scripts").mkdir()
            for f in ("research_publish_current.sh", "research_publication_guard.py"):
                shutil.copy(ROOT / "scripts" / f, repo / "scripts" / f)
            # These stubs only record calls; all git comparisons/fetch/commit/push are real, to a temp bare remote.
            body = ("import os,sys\nwith open(os.environ['CALLS'],'a') as f: print(sys.argv[1], file=f)\n"
                    "sys.exit(1 if os.environ.get('FAIL') == sys.argv[1] else 0)\n")
            for f in ("research_publish.py", "generated_branch.py"):
                (repo / "scripts" / f).write_text(body)
            for f in ("docs/report/research/file", "data/file", "docs/report/kline-corrections.json"):
                p = repo / f
                p.parent.mkdir(exist_ok=True, parents=True)
                p.write_text("{}")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            remote = root / "bare"
            git("clone", "--bare", ".", str(remote))
            git("remote", "add", "origin", remote.as_uri())
            (repo / "README").touch()
            git("add", "."); git("commit", "-qm", "irrelevant"); git("push", "-q", "origin", "HEAD:main")
            def publish(sha, allow, mode, fail=""):
                out, calls = root / "out", root / "calls"
                out.write_text(""); calls.write_text("")
                res = subprocess.run(["bash", "scripts/research_publish_current.sh"], cwd=repo, capture_output=True,
                                     env=dict(os.environ, ALLOW_RECOLLECT=allow, SOURCE_SHA=sha, ARTIFACTS=str(root),
                                              GENERATED_BRANCH_MODE=mode, FAIL=fail, CALLS=str(calls), GITHUB_OUTPUT=str(out)))
                return res.returncode, out.read_text(), calls.read_text().splitlines()
            for mode, steps in (("1", ["overlay", "publish"]), ("0", ["overlay"])):
                self.assertEqual(publish(base, "true", mode), (0, "", steps))
                self.assertNotEqual(publish("bad-sha", "true", mode)[0], 0)
            (repo / "requirements.research-collect.txt").write_text("-c requirements.research-constraints.txt\npandas\n")
            git("add", "."); git("commit", "-qm", "selector changed"); git("push", "-q", "origin", "HEAD:main")
            self.assertEqual(publish(base, "true", "1"), (0, "recollect=true\n", []))
            before_constraint_change = git("rev-parse", "HEAD")
            (repo / "requirements.research-constraints.txt").write_text("pandas>=2,<4\n")
            git("add", "."); git("commit", "-qm", "bounds changed"); git("push", "-q", "origin", "HEAD:main")
            self.assertEqual(publish(before_constraint_change, "true", "1"), (0, "recollect=true\n", []))
            research_source = git("rev-parse", "HEAD")
            (repo / "requirements.txt").write_text("flask>=3,<4\n")
            git("add", "."); git("commit", "-qm", "unrelated root bound"); git("push", "-q", "origin", "HEAD:main")
            self.assertEqual(publish(research_source, "true", "1"), (0, "", ["overlay", "publish"]))
            (repo / "scripts/build_research.py").touch()
            git("add", "."); git("commit", "-qm", "implementation"); git("push", "-q", "origin", "HEAD:main")
            latest = git("rev-parse", "HEAD")
            for mode in ("0", "1"):
                self.assertEqual(publish(base, "true", mode), (0, "recollect=true\n", []))
                rc, marker, calls = publish(base, "false", mode)
                self.assertNotEqual(rc, 0)
                self.assertEqual((marker, calls), ("", []))
                self.assertEqual(publish(latest, "false", mode)[0], 0)
                self.assertNotEqual(publish(latest, "false", mode, "overlay")[0], 0)
            self.assertNotEqual(publish(latest, "false", "1", "publish")[0], 0)

    def test_retry_stays_in_same_run_with_original_plan_and_isolated_artifact(self):
        wf = workflow("research-data.yml")
        jobs = wf["jobs"]
        retry, end = jobs["recollect"], jobs["publish-recollection"]
        self.assertEqual(wf["concurrency"], {"group": "research-public-data", "cancel-in-progress": "false"})
        self.assertFalse(any("dispatches" in step.get("run", "") for j in jobs.values() for step in j.get("steps", [])))
        self.assertNotIn("permissions", retry)  # read-only default; no dispatch token
        self.assertIn("needs.publish.outputs.recollect == 'true'", retry["if"])
        self.assertEqual(end["needs"], "recollect")
        self.assertIn("needs.recollect.result == 'success'", end["if"])
        first = next(s for s in jobs["publish"]["steps"] if s.get("id") == "publish")
        for job in ("institutional", "refresh"):
            self.assertEqual(jobs[job]["steps"][0]["with"]["ref"], first["env"]["SOURCE_SHA"])
        self.assertIn("needs.refresh.result == 'success'", first["env"]["ALLOW_RECOLLECT"])
        self.assertEqual(retry["steps"][0]["with"]["ref"], "main")
        self.assertIn("git rev-parse --verify HEAD", retry["steps"][1]["run"])
        assert_final_publication_receipt(self, end["steps"], "republish")
        publication = end["steps"][-2]
        self.assertEqual(publication["env"]["SOURCE_SHA"], "${{ needs.recollect.outputs.source }}")
        self.assertEqual(publication["env"]["ALLOW_RECOLLECT"], "false")
        self.assertNotEqual(first["env"]["ARTIFACTS"], publication["env"]["ARTIFACTS"])
        self.assertEqual(end["steps"][-3]["with"]["name"], retry["steps"][-1]["with"]["name"])
        self.assertEqual(publication["run"], first["run"])
        self.assertEqual(retry["env"]["MARKET"], "${{ needs.plan.outputs.market }}")
        self.assertEqual(retry["env"]["BACKFILL_DAYS"], "${{ inputs.days || '95' }}")
        with TemporaryDirectory() as directory:
            for schedule in ("23 11 * * 1-5", "23 5 * * 2-6", ""):
                out = Path(directory) / "output"
                out.write_text("")
                subprocess.run(["bash", "-eu", "-c", jobs["plan"]["steps"][0]["run"]], check=True,
                               env=dict(os.environ, GITHUB_OUTPUT=str(out), SCHEDULE=schedule))
                plan = dict(line.split("=", 1) for line in out.read_text().splitlines())
                modules = json.loads(plan["modules"])
                with patch("scripts.research_refresh_module.subprocess.run") as run:
                    recollect_public(modules, plan["market"], "17", directory)
                    expected = []
                    for module in modules:
                        if module != "sec":
                            expected.extend([command(module, plan["market"], "17"),
                                             ["scripts/research_publish.py", "stage", module, "--dest", directory]])
                    self.assertEqual([call.args[0][1:] for call in run.call_args_list], expected)
                    self.assertTrue(all(call.kwargs["check"] for call in run.call_args_list))
        with TemporaryDirectory() as directory:
            out = Path(directory) / "output"
            out.write_text("")
            subprocess.run(["bash", "-eu", "-c", jobs["plan"]["steps"][0]["run"]], check=True,
                           env=dict(os.environ, GITHUB_OUTPUT=str(out), SCHEDULE="23 5 * * 0,1"))
            values = dict(line.split("=", 1) for line in out.read_text().splitlines())
            self.assertEqual(values["taiwan"], "false")
            self.assertEqual(json.loads(values["modules"]), ["btc"])
            with patch("scripts.research_refresh_module.subprocess.run") as run:
                recollect_public(["btc"], "all", "95", directory)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0][1:], ["scripts/research_btc_weekend.py", "--dest", directory])
                with self.assertRaises(ValueError):
                    recollect_public(["btc", "sec"], "all", "95", directory)
        with patch("scripts.research_refresh_module.subprocess.run", side_effect=subprocess.CalledProcessError(1, "collect")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                recollect_public(["volume", "world"], "US", "17", "/unused")
            self.assertEqual(run.call_count, 1)
            with self.assertRaises(ValueError):
                recollect_public(["unknown"], "TW", "17", "/unused")


class ConservativePePublicationTests(unittest.TestCase):
    def test_one_use_quota_is_owner_only_never_delivery_and_never_exposes_secondary_credentials(self):
        job = workflow("conservative-pe-ai.yml")
        self.assertEqual(job["permissions"], {"contents": "read"})
        inputs = job["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["confirm_project"]["default"], "false")
        self.assertEqual(inputs["project_observation"]["default"], "")
        checks = job["jobs"]
        self.assertEqual(checks["verify"]["if"], "github.event_name == 'pull_request'")
        self.assertIn("!inputs.confirm_project && !inputs.project_observation",
                      checks["delivery-slot"]["with"]["compatible-inputs"])
        refresh = checks["refresh"]
        for check in ("github.ref == 'refs/heads/main'", "github.event_name == 'workflow_dispatch'",
                      "github.actor == github.repository_owner", "github.triggering_actor == github.repository_owner",
                      "github.run_attempt == '1'", "!inputs.delivery", "inputs.mode == 'normal'"):
            self.assertIn(check, refresh["if"])
        analysis = next(step for step in refresh["steps"] if step.get("id") == "analyze")
        self.assertNotIn("inputs.", analysis["run"])
        self.assertIn("inputs.confirm_project", analysis["env"]["PROJECT_CONFIRMED"])
        self.assertIn("inputs.project_observation", analysis["env"]["PROJECT_OBSERVATION"])
        for key, value in analysis["env"].items():
            if "secrets." in value and key != "GEMINI_API_KEY":
                self.assertIn("!inputs.confirm_project &&", value)

    def test_capacity_warning_only_after_completed_publications_and_successful_normal_analysis(self):
        steps = workflow("conservative-pe-ai.yml")["jobs"]["refresh"]["steps"]
        assert_final_publication_receipt(self, steps, "finalize_publication")
        final = steps[-2]
        self.assertIn("steps.analyze.outcome == 'success'", final["if"])
        self.assertEqual([s.get("id") for s in steps[-4:-2]], ["reports", "stress"])
        for outcome, reports, stress, code in (
            ("ok", "success", "success", 0), ("capacity-only", "success", "success", 0),
            ("failed", "success", "success", 1), ("", "success", "success", 1),
            ("capacity-only", "failure", "success", 1), ("capacity-only", "success", "failure", 1),
            ("capacity-only", "skipped", "success", 1),
            ("validation-skip", "success", "success", 0), ("validation-skip", "failure", "success", 1),
            ("validation-skip", "success", "failure", 1), ("validation-skip", "success", "skipped", 1),
        ):
            with self.subTest(outcome=outcome, reports=reports, stress=stress):
                res = subprocess.run(["bash", "-c", final["run"]], capture_output=True, text=True,
                                     env=dict(os.environ, ANALYSIS_OUTCOME=outcome, REPORTS=reports, STRESS=stress))
                self.assertEqual(res.returncode, code)
                self.assertEqual("::warning::" in res.stdout, code == 0 and outcome in ("capacity-only", "validation-skip"))
