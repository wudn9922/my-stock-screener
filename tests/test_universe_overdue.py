"""Offline queue and publication regressions, no changes to archive acceptance."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

import _test_paths  # noqa: F401
import build_universe_full as bu
from scripts import build_data_status as ds


NOW = datetime.fromisoformat("2026-12-12T04:09:35+00:00")


class ArchiveQueueTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = directory.name
        args = bu.parse_args(["--cache-dir", root, "--report-dir", root,
                              "--archive-dir", str(Path(root) / "archive"), "--markets", "TW,US"])
        self.job = bu.Run(args, now=NOW, log=lambda *_: None, sleep=lambda _: None)
        self.job.listing = {"US": {"OLD": {}, "BIG": {}, "INTZ": {}}, "TW": {"4304.TWO": {}}}
        self.job.us_profiles["BIG"] = {"cap": 10**12}
        for symbol, since, retry in [("OLD", "05", "12"), ("BIG", "10", "12"),
                                     ("INTZ", "04", "19"), ("4304.TWO", "07", "14")]:
            self.job.entry(symbol).update(
                archiveAdjustmentBlocked=True, archiveAdjustmentBlockedAt=f"2026-12-{since}T09:00:00Z",
                fails=3, retryAfter=f"2026-12-{retry}", archiveAdjustmentBlockReason="inconsistent-history")

    def test_oldest_due_first_before_large_cap_but_no_cooldown_override(self):
        self.assertEqual(self.job.plan(), [("OLD", "full", "adjusted"), ("BIG", "full", "adjusted")])
        self.job.today = "2026-12-14"
        self.assertEqual([s for s, _, _ in self.job.plan()], ["OLD", "4304.TWO", "BIG"])

    def test_repair_window_exhausted_leaves_regular_work_and_original_retry_dates(self):
        queue = self.job.plan()
        original = self.job.entry("OLD").copy()
        queue.append(("NEW", "full", "new"))
        with patch.object(self.job, "time_left", return_value=29), patch.object(
                self.job, "fetch_chart", return_value=pd.DataFrame()) as fetch:
            self.job.execute(queue)
        fetch.assert_called_once_with("NEW", bu.FULL_RANGE)
        summary = self.job.adjustment_telemetry.summary()
        self.assertEqual((summary["refetched"], summary["notReachedTimeBudget"]), (0, 2))
        self.assertEqual(self.job.entry("OLD"), original)
        self.assertTrue(any("延後 2 檔" in line for line in self.job.warnings))

    def test_expiry_between_initial_and_history_fetch_is_not_a_source_failure(self):
        queue = self.job.plan()
        original = self.job.entry("OLD").copy()
        frame = pd.DataFrame([[1, 1, 1, 1, 1]], columns=bu.uc.PRICE_COLUMNS,
                             index=pd.to_datetime(["2026-12-11"]))
        with patch.object(self.job, "fetch_chart", return_value=frame), patch.object(
                self.job, "adjustment_source", side_effect=bu.AdjustmentHold("insufficient-budget", "defer")):
            self.job.execute(queue)
        summary = self.job.adjustment_telemetry.summary()
        self.assertEqual(summary["heldByReason"], {"insufficient-budget": 2})
        self.assertEqual(self.job.entry("OLD"), original)


class SameDayCheckTest(TestCase):
    def test_us_price_quality_warning_is_not_a_false_delay(self):
        us = {"counts": {"stale": 0, "missing": 0}, "asOf": "2026-12-11"}
        document = {"markets": {"US": us}, "generatedAt": NOW.isoformat()}
        source = next(s for s in ds.SOURCES if s.id == "universe-us")
        for off, n, warn in [(10, 26, True), (1, 5, False), (0, 0, False), (5, 3, False)]:
            with self.subTest(off=off, n=n):
                us["sameDayCheck"] = {"samples": n, "closeOff": off}
                row = ds.evaluate(source, document, NOW)
                self.assertEqual(row["status"], "ok")
                self.assertEqual("收盤差異警示" in row["name"], warn)
                self.assertEqual("同日收盤比對警示" in row["reason"], warn)
