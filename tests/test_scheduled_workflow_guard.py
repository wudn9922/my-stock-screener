from datetime import timedelta
from pathlib import Path
import subprocess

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


def run(run_id, start, event="schedule", branch="main", status="completed", conclusion="success", attempt=1):
    return {"id": run_id, "created_at": start, "event": event, "head_branch": branch,
            "status": status, "conclusion": conclusion, "run_attempt": attempt}


def job(step, name="build", attempt=1, conclusion="success"):
    return {"name": name, "run_attempt": attempt, "status": "completed",
            "conclusion": conclusion, "steps": [step]}


def receipt(slot, name="build", **kwargs):
    return job(publication_step(name=f"{guard.RECEIPT} {slot}", **kwargs), name=name)


def external_marker(**kwargs):
    return job(publication_step(name=guard.EXTERNAL_OPT_IN, **kwargs), name="delivery-slot / lookup")


class WorkflowGuardTests(unittest.TestCase):
    def decide(self, current, runs, jobs, attempt=1,
               workflow="schedule.yml", clock=guard.DAILY, publication=guard.DAILY_PUBLICATION, event_schedule=None,
               *, opted_in_dispatch=False, created_since=None):
        def rest(path):
            raw = urlsplit(path)
            if raw.path == "actions/runs/10":
                return {"created_at": current}
            if raw.path == f"actions/workflows/{workflow}/runs":
                query = parse_qs(raw.query)
                self.assertEqual(query["branch"], ["main"])
                self.assertEqual(query["per_page"], ["100"])
                self.assertRegex(query["created"][0], r"^>=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
                if created_since is not None:
                    self.assertEqual(query["created"], [f">={created_since}"])
                return {"workflow_runs": runs, "total_count": len(runs)}
            return {"jobs": jobs[raw.path], "total_count": len(jobs[raw.path])}

        return guard.published_run(rest, workflow, clock, publication, 10, attempt, event_schedule,
                                   opted_in_dispatch=opted_in_dispatch)

    def test_saturday_backup_and_delayed_cron_serialize_and_use_one_receipt(self):
        file = "schedule-us-saturday.yml"
        directory = Path(__file__).resolve().parents[1] / ".github/workflows"
        config = yaml.safe_load((directory / file).read_text())
        self.assertEqual(config["concurrency"], {"group": "daily-stock-screener", "cancel-in-progress": False})
        publish = next(s for s in config["jobs"]["build"]["steps"] if s.get("id") == "publish")
        self.assertEqual(publish["name"], guard.SATURDAY_PUSH)
        slot, backup = "2026-12-19T08:47:00Z", "2026-12-19T09:00:00Z"
        finished = "2026-12-19T09:13:00Z"
        cron = run(9, slot)
        manual = run(9, backup, event="workflow_dispatch")
        marker = external_marker(completed_at=backup)
        final = receipt(slot, completed_at=finished)
        push = publication_step(guard.SATURDAY_PUSH, completed_at=finished)
        final["steps"].insert(0, push)

        def check(when, prior=None, jobs=(), expected=None):
            result = self.decide(when, [prior] if prior else [], {"actions/runs/9/attempts/1/jobs": jobs},
                                 workflow=file, clock=guard.clock_for(file), publication=guard.POLICIES[file],
                                 opted_in_dispatch=when == backup)
            self.assertEqual(result, (stamp(slot), expected))

        check(backup)  # Native cron never arrived.
        check(backup, cron, [final], 9)  # Created before the first build finished, checked after the lock.
        check(slot, manual, [marker, final], 9)  # Later contender acquired the lock first.
        check("2026-12-20T01:54:00Z", manual, [marker, final], 9)
        check(backup, dict(cron, status="in_progress"), [final], 9)
        check(slot, dict(manual, display_title="Saturday US preview"), [job(dict(push, conclusion="skipped"))])
        check(backup, cron, [job(dict(push, conclusion="skipped"), conclusion="failure")])
        check(backup, cron, [{"name": "build", "steps": [], "status": "completed", "conclusion": "skipped"}])
        for state in ("success", "failure", "cancelled", None):
            with self.subTest(state=state), self.assertRaisesRegex(guard.SaturdayUnverified, "run 9 attempt 1"):
                step = dict(push, status="completed" if state else "in_progress", conclusion=state)
                check(backup, cron, [job(step, conclusion=state)])
        with self.assertRaisesRegex(guard.SaturdayUnverified, "republish blocked"):
            check(slot, manual, [marker, job(push)])
        with self.assertRaisesRegex(guard.SaturdayUnverified, "republish blocked"):
            check(backup, cron, [dict(final, conclusion="failure")])
        with self.assertRaisesRegex(guard.SaturdayUnverified, "republish blocked"):
            check(backup, cron, [])
        with self.assertRaisesRegex(guard.SaturdayUnverified, "republish blocked"):
            check(slot, dict(manual, display_title="Saturday US publication"), [marker])

    def test_saturday_incomplete_actions_page_cannot_authorize_writes(self):
        for kind in ("workflow_runs", "jobs"):
            with self.subTest(kind=kind), self.assertRaisesRegex(guard.SaturdayUnverified, "Incomplete"):
                list(guard.paginate(lambda _, key=kind: {key: [], "total_count": 1}, "path", kind, verify_count=True))

    def test_saturday_unverified_fails_without_authorizing_build(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            environment = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                           "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "example/repo",
                           "GITHUB_RUN_ID": "10", "GITHUB_RUN_ATTEMPT": "1"}
            for fault, expected in ((OSError("sensitive payload"), "OSError"),
                                    (guard.SaturdayUnverified("Incomplete Saturday Actions listing"), "Incomplete")):
                with self.subTest(reason=expected), patch("sys.argv", ["guard", guard.SATURDAY, "--delivery"]), \
                        patch.dict("os.environ", environment, clear=True), \
                        patch.object(guard, "github_request", side_effect=fault):
                    with self.assertRaisesRegex(SystemExit, expected) as failure:
                        guard.main()
                    self.assertNotIn("sensitive payload", str(failure.exception))
                    self.assertFalse(output.exists())

    def test_external_and_a_delayed_cron_share_slot_across_midnight(self):
        expected = stamp("2026-12-04T08:47:00Z")
        for now in ("2026-12-04T09:00:00Z", "2026-12-04T22:00:00Z", "2026-12-05T09:00:00Z"):
            with self.subTest(now=now):
                # The publisher job may already be visible while the earlier
                # run is still in progress (e.g. its notifier has not completed).
                prior = run(9, "2026-12-04T09:00:00Z", event="workflow_dispatch", status="in_progress")
                slot, seen = self.decide(now, [prior], {"actions/runs/9/attempts/1/jobs": [
                    external_marker(), receipt(expected.isoformat()),
                ]})
                self.assertEqual((slot, seen), (expected, 9))

    def test_bidirectional_dedup_all_policies_and_manual_not_evidence(self):
        now = stamp("2026-12-04T21:00:00Z")
        for workflow, policy in guard.POLICIES.items():
            clock = guard.clock_for(workflow)
            slot = clock.containing_slot(now)
            completed_at = now.isoformat()
            names = policy.alternatives[0]
            recorded = {}
            for name, step in names:
                if step == guard.RECEIPT:
                    step += f" {slot.isoformat()}"
                recorded.setdefault(name, job(publication_step(name=step), name=name, conclusion="success"))
                records = recorded[name]["steps"]
                recorded_step = publication_step(name=step, completed_at=completed_at)
                if records[0]["name"] == step:
                    records[0] = recorded_step
                else:
                    records.append(recorded_step)
            final = receipt(slot.isoformat(), names[-1][0], completed_at=completed_at)
            marker = external_marker(completed_at=completed_at)
            publication = list(recorded.values())
            for event, evidence, expected in (
                ("schedule", publication, 9),
                ("workflow_dispatch", [marker, final], 9),
                ("workflow_dispatch", publication, None),  # ordinary maintenance
                ("workflow_dispatch", [final], None),      # old manual MA/MOPS receipt
                ("workflow_dispatch", [marker], None),     # failed/incomplete opt-in
            ):
                with self.subTest(workflow=workflow, event=event, expected=expected):
                    earlier = [run(9, now.isoformat(), event=event)]
                    _, seen = self.decide(now.isoformat(), earlier, {"actions/runs/9/attempts/1/jobs": evidence},
                                          workflow=workflow, clock=clock, publication=policy)
                    self.assertEqual(seen, expected)

    def test_opt_in_and_receipt_must_be_in_the_same_attempt(self):
        earlier = [run(9, "2026-12-04T09:00:00Z", event="workflow_dispatch", attempt=2)]
        proof = receipt("2026-12-04T08:47:00+00:00")
        for first, second in (([external_marker()], [proof]),
                              ([], [external_marker(), receipt("2026-12-04T08:47:00+00:00", conclusion="failure")]),
                              ([], [external_marker(), receipt("2026-12-04T08:47:00+00:00", "unrelated")])):
            _, seen = self.decide("2026-12-04T10:00:00Z", earlier, {
                "actions/runs/9/attempts/1/jobs": first, "actions/runs/9/attempts/2/jobs": second,
            })
            self.assertIsNone(seen)

    def test_all_configured_windows_accept_external_delay_up_to_45_minutes(self):
        start = stamp("2026-01-01T00:00:00Z").date()
        for workflow in guard.POLICIES:
            clock = guard.clock_for(workflow)
            crons = guard.delivery_crons(workflow)
            ticks = {tick for cron in crons for offset in range(365)
                     for tick in guard.parse_cron(cron).times_for(start + timedelta(days=offset))}
            self.assertTrue(ticks, workflow)
            for tick in ticks:
                self.assertEqual(clock.containing_slot(tick + timedelta(minutes=45)),
                                 clock.containing_slot(tick), (workflow, tick))

    def test_opted_in_dispatch_rounds_into_next_slot_only_in_its_three_minute_window(self):
        cases = (
            ("schedule.yml", "2026-12-04T08:47:00Z"),
            ("research-data.yml", "2026-12-04T05:23:00Z"),
            ("research-data.yml", "2026-12-04T11:23:00Z"),
            ("fundamentals.yml", "2026-12-04T17:23:00Z"),
            ("fundamentals.yml", "2026-12-04T20:23:00Z"),
        )
        for workflow, value in cases:
            clock, policy = guard.clock_for(workflow), guard.POLICIES[workflow]
            slot = stamp(value)
            prior = clock.containing_slot(slot - timedelta(seconds=1))
            self.assertLess(prior, slot)
            for lead in (timedelta(seconds=1), timedelta(minutes=3), timedelta(minutes=3, seconds=1),
                         timedelta(minutes=10)):
                when = (slot - lead).isoformat()
                for opted_in in (False, True):
                    with self.subTest(workflow=workflow, slot=slot, lead=lead, opted_in=opted_in):
                        chosen, seen = self.decide(when, [], {}, workflow=workflow, clock=clock, publication=policy,
                                                   opted_in_dispatch=opted_in)
                        self.assertEqual(chosen, slot if opted_in and lead <= guard.EARLY_DISPATCH else prior)
                        self.assertIsNone(seen)
            cron = guard.cron_for_slot(workflow, slot)
            if cron:
                event_time = (slot - timedelta(seconds=1)).isoformat()
                prior_same_cron = guard.CronClock((cron,)).containing_slot(stamp(event_time))
                chosen, _ = self.decide(event_time, [], {}, workflow=workflow, clock=clock, publication=policy,
                                        event_schedule=cron)
                self.assertEqual(chosen, prior_same_cron)

    def test_preslot_receipt_is_credited_for_opted_in_dispatch_only(self):
        expected = stamp("2026-12-04T08:47:00Z")
        search_start = "2026-12-04T08:44:00Z"
        complete = "2026-12-04T08:46:59Z"
        for created in (search_start, complete):
            evidence = [external_marker(completed_at=created), receipt(expected.isoformat(), completed_at=complete)]
            for event, opted_in, tested_evidence, result in (
                ("workflow_dispatch", True, evidence, 9),
                # A later native cron must see a valid early dispatch receipt.
                ("workflow_dispatch", False, evidence, 9),
                ("workflow_dispatch", False, evidence[1:], None),
                ("schedule", False, evidence, None),
            ):
                with self.subTest(created=created, event=event, opted_in=opted_in, result=result):
                    _, seen = self.decide("2026-12-04T08:49:00Z", [run(9, created, event=event)],
                                          {"actions/runs/9/attempts/1/jobs": tested_evidence},
                                          event_schedule=None if opted_in else guard.cron_for_slot("schedule.yml", expected),
                                          opted_in_dispatch=opted_in, created_since=search_start)
                    self.assertEqual(seen, result)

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

    def test_all_delivery_workflows_have_a_serial_publication_guard_and_proof_policy(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        scheduled, manual_only = {}, set()
        for filename in workflows.glob("*.yml"):
            workflow = yaml.safe_load(filename.read_text())
            on = workflow[True]
            native = on.get("schedule") if isinstance(on, dict) else None
            if filename.name == "taifex-retail-positioning.yml":
                # Native retries are intentionally not gated by external dispatch
                # receipts. The validated as-of date is the deduplication key.
                self.assertEqual(set(on), {"schedule"})
                self.assertGreater(len(native), 1)
                self.assertTrue(workflow["concurrency"]["group"])
                self.assertIs(workflow["concurrency"]["cancel-in-progress"], False)
                self.assertNotIn(filename.name, guard.POLICIES)
                continue
            if filename.name in guard.DISPATCH_ONLY_SLOTS:
                self.assertIsNone(native, filename.name)
                manual_only.add(filename.name)
            elif native:
                scheduled[filename.name] = tuple(row["cron"] for row in native)
            else:
                continue
            self.assertTrue(workflow["concurrency"]["group"])
            self.assertIs(workflow["concurrency"]["cancel-in-progress"], False)
            jobs = workflow["jobs"]
            delivery = on["workflow_dispatch"]["inputs"]["delivery"]
            self.assertEqual(delivery["type"], "boolean", filename.name)
            self.assertIs(delivery["default"], False, filename.name)
            if filename.name == "schedule.yml":
                check = next(step for step in jobs["build"]["steps"] if step.get("id") == "guard")
                self.assertIn("scripts/scheduled_workflow_guard.py", check["run"])
                marker = next(step for step in jobs["build"]["steps"] if step.get("name") == guard.EXTERNAL_OPT_IN)
                self.assertIn("&& inputs.delivery", marker["if"])
            else:
                check = jobs["delivery-slot"]
                self.assertEqual(check["uses"], "./.github/workflows/scheduled-slot-guard.yml")
                self.assertEqual(check["permissions"], {"contents": "read", "actions": "read"})
                self.assertIn("delivery-slot", jobs["notify-system-failure"]["needs"])
            self.assertIn("github.event_name == 'workflow_dispatch' && inputs.delivery", check["if"])
            self.assertNotIn("record-only", str(check))
            for alternative in guard.POLICIES[filename.name].alternatives:
                steps = jobs[alternative[-1][0]]["steps"]
                marker = next(entry for entry in steps if entry.get("name", "").startswith(guard.RECEIPT + " "))
                self.assertIn("slot", marker["if"])
                self.assertIn("outcome == 'success'", marker["if"])
                for job_id, step in alternative:
                    names = [entry.get("name", "").split(" ${{")[0] for entry in jobs[job_id].get("steps", ())]
                    self.assertIn(step, names, (filename.name, job_id))
        self.assertEqual(manual_only, set(guard.DISPATCH_ONLY_SLOTS))
        self.assertEqual(set(scheduled) | manual_only, set(guard.POLICIES))
        self.assertEqual(scheduled, {name: crons for name, (_, crons) in guard.SCHEDULES.items()})

    def test_expired_free_fill_native_cadence_does_not_remove_manual_delivery_dedup(self):
        file = "conservative-pe-free-fill.yml"
        slot = stamp("2026-12-18T09:37:00Z")
        self.assertNotIn(file, guard.SCHEDULES)
        self.assertEqual(guard.cron_for_slot(file, slot), "")
        early = "2026-12-18T09:35:00Z"
        self.assertEqual(guard.dispatch_slot(guard.clock_for(file, external=True), stamp(early)), slot)
        prior = run(9, early, event="workflow_dispatch")
        final = receipt(slot.isoformat(), "fill", completed_at="2026-12-18T09:38:00Z")
        marker = external_marker(completed_at="2026-12-18T09:36:00Z")
        for proof, expected in (([marker, final], 9), ([final], None), ([marker], None)):
            with self.subTest(proof=proof):
                chosen, seen = self.decide("2026-12-18T09:42:00Z", [prior],
                                           {"actions/runs/9/attempts/1/jobs": proof}, workflow=file,
                                           clock=guard.clock_for(file, external=True),
                                           publication=guard.POLICIES[file], opted_in_dispatch=True)
                self.assertEqual((chosen, seen), (slot, expected))

    def test_free_fill_retired_cron_is_safe_for_queued_old_events_only(self):
        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/conservative-pe-free-fill.yml"
        spec = yaml.safe_load(workflow.read_text())
        steps = spec["jobs"]["fill"]["steps"]
        commands = next(step["run"] for step in steps if step.get("id") == "fill")
        guard_only = commands.split("flags=(", 1)[0]
        at_cutoff = int(stamp("2026-12-18T09:00:00Z").timestamp())
        for event, now, should_continue in (("schedule", at_cutoff - 1, True),
                                            ("schedule", at_cutoff, False),
                                            ("schedule", at_cutoff + 60, False),
                                            ("workflow_dispatch", at_cutoff + 60, True)):
            with self.subTest(event=event, now=now):
                shell = 'date() { if [ "$*" = "-u +%s" ]; then echo ' + str(now) + '; else command date "$@"; fi; }\n'
                shell += f"export GITHUB_EVENT_NAME={event}\n"
                shell += guard_only + "echo would-continue-with-manual-policy\n"
                run = subprocess.run(["bash", "-e", "-c", shell], check=True, text=True, capture_output=True)
                self.assertEqual("would-continue-with-manual-policy" in run.stdout, should_continue)

    def test_ma_publisher_job_recognizes_real_current_and_historical_monthly_receipts(self):
        policy = guard.POLICIES["ma-recommendations.yml"]
        slot = stamp("2026-12-01T00:00:00Z")
        finished = "2026-12-02T08:22:00Z"
        self.assertEqual(policy.receipt_jobs, {"build", "publish"})
        for publisher in ("build", "publish"):
            with self.subTest(publisher=publisher):
                real = job(publication_step(name=guard.RECEIPT + " " + slot.isoformat(),
                                            completed_at=finished), name=publisher)
                self.assertTrue(policy.present([real], slot, receipt_slots={slot}))
                self.assertFalse(policy.present([real], slot, receipt_slots={slot}, external=True))
                self.assertTrue(policy.present([external_marker(), real], slot,
                                               receipt_slots={slot}, external=True))
                self.assertFalse(policy.present([real], slot, receipt_slots=set()))
        build_only = job(publication_step(name="Build recommendations", completed_at=finished), name="build")
        self.assertFalse(policy.present([build_only], slot, receipt_slots={slot}))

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

    def test_guard_rejects_opted_in_maintenance_before_network(self):
        import os
        directory = Path(__file__).resolve().parents[1] / ".github/workflows"
        helper = yaml.safe_load((directory / "scheduled-slot-guard.yml").read_text())
        steps = helper["jobs"]["lookup"]["steps"]
        check = next(step for step in steps if step.get("id") == "check")
        opt_in = next(step for step in steps if step.get("name") == guard.EXTERNAL_OPT_IN)
        self.assertIn("github.event.inputs.delivery == 'true'", opt_in["if"])
        self.assertIn("steps.check.outputs.skip == 'false'", opt_in["if"])
        for name in ("fundamentals", "conservative-pe-ai", "ma-recommendations", "margin-temperature",
                     "research-data", "tw-chips", "universe-full"):
            workflow = yaml.safe_load((directory / f"{name}.yml").read_text())
            self.assertIn("compatible-inputs", workflow["jobs"]["delivery-slot"]["with"], name)
        denied = subprocess.run(["/bin/bash", "-euo", "pipefail", "-c", check["run"]],
                                capture_output=True, text=True,
                                env=dict(os.environ, GITHUB_EVENT_NAME="workflow_dispatch",
                                         COMPATIBLE_INPUTS="false", WORKFLOW_FILE="dummy.yml", PATH="/nonexistent"))
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Use manual maintenance without delivery", denied.stdout)
        self.assertEqual(denied.stderr, "")

    def test_opt_in_on_non_main_does_not_access_github_or_publish(self):
        with patch("sys.argv", ["guard", "schedule.yml", "--delivery"]), patch.dict(
                "os.environ", {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/test"},
                clear=True), patch.object(guard, "github_request", side_effect=AssertionError("no network")):
            with self.assertRaisesRegex(SystemExit, r"requires main"):
                guard.main()

    def test_legacy_manual_command_alias_never_reads_github_or_emits_receipt(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            with patch("sys.argv", ["guard", "ma-recommendations.yml", "--record-only"]), patch.dict(
                    "os.environ", {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                                   "GITHUB_OUTPUT": str(output)}, clear=True), patch.object(
                    guard, "github_request", side_effect=AssertionError("no network")):
                guard.main()
            self.assertEqual(output.read_text(), "skip=false\n")

    def test_historical_dispatch_without_cli_opt_in_cannot_query_or_mint_evidence(self):
        from tempfile import TemporaryDirectory
        for workflow in ("schedule.yml", "fundamentals.yml"):
            with self.subTest(workflow=workflow), TemporaryDirectory() as directory:
                output = Path(directory) / "out"
                with patch("sys.argv", ["guard", workflow]), patch.dict(
                        "os.environ", {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                                       "GITHUB_OUTPUT": str(output)}, clear=True), patch.object(
                        guard, "github_request", side_effect=AssertionError("no network")):
                    guard.main()
                self.assertEqual(output.read_text(), "skip=false\n")

    def test_chips_requires_built_output_and_final_receipt_even_from_github_cron(self):
        file = "tw-chips.yml"
        clock, policy = guard.clock_for(file), guard.POLICIES[file]
        earlier = [run(9, "2026-12-04T11:42:00Z")]
        at = "2026-12-04T11:51:00Z"
        for step in (guard.PUBLISH, guard.LEGACY):
            _, seen = self.decide(at, earlier, {"actions/runs/9/attempts/1/jobs": [
                job(publication_step(name=step, completed_at=at)),
            ]}, workflow=file, clock=clock, publication=policy)
            self.assertIsNone(seen)
        _, seen = self.decide(at, earlier, {"actions/runs/9/attempts/1/jobs": [
            receipt("2026-12-04T11:41:00+00:00", completed_at=at),
        ]}, workflow=file, clock=clock, publication=policy)
        self.assertEqual(seen, 9)
        directory = Path(__file__).resolve().parents[1] / ".github/workflows"
        workflow = yaml.safe_load((directory / file).read_text())
        self.assertIn("steps.build_chips.outputs.delivery_ready == 'true'", workflow["jobs"]["build"]["steps"][-1]["if"])

    def test_late_chips_cron_does_not_skip_partial_external_publication(self):
        workflow = "tw-chips.yml"
        scheduled = "2026-12-08T11:41:00+00:00"
        original = "2026-12-08T11:46:10Z"
        completed = "2026-12-08T11:48:00Z"
        for result, expected in (("skipped", None), ("success", 9)):
            with self.subTest(result=result):
                final = receipt(scheduled, completed_at=completed, conclusion=result)
                final["steps"].append(publication_step(name=guard.PUBLISH, completed_at=completed))
                slot, seen = self.decide(
                    "2026-12-08T22:36:40Z", [run(9, original, event="workflow_dispatch")],
                    {"actions/runs/9/attempts/1/jobs": [external_marker(completed_at=completed), final]},
                    workflow=workflow, clock=guard.clock_for(workflow), publication=guard.POLICIES[workflow],
                )
                self.assertEqual((slot, seen), (stamp(scheduled), expected))

    def test_opted_in_recipe_outputs_follow_resolved_cron_window(self):
        from tempfile import TemporaryDirectory
        cases = (
            ("research-data.yml", "2026-12-04T05:43:00Z", "23 5 * * 2-6"),
            ("research-data.yml", "2026-12-04T11:48:00Z", "23 11 * * 1-5"),
            ("conservative-pe-ai.yml", "2026-12-04T16:22:00Z", "43 15 * * *"),
        )
        for workflow, when, cron in cases:
            with self.subTest(workflow=workflow, cron=cron), TemporaryDirectory() as directory:
                output = Path(directory) / "out"
                def api(path, *, when=when):
                    return {"created_at": when} if path == "actions/runs/10" else {"workflow_runs": []}
                environment = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                               "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "example/repo",
                               "GITHUB_RUN_ID": "10", "GITHUB_RUN_ATTEMPT": "1"}
                with patch("sys.argv", ["guard", workflow, "--delivery"]), patch.dict("os.environ", environment, clear=True), \
                        patch.object(guard, "github_request", return_value=api):
                    guard.main()
                fields = dict(line.split("=", 1) for line in output.read_text().splitlines())
                self.assertEqual(fields["skip"], "false")
                self.assertEqual(fields["cron"], cron)

    def test_research_weekend_slot_is_native_only_and_does_not_claim_weekday_receipts(self):
        workflow = "research-data.yml"
        now = stamp("2026-12-06T05:43:00Z")
        native = guard.clock_for(workflow)
        external = guard.clock_for(workflow, external=True)
        self.assertEqual(native.containing_slot(now), stamp("2026-12-06T05:23:00Z"))
        self.assertEqual(external.containing_slot(now), stamp("2026-12-05T05:23:00Z"))
        self.assertEqual(guard.cron_for_slot(workflow, stamp("2026-12-07T05:23:00Z")), "23 5 * * 0,1")

    def test_native_sec_research_slot_requires_its_own_receipt(self):
        workflow = "research-data.yml"
        slot = "2026-12-04T09:23:00Z"
        when = "2026-12-04T09:51:00Z"
        clock = guard.clock_for(workflow)
        self.assertEqual(clock.containing_slot(stamp(when)), stamp(slot))
        self.assertEqual(guard.cron_for_slot(workflow, stamp(slot)), guard.RESEARCH_SEC_ONLY_CRON)
        self.assertEqual(
            guard.clock_for(workflow, external=True).containing_slot(stamp(when)),
            stamp("2026-12-04T05:23:00Z"),
        )
        previous = run(9, slot)
        for receipt_slot, outcome in (("2026-12-04T05:23:00Z", None), (slot, 9)):
            with self.subTest(receipt_slot=receipt_slot):
                proof = receipt(receipt_slot, name="publish", completed_at=when)
                resolved = self.decide(
                    when, [previous], {"actions/runs/9/attempts/1/jobs": [proof]},
                    workflow=workflow, clock=clock, publication=guard.POLICIES[workflow],
                    event_schedule=guard.RESEARCH_SEC_ONLY_CRON,
                )
                self.assertEqual(resolved, (stamp(slot), outcome))

    def test_later_intra_day_slots_do_not_suppress_a_delayed_earlier_slot(self):
        cases = {
            "conservative-pe-ai.yml": ("2026-12-04T03:17:00Z", "2026-12-04T15:43:00Z"),
            "data-status.yml": ("2026-12-04T00:35:00Z", "2026-12-04T10:35:00Z"),
            "market-extras.yml": ("2026-12-04T12:41:00Z", "2026-12-04T13:41:00Z"),
            "research-data.yml": ("2026-12-04T05:23:00Z", "2026-12-04T11:23:00Z"),
        }
        for workflow, (first, second) in cases.items():
            with self.subTest(workflow=workflow):
                policy, clock = guard.POLICIES[workflow], guard.clock_for(workflow)
                completion = (stamp(second) + timedelta(minutes=10)).isoformat()
                prior = [run(9, second, event="workflow_dispatch")]
                job_name = policy.alternatives[0][-1][0]
                evidence = [external_marker(completed_at=completion),
                            receipt(stamp(second).isoformat(), job_name, completed_at=completion)]
                slot, seen = self.decide(first, prior, {"actions/runs/9/attempts/1/jobs": evidence},
                                         workflow=workflow, clock=clock, publication=policy)
                self.assertEqual((slot, seen), (stamp(first), None))
                cron = guard.cron_for_slot(workflow, stamp(first))
                slot, seen = self.decide(completion, prior, {"actions/runs/9/attempts/1/jobs": evidence},
                                         workflow=workflow, clock=clock, publication=policy, event_schedule=cron)
                self.assertEqual((slot, seen), (stamp(first), None))

    def test_receipts_are_exact_across_days_even_after_a_generic_publish(self):
        current = "2026-12-04T21:00:00Z"
        # Advance more than one month so the monthly MA delivery also changes.
        later = "2027-01-06T21:00:00Z"
        for workflow, policy in guard.POLICIES.items():
            clock = guard.clock_for(workflow)
            slot, future = map(lambda when: clock.containing_slot(stamp(when)), (current, later))
            self.assertLess(slot.date(), future.date())
            generic = {}
            for name, step in policy.alternatives[0]:
                if step != guard.RECEIPT:
                    generic.setdefault(name, []).append(publication_step(name=step, completed_at=later))
            final_name = policy.alternatives[0][-1][0]
            generic.setdefault(final_name, []).extend(receipt(future.isoformat(), completed_at=later)["steps"])
            jobs = [dict(job(steps[0], name=name), steps=steps) for name, steps in generic.items()]
            for event in ("schedule", "workflow_dispatch"):
                with self.subTest(workflow=workflow, event=event):
                    candidate = jobs + ([external_marker(completed_at=later)] if event == "workflow_dispatch" else [])
                    self.assertEqual(self.decide(current, [run(9, later, event=event)],
                        {"actions/runs/9/attempts/1/jobs": candidate},
                        workflow=workflow, clock=clock, publication=policy), (slot, None))

    def test_daily_legacy_publish_cannot_override_an_uncompleted_or_slotless_receipt(self):
        now = "2026-12-04T10:00:00Z"
        prior = [run(9, "2026-12-04T09:00:00Z")]
        generic = publication_step()
        final_receipts = (
            (None, 9),  # Historical job without a receipt step.
            (publication_step(guard.RECEIPT, completed_at=now), None),
            (publication_step(f"{guard.RECEIPT} 2026-12-04T08:47:00+00:00", conclusion="skipped"), None),
            (publication_step(f"{guard.RECEIPT} 2026-12-04T08:47:00+00:00", completed_at=now), 9),
        )
        for final, expected in final_receipts:
            with self.subTest(final=final):
                candidate = job(generic)
                if final is not None:
                    candidate["steps"].append(final)
                _, seen = self.decide(now, prior, {"actions/runs/9/attempts/1/jobs": [candidate]})
                self.assertEqual(seen, expected)

    def test_late_fundamentals_backup_yields_only_to_same_night_opted_in_dispatch(self):
        workflow = "fundamentals.yml"
        clock, policy = guard.clock_for(workflow), guard.POLICIES[workflow]
        early = "2026-12-04T17:23:00Z"
        backup = "2026-12-04T19:37:00Z"
        late = "2026-12-04T20:23:00Z"
        next_late = "2026-12-05T20:23:00Z"
        backup_cron = guard.cron_for_slot(workflow, stamp(backup))
        self.assertEqual(backup_cron, "37 19 * * *")
        self.assertEqual(guard.allowed_receipt_slots(workflow, stamp(backup), backup_cron, "workflow_dispatch"),
                         {stamp(backup), stamp(late)})
        self.assertEqual(guard.allowed_receipt_slots(workflow, stamp(early), backup_cron, "workflow_dispatch"),
                         {stamp(early)})
        now_after_late = "2026-12-04T21:10:00Z"
        cases = (
            # Current even though both contenders queued after 04:23 Taipei.
            (now_after_late, backup, backup_cron, late, "workflow_dispatch", True, late, 9),
            (now_after_late, backup, backup_cron, late, "workflow_dispatch", False, late, None),
            (now_after_late, backup, backup_cron, late, "schedule", False, late, None),
            (now_after_late, backup, backup_cron, early, "workflow_dispatch", True, early, None),
            (now_after_late, backup, backup_cron, late, "workflow_dispatch", True, early, None),
            (now_after_late, backup, backup_cron, next_late, "workflow_dispatch", True, next_late, None),
            # Date-based association survives a delayed cron crossing midnight UTC.
            ("2026-12-05T00:45:00Z", backup, backup_cron, late, "workflow_dispatch", True, late, 9),
            # External slots do not inherit the alias, even in the 03:37 window.
            (backup, backup, None, late, "workflow_dispatch", True, late, None),
            (early, early, None, late, "workflow_dispatch", True, late, None),
            (early, early, None, backup, "schedule", False, backup, None),
            (late, late, None, late, "schedule", False, backup, None),
            (late, late, None, early, "workflow_dispatch", True, early, None),
            (early, early, None, early, "workflow_dispatch", True, early, 9),
            (late, late, None, late, "workflow_dispatch", True, late, 9),
        )
        for now, current_slot, cron, created, event, opted_in, claimed, expected in cases:
            with self.subTest(now=now, cron=cron, created=created, event=event, claimed=claimed, opted_in=opted_in):
                completed = (stamp(created) + timedelta(minutes=5)).isoformat()
                evidence = [receipt(stamp(claimed).isoformat(), completed_at=completed)]
                if opted_in:
                    evidence.append(external_marker(completed_at=completed))
                self.assertEqual(self.decide(now, [run(9, created, event=event)],
                    {"actions/runs/9/attempts/1/jobs": evidence}, workflow=workflow, clock=clock,
                    publication=policy, event_schedule=cron), (stamp(current_slot), expected))
        # Generic publish, even on an earlier explicitly opted-in run, is not a final receipt.
        _, seen = self.decide(now_after_late, [run(9, late, event="workflow_dispatch")], {
            "actions/runs/9/attempts/1/jobs": [
                external_marker(completed_at=now_after_late),
                job(publication_step(guard.PUBLISH, completed_at=now_after_late)),
            ],
        }, workflow=workflow, clock=clock, publication=policy, event_schedule=backup_cron)
        self.assertIsNone(seen)

    def test_rest_failure_is_not_a_successful_skip(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            output = Path(directory) / "out"
            with patch("sys.argv", ["guard", "schedule.yml", "--delivery"]), \
                    patch.dict("os.environ", {"GITHUB_OUTPUT": str(output), "GITHUB_REF": "refs/heads/main",
                                              "GITHUB_REPOSITORY": "example/repo", "GITHUB_RUN_ID": "10",
                                              "GITHUB_EVENT_NAME": "workflow_dispatch",
                                              "GITHUB_RUN_ATTEMPT": "1", "GH_TOKEN": "fixture-value"}, clear=True), \
                    patch.object(guard, "github_request", side_effect=OSError("fixture-value")):
                with self.assertRaisesRegex(SystemExit, r"\(OSError\)") as failure:
                    guard.main()
                self.assertNotIn("fixture-value", str(failure.exception))
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
