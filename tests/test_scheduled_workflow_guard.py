from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch

from scripts import scheduled_workflow_guard as guard


def stamp(when):
    return guard.parse_timestamp(when)


def publication_step(name=None, conclusion="success", completed_at="2026-12-04T09:45:00Z"):
    return {"name": name or guard.DAILY_PUBLICATION.alternatives[0][0][1], "status": "completed",
            "conclusion": conclusion, "completed_at": completed_at}


def run(run_id, start, event="workflow_dispatch", branch="main", status="completed", conclusion="success"):
    return {"id": run_id, "created_at": start, "event": event, "head_branch": branch,
            "status": status, "conclusion": conclusion}


def job(step, name="build", attempt=1, conclusion="success"):
    return {"name": name, "run_attempt": attempt, "status": "completed",
            "conclusion": conclusion, "steps": [step]}


class WorkflowGuardTests(unittest.TestCase):
    def decide(self, current, runs, jobs, attempt=1):
        def rest(path):
            raw = urlsplit(path)
            if raw.path == "actions/runs/10":
                return {"created_at": current}
            if raw.path == "actions/workflows/schedule.yml/runs":
                query = parse_qs(raw.query)
                self.assertEqual(query["branch"], ["main"])
                self.assertEqual(query["per_page"], ["100"])
                return {"workflow_runs": runs}
            return {"jobs": jobs[raw.path]}

        return guard.published_run(rest, "schedule.yml", guard.DAILY, guard.DAILY_PUBLICATION, 10, attempt)

    def test_external_and_a_delayed_cron_share_slot_across_midnight(self):
        expected = stamp("2026-12-04T08:47:00Z")
        for now in ("2026-12-04T09:00:00Z", "2026-12-04T22:00:00Z", "2026-12-05T09:00:00Z"):
            with self.subTest(now=now):
                slot, seen = self.decide(now, [run(9, "2026-12-04T09:00:00Z")],
                                         {"actions/runs/9/jobs": [job(publication_step())]})
                self.assertEqual((slot, seen), (expected, 9))

    def test_previous_delivery_does_not_block_new_slot(self):
        _, seen = self.decide("2026-12-06T09:00:00Z", [run(9, "2026-12-04T09:00:00Z")], {})
        self.assertIsNone(seen)

    def test_later_slot_already_published_prevents_older_delivery(self):
        # A retry of a queued older run must not update over Sunday's delivery.
        _, seen = self.decide("2026-12-04T09:00:00Z",
                              [run(11, "2026-12-06T09:00:00Z")],
                              {"actions/runs/11/jobs": [job(publication_step(completed_at="2026-12-06T09:45:00Z"))]})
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
                                      {"actions/runs/9/jobs": [job(step)]})
                self.assertIsNone(seen)

    def test_successful_publish_counts_even_if_notification_or_rerun_failed(self):
        _, seen = self.decide("2026-12-04T10:00:00Z",
                              [run(9, "2026-12-04T09:00:00Z", conclusion="failure")],
                              {"actions/runs/9/jobs": [
                                  job(publication_step(name="Commit and Push changes"), conclusion="failure"),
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
