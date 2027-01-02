"""Offline held-source review through the actual collector, staging and publisher."""
from datetime import timedelta
from unittest.mock import Mock

from tests.test_kline_archive import _ArchiveCase, NOW, bu, frame, ka, row
from scripts import archive_block_age as age, held_kline_recovery as recovery, us_revision_evidence as rev


class HeldRecovery(_ArchiveCase):
    def setUp(self):
        super().setUp()
        self.days = rev.completed("2026-10-15", NOW)
        self.old = [row(d) for d in self.days[:-1]]
        self.seed(rows=self.old)
        self.cache_rows("AAPL", self.old)
        self.args = bu.parse_args(["--cache-dir", str(self.cache), "--archive-dir", str(self.archive),
                                   "--markets", "US", "--budget", "120"])
        self.job = bu.Run(self.args, now=NOW, sleep=lambda _: None, log=lambda _: None)
        self.job.listing = {"US": {"AAPL": {}}}
        self.hold("AAPL")

    def hold(self, symbol):
        self.job.entry(symbol).update(archiveAdjustmentBlocked=True, archiveAdjustmentBlockReason="us-source-revision",
                                      archiveAdjustmentBlockedAt="2026-10-02T22:00:00Z", retryAfter="2026-10-31",
                                      failReason="US source revision held: invalid-source-row")

    def collect(self, rows, split=False):
        daily = frame(rows)
        daily.attrs[rev.ATTR] = {
            "meta": dict(symbol="AAPL", dataGranularity="1d", currency="USD",
                         instrumentType="EQUITY", exchangeTimezoneName="America/New_York"),
            "splitDays": [self.days[-1]] if split else [],
            "rows": [list(r) for r in rows],
        }
        if split:
            daily.attrs["splitEvents"] = [(self.days[-1], 2, 1)]
        self.job.fetch_chart = Mock(return_value=daily)
        self.job.execute(self.job.plan())
        self.job.save()

    def publish(self):
        ka.stage_cache(self.cache, self.archive, self.payload, now=self.job.now)
        return ka.apply_operations(self.archive, self.payload, now=self.job.now)

    def test_missing_older_history_only_appends_and_revalidates_at_publish(self):
        tail = row(self.days[-1], 101)
        self.collect(self.old[1:] + [tail])
        self.assertEqual(self.job.fetch_chart.call_count, 1)
        self.assertEqual(self.publish()["added"], 1)
        self.assertEqual(ka.symbol_rows(self.archive, "AAPL"), self.old + [tail])
        event = ka.ki.read_log(self.archive / ka.LOG)["events"][-1]
        self.assertEqual(event["proofVersion"], rev.RECENT_PROOF)
        rev.verify_record(event)

    def test_unexplained_repricing_remains_blocked_and_retry_is_visible(self):
        self.collect([row(d, 50) for d in self.days])
        self.assertTrue(self.job.entry("AAPL")["archiveAdjustmentBlocked"])
        self.assertFalse(self.job.plan())
        report = age.measure(self.job.state["symbols"], "US", NOW)
        hold = age.validated({"US": {age.FIELD: report}}, "US")["holds"][0]
        self.assertEqual(hold["detail"], "close-mismatch")
        self.assertEqual(hold["retryAfter"], "2026-10-25")
        self.assertGreater(hold["overdueSessions"], 3)
        self.assertEqual(self.publish()["corrected"], 0)

    def test_split_needs_ratio_and_two_observations_then_corrects(self):
        rows = [ka.normalize([day, 50, 50.5, 49.5, 50, 2000]) for day in self.days]
        self.collect(rows, split=True)
        self.assertTrue(self.job.entry("AAPL")["archiveAdjustmentBlocked"])
        self.assertEqual(ka.symbol_rows(self.archive, "AAPL"), self.old)
        self.job.now += timedelta(days=1)
        self.job.today = self.job.now.date().isoformat()
        self.collect(rows, split=True)
        self.assertEqual(self.publish()["corrected"], len(self.old))
        self.assertEqual(ka.symbol_rows(self.archive, "AAPL"), rows)

    def test_review_limit_includes_due_and_cooling_names(self):
        for i in range(recovery.LIMIT["US"] + 5):
            symbol = f"TEST{i}"
            self.job.listing["US"][symbol] = {}
            self.hold(symbol)
            if i % 2:
                self.job.entry(symbol)["retryAfter"] = self.job.today
        self.assertEqual(len(self.job.plan()), recovery.LIMIT["US"])

    def test_taiwan_volume_revision_preserves_retained_bars(self):
        days = ["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28"]
        old = [row(d) for d in days[:-1]]
        source = [row(d, volume=900) for d in days]
        packet = {"meta": {"symbol": "4304.TWO"}, "splitDays": [], "rows": source}
        now = NOW.replace(month=12, day=28, hour=9)
        self.assertEqual(recovery.taiwan_tail("4304.TWO", old, packet, source, now, set()), source[-1:])
        packet["rows"] = source[:-1]
        with self.assertRaises(ValueError):
            recovery.taiwan_tail("4304.TWO", old, packet, source[:-1], now, set())

    def test_split_event_without_matching_volume_is_not_rewrite_evidence(self):
        rows = [ka.normalize([day, 50, 50.5, 49.5, 50, 1000]) for day in self.days]
        self.collect(rows, split=True)
        self.assertNotIn(recovery.SPLIT, self.job.entry("AAPL"))
        self.assertTrue(self.job.entry("AAPL")["archiveAdjustmentBlocked"])

    def test_rewrite_cap_rejects_whole_split_without_partial_history(self):
        from unittest.mock import patch

        rows = [ka.normalize([day, 50, 50.5, 49.5, 50, 2000]) for day in self.days]
        with patch.object(recovery, "MAX_REWRITE", len(self.old) - 1):
            self.collect(rows, split=True)
        self.assertNotIn(recovery.SPLIT, self.job.entry("AAPL"))
        self.assertTrue(self.job.entry("AAPL")["archiveAdjustmentBlocked"])

    def test_missing_latest_value_cannot_be_treated_as_old_source_noise(self):
        daily = self.old + [row(self.days[-1])]
        packet = {"meta": dict(symbol="AAPL", dataGranularity="1d", currency="USD",
                               instrumentType="EQUITY", exchangeTimezoneName="America/New_York"),
                  "splitDays": [], "rows": [list(r) for r in daily]}
        packet["rows"][-1][4] = None
        with self.assertRaisesRegex(ValueError, "invalid-source-row"):
            rev.checked_candidate("AAPL", self.old, packet, NOW, accepted=daily, version=rev.RECENT_PROOF)

    def test_recent_quality_hold_gets_one_bounded_review_on_new_completed_quote(self):
        entry = self.job.entry("AAPL")
        entry[age.BLOCKED_AT] = NOW.isoformat()
        session = self.days[-1]
        self.job.snapshots["US"] = {"date": session, "bars": {"AAPL": {"date": session}}}
        self.assertEqual(self.job.plan(), [("AAPL", "full", "adjusted")])
        entry[recovery.ATTEMPT] = NOW.isoformat()
        self.assertFalse(self.job.plan())
        entry.pop(recovery.ATTEMPT)
        entry["failReason"] = "HTTP 429"
        self.assertFalse(self.job.plan())

    def test_actual_mismatch_date_and_dollars_are_not_lost(self):
        daily = self.old + [row(self.days[-1])]
        packet = {"meta": dict(symbol="AAPL", dataGranularity="1d", currency="USD",
                               instrumentType="EQUITY", exchangeTimezoneName="America/New_York"),
                  "splitDays": [], "rows": [list(r) for r in daily]}
        packet["rows"][-2][4] = "100.02"
        with self.assertRaises(rev.policy.CloseMismatch) as capture:
            rev.checked_candidate("AAPL", self.old, packet, NOW, version=rev.RECENT_PROOF)
        self.assertEqual(capture.exception.witness, {"date": self.old[-1][0], "archive": "100.0000",
                                                     "yahoo": "100.0200"})

    def test_missing_interior_trade_revalidated_and_old_rows_untouched_on_two_applies(self):
        days = rev.completed("2026-09-01", NOW)
        missing = days[15:17]
        existing = {r[0] for r in self.old}
        old = [row(d) for d in days[:-1] if d not in missing]
        ka.put_symbol(self.archive, "AAPL", [r for r in old if r[0] not in existing], "backfill",
                      fetched_at=NOW.isoformat())
        ka.update_manifest(self.archive)
        self.checkpoint()
        self.cache_rows("AAPL", old)
        self.collect([row(d) for d in days])
        result = self.publish()
        self.assertEqual((result["added"], result["corrected"]), (3, 0))
        self.assertEqual(ka.symbol_rows(self.archive, "AAPL"), [row(d) for d in days])
        self.assertEqual(ka.apply_operations(self.archive, self.payload, now=NOW)["added"], 0)
        ev = next(e for e in ka.ki.read_log(self.archive / ka.LOG)["events"] if e.get("proofVersion") == rev.GAP_PROOF)
        self.assertEqual(ev["revision"]["gapDates"], missing)
        rev.verify_new_record(self.archive, "HEAD", ev)
        # The older close discrepancy cannot be hidden just because the last five are fine.
        packet = rev.proof_path(self.cache, "AAPL")
        import json
        source = json.loads(packet.read_text())["packet"]
        import copy
        partial = copy.deepcopy(source)
        index = next(i for i, r in enumerate(partial["rows"]) if r[0] == missing[0])
        partial["rows"][index] = [missing[0], 100, 100, 100, 100, 0]
        proof, partial_rows = rev.checked_candidate("AAPL", old, partial, NOW, version=rev.GAP_PROOF)
        self.assertNotIn(missing[0], {r[0] for r in partial_rows})
        self.assertIn(missing[1], {r[0] for r in partial_rows})
        self.assertEqual(proof["receipt"]["unconfirmedGapDates"], missing[:1])
        rev.verify_record(rev.make_record(proof))
        partial["rows"][index][2] = 101
        with self.assertRaisesRegex(ValueError, "unverified-interior-gap"):
            rev.checked_candidate("AAPL", old, partial, NOW, version=rev.GAP_PROOF)
        source["rows"][9][4] = "100.25"
        with self.assertRaisesRegex(ValueError, "close-mismatch"):
            rev.checked_candidate("AAPL", old, source, NOW, version=rev.GAP_PROOF)
        source["rows"][9][4] = "100"
        source["splitDays"] = missing[:1]
        with self.assertRaisesRegex(ValueError, "split-in-range"):
            rev.checked_candidate("AAPL", old, source, NOW, version=rev.GAP_PROOF)


    def test_legacy_mismatch_without_date_checks_received_overlap_beyond_five_anchors(self):
        entry = self.job.entry("AAPL")
        entry["failReason"] = "US source revision held: close-mismatch"
        changed = list(self.old[0])
        changed[4] = "100.25"
        self.collect([changed, *self.old[1:], row(self.days[-1])])
        self.assertTrue(entry["archiveAdjustmentBlocked"])
        self.assertEqual(entry["archiveRejectedClose"]["date"], self.old[0][0])
        self.assertEqual(self.publish()["added"], 0)

    def test_short_window_never_forgets_a_previously_disputed_close(self):
        previous = self.old[0]
        witness = {"date": previous[0], "archive": previous[4], "yahoo": "135"}
        self.job.entry("AAPL")["archiveRejectedClose"] = witness
        self.collect(self.old[1:] + [row(self.days[-1])])
        self.assertTrue(self.job.entry("AAPL")["archiveAdjustmentBlocked"])
        self.assertEqual(self.publish()["added"], 0)
        self.assertTrue(rev.policy.rejected_close_resolved(witness, {previous[0]: previous},
                                                           {"rows": [previous]}))

    def test_disputed_close_may_settle_on_the_three_decimal_grid(self):
        day = self.old[0][0]
        kept = (day, "0.9800", "0.9900", "0.9700", "0.9733", 1000)
        witness = {"date": day, "archive": "0.9733", "yahoo": "1.2000"}
        def resolved(close, bar=kept):
            return rev.policy.rejected_close_resolved(
                witness, {day: bar}, {"rows": [[day, "0.98", "0.99", "0.97", close, 1000]]})
        self.assertTrue(resolved("0.973"))    # same rule as every other retained close
        self.assertFalse(resolved("0.985"))
        # A later correction of the archive is judged on its current price, not the old witness.
        self.assertTrue(resolved("0.985", (day, "0.9800", "0.9900", "0.9700", "0.9850", 1000)))
