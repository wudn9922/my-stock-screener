"""Offline entry-point contract: accepted Yahoo packet → rolling cache → immutable transport → archive."""

from copy import deepcopy
from datetime import datetime, time
from unittest.mock import Mock, patch

from tests.test_kline_archive import _ArchiveCase, NOW, bu, ka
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

    def test_failures_do_not_reclassify_candidate_as_large_price_adjustment(self):
        self.collect(error=ValueError("source unavailable"))
        self.assertTrue(self.job.entry(self.symbol).get(rev.MARK))
        self.q["indicators"]["quote"][0]["close"][0] = 0.93
        self.collect()
        self.assertIn("close-mismatch", self.job.entry(self.symbol)["failReason"])
        self.assertTrue(self.job.entry(self.symbol)["archiveAdjustmentBlocked"])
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

    def test_cold_cache_cannot_replace_historical_rows_of_previously_enrolled_symbol(self):
        self.stage()
        ka.apply_operations(self.archive, self.payload, now=NOW)
        # A new process after a rolling-cache eviction sees only the permanent journal.
        fresh_job = bu.Run(self.job.args, now=NOW, sleep=lambda _: None, log=lambda _: None)
        fresh_job.net = self.job.net
        fresh_job.entry(self.symbol).clear()
        self.q["indicators"]["quote"][0]["close"][0] = 0.93
        with patch.object(fresh_job.net, "chart", return_value=self.payload_data):
            fresh_job.execute([(self.symbol, "full", "adjusted")])
        self.assertIn("close-mismatch", fresh_job.entry(self.symbol)["failReason"])
        self.assertFalse((self.cache / "archive-adjustments/BLRX.json").exists())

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
