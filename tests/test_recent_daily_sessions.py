"""Offline regression for the 2026-12-23 09:40Z report; no Yahoo calls or workflow dispatch."""
from datetime import datetime, timezone
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import _test_paths  # noqa: F401
import index_history
import report_json
from scripts import build_data_status, build_themes, recent_daily_sessions as recent
from scripts.refresh_archive_instruments import benchmark_quote_gap
from test_index_daily import archive_for

NOW = datetime(2026, 12, 23, 9, 40, tzinfo=timezone.utc)


def frame(days, closes):
    return pd.DataFrame({c: closes for c in recent.FIELDS[:4]} | {"Volume": 1000},
                        index=pd.DatetimeIndex(days, name="Date"))


def recent_frame(exchange, tail=100.0):
    days = recent.completed_sessions(exchange, NOW)
    return frame(days, [100.] * (len(days) - 1) + [tail])


class DailySessionTests(unittest.TestCase):
    def test_report_actual_twii_missing_interior_alternate_supplies_361_not_569(self):
        rows = recent_frame("XTAI", 37271.13)
        rows.iloc[-3, :4] = 39520.6914
        rows.iloc[-2, :4] = 38667.49
        raw = rows.drop(rows.index[-2])
        with patch.dict(index_history.INDEX_HISTORY_CACHE, clear=True), \
             patch.object(index_history.yf, "download", return_value=raw), \
             patch.object(index_history, "extract_yfinance_data", return_value=raw), \
             patch.object(recent, "alternate", return_value=rows) as retry, \
             patch.object(recent, "local_sources", side_effect=AssertionError("must not read archive")):
            fixed = index_history.download_index_history("^TWII", now=NOW, auto_adjust=False)
            result = report_json.build_index_snapshot("^TWII", [2])
            self.assertEqual((result["asOf"], result["close"], result["changePct"]), ("2026-12-23", 37271.13, -3.61))
            self.assertEqual(fixed.index.tolist(), rows.index.tolist())
            self.assertIn("Yahoo history", result["source"])
            retry.assert_called_once()

    def test_missing_interior_without_repair_keeps_close_but_no_two_day_change(self):
        row = recent_frame("XTAI", 37271.13).drop(pd.Timestamp("2026-12-22"))
        with patch.dict(index_history.INDEX_HISTORY_CACHE, {"^TWII": {"df": row, "source": "Yahoo"}}):
            result = report_json.build_index_snapshot("^TWII", [])
        self.assertEqual(result["asOf"], "2026-12-23")
        self.assertIsNone(result["changePct"])

    def test_verified_archive_or_same_symbol_csv_only_after_one_bounded_retry(self):
        rows = recent_frame("XNYS", 728.7)
        older = rows.iloc[:-1]
        for mode in ("archive", "csv", "tampered", "mismatch", "proxy-only"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as d:
                path = Path(d)
                if mode in ("archive", "tampered"):
                    archive_for(path, "SPY", rows)
                    if mode == "tampered":
                        (path / "us/SPY/2026.csv").write_bytes(b"Date,Open,High,Low,Close,Volume\n")
                else:
                    local = rows.copy()
                    if mode == "mismatch":
                        local.iloc[-2, :4] *= .8
                    local.to_csv(path / ("MRNA.csv" if mode == "proxy-only" else "SPY.csv"))
                retry = Mock(side_effect=OSError("temporary"))
                out, labels = recent.repair("SPY", older, NOW, exchange="XNYS", fetch=retry, data=path, archive=path)
                retry.assert_called_once()
                if mode in ("archive", "csv"):
                    self.assertEqual(out.loc["2026-12-22", "Close"], 728.7)
                    self.assertEqual(labels, ["kline-archive" if mode == "archive" else "daily-CSV"])
                else:
                    self.assertEqual(out.index[-1], pd.Timestamp("2026-12-21"))
                    self.assertEqual(labels, [])

    def test_expected_tail_and_holidays_use_index_market_not_new_york_or_weekdays(self):
        # US Independence Day observed Friday; the French cash market traded July 3.
        stamp = datetime(2026, 7, 3, 17, 15, tzinfo=timezone.utc)
        self.assertEqual(recent.completed_sessions("XNYS", stamp)[-1], pd.Timestamp("2026-07-02"))
        self.assertEqual(recent.completed_sessions("XPAR", stamp)[-1], pd.Timestamp("2026-07-03"))
        self.assertEqual(recent.completed_sessions("XTAI", NOW)[-1], pd.Timestamp("2026-12-23"))
        self.assertEqual(recent.completed_sessions("XLON", NOW)[-1], pd.Timestamp("2026-12-22"))
        # Never give a current-date still-open US (or after-venue-close-but-unsettled) bar a data day.
        current = recent_frame("XNYS")
        extra = pd.concat([current, frame(["2026-12-23"], [999])])
        out, _ = recent.repair("^GSPC", extra, NOW, exchange="XNYS", fetch=Mock(side_effect=AssertionError))
        self.assertEqual(out.index[-1], current.index[-1])
        self.assertEqual(recent.prior_session("^GSPC", "2026-07-06"), "2026-07-02")
        self.assertEqual(recent.prior_session("^FCHI", "2026-07-06"), "2026-07-03")

    def test_end_to_end_theme_download_recovers_benchmark_and_reference_etf(self):
        cal = pd.bdate_range(end="2026-12-22", periods=145)
        tail = recent.completed_sessions("XNYS", NOW)
        cal = cal[cal < tail[0]].union(tail)
        full = frame(cal, [100.] * (len(cal) - 1) + [110.])
        stale = full.iloc[:-1]
        config = {"benchmark": "SPY", "parents": [{"key": "p", "name": "parent"}],
                  "themes": [{"key": "tech", "name": "科技", "parent": "p", "description": "fixture", "etf": "XLK",
                              "tickers": [("A", "A", "A")]}]}
        original = pd.concat({"SPY": stale, "XLK": stale, "A": full}, axis=1)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for symbol in ("SPY", "XLK"):
                full.to_csv(root / f"{symbol}.csv")
            real_local = recent.local_sources
            with patch.object(recent, "alternate", return_value=stale) as retry, \
                 patch.object(recent, "local_sources", side_effect=lambda s, n, a, data: real_local(s, n, root, root)):
                prices = build_themes.download_prices(["SPY", "XLK", "A"], downloader=lambda _: original,
                                                      reference_symbols={"SPY", "XLK"}, now=NOW)
            self.assertEqual(retry.call_count, 2)
            result = build_themes.build_payload(prices, config, NOW, recent_sessions=tail.strftime("%Y-%m-%d").tolist())
            self.assertEqual(result["asOf"], "2026-12-22")
            self.assertEqual(result["themes"][0]["etf"]["returns"]["d1"], 10.)
            # An interior gap is retained in the common timeline so two days never look like one.
            prices["SPY"] = [x for x in prices["SPY"] if x[0] != "2026-12-21"]
            result = build_themes.build_payload(prices, config, NOW, recent_sessions=tail.strftime("%Y-%m-%d").tolist())
            self.assertIsNone(result["benchmark"]["returns"]["d1"])

    def test_data_status_uses_each_index_actual_date_and_calendar(self):
        required = {"^GSPC": "XNYS", "^DJI": "XNYS", "^IXIC": "XNYS", "^FTSE": "XLON",
                    "^GDAXI": "XETR", "^FCHI": "XPAR"}
        for symbol, cal in required.items():
            source = next(s for s in build_data_status.SOURCES if s.date_field == f"worldIndices.{symbol}.asOf")
            self.assertEqual(source.calendar, cal)
            self.assertEqual(build_data_status.expected_date(source, NOW), "2026-12-22")
            old = {"generatedAt": NOW.isoformat(), "worldIndices": [{"symbol": symbol, "asOf": "2026-12-21"}]}
            result = build_data_status.evaluate(source, old, NOW)
            self.assertEqual((result["status"], result["dataDate"], result["lagTradingDays"]), ("late", "2026-12-21", 1))

    def test_stale_or_nonconsecutive_archive_quote_cannot_skip_chart(self):
        self.assertTrue(benchmark_quote_gap("^GSPC", "2026-12-21", "2026-12-21", NOW))
        self.assertTrue(benchmark_quote_gap("SPY", "2026-12-18", "2026-12-22", NOW))
        self.assertFalse(benchmark_quote_gap("SPY", "2026-12-21", "2026-12-22", NOW))
        self.assertFalse(benchmark_quote_gap("^GSPC", "2026-12-22", "2026-12-22", NOW))
        self.assertFalse(benchmark_quote_gap("MRNA", "2026-12-21", "2026-12-21", NOW))

    def test_sparse_read_only_workflow_inputs_are_bounded_and_cover_target_paths(self):
        paths = list(recent.sparse_patterns(NOW))
        self.assertIn("/index/us/%5EGSPC.json", paths)
        self.assertIn("/us/SPY/2026.csv", paths)
        self.assertNotIn("/us/MRNA/2026.csv", paths)
        self.assertTrue(all("*" not in path for path in paths))
        workflow = (recent.ROOT / ".github/workflows/schedule.yml").read_text()
        self.assertLess(workflow.index("path: .cache/kline-archive"), workflow.index("run: python main.py"))
        self.assertIn("persist-credentials: false", workflow)
