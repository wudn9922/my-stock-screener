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
        for i in range(25):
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
