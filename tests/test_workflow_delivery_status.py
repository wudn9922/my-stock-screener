"""Synthetic run/attempt metadata only. No GitHub, Discord, LINE, or external schedule."""
from http.client import IncompleteRead
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import yaml

from scripts import scheduled_workflow_guard as guard
from scripts import workflow_delivery_status as monitor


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

    def test_optional_insider_status_needs_an_opted_in_external_dispatch_and_true_receipt(self):
        filename = "insider-buys-us.yml"
        at, slot = "2026-12-15T08:13:00Z", "2026-12-15T08:13:00+00:00"
        later = stamp("2026-12-15T10:00:00Z")
        dispatch = run(2, at)
        receipt = step(f"{guard.RECEIPT} {slot}", at)
        publish = step("Publish only the US insider report", at)
        opt_in = job("delivery-slot / lookup", step(guard.EXTERNAL_OPT_IN, at))
        native = run(1, at, event="schedule")
        evidence = [job("collect", publish, receipt)]
        result = monitor.observe(api_for([native, dispatch], {(1, 1): evidence, (2, 1): evidence}),
                                 filename, later)
        self.assertEqual(result, {"status": "not_configured", "missingSlots": [],
                                  "lastReceiptSlot": None, "lastDispatchAt": None})
        running = monitor.observe(api_for([dispatch], {(2, 1): [opt_in]}), filename, later)
        self.assertEqual(running["lastDispatchAt"], slot)
        self.assertIsNone(running["lastReceiptSlot"])
        complete = monitor.observe(api_for([dispatch], {(2, 1): [opt_in, *evidence]}), filename, later)
        self.assertEqual(complete, {"status": "ok", "missingSlots": [],
                                    "lastDispatchAt": slot, "lastReceiptSlot": slot})
        self.assertNotIn(filename, monitor.EXTERNALLY_EXPECTED)  # no new notification subscription


    def test_external_rates_and_calendar_share_native_slot_without_making_a_subscription(self):
        for name, minute, builder, publisher in (
            ("market-calendar.yml", "00:20", "calendar", "Publish only the calendar owner"),
            ("refresh-us-rates.yml", "01:13", "refresh", guard.PUBLISH),
        ):
            with self.subTest(workflow=name):
                slot = f"2026-12-16T{minute}:00+00:00"
                at = (stamp(slot) + guard.timedelta(minutes=5)).isoformat()
                later = stamp("2026-12-16T03:30:00Z")
                self.assertEqual(guard.dispatch_slot(guard.clock_for(name), stamp(at)).isoformat(), slot)
                evidence = [job(builder, step(publisher, at), step(f"{guard.RECEIPT} {slot}", at))]
                opt_in = job("delivery-slot / lookup", step(guard.EXTERNAL_OPT_IN, at))
                native = run(1, at, event="schedule")
                manual = run(2, at)
                self.assertEqual(monitor.observe(api_for([native, manual], {(1, 1): evidence, (2, 1): evidence}),
                                                 name, later)["status"], "not_configured")
                tracked = monitor.observe(api_for([manual], {(2, 1): [opt_in, *evidence]}), name, later)
                self.assertEqual((tracked["status"], tracked["lastReceiptSlot"]), ("ok", slot))
                self.assertNotIn(name, monitor.EXTERNALLY_EXPECTED)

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

    def test_research_btc_and_sec_native_slots_do_not_page_for_external_delivery(self):
        filename = "research-data.yml"
        checked = stamp("2026-11-30T14:00:00Z")  # Monday after both market slots' deadlines.
        native_btc = stamp("2026-11-30T05:23:00Z")
        native_sec = stamp("2026-11-28T09:23:00Z")
        taiwan = stamp("2026-11-30T11:23:00Z")
        us = stamp("2026-11-28T05:23:00Z")  # Saturday, the latest ordinary US delivery.
        self.assertEqual(guard.clock_for(filename).containing_slot(native_btc), native_btc)
        self.assertEqual(set(monitor.matured_slots(filename, checked)), {taiwan, us})
        self.assertEqual(guard.clock_for(filename).containing_slot(native_sec), native_sec)
        native_receipt = job("publish", step(f"{guard.RECEIPT} {native_sec.isoformat()}", native_sec.isoformat()))
        with_native_only = api_for([run(3, native_sec.isoformat(), "schedule")], {(3, 1): [native_receipt]})
        for lookup, last_receipt in ((api_for(), None), (with_native_only, native_sec.isoformat())):
            observed = monitor.observe(lookup, filename, checked)
            self.assertEqual(observed["missingSlots"], [us.isoformat(), taiwan.isoformat()])
            self.assertEqual(observed["lastReceiptSlot"], last_receipt)

    def test_late_external_research_arrival_still_matches_the_regular_us_slot(self):
        at = "2026-12-04T09:35:00Z"
        native_sec = "2026-12-04T09:23:00+00:00"
        receipt = job("publish", step(f"{guard.RECEIPT} {native_sec}", at))
        arrival = job("delivery-slot / lookup", step(monitor.ARRIVAL, at), step(guard.EXTERNAL_OPT_IN, at))
        observed = monitor.observe(api_for([run(4, at)], {(4, 1): [arrival, receipt]}),
                                   "research-data.yml", stamp("2026-12-04T16:00:00Z"))
        self.assertEqual(observed["missingSlots"], ["2026-12-04T11:23:00+00:00"])
        self.assertIsNone(observed["lastReceiptSlot"])  # External cannot claim the SEC-only receipt.

    def test_invalid_slot_or_interrupted_http_is_unknown_without_losing_last_receipt(self):
        now = stamp("2026-12-04T16:00:00Z")
        previous = {"lastReceiptSlot": "2026-12-04T11:23:00+00:00"}
        def truncated(_):
            raise IncompleteRead(b"fixture content must not appear")
        with patch.dict(guard.SCHEDULES, {"research-data.yml": ("Research", ("0 11 * * MON",))}):
            observed = monitor.observe(api_for(), "research-data.yml", now, previous)
            self.assertEqual(observed, {"status": "unknown", "missingSlots": [],
                                        "lastDispatchAt": None, **previous})
        for name, expected in (("research-data.yml", "unknown"), ("dependency-audit.yml", "not_expected")):
            with self.subTest(name=name):
                observed = monitor.observe(truncated, name, now, previous)
                self.assertEqual(observed, {"status": expected, "missingSlots": [],
                                            "lastDispatchAt": None, **previous})

    def test_ninety_minute_boundary_and_same_night_fundamentals_backup(self):
        backup = "2026-12-04T19:37:00+00:00"
        for checked_at, expected in (("2026-12-04T21:07:00Z", False),
                                     ("2026-12-04T21:07:01Z", True)):
            status = monitor.observe(api_for(), "fundamentals.yml", stamp(checked_at))
            self.assertEqual(backup in status["missingSlots"], expected)
        # At 22:00 UTC the current day's native backup AND both external
        # times are mature. The later dispatch covers the native backup only.
        early, backup, late = ("2026-12-04T17:23:00Z", "2026-12-04T19:37:00Z", "2026-12-04T20:23:00Z")
        for arrivals, missing in (((late,), [early]), ((early,), [backup, late]), ((early, late), [])):
            with self.subTest(arrivals=arrivals):
                runs = [run(i, at) for i, at in enumerate(arrivals, 1)]
                jobs = {(i, 1): [job("delivery-slot / lookup", step(monitor.ARRIVAL, at))]
                        for i, at in enumerate(arrivals, 1)}
                observed = monitor.observe(api_for(runs, jobs), "fundamentals.yml", stamp("2026-12-04T22:00:00Z"))
                self.assertEqual(observed["missingSlots"], [stamp(at).isoformat() for at in missing])
                self.assertEqual(observed["status"], "missing" if missing else "ok")
                self.assertEqual(observed["lastDispatchAt"], stamp(arrivals[-1]).isoformat())

    def test_native_run_delayed_fifty_minutes_and_still_active_at_minute_92(self):
        slot = "2026-12-04T08:47:00+00:00"
        created, checked, finished = "2026-12-04T09:37:00Z", "2026-12-04T10:19:00Z", "2026-12-04T10:22:00Z"
        for status in ("queued", "in_progress"):
            observed = monitor.observe(api_for([run(1, created, "schedule", status)]), "schedule.yml", stamp(checked))
            self.assertEqual((observed["status"], observed["missingSlots"]), ("unknown", []))
        # Once the same run is terminal, its receipt, not a sticky hold,
        # decides whether this delivery can be accounted for.
        for proof, result in (([], "missing"), ([job("build", step(guard.PUBLISH, finished),
                                                    step(f"{guard.RECEIPT} {slot}", finished))], "ok")):
            observed = monitor.observe(api_for([run(1, created, "schedule")], {(1, 1): proof}),
                                       "schedule.yml", stamp(finished))
            self.assertEqual(observed["status"], result)

    def test_native_hold_is_not_an_external_fundamentals_arrival(self):
        early, late = "2026-12-04T17:23:00+00:00", "2026-12-04T20:23:00+00:00"
        # GitHub's 19:37 schedule got created after 20:23. It can account
        # for the native backup, NOT either of the external-only jobs.
        observed = monitor.observe(api_for([run(2, "2026-12-04T20:27:00Z", "schedule", "in_progress")]),
                                   "fundamentals.yml", stamp("2026-12-04T22:00:00Z"))
        self.assertEqual((observed["status"], observed["missingSlots"]), ("missing", [early, late]))

    def test_retained_market_extras_slot_is_native_only(self):
        workflow = "market-extras.yml"
        native = stamp("2026-12-04T03:17:00Z")
        earlier = stamp("2026-12-04T01:41:00Z")
        now = stamp("2026-12-04T04:55:00Z")
        self.assertEqual(guard.clock_for(workflow).containing_slot(now), native)
        self.assertEqual(guard.clock_for(workflow, external=True).containing_slot(now), earlier)
        self.assertEqual(guard.cron_for_slot(workflow, native), "17 3 * * 2-6")
        self.assertNotIn(native, monitor.matured_slots(workflow, now))

    def test_native_market_extras_run_holds_only_its_own_matured_slot(self):
        now = stamp("2026-12-04T14:15:00Z")
        early = "2026-12-04T01:41:00Z"
        held = "2026-12-04T12:41:00Z"
        other_slots = ("2026-12-03T21:41:00Z", "2026-12-03T22:41:00Z", "2026-12-03T13:41:00Z")
        runs = [run(number, at) for number, at in enumerate(other_slots, 1)]
        jobs = {(number, 1): [job("delivery-slot / lookup", step(monitor.ARRIVAL, at))]
                for number, at in enumerate(other_slots, 1)}
        for status in ("queued", "in_progress"):
            with self.subTest(status=status):
                active = run(9, "2026-12-04T12:43:00Z", "schedule", status)
                observed = monitor.observe(api_for([*runs, active], jobs), "market-extras.yml", now)
                self.assertEqual((observed["status"], observed["missingSlots"]),
                                 ("missing", [stamp(early).isoformat()]))

        # The most recent native slot at creation is today's 13:41, which
        # is not mature yet. It cannot mask today's independently missed 12:41.
        active = run(9, "2026-12-04T13:42:00Z", "schedule", "queued")
        observed = monitor.observe(api_for([*runs, active], jobs), "market-extras.yml", now)
        self.assertEqual((observed["status"], observed["missingSlots"]),
                         ("missing", [stamp(early).isoformat(), stamp(held).isoformat()]))

    def test_native_only_api_outage_keeps_not_expected_status(self):
        def unavailable(_):
            raise OSError("unavailable")
        previous = {"lastReceiptSlot": "2026-12-04T03:17:00Z"}
        observed = monitor.observe(unavailable, "conservative-pe-ai.yml", stamp("2026-12-04T18:00:00Z"), previous)
        self.assertEqual(observed, {"status": "not_expected", "missingSlots": [],
                                    "lastDispatchAt": None, "lastReceiptSlot": stamp(previous["lastReceiptSlot"]).isoformat()})

    def test_native_only_policy_without_external_delivery_keeps_receipt_metadata(self):
        slot, at = "2026-12-04T03:17:00+00:00", "2026-12-04T03:45:00Z"
        jobs = [job("refresh", step("Publish completed reports even after a partial failure", at),
                    step("Publish mechanical stress separately from AI", at), step(f"{guard.RECEIPT} {slot}", at))]
        for runs, receipts, latest in (([], {}, None), ([run(2, at, "schedule")], {(2, 1): jobs}, slot)):
            observed = monitor.observe(api_for(runs, receipts), "conservative-pe-ai.yml", stamp("2026-12-04T18:00:00Z"))
            self.assertEqual(observed, {"status": "not_expected", "missingSlots": [],
                                        "lastDispatchAt": None, "lastReceiptSlot": latest})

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

    def test_grouped_upcoming_receipts_use_only_successful_step_on_a_prior_main_attempt(self):
        day, at = "2026-12-17", "2026-12-17T15:35:00Z"
        name = f"{monitor.UPCOMING_NOTICE} {day} failure:upcoming-events/TWO:notice"
        other = f"{monitor.UPCOMING_NOTICE} {day} recovered:upcoming-events/TWO:disposal"
        external = f"{monitor.NOTICE} {day}"
        accepted = {
            (1, 1): [job("check", step(other, at, "skipped"), step(name, at), step(external, at),
                         step("Not a public receipt", at))],
            (1, 2): [job("check", step(other, at))],
            (2, 1): [job("check", step(other, at))],
            (3, 1): [job("unrelated", step(other, at))],
        }
        runs = [run(1, at, attempt=2), run(2, at, branch="preview"), run(3, at)]
        fetch = api_for(runs, accepted)
        self.assertEqual(monitor.watchdog_notice_receipts(fetch, day, run_id=1, run_attempt=2),
                         ({name, external}, True))
        self.assertEqual(monitor.watchdog_notice_receipts(fetch, "2026-12-18", run_id=1, run_attempt=2),
                         (set(), True))
        self.assertEqual(monitor.watchdog_notice_receipts(fetch, day, run_id=1, run_attempt=1), (set(), True))
        self.assertTrue(monitor.notice_already_accepted(fetch, day, run_id=1, run_attempt=2))
        self.assertFalse(monitor.notice_already_accepted(api_for([run(1, at)], {(1, 1): [job("check", step(name, at))]}), day))

        def unavailable(_path):
            raise IncompleteRead(b'')
        self.assertEqual(monitor.watchdog_notice_receipts(unavailable, day), (set(), False))
