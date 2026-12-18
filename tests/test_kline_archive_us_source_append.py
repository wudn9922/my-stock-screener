"""Offline entry-point contract: accepted Yahoo packet → rolling cache → immutable transport → archive."""

from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, time
import json
import os
from unittest.mock import Mock, patch

from tests.test_kline_archive import _ArchiveCase, NOW, bu, ka, uc
from scripts import us_revision_evidence as rev


class USSourceRevisionIntegration(_ArchiveCase):
    def setUp(self):
        super().setUp()
        self.symbol = "BLRX"
        self.days = ["2026-10-21", "2026-10-22", "2026-10-23"]
        self.prior = [ka.normalize([d, 0.95, 0.96, 0.93, 0.9401, 100]) for d in self.days[:2]]
        self.seed(self.symbol, self.prior)
        self.base = self.checkpoint()
        self.cache_rows(self.symbol, self.prior)
        args = bu.parse_args(
            [
                "--cache-dir",
                str(self.cache),
                "--archive-dir",
                str(self.archive),
                "--markets",
                "US",
                "--budget",
                "120",
            ]
        )
        self.job = bu.Run(args, now=NOW, sleep=lambda _: None, log=lambda _: None)
        self.job.net = Mock(spec=bu.Network)
        self.job.listing = {"US": {self.symbol: {}}}
        self.job.entry(self.symbol).update(archiveAdjustmentBlocked=True, failReason=rev.OLD_WARNING)
        self.payload_data = {
            "chart": {
                "error": None,
                "result": [
                    {
                        "meta": {
                            "symbol": self.symbol,
                            "currency": "USD",
                            "exchangeTimezoneName": "America/New_York",
                            "dataGranularity": "1d",
                            "instrumentType": "EQUITY",
                        },
                        "timestamp": [
                            int(
                                datetime.combine(datetime.fromisoformat(d).date(), time(9, 30), rev.NY).timestamp()
                            )
                            for d in self.days
                        ],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [0.95] * 3,
                                    "high": [0.96] * 3,
                                    "low": [0.93] * 3,
                                    "close": [0.9399999976158142, 0.9401, 0.95],
                                    "volume": [999999, 100, 123],
                                }
                            ]
                        },
                    }
                ],
            }
        }
        self.q = self.payload_data["chart"]["result"][0]

    def collect(self, error=None):
        with patch.object(self.job.net, "chart", return_value=self.payload_data, side_effect=error):
            self.job.execute([(self.symbol, "full", "adjusted")])

    def stage(self):
        self.collect()
        self.assertFalse(
            self.job.entry(self.symbol).get("archiveAdjustmentBlocked"),
            self.job.entry(self.symbol).get("failReason"),
        )
        plan = ka.stage_cache(self.cache, self.archive, self.payload, NOW)
        self.assertFalse(plan["skipped"])
        self.assertEqual(len(plan["symbols"]), 1)
        return plan

    def test_actual_collector_stage_apply_verify_receipt_and_idempotence(self):
        plan = self.stage()
        self.assertIn("revisionProofId", plan["symbols"][0])
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)
        result = ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual((result["added"], result["corrected"]), (1, 0))
        after = ka.symbol_rows(self.archive, self.symbol)
        self.assertEqual(after[:-1], self.prior)
        self.assertEqual(after[-1], ka.normalize([self.days[-1], 0.95, 0.96, 0.93, 0.95, 123]))
        [event] = ka.json_read(self.archive / ka.LOG, {})["events"]
        self.assertEqual(event["revision"]["changedDays"], 1)
        self.assertEqual(event["revision"]["maxDifference"]["volume"], 999899)
        self.assertEqual(event["revision"]["maxTicksWitness"]["close"]["ticks"], 1)
        ka.verify(self.archive, self.base)
        self.assertEqual(ka.apply_operations(self.archive, self.payload, now=NOW)["added"], 0)
        self.assertEqual(ka.json_read(self.archive / ka.LOG, {})["events"], [event])

    def test_due_stale_stock_without_active_hold_rechecks_and_publishes_verified_tail(self):
        job, symbol = self.job, self.symbol
        entry = job.entry(symbol)
        entry.pop("archiveAdjustmentBlocked")
        entry.update(verified=job.today, seededFromArchive=True)
        job.stale_us = {symbol: self.days[1], "GONE": self.days[0]}
        entry["retryAfter"] = "2027-01-01"
        self.assertEqual(job.plan(), [])
        self.assertEqual(entry["retryAfter"], "2027-01-01")
        entry["retryAfter"] = job.today
        queue = job.plan()
        self.assertEqual(queue, [(symbol, "full", "adjusted")])
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(queue)
        self.assertNotIn("retryAfter", entry)
        self.assertEqual(job.plan(), [(symbol, "full", "adjusted")])  # proof sticky until archive receipt
        plan = ka.stage_cache(self.cache, self.archive, self.payload, NOW)
        self.assertFalse(plan["skipped"])
        self.assertIn("revisionProofId", plan["symbols"][0])
        self.assertEqual(ka.apply_operations(self.archive, self.payload, now=NOW)["added"], 1)
        self.assertEqual(ka.symbol_rows(self.archive, symbol)[:-1], self.prior)
        self.assertEqual(ka.symbol_rows(self.archive, symbol)[-1][0], self.days[-1])

    def test_stale_recheck_requires_named_packet_and_complete_tail_even_if_old_rows_match(self):
        job, symbol = self.job, self.symbol
        job.stale_us = {symbol: self.days[1]}
        entry = job.entry(symbol)
        entry.pop("archiveAdjustmentBlocked")
        quote = self.q["indicators"]["quote"][0]
        quote["close"][0] = 0.9401
        quote["volume"][0] = 100
        self.q["meta"]["currency"] = "EUR"
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(job.plan())
        self.assertEqual(entry["archiveAdjustmentBlockReason"], "verification-required")
        self.q["meta"]["currency"] = "USD"
        self.q["timestamp"].pop()
        for column in quote.values():
            column.pop()
        job.now = job.now.replace(day=26)
        job.today = job.now.date().isoformat()
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(job.plan())
        self.assertEqual(entry["archiveAdjustmentBlockReason"], "incomplete-history")
        self.assertEqual(ka.symbol_rows(self.archive, symbol), self.prior)

    def test_raw_required_invalid_volume_holds_and_logs_only_safe_detail(self):
        log = Mock()
        self.job.log = log
        self.q["indicators"]["quote"][0]["volume"][-1] = 123.125
        self.collect()
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.assertTrue(self.job.entry(self.symbol)["archiveAdjustmentBlocked"])
        [line] = [c.args[0] for c in log.call_args_list if c.args[0].startswith("US archive invalid row ")]
        self.assertIn(self.symbol, line)
        self.assertEqual(json.loads(line.split(": ", 1)[1]), {
            "scope": "source", "row": 3, "date": self.days[-1], "field": "volume", "category": "fractional",
        })
        self.assertNotIn("123.125", line)

    def retry_latest_bad_bar(self, change_retry=None):
        corrected = deepcopy(self.payload_data)
        retry = corrected["chart"]["result"][0]
        if change_retry is not None:
            change_retry(retry)
        quote = self.q["indicators"]["quote"][0]
        quote["high"][-1] = None  # only the latest completed session is eligible for the existing refetch
        with patch.object(self.job.net, "chart", side_effect=[self.payload_data, corrected]) as requests:
            self.job.execute([(self.symbol, "full", "adjusted")])
        self.assertEqual(requests.call_count, 2)  # no additional request beyond the integrity refetch
        self.job.net.chart_period.assert_not_called()
        return rev.source_packet(corrected, self.symbol)

    def test_latest_bad_yahoo_bar_uses_only_the_complete_clean_retry_packet(self):
        file = self.archive / "us" / self.symbol / "2026.csv"
        previous = file.read_bytes()
        retried = self.retry_latest_bad_bar()
        self.assertFalse(self.job.entry(self.symbol).get("archiveAdjustmentBlocked"))
        proof = ka.json_read(rev.proof_path(self.cache, self.symbol), None)
        self.assertEqual(proof["packet"], retried)
        self.assertEqual(file.read_bytes(), previous)
        self.assertEqual(ka.stage_cache(self.cache, self.archive, self.payload, NOW)["skipped"], [])
        applied = ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual((applied["added"], applied["corrected"]), (1, 0))
        self.assertEqual(file.read_bytes().splitlines(keepends=True)[:-1], previous.splitlines(keepends=True))
        ka.verify(self.archive, self.base)

    def assert_unproven_retry_is_held(self, change_retry):
        self.retry_latest_bad_bar(change_retry)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)
        self.assertTrue(self.job.entry(self.symbol)["archiveAdjustmentBlocked"])
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())

    def test_retry_with_a_different_valid_history_cannot_prove_a_mixed_frame(self):
        def different_history(result):
            result["indicators"]["quote"][0]["high"][0] = 0.963  # valid, but differs from the accepted first packet

        self.assert_unproven_retry_is_held(different_history)

    def test_retry_with_invalid_accepted_tail_volume_still_cannot_prove_a_bar(self):
        def fractional_volume(result):
            result["indicators"]["quote"][0]["volume"][-1] = 123.5

        self.assert_unproven_retry_is_held(fractional_volume)

    def test_retry_missing_source_identity_still_cannot_prove_a_bar(self):
        def wrong_identity(result):
            result["meta"]["currency"] = "CAD"

        self.assert_unproven_retry_is_held(wrong_identity)

    def test_retry_with_completed_tail_split_still_cannot_prove_append_only(self):
        def tail_split(result):
            stamp = result["timestamp"][-1]
            result["events"] = {"splits": {str(stamp): {"date": stamp, "numerator": 2, "denominator": 1}}}

        self.assert_unproven_retry_is_held(tail_split)

    def test_only_proven_out_of_scope_daily_rows_can_have_missing_values(self):
        packet = rev.source_packet(self.payload_data, self.symbol)
        self.assertIsNotNone(packet)
        as_of = datetime(2026, 10, 26, 10, 0, tzinfo=rev.NY)
        packet["rows"].insert(0, ["2026-10-20", None, None, None, None, None])
        packet["rows"].append(["2026-10-26", None, None, None, None, None])
        _, tail = rev.checked_candidate(self.symbol, self.prior, packet, as_of)
        self.assertEqual([r[0] for r in tail], [self.days[-1]])
        with self.assertRaises(rev.policy.InvalidRevisionRow) as cm:
            rev.checked_candidate(self.symbol, self.prior, packet, as_of.replace(hour=17))
        self.assertEqual(cm.exception.detail["date"], "2026-10-26")
        self.assertEqual(cm.exception.detail["category"], "missing")

    def test_adjustment_summary_counts_proof_after_write_and_plan_skip_reasons(self):
        job = self.job
        job.entry("COOL").update(archiveAdjustmentBlocked=True, retryAfter="2026-10-25")
        job.entry("OUT").update(archiveAdjustmentBlocked=True, retryAfter=job.today)
        job.entry("2330.TW").update(archiveAdjustmentBlocked=True)
        job.listing["US"]["COOL"] = {}
        queue = job.plan()
        self.assertEqual(queue, [(self.symbol, "full", "adjusted")])
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(queue)
        self.assertEqual(job.adjustment_telemetry.summary(), {
            "blockedAtStart": 3, "dueByToday": 2, "queued": 1, "dueNotQueued": 1,
            "dueNotInListing": 1, "dueListedNotQueued": 0, "dueNotInListingSamples": ["OUT"],
            "refetched": 1, "proofsWritten": 1, "revalidatedWithoutMinorProof": 0, "heldByReason": {}, "notReachedTimeBudget": 0,
            "notReachedRateLimit": 0, "notReachedOther": 0})
        plan = ka.stage_cache(self.cache, self.archive, self.payload, NOW)
        self.assertEqual(plan["skippedByReason"], {"Pending verified daily adjustment source": 3})
        self.assertEqual(ka.json_read(self.payload / "operations.json", {})["skippedByReason"],
                         plan["skippedByReason"])
        self.assertEqual([r["symbol"] for r in plan["symbols"]], [self.symbol])

    def test_identical_ohlcv_clears_hold_without_minor_proof_and_reports_success(self):
        job = self.job
        quote = self.q["indicators"]["quote"][0]
        quote["close"][0], quote["volume"][0] = 0.9401, 100  # now matches every archived OHLCV row
        queue = job.plan()
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(queue)
        entry = bu.uc.load_state(str(self.cache))["symbols"][self.symbol]
        self.assertFalse(entry.get("archiveAdjustmentBlocked"))
        self.assertEqual(entry["archiveAdjustmentChecked"], job.today)
        self.assertNotIn(rev.STATE_KEY, entry)
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        counts = job.adjustment_telemetry.summary()
        self.assertEqual((counts["refetched"], counts["revalidatedWithoutMinorProof"],
                          counts["proofsWritten"], counts["heldByReason"]), (1, 1, 0, {}))

    def test_adjustment_summary_does_not_count_unreached_as_429_attempts(self):
        job = self.job
        job.listing["US"]["ZZZ"] = {}
        job.entry("ZZZ").update(archiveAdjustmentBlocked=True)
        queue = job.plan()
        with patch.object(job, "fetch_chart", side_effect=bu.RateLimited(429, self.symbol)) as fetch:
            job.execute(queue)
        self.assertEqual(fetch.call_count, 1)
        summary = job.adjustment_telemetry.summary()
        self.assertEqual((summary["queued"], summary["refetched"], summary["notReachedRateLimit"],
                          summary["proofsWritten"], summary["heldByReason"]),
                         (2, 1, 1, 0, {"rate-limit": 1}))

    def test_build_summary_on_connection_429_reports_unreached_without_false_attempt(self):
        self.job.save()
        self.job.args.report_dir = str(self.root / "report")
        self.job.net.connect_yahoo.side_effect = bu.RateLimited(429, "getcrumb")
        step_summary = self.root / "step-summary.md"
        messages = []
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(step_summary)}))
            stack.enter_context(patch.object(bu.Run, "load_lists", lambda job: job.listing.update(self.job.listing)))
            for name in ("load_benchmarks", "load_quote_snapshots"):
                stack.enter_context(patch.object(bu.Run, name))
            bu.run(self.job.args, net=self.job.net, now=NOW, sleep=lambda _: None, log=messages.append)
        [line] = [m for m in messages if m.startswith("US archive adjustment (pre-run blocked cohort): ")]
        self.assertIn(line, step_summary.read_text())
        counts = json.loads(line.split(": ", 1)[1])
        self.assertEqual((counts["queued"], counts["refetched"], counts["notReachedRateLimit"]), (1, 0, 1))
        self.job.net.chart.assert_not_called()

    def test_adjustment_summary_timeout_before_first_request(self):
        job = self.job
        queue = job.plan()
        with patch.object(job, "time_left", return_value=0), patch.object(job, "fetch_chart") as fetch:
            job.execute(queue)
        fetch.assert_not_called()
        summary = job.adjustment_telemetry.summary()
        self.assertEqual((summary["refetched"], summary["notReachedTimeBudget"],
                          summary["notReachedRateLimit"], summary["heldByReason"]), (0, 1, 0, {}))

    def test_adjustment_summary_reports_specific_policy_hold(self):
        job = self.job
        queue = job.plan()
        # A retained close more than one tick away stays blocked.
        self.q["indicators"]["quote"][0]["close"][0] = 0.9399
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(queue)
        summary = job.adjustment_telemetry.summary()
        self.assertEqual(summary["heldByReason"], {"us-source-revision:close-mismatch": 1})
        self.assertEqual(summary["revalidatedWithoutMinorProof"], 0)
        self.assertEqual(summary["proofsWritten"], 0)
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())

    def test_ohl_only_revision_keeps_archive_rows_and_appends_verified_tail(self):
        log = Mock()
        self.job.log = log
        quote = self.q["indicators"]["quote"][0]
        # Open/high revised far beyond the 1% minor band; every retained close is within one tick.
        quote["open"][0], quote["high"][0] = 0.94, 0.99
        plan = self.stage()
        self.assertIn("revisionProofId", plan["symbols"][0])
        self.assertTrue(any("Archive OHL-only revision kept" in str(c) for c in log.call_args_list))
        result = ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual((result["added"], result["corrected"]), (1, 0))
        after = ka.symbol_rows(self.archive, self.symbol)
        self.assertEqual(after[:-1], self.prior)  # permanent rows are never rewritten
        self.assertEqual(after[-1], ka.normalize([self.days[-1], 0.95, 0.96, 0.93, 0.95, 123]))
        [event] = ka.json_read(self.archive / ka.LOG, {})["events"]
        self.assertIs(event["revision"]["ohlBeyondMinor"], True)
        ka.verify(self.archive, self.base)
        summary = self.job.adjustment_telemetry.summary()
        self.assertEqual(summary["heldByReason"], {})

    def test_due_ohl_hold_rebuilds_from_complete_verified_period_not_an_unchecked_replacement(self):
        job = self.job
        job.entry(self.symbol).update(
            archiveAdjustmentBlockReason="us-source-revision",
            failReason="US source revision held: ohl-outside-tolerance", retryAfter=job.today)
        partial = deepcopy(self.payload_data)
        part = partial["chart"]["result"][0]
        part["timestamp"].pop(0)
        for column in part["indicators"]["quote"][0].values():
            column.pop(0)
        job.net.chart.return_value = partial
        job.net.chart_period.return_value = self.payload_data
        job.execute(job.plan())
        job.net.chart.assert_called_once_with(self.symbol, bu.FULL_RANGE)
        job.net.chart_period.assert_called_once()
        self.assertFalse(job.entry(self.symbol).get("archiveAdjustmentBlocked"))
        self.assertTrue(rev.proof_path(self.cache, self.symbol).is_file())
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_apply_rejects_concurrent_prefix_change(self):
        self.stage()
        ka.put_symbol(self.archive, self.symbol, [ka.normalize([self.days[-1], 1, 1, 1, 1, 1])])
        before = ka.symbol_rows(self.archive, self.symbol)
        with self.assertRaises(ValueError):
            ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), before)
        self.assertFalse(ka.json_read(self.archive / ka.LOG, {})["events"])

    def test_cannot_remove_revision_marker_and_apply_as_plain_daily(self):
        plan = self.stage()
        del plan["symbols"][0]["revisionProofId"]
        ka.json_write(self.payload / "operations.json", plan)
        with self.assertRaisesRegex(ValueError, "inventory"):
            ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_failed_source_revision_keeps_hold_without_a_durable_proof_or_split_authorization(self):
        self.collect(error=ValueError("source unavailable"))
        self.assertFalse(self.job.entry(self.symbol).get(rev.MARK))
        self.q["indicators"]["quote"][0]["close"][0] = 0.9399  # within 0.5%, but > 1 tick
        with patch.object(self.job.net, "chart", return_value=self.payload_data) as fetch:
            self.job.execute([(self.symbol, "full", "adjusted"), (self.symbol, "recent", "verify")])
        self.assertEqual(fetch.call_count, 1)  # no second route in the rejected batch
        self.assertIn("close-mismatch", self.job.entry(self.symbol)["failReason"])
        self.assertFalse(self.job.entry(self.symbol).get(rev.MARK))
        self.assertNotIn(rev.STATE_KEY, self.job.entry(self.symbol))
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.split_packet()
        job = self.job
        job.now = NOW.replace(day=27)
        job.today = job.now.date().isoformat()
        queue = job.plan()
        self.assertEqual(queue, [(self.symbol, "full", "adjusted")])
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(queue)
        self.assertEqual(job.entry(self.symbol)["failReason"], "US source revision held: split-in-range")
        self.assertTrue(job.entry(self.symbol)[rev.RECOVERY])
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_produced_pending_proof_blocks_large_difference_even_from_incremental_lane(self):
        self.collect()
        e = self.job.entry(self.symbol)
        proof_id = e[rev.STATE_KEY]
        self.assertTrue(e[rev.MARK])
        self.q["indicators"]["quote"][0]["close"][0] = 0.93
        with patch.object(self.job.net, "chart", return_value=self.payload_data):
            self.job.execute([(self.symbol, "recent", "verify")])
        self.assertEqual(e["failReason"], "US source revision held: close-mismatch")
        self.assertTrue(e["archiveAdjustmentBlocked"])
        self.assertEqual(e[rev.STATE_KEY], proof_id)
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())

    def test_split_or_changed_yahoo_identity_or_corrupt_raw_bar_hold(self):
        for issue in ("split", "identity", "row"):
            with self.subTest(issue=issue):
                packet = deepcopy(self.payload_data)
                result = packet["chart"]["result"][0]
                if issue == "split":
                    stamp = result["timestamp"][-1]
                    result["events"] = {"splits": {str(stamp): {"date": stamp, "numerator": 2, "denominator": 1}}}
                elif issue == "identity":
                    result["meta"]["currency"] = "CAD"
                else:
                    result["indicators"]["quote"][0]["low"][1] = 0.94010000001
                with self.assertRaises(ValueError):
                    rev.checked_candidate(self.symbol, self.prior, rev.source_packet(packet, self.symbol), NOW)

    def test_superseded_baseline_and_receipt_tampering(self):
        self.stage()
        baseline = self.root / "prior-transport"
        ka.stage_cache(self.cache, self.archive, baseline, NOW)
        # A previously staged revision must not run before its replacement.
        second = self.root / "second"
        plan = ka.stage_cache(self.cache, self.archive, second, NOW, previous=baseline)
        self.assertTrue(plan["baseline"])
        result = ka.apply_operations(self.archive, second, now=NOW)
        self.assertEqual(result["added"], 1)
        journal = ka.json_read(self.archive / ka.LOG, {})
        journal["events"][0]["revision"]["changedDays"] = 0
        ka.json_write(self.archive / ka.LOG, journal)
        with self.assertRaisesRegex(ValueError, "Invalid US source revision receipt"):
            ka.verify(self.archive, self.base)

    def test_baseline_cannot_append_when_current_source_held(self):
        self.stage()
        baseline = self.root / "prior"
        ka.stage_cache(self.cache, self.archive, baseline, NOW)
        self.q["indicators"]["quote"][0]["close"][0] = 0.93
        self.collect()
        second = self.root / "second"
        plan = ka.stage_cache(self.cache, self.archive, second, NOW, previous=baseline)
        self.assertFalse(plan["symbols"])
        self.assertTrue(plan["skipped"])
        self.assertEqual(ka.apply_operations(self.archive, second, now=NOW)["added"], 0)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_transported_source_cannot_be_substituted(self):
        self.stage()
        path = rev.proof_path(self.payload, self.symbol)
        proof = ka.json_read(path, None)
        proof["packet"]["rows"][-1][-1] += 100
        ka.json_write(path, proof)
        with self.assertRaisesRegex(ValueError, "proof digest"):
            ka.apply_operations(self.archive, self.payload, now=NOW)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_gap_after_tip_is_not_implicitly_treated_as_a_holiday(self):
        packet = rev.source_packet(self.payload_data, self.symbol)
        packet["rows"].pop(1)
        with self.assertRaisesRegex(ValueError, "tail-session-gap"):
            rev.checked_candidate(self.symbol, self.prior[:1], packet, NOW)

    def split_packet(self):
        # Independently evidenced 2:1 split after the last archived Friday.
        stamp = int(datetime(2026, 10, 26, 9, 30, tzinfo=rev.NY).timestamp())
        self.q["timestamp"].append(stamp)
        self.q["events"] = {
            "splits": {str(stamp): {"date": stamp, "numerator": 2, "denominator": 1, "splitRatio": "2:1"}}
        }
        for field, val in zip(rev.policy.FIELDS, [0.475, 0.48, 0.465, 0.475, 246], strict=True):
            self.q["indicators"]["quote"][0][field].append(val)

    def test_committed_append_unlocks_later_two_for_one_split(self):
        self.stage()
        ka.apply_operations(self.archive, self.payload, now=NOW)
        first_append = self.checkpoint()
        next_run = bu.Run(self.job.args, now=NOW.replace(day=27), sleep=lambda _: None, log=lambda _: None)
        next_run.net, next_run.listing = self.job.net, self.job.listing
        e = next_run.entry(self.symbol)
        self.assertTrue(e[rev.MARK] and e[rev.STATE_KEY])
        next_run.plan()
        self.assertNotIn(rev.STATE_KEY, e)
        self.assertNotIn(rev.MARK, e)
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.split_packet()
        with patch.object(next_run.net, "chart", return_value=self.payload_data):
            next_run.execute([(self.symbol, "full", "adjusted")])
        self.assertFalse(e.get("archiveAdjustmentBlocked"), e)
        legacy = ka.json_read(self.cache / "archive-adjustments/BLRX.json", {})
        self.assertAlmostEqual(legacy["comparison"]["worst"], 0.5, places=3)
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        transport = self.root / "later-split"
        plan = ka.stage_cache(self.cache, self.archive, transport, next_run.now)
        [item] = plan["symbols"]
        self.assertNotIn("revisionProofId", item)
        self.assertTrue(item["correction"])
        result = ka.apply_operations(self.archive, transport, now=next_run.now)
        self.assertEqual((result["corrected"], result["added"]), (3, 1))
        ka.verify(self.archive, first_append)

    def test_pending_proof_replaced_by_exact_complete_source_and_requires_new_receipt(self):
        self.stage()
        job, symbol = self.job, self.symbol
        entry = job.entry(symbol)
        old_id = entry[rev.STATE_KEY]
        quote = self.q["indicators"]["quote"][0]
        quote["close"][0], quote["volume"][0] = 0.9401, 100
        self.collect()
        path = rev.proof_path(self.cache, symbol)
        proof = ka.json_read(path, {})
        self.assertEqual(proof["version"], rev.EXACT_PROOF)
        self.assertEqual(proof["receipt"]["changedDays"], 0)
        self.assertNotEqual(entry[rev.STATE_KEY], old_id)
        self.assertTrue(entry[rev.MARK])
        self.assertEqual(ka.symbol_rows(self.archive, symbol), self.prior)

        second = self.root / "checked-exact"
        batch = ka.stage_cache(self.cache, self.archive, second, NOW, previous=self.payload)
        [item] = batch["symbols"]
        self.assertEqual(item["revisionProofId"], entry[rev.STATE_KEY])
        self.assertFalse(item.get("correction"))
        self.assertEqual(ka.apply_operations(self.archive, second, now=NOW),
                         {"added": 1, "corrected": 0, "conflicts": 0, "blocked": 0})
        self.assertEqual(ka.symbol_rows(self.archive, symbol)[:-1], self.prior)
        [event] = ka.json_read(self.archive / ka.LOG, {})["events"]
        self.assertEqual(event["proofVersion"], rev.EXACT_PROOF)
        self.assertEqual(event["proofSha256"], entry[rev.STATE_KEY])
        self.assertEqual(job.stats["US.exactOverlapProofs"], 1)
        ka.verify(self.archive, self.base)
        next_run = bu.Run(job.args, now=NOW, sleep=lambda _: None, log=lambda _: None)
        next_run.listing = job.listing
        next_run.plan()
        self.assertFalse(path.exists())
        self.assertNotIn(rev.STATE_KEY, next_run.entry(symbol))
        self.assertNotIn(rev.RECOVERY, next_run.entry(symbol))

    def test_exact_overlap_proof_does_not_relax_any_packet_guard(self):
        quote = self.q["indicators"]["quote"][0]
        quote["close"][0], quote["volume"][0] = 0.9401, 100
        original = rev.source_packet(self.payload_data, self.symbol)
        for issue in ("split", "wrong-type", "no-tail", "changed-overlap", "missing-volume", "unmatched-cache"):
            with self.subTest(issue=issue):
                packet = deepcopy(original)
                accepted = None
                if issue == "split":
                    packet["splitDays"] = [self.days[-1]]
                elif issue == "wrong-type":
                    packet["meta"]["instrumentType"] = "ETF"
                elif issue == "no-tail":
                    packet["rows"].pop()
                elif issue == "changed-overlap":
                    packet["rows"][0][5] = 112
                elif issue == "missing-volume":
                    packet["rows"][-1][5] = None
                else:
                    accepted = self.prior
                with self.assertRaises(ValueError):
                    rev.checked_candidate(
                        self.symbol, self.prior, packet, NOW, accepted=accepted, version=rev.EXACT_PROOF
                    )
        with self.assertRaisesRegex(ValueError, "Unknown US source proof version"):
            rev.checked_candidate(self.symbol, self.prior, original, NOW, version=True)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def legacy_ohl_hold(self):
        job, symbol = self.job, self.symbol
        job.stale_us = {symbol: self.days[1]}
        entry = job.entry(symbol)
        entry.update(archiveAdjustmentBlockReason="us-source-revision",
                     failReason="US source revision held: ohl-outside-tolerance",
                     retryAfter="2026-10-27", fails=3)
        return entry

    def test_legacy_ohl_recheck_keeps_cooldown_on_transport_error_only_once(self):
        job, symbol = self.job, self.symbol
        entry = self.legacy_ohl_hold()
        self.assertEqual(job.plan(), [(symbol, "full", "adjusted")])
        self.assertNotIn("legacyUsOhlRechecked", entry)  # queue admission is not an attempt
        self.collect(error=ValueError("test unavailable"))
        self.assertEqual(entry["legacyUsOhlRechecked"], job.today)
        self.assertEqual((entry["retryAfter"], entry["fails"]), ("2026-10-27", 3))
        self.assertTrue(entry["archiveAdjustmentBlocked"])
        self.assertEqual(job.plan(), [])
        job.today = "2026-10-27"
        self.assertEqual(job.plan(), [(symbol, "full", "adjusted")])  # ordinary retry is unaffected
        self.assertEqual(job.stats["US.legacyOhlAttempted"], 1)
        self.assertFalse(job.stats["US.legacyOhlProofs"])

    def test_legacy_recheck_queue_is_bounded_and_ordinary_due_adjustment_is_first(self):
        job = self.job
        sample = self.legacy_ohl_hold().copy()
        total = bu.LEGACY_OHL_RECHECK_LIMIT + 5
        for i in range(total):
            ticker = f"MOCK{i}"
            job.listing["US"][ticker] = {}
            job.stale_us[ticker] = self.days[0]
            job.entry(ticker).update(sample)
        job.entry("MOCK0")["retryAfter"] = job.today
        queue = job.plan()
        self.assertEqual(queue[0], ("MOCK0", "full", "adjusted"))
        self.assertEqual(len(queue), bu.LEGACY_OHL_RECHECK_LIMIT + 1)
        self.assertEqual(job.stats["US.legacyOhlQueued"], bu.LEGACY_OHL_RECHECK_LIMIT)
        self.assertTrue(all("legacyUsOhlRechecked" not in job.entry(symbol) for symbol, _, _ in queue))

    def test_retired_ohl_rule_qualifies_for_new_proof_without_resetting_other_holds(self):
        job, symbol = self.job, self.symbol
        entry = self.legacy_ohl_hold()
        old_reason = entry["failReason"]
        for other in ("close-mismatch", "archive-session-gap", "invalid-source-row"):
            entry["failReason"] = "US source revision held: " + other
            self.assertEqual(job.plan(), [])
        entry["failReason"] = old_reason
        plan = job.plan()
        self.assertEqual(entry["retryAfter"], "2026-10-27")
        with patch.object(job.net, "chart", return_value=self.payload_data):
            job.execute(plan)
        self.assertNotIn("archiveAdjustmentBlocked", entry)
        batch = ka.stage_cache(self.cache, self.archive, self.payload, NOW)
        self.assertTrue(batch["symbols"][0]["revisionProofId"])
        self.assertEqual(ka.apply_operations(self.archive, self.payload, now=NOW)["added"], 1)
        self.assertEqual(ka.symbol_rows(self.archive, symbol)[:-1], self.prior)

    def test_source_revision_early_recheck_cannot_fall_back_to_historical_rewrite(self):
        entry = self.legacy_ohl_hold()
        self.assertEqual(self.job.plan(), [(self.symbol, "full", "adjusted")])
        quote = self.q["indicators"]["quote"][0]
        quote["close"][0] = 0.931  # > 0.5%; would normally try historical correction.
        self.collect()
        self.assertTrue(entry["archiveAdjustmentBlocked"])
        self.assertEqual(entry["failReason"], "US source revision held: close-mismatch")
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_expired_source_revision_hold_cannot_rewrite_and_guard_survives_other_hold_codes(self):
        job, symbol = self.job, self.symbol
        entry = job.entry(symbol)
        entry.update(archiveAdjustmentBlockReason="us-source-revision",
                     failReason="US source revision held: close-mismatch", retryAfter=job.today)
        self.assertNotIn(rev.STATE_KEY, entry)
        self.assertEqual(job.plan(), [(symbol, "full", "adjusted")])
        self.assertFalse(job.early_ohl_rechecks)
        self.assertFalse(entry.get(rev.RECOVERY))
        self.q["indicators"]["quote"][0]["close"][0] = 0.931  # >0.5% regular correction threshold
        self.collect()
        self.assertTrue(entry[rev.RECOVERY])
        self.assertEqual(entry["archiveAdjustmentBlockReason"], "us-source-revision")
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())

        # A fresh incomplete source can change the observable hold code. That
        # must not unlock the next ordinary retry or publisher baseline.
        entry.update(archiveAdjustmentBlockReason="incomplete-history", retryAfter=job.today)
        job.save()
        restarted = bu.Run(job.args, now=NOW, sleep=lambda _: None, log=lambda _: None)
        restarted.net, restarted.listing = job.net, job.listing
        with patch.object(restarted.net, "chart", return_value=self.payload_data):
            restarted.execute(restarted.plan())
        self.assertEqual(restarted.entry(symbol)["failReason"], "US source revision held: close-mismatch")
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())
        self.assertEqual(ka.symbol_rows(self.archive, symbol), self.prior)

    def test_recovery_marker_forbids_plain_publisher_transport_without_a_proof(self):
        self.cache_rows(self.symbol, [*self.prior, ka.normalize([self.days[-1], 0.95, 0.96, 0.93, 0.95, 123])])
        state = uc.load_state(str(self.cache))
        entry = state["symbols"][self.symbol]
        entry[rev.RECOVERY] = True
        self.assertNotIn(rev.STATE_KEY, entry)
        uc.save_state(str(self.cache), state)
        plan = ka.stage_cache(self.cache, self.archive, self.payload, NOW)
        self.assertFalse(plan["symbols"])
        self.assertEqual(plan["skipped"][0]["symbol"], self.symbol)
        self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)

    def test_older_same_symbol_receipt_does_not_unlock_new_missing_proof(self):
        self.stage()
        ka.apply_operations(self.archive, self.payload, now=NOW)
        next_run = bu.Run(self.job.args, now=NOW, sleep=lambda _: None, log=lambda _: None)
        next_run.net, next_run.listing = self.job.net, self.job.listing
        e = next_run.entry(self.symbol)
        next_run.plan()
        e[rev.MARK] = True
        e[rev.STATE_KEY] = "0" * 64  # new unarchived proof whose transport was lost
        next_run.save()
        locked = self.root / "locked"
        self.assertFalse(ka.stage_cache(self.cache, self.archive, locked, NOW)["symbols"])
        self.assertIn((self.symbol, "full", "adjusted"), next_run.plan())
        self.assertTrue(e[rev.MARK])
        self.q["indicators"]["quote"][0]["close"][0] = 0.93
        with patch.object(next_run.net, "chart", return_value=self.payload_data):
            next_run.execute([(self.symbol, "full", "adjusted")])
        self.assertEqual(e["failReason"], "US source revision held: close-mismatch")
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())

    def test_old_warning_and_stale_marker_without_any_proof_do_not_block_new_split(self):
        self.job.entry(self.symbol)[rev.MARK] = True
        self.assertNotIn(rev.STATE_KEY, self.job.entry(self.symbol))
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.assertIn((self.symbol, "full", "adjusted"), self.job.plan())
        self.split_packet()
        self.job.now = NOW.replace(day=27)
        self.collect()
        self.assertFalse(self.job.entry(self.symbol).get(rev.MARK))
        self.assertTrue((self.cache / "archive-adjustments/BLRX.json").exists())

    def test_final_quality_gate_cannot_replace_source_after_proof_or_touch_old_cache(self):
        from tests.test_kline_archive import uc

        source = self.cache / "bars" / "BLRX.csv"
        before = source.read_bytes()
        real_check = uc.accept_frame

        def changed(frame, symbol, **kw):
            self.assertIsNone(kw["refetch"])
            self.assertIsNone(kw["us_source"])
            self.assertIsNone(kw["official"])
            filtered = real_check(frame, symbol, **kw)
            filtered.iloc[-1, filtered.columns.get_loc("Volume")] += 1
            return filtered

        with patch.object(uc, "accept_frame", side_effect=changed):
            self.collect()
        self.assertEqual(source.read_bytes(), before)
        self.assertTrue(self.job.entry(self.symbol)["archiveAdjustmentBlocked"])
        self.assertFalse(rev.proof_path(self.cache, self.symbol).exists())
        self.assertFalse(self.job.stats["chart.adjusted"])
        self.assertEqual(self.job.entry(self.symbol)["archiveAdjustmentBlockReason"], "us-source-revision")
        self.assertFalse(ka.stage_cache(self.cache, self.archive, self.payload, NOW)["symbols"])

    def test_orphaned_cache_marker_refuses_old_plain_baseline(self):

        self.cache_rows(self.symbol, self.prior + [ka.normalize([self.days[-1], 1, 1, 1, 1, 1])])
        baseline = self.root / "old-plain-baseline"
        ordinary = ka.stage_cache(self.cache, self.archive, baseline, NOW)
        self.assertEqual(len(ordinary["symbols"]), 1)
        self.assertNotIn("revisionProofId", ordinary["symbols"][0])
        self.collect()
        self.job.entry(self.symbol).pop(rev.STATE_KEY)
        self.job.entry(self.symbol).pop(rev.MARK)
        self.assertIn((self.symbol, "full", "adjusted"), self.job.plan())
        self.assertTrue(self.job.entry(self.symbol)[rev.MARK])
        self.job.save()
        for n in (1, 2):
            if n == 2:
                rev.proof_path(self.cache, self.symbol).unlink()
            second = self.root / ("second-" + str(n))
            plan = ka.stage_cache(self.cache, self.archive, second, NOW, previous=baseline)
            self.assertFalse(plan["symbols"])
            self.assertFalse(ka.json_read(second / "baseline/operations.json", {})["symbols"])
            self.assertTrue(plan["skipped"])
            self.assertEqual(ka.apply_operations(self.archive, second, now=NOW)["added"], 0)
            self.assertEqual(ka.symbol_rows(self.archive, self.symbol), self.prior)
        self.assertIn((self.symbol, "full", "adjusted"), self.job.plan())
