"""Synthetic run/attempt metadata only. No GitHub, Discord, LINE, or external schedule."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yaml
from unittest import TestCase

from scripts import scheduled_workflow_guard as guard, workflow_delivery_status as monitor


def stamp(value):
    return guard.parse_timestamp(value)


def run(number, created, event="workflow_dispatch", status="completed", attempt=1, branch="main"):
    return {"id": number, "created_at": created, "event": event, "status": status,
            "run_attempt": attempt, "head_branch": branch, "actor": {"login": "never-serialize"}}


def step(name, completed, conclusion="success"):
    return {"name": name, "completed_at": completed, "status": "completed", "conclusion": conclusion}


def job(name, *pieces, conclusion="success"):
    return {"name": name, "steps": list(pieces), "status": "completed", "conclusion": conclusion}


def api_for(runs=(), jobs=None):
    def fetch(path):
        endpoint = urlsplit(path)
        query = parse_qs(endpoint.query)
        if endpoint.path.startswith("actions/workflows/"):
            if "event" in query:
                return {"workflow_runs": [item for item in runs if item["event"] == query["event"][0]]}
            return {"workflow_runs": list(runs)}
        _, _, number, _, attempt, _ = endpoint.path.split("/")
        return {"jobs": (jobs or {}).get((int(number), int(attempt)), [])}
    return fetch


class DeliveryStatus(TestCase):
    def test_arrival_is_proven_even_when_the_preslot_guard_failed_and_never_published(self):
        at = "2026-12-04T08:46:59Z"
        received = job("build", step(monitor.ARRIVAL, at), conclusion="failure")
        fetched = api_for([run(9, at)], {(9, 1): [received]})
        value = monitor.observe(fetched, "schedule.yml", stamp("2026-12-04T12:00:00Z"))
        self.assertEqual(value, {"status": "ok", "lastDispatchAt": stamp(at).isoformat(),
                                 "missingSlots": [], "lastReceiptSlot": None})

    def test_manual_generic_publish_and_unverified_receipt_do_not_count(self):
        at = "2026-12-04T09:00:00Z"
        slot = "2026-12-04T08:47:00+00:00"
        for event, evidence in (
            ("schedule", [job("build", step(guard.PUBLISH, at))]),
            ("workflow_dispatch", [job("build", step(guard.PUBLISH, at), step(f"{guard.RECEIPT} {slot}", at))]),
            ("workflow_dispatch", [job("unrelated", step(monitor.ARRIVAL, at))]),
        ):
            with self.subTest(event=event, evidence=evidence):
                observed = monitor.observe(api_for([run(9, at, event)], {(9, 1): evidence}),
                                           "schedule.yml", stamp("2026-12-04T12:00:00Z"))
                self.assertEqual(observed, {"status": "missing", "lastDispatchAt": None,
                                            "missingSlots": [slot], "lastReceiptSlot": None})

    def test_independent_github_slots_and_delayed_schedule_receipt(self):
        early, late = "2026-12-04T05:23:00+00:00", "2026-12-04T11:23:00+00:00"
        arrived = "2026-12-04T15:00:00Z"
        later_receipt = job("publish", step(f"{guard.RECEIPT} {late}", arrived))
        earlier_receipt = job("publish", step(f"{guard.RECEIPT} {early}", arrived))
        runs = [run(1, arrived, "schedule"), run(2, arrived, "schedule")]
        before = monitor.observe(api_for(runs, {(2, 1): [later_receipt]}),
                                 "research-data.yml", stamp("2026-12-04T16:00:00Z"))
        self.assertEqual((before["status"], before["missingSlots"], before["lastReceiptSlot"]),
                         ("missing", [early], late))
        after = monitor.observe(api_for(runs, {(1, 1): [earlier_receipt], (2, 1): [later_receipt]}),
                                "research-data.yml", stamp("2026-12-04T16:00:00Z"))
        self.assertEqual((after["status"], after["missingSlots"], after["lastReceiptSlot"]), ("ok", [], late))

    def test_ninety_minute_boundary_and_same_night_fundamentals_backup(self):
        backup = "2026-12-04T19:37:00+00:00"
        for checked_at, expected in (("2026-12-04T21:07:00Z", False),
                                     ("2026-12-04T21:07:01Z", True)):
            status = monitor.observe(api_for(), "fundamentals.yml", stamp(checked_at))
            self.assertEqual(backup in status["missingSlots"], expected)
        late, early = "2026-12-04T20:23:00Z", "2026-12-04T17:23:00Z"
        for at, expected in ((late, "ok"), (early, "missing")):
            evidence = [job("delivery-slot / lookup", step(monitor.ARRIVAL, at))]
            observed = monitor.observe(api_for([run(1, at)], {(1, 1): evidence}),
                                       "fundamentals.yml", stamp("2026-12-04T21:08:00Z"))
            self.assertEqual(observed["status"], expected)

    def test_legacy_opt_in_keeps_attribution_but_receipt_is_same_attempt_and_publisher(self):
        at = "2026-12-04T09:00:00Z"
        slot = "2026-12-04T08:47:00+00:00"
        optin = step(guard.EXTERNAL_OPT_IN, at)
        receipt = step(f"{guard.RECEIPT} {slot}", at)
        for second, first, expected in (
            ([job("build", optin, receipt)], [], slot),
            ([job("build", optin)], [job("build", receipt)], None),
            ([job("build", optin), job("other", receipt)], [], None),
        ):
            observed = monitor.observe(api_for([run(9, at, attempt=2)], {(9, 1): first, (9, 2): second}),
                                       "schedule.yml", stamp("2026-12-04T12:00:00Z"))
            self.assertEqual(observed["lastDispatchAt"], stamp(at).isoformat())
            self.assertEqual(observed["lastReceiptSlot"], expected)

    def test_scheduled_and_external_preslot_receipts_are_distinct(self):
        receipt_at = "2026-12-04T08:46:59Z"
        slot = "2026-12-04T08:47:00+00:00"
        evidence = [job("build", step(guard.PUBLISH, receipt_at), step(guard.EXTERNAL_OPT_IN, receipt_at),
                        step(f"{guard.RECEIPT} {slot}", receipt_at))]
        for event, expected in (("schedule", None), ("workflow_dispatch", slot)):
            observed = monitor.observe(api_for([run(9, receipt_at, event)], {(9, 1): evidence}),
                                       "schedule.yml", stamp("2026-12-04T12:00:00Z"))
            self.assertEqual(observed["lastReceiptSlot"], expected)

    def test_outage_inadequate_history_and_queued_ambiguity_never_claim_missing(self):
        previous = {"lastDispatchAt": "2026-12-03T09:00:00Z", "lastReceiptSlot": "2026-12-03T08:47:00Z"}
        def unavailable(_):
            raise OSError("token-fixture-not-in-status")
        at = "2026-12-04T09:00:00Z"
        for fetch in (
            unavailable, api_for([run(9, at, status="queued")]),
            api_for([run(index, at) for index in range(100, 100 + monitor.RUN_LIMIT)]),
        ):
            observed = monitor.observe(fetch, "schedule.yml", stamp("2026-12-04T12:00:00Z"), previous)
            self.assertEqual(observed, {"status": "unknown", "missingSlots": [],
                                        **{k: stamp(v).isoformat() for k, v in previous.items()}})

    def test_arrival_marks_only_opt_in_before_checkout_or_guard_api(self):
        workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
        for filename, job_name in (("schedule.yml", "build"), ("scheduled-slot-guard.yml", "lookup")):
            document = yaml.safe_load((workflows / filename).read_text())
            first = document["jobs"][job_name]["steps"][0]
            self.assertEqual(first["name"], monitor.ARRIVAL)
            self.assertIn("github.event_name == 'workflow_dispatch'", first["if"])
            self.assertIn("inputs.delivery", first["if"])
            self.assertIn("refs/heads/main", first["if"])
        workflow = yaml.safe_load((workflows / "daily-watchdog.yml").read_text())
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])
        steps = workflow["jobs"]["check"]["steps"]
        acknowledgement = next(item for item in steps if item.get("name", "").startswith(monitor.NOTICE))
        self.assertIn("health_notice.outputs.delivered == 'true'", acknowledgement["if"])
        self.assertIn("delivery_notice_day", acknowledgement["if"])

    def test_daily_notice_same_date_suppresses_after_cache_loss(self):
        at = "2026-12-04T17:30:00Z"
        current = run(20, at, "schedule", "in_progress", attempt=2)
        prior = run(9, at, "schedule")
        receipt = job("check", step(f"{monitor.NOTICE} 2026-12-05", at))
        rest = api_for([current, prior], {(9, 1): [receipt]})
        self.assertTrue(monitor.notice_already_accepted(rest, "2026-12-05", run_id=20, run_attempt=2))
        self.assertFalse(monitor.notice_already_accepted(rest, "2026-12-06", run_id=20, run_attempt=2))
        self.assertTrue(monitor.notice_already_accepted(rest, "2026-12-05", run_id=9, run_attempt=2))
        self.assertFalse(monitor.notice_already_accepted(rest, "2026-12-05", run_id=9, run_attempt=1))
