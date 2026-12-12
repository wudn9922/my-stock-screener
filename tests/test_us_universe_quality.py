from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import build_universe_full as bu
import report_metrics as rm
import universe_cache as uc
import us_universe_quality as quality

ASOF = "2026-12-03"
NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
FIELDS = ["symbol", "fromHi52", "changePct", "atrPct", "range20", "dataAnomaly"]


class UniverseQualityTest(unittest.TestCase):
    def test_report_quality_threshold_boundaries_and_missing_are_distinct(self):
        self.assertEqual(quality.anomaly_fields(dict(fromHi52=-99, changePct=150, atrPct=100, range20=2000)),
                         ["fromHi52", "changePct"])
        self.assertEqual(quality.anomaly_fields(dict(changePct=80, r63=500)), [])
        self.assertEqual(quality.anomaly_fields(dict(changePct=-80)), [])
        self.assertEqual(quality.anomaly_fields(dict(changePct=-80.01, r63=500.01)), ["changePct", "r63"])
        self.assertEqual(quality.anomaly_fields(dict(fromHi52=-98.99, changePct=150.01, atrPct=100.01, range20=2000.01)),
                         ["changePct", "atrPct", "range20"])
        self.assertEqual(quality.anomaly_fields(dict(fromHi52=None, changePct=None, atrPct=None, range20=None)), [])

    def test_us_extremes_are_unranked_and_scheduled_for_split_verification(self):
        # Generated universe, 2026-12-11. Today's change alone misses AOMC.
        rows = [["AOMC", -11.29, 1382.48], ["GNLN", 137.11, -58.63], ["OK", 10, 20]]
        us = {"scope": "full", "rows": rows}
        self.assertEqual(quality.previous_candidates(
            {"markets": {"US": us}}, ["symbol", "changePct", "r63"]), {"AOMC", "GNLN"})
        records = [{"symbol": symbol, "changePct": change, "asOf": ASOF,
                    "metrics": {"rsScore": score, "r63": score, "rsRank": 99}}
                   for symbol, change, score in rows]
        records.extend({"symbol": f"PEER{i}", "changePct": 1, "asOf": ASOF, "metrics": {"rsScore": i}}
                       for i in range(9))
        self.assertEqual(quality.guard(records, rm.assign_rs_rank, rm.RS_SCORE_FIELD),
                         {"AOMC": "r63", "GNLN": "changePct"})
        for record in records[:2]:
            self.assertNotIn("rsRank", record["metrics"])
            self.assertNotIn("rsScore", record["metrics"])
        self.assertEqual(records[2]["metrics"]["rsRank"], 95)
        # A batch quote alone cannot bypass split checks for a +137.11% day.
        previous = {"last": "2026-12-02", "close": 100, "full": "x"}
        quote = {"date": ASOF, "close": 237.11, "previousClose": 100}
        self.assertEqual(uc.snapshot_action(previous, quote, uc.TradingCalendar(
            ["2026-12-02", ASOF]), "US")[0], "adjusted")

    def test_existing_legacy_and_flagged_outliers_get_budgeted_daily_chart_work(self):
        with TemporaryDirectory() as tmp:
            args = bu.parse_args(["--cache-dir", tmp, "--report-dir", tmp, "--markets", "US"])
            job = bu.Run(args, now=NOW, log=lambda *_: None)
            job.closures = {"us": {}}
            job.listing["US"] = {"FCHL": {}, "NIVF": {}, "HELD": {}, "OK": {}}
            rm.write_universe_json({"fields": FIELDS, "markets": {"US": {
                "scope": "full", "rows": [
                    ["FCHL", -99.08, 21042.86, 13.86, 29066.67, None],
                    ["NIVF", None, None, None, None, "atrPct"],
                    ["HELD", None, None, None, None, "fromHi52"],
                    ["OK", -10, -3, 5, 300, None],
                ],
            }}}, tmp)
            job.entry("NIVF").update(full=ASOF, last=ASOF, verified="2026-12-01")
            row = pd.DataFrame({"Open": [1.25], "High": [1.25], "Low": [1.25], "Close": [1.25],
                                "Volume": [1]}, index=pd.to_datetime([ASOF]))
            uc.write_bars(uc.bars_path(tmp, "NIVF"), row, now=NOW)
            job.entry("HELD")["retryAfter"] = "2026-12-09"
            with patch.object(bu, "VERIFY_PER_RUN", 1):
                self.assertEqual(job.plan(), [("FCHL", "full", "quality"), ("OK", "full", "new")])
                job.entry("FCHL")[quality.LAST_REVIEW] = ASOF
                # The last verified outlier does not request a second quality
                # check; a different pending listing gets that existing slot.
                self.assertEqual(job.plan()[0], ("NIVF", "full", "quality"))

    def test_real_universe_writer_retains_flagged_row_for_status_not_for_factors(self):
        with TemporaryDirectory() as tmp:
            args = bu.parse_args(["--cache-dir", tmp, "--report-dir", tmp, "--markets", "US", "--offline"])
            job = bu.Run(args, now=NOW, log=lambda *_: None)
            symbols = ["FCHL", "GOOD"]
            job.listing["US"] = {s: {"name": s} for s in symbols}
            job.calendars["US"] = uc.TradingCalendar([ASOF])
            dates = pd.bdate_range(end=ASOF, periods=267)
            job.bench["US"] = {"symbol": "SPY", "close": pd.Series(range(10, 277), index=dates)}
            for s in symbols:
                closes = [10 + i * .02 for i in range(len(dates))] if s == "GOOD" else [.007] * (len(dates)-1) + [1.48]
                frame = pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes,
                                      "Volume": [5000] * len(dates)}, index=dates)
                written = uc.write_bars(uc.bars_path(tmp, s), frame, now=NOW)
                uc.record_frame(job.state, s, written, ASOF, full=True)
            visible = job.build_market("US")
            self.assertEqual(visible["counts"]["anomalies"], 1)
            self.assertEqual(visible["counts"]["rows"], 2)
            bu.write_markets(tmp, {"US": visible}, ASOF)
            report = rm.read_universe_json(tmp)
            rows = {row[0]: dict(zip(report["fields"], row, strict=False)) for row in report["markets"]["US"]["rows"]}
            bad = rows["FCHL"]
            self.assertEqual(bad["close"], 1.48)
            self.assertIn("changePct", bad["dataAnomaly"])
            for field in ("changePct", "atrPct", "range20", "hi52", "fromHi52", "r21", "rsScore",
                          "rsRank", "ma20", "turnover20", "volumeAvg20"):
                self.assertIsNone(bad[field], field)
            self.assertIsNone(rows["GOOD"]["dataAnomaly"])
            self.assertIsNotNone(rows["GOOD"]["atrPct"])
            daily = rm.build_universe_payload({"US": {"asOf": ASOF}})
            merged, kept = rm.keep_fresh_full_markets(daily, report, today=ASOF)
            self.assertIn("US", kept)
            self.assertEqual(merged["markets"]["US"]["rows"][0][merged["fields"].index("dataAnomaly")],
                             bad["dataAnomaly"])

    def test_reviewed_steady_mover_returns_to_ranking_but_daily_limit_still_holds(self):
        self.assertTrue(quality.steady_path([10 * 1.04 ** i for i in range(80)]))
        self.assertFalse(quality.steady_path([10] * 40 + [100] * 40))  # unadjusted 1:10 reverse split
        self.assertFalse(quality.steady_path([5]))
        records = [{"symbol": s, "changePct": change, "asOf": ASOF, "metrics": {"rsScore": 600, "r63": 600}}
                   for s, change in (("RUN", 5), ("JUMP", 120))]
        records.extend({"symbol": f"PEER{i}", "changePct": 1, "asOf": ASOF, "metrics": {"rsScore": i}}
                       for i in range(9))
        self.assertEqual(quality.guard(records, rm.assign_rs_rank, rm.RS_SCORE_FIELD, vouched={"RUN", "JUMP"}),
                         {"JUMP": "changePct"})
        self.assertEqual(records[0]["metrics"]["rsRank"], 95)

    def test_build_market_ranks_big_mover_only_after_recent_split_free_review(self):
        dates = pd.bdate_range(end=ASOF, periods=267)
        closes = [10.0] * 203 + [10 * 1.033 ** i for i in range(1, 65)]
        for reviewed, expected in ((None, 1), ("2026-11-01", 1), (ASOF, 0)):
            with self.subTest(reviewed=reviewed), TemporaryDirectory() as tmp:
                args = bu.parse_args(["--cache-dir", tmp, "--report-dir", tmp, "--markets", "US", "--offline"])
                job = bu.Run(args, now=NOW, log=lambda *_: None)
                job.listing["US"] = {"RUN": {"name": "RUN"}}
                job.calendars["US"] = uc.TradingCalendar([ASOF])
                job.bench["US"] = {"symbol": "SPY", "close": pd.Series(range(10, 277), index=dates)}
                frame = pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes,
                                      "Volume": [5000] * len(dates)}, index=dates)
                written = uc.write_bars(uc.bars_path(tmp, "RUN"), frame, now=NOW)
                uc.record_frame(job.state, "RUN", written, ASOF, full=True)
                if reviewed:
                    job.entry("RUN")[quality.LAST_REVIEW] = reviewed
                visible = job.build_market("US")
                self.assertEqual(visible["counts"]["anomalies"], expected)

    def test_anomalous_symbols_do_not_distort_ranks_of_healthy_peers(self):
        records = [{"symbol": str(i), "changePct": 1, "asOf": ASOF, "metrics": {"rsScore": i}} for i in range(10)]
        records.append({"symbol": "BAD", "changePct": 200, "asOf": ASOF, "metrics": {"rsScore": 500}})
        self.assertEqual(quality.guard(records, rm.assign_rs_rank, rm.RS_SCORE_FIELD), {"BAD": "changePct"})
        self.assertEqual(records[9]["metrics"]["rsRank"], 95)


if __name__ == "__main__":
    unittest.main()
