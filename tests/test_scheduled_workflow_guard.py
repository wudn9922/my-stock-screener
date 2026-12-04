from pathlib import Path

import yaml
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch

from scripts import scheduled_workflow_guard as guard


def stamp(when):
    return guard.parse_timestamp(when)


def publication_step(name=None, conclusion="success", completed_at="2026-12-04T09:45:00Z"):
    return {"name": name or guard.DAILY_PUBLICATION.alternatives[0][0][1], "status": "completed",
            "conclusion": conclusion, "completed_at": completed_at}


def run(run_id, start, event="workflow_dispatch", branch="main", status="completed", conclusion="success", attempt=1):
    return {"id": run_id, "created_at": start, "event": event, "head_branch": branch,
            "status": status, "conclusion": conclusion, "run_attempt": attempt}


def job(step, name="build", attempt=1, conclusion="success"):
    return {"name": name, "run_attempt": attempt, "status": "completed",
            "conclusion": conclusion, "steps": [step]}


class WorkflowGuardTests(unittest.TestCase):
    def decide(self, current, runs, jobs, attempt=1,
               workflow="schedule.yml", clock=guard.DAILY, publication=guard.DAILY_PUBLICATION, event_schedule=None):
        def rest(path):
            raw = urlsplit(path)
            if raw.path == "actions/runs/10":
                return {"created_at": current}
            if raw.path == f"actions/workflows/{workflow}/runs":
                query = parse_qs(raw.query)
                self.assertEqual(query["branch"], ["main"])
                self.assertEqual(query["per_page"], ["100"])
                self.assertRegex(query["created"][0], r"^>=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
                return {"workflow_runs": runs}
            return {"jobs": jobs[raw.path]}

        return guard.published_run(rest, workflow, clock, publication, 10, attempt, event_schedule)

    def test_external_and_a_delayed_cron_share_slot_across_midnight(self):
        expected = stamp("2026-12-04T08:47:00Z")
        for now in ("2026-12-04T09:00:00Z", "2026-12-04T22:00:00Z", "2026-12-05T09:00:00Z"):
            with self.subTest(now=now):
                slot, seen = self.decide(now, [run(9, "2026-12-04T09:00:00Z")],
                                         {"actions/runs/9/attempts/1/jobs": [job(publication_step())]})
                self.assertEqual((slot, seen), (expected, 9))

    def test_previous_delivery_does_not_block_new_slot(self):
        _, seen = self.decide("2026-12-06T09:00:00Z", [run(9, "2026-12-04T09:00:00Z")], {})
        self.assertIsNone(seen)

    def test_later_slot_already_published_prevents_older_delivery(self):
        # A retry of a queued older run must not update over Sunday's delivery.
        _, seen = self.decide("2026-12-04T09:00:00Z",
                              [run(11, "2026-12-06T09:00:00Z")],
                              {"actions/runs/11/attempts/1/jobs": [job(publication_step(completed_at="2026-12-06T09:45:00Z"))]})
        self.assertEqual(seen, 11)

    def test_queued_and_unrelated_events_do_not_count(self):
        cases = [run(8, "2026-12-04T09:00:00Z", status="queued"),
                 run(9, "2026-12-04T09:00:00Z", event="pull_request"),
                 run(11, "2026-12-04T09:00:00Z", branch="development")]
        _, seen = self.decide("2026-12-04T10:00:00Z", cases, {})
        self.assertIsNone(seen)

    def test_skips_failures_and_success_without_publish_do_not_block(self):
        earlier = [run(9, "2026-12-04T09:00:00Z")]
        for step in (publication_step(conclusion="skipped"), publication_step(conclusion="failure"),
                     publication_step(conclusion="cancelled"), publication_step(name="Run Screener"),
                     publication_step(completed_at="2026-12-03T12:00:00Z")):
            with self.subTest(step=step):
                _, seen = self.decide("2026-12-04T10:00:00Z", earlier,
                                      {"actions/runs/9/attempts/1/jobs": [job(step)]})
                self.assertIsNone(seen)

    def test_successful_publish_counts_even_if_notification_or_rerun_failed(self):
        _, seen = self.decide("2026-12-04T10:00:00Z",
                              [run(9, "2026-12-04T09:00:00Z", conclusion="failure", attempt=2)],
                              {"actions/runs/9/attempts/1/jobs": [
                                  job(publication_step(name="Commit and Push changes"), conclusion="failure"),
                              ], "actions/runs/9/attempts/2/jobs": [
                                  job(publication_step(conclusion="skipped"), attempt=2, conclusion="failure"),
                              ]})
        self.assertEqual(seen, 9)

    def test_same_run_counts_only_previous_attempts(self):
        current = run(10, "2026-12-04T09:00:00Z", status="in_progress")
        _, seen = self.decide(current["created_at"], [current], {})
        self.assertIsNone(seen)
        _, seen = self.decide(current["created_at"], [current],
                              {"actions/runs/10/attempts/1/jobs": [job(publication_step())]}, attempt=2)
        self.assertEqual(seen, 10)

    def test_guard_force_does_not_read_github(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            with patch("sys.argv", ["guard", "schedule.yml", "--force"]), \
                    patch.dict("os.environ", {"GITHUB_OUTPUT": str(output), "GITHUB_REF": "refs/heads/main"}, clear=True), \
                    patch.object(guard, "github_request", side_effect=AssertionError("no network")):
                guard.main()
            self.assertEqual(output.read_text(), "skip=false\n")

    def test_all_cron_workflows_have_a_serial_publication_guard_and_proof_policy(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        scheduled = {}
        for filename in workflows.glob("*.yml"):
            workflow = yaml.safe_load(filename.read_text())
            on = workflow[True]
            if not isinstance(on, dict) or not on.get("schedule"):
                continue
            scheduled[filename.name] = tuple(row["cron"] for row in on["schedule"])
            self.assertTrue(workflow["concurrency"]["group"])
            self.assertIs(workflow["concurrency"]["cancel-in-progress"], False)
            jobs = workflow["jobs"]
            if filename.name == "schedule.yml":
                self.assertTrue(any(
                    "scripts/scheduled_workflow_guard.py" in step.get("run", "")
                    for step in jobs["build"]["steps"]
                ))
            else:
                self.assertEqual(jobs["delivery-slot"]["uses"], "./.github/workflows/scheduled-slot-guard.yml")
                self.assertEqual(jobs["delivery-slot"]["permissions"], {"contents": "read", "actions": "read"})
                self.assertIn("delivery-slot", jobs["notify-system-failure"]["needs"])
            for alternative in guard.POLICIES[filename.name].alternatives:
                for job_id, step in alternative:
                    names = [entry.get("name", "").split(" ${{")[0] for entry in jobs[job_id].get("steps", ())]
                    self.assertIn(step, names, (filename.name, job_id))
        self.assertEqual(set(scheduled), set(guard.POLICIES))
        self.assertEqual(scheduled, {name: crons for name, (_, crons) in guard.SCHEDULES.items()})

    def test_archive_receipt_cannot_combine_publishers_from_different_attempts(self):
        workflow = "universe-full.yml"
        clock = guard.CronClock(("17 3 * * 1-6",))
        earlier = [run(9, "2026-12-04T05:00:00Z", event="schedule", attempt=2)]
        build = job(publication_step(name=guard.PUBLISH))
        archive = job(publication_step(name="Verify, append and push only kline-archive"), name="archive")
        archive["steps"].append(publication_step(name="Merge archive correction events into the existing main journal"))
        _, result = self.decide("2026-12-04T06:00:00Z", earlier, {
            "actions/runs/9/attempts/1/jobs": [archive],
            "actions/runs/9/attempts/2/jobs": [build],
        }, workflow=workflow, clock=clock, publication=guard.POLICIES[workflow])
        self.assertIsNone(result)
        _, result = self.decide("2026-12-04T06:00:00Z", earlier, {
            "actions/runs/9/attempts/1/jobs": [build, archive],
            "actions/runs/9/attempts/2/jobs": [],
        }, workflow=workflow, clock=clock, publication=guard.POLICIES[workflow])
        self.assertEqual(result, 9)

    def test_delayed_research_slot_does_not_count_different_scope_or_unreceipted_success(self):
        workflow = "research-data.yml"
        crons = guard.SCHEDULES[workflow][1]
        clock = guard.CronClock(crons)
        earlier = [run(9, "2026-12-04T11:24:00Z", event="schedule")]
        latest = job(publication_step(name=guard.RECEIPT + " 2026-12-04T11:23:00+00:00",
                                              completed_at="2026-12-04T11:38:00Z"), name="publish")
        slot, result = self.decide("2026-12-04T11:40:00Z", earlier,
                                   {"actions/runs/9/attempts/1/jobs": [latest]},
                                   workflow=workflow, clock=clock, publication=guard.POLICIES[workflow],
                                   event_schedule=crons[1])
        self.assertEqual(slot, stamp("2026-12-04T05:23:00Z"))
        self.assertIsNone(result)
        completed = job(publication_step(name=guard.RECEIPT + " 2026-12-04T05:23:00+00:00",
                                         completed_at="2026-12-04T11:38:00Z"), name="publish")
        _, result = self.decide("2026-12-04T11:40:00Z", earlier,
                                {"actions/runs/9/attempts/1/jobs": [completed]},
                                workflow=workflow, clock=clock, publication=guard.POLICIES[workflow],
                                event_schedule=crons[1])
        self.assertEqual(result, 9)

    def test_mops_external_windows_are_separate_and_custom_runs_do_not_prove_output(self):
        workflow = "fundamentals.yml"
        clock = guard.CronClock(guard.SCHEDULES[workflow][1] + guard.DISPATCH_SLOTS[workflow])
        previous = [run(9, "2026-12-03T17:23:00Z")]
        selected, result = self.decide("2026-12-03T20:23:00Z", previous, {},
                                       workflow=workflow, publication=guard.POLICIES[workflow], clock=clock)
        self.assertEqual(selected, stamp("2026-12-03T20:23:00Z"))
        self.assertIsNone(result)
        duplicate = [run(9, "2026-12-03T20:23:00Z")]
        selected, result = self.decide("2026-12-03T20:25:00Z", duplicate,
            {"actions/runs/9/attempts/1/jobs": [job(publication_step(completed_at="2026-12-03T20:24:00Z"))]},
            workflow=workflow, publication=guard.POLICIES[workflow], clock=clock)
        self.assertIsNone(result)  # Manual publishing did not emit a normal-recipe receipt.

    def test_manual_receipt_failure_keeps_maintenance_available(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            with patch("sys.argv", ["guard", "ma-recommendations.yml", "--record-only"]), \
                    patch.dict("os.environ", {"GITHUB_OUTPUT": str(output), "GITHUB_REF": "refs/heads/main",
                                              "GITHUB_REPOSITORY": "example/repo"}, clear=True), \
                    patch.object(guard, "github_request", side_effect=OSError("unavailable")):
                guard.main()
            self.assertEqual(output.read_text(), "skip=false\n")

    def test_rest_failure_is_not_a_successful_skip(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            with patch("sys.argv", ["guard", "schedule.yml"]), \
                    patch.dict("os.environ", {"GITHUB_OUTPUT": str(output), "GITHUB_REF": "refs/heads/main",
                                              "GITHUB_REPOSITORY": "example/repo", "GITHUB_RUN_ID": "10",
                                              "GITHUB_RUN_ATTEMPT": "1", "GH_TOKEN": "fixture-value"}, clear=True), \
                    patch.object(guard, "github_request", side_effect=OSError("fixture-value")):
                with self.assertRaisesRegex(SystemExit, r"\(OSError\)") as failure:
                    guard.main()
                self.assertNotIn("fixture-value", str(failure.exception))
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
