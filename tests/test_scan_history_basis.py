"""The daily scan computes on one price basis with a full RS window, and never rewrites old CSV rows."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import kline_integrity
import market_scan
import report_metrics
import screener_config

DATES = pd.bdate_range(end="2026-10-20", periods=300)


def prices(dates=DATES, scale=1.0, volume=1_000_000):
    close = pd.Series([100 * 1.001 ** (300 - len(dates) + i) for i in range(len(dates))], index=dates) * scale
    return pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * .99, "Close": close, "Volume": volume})


def batch(frames):
    return pd.concat(frames, axis=1).swaplevel(0, 1, axis=1)


class ScanHistoryBasisTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "data"
        self.data.mkdir()
        self.log = Path(temp.name) / "journal.json"
        for patcher in (patch.object(screener_config, "DATA_DIR", str(self.data)),
                        patch.object(kline_integrity, "LOG_PATH", self.log),
                        patch.dict(report_metrics.ANALYSIS_HISTORY, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save(self, symbol, frame):
        frame.to_csv(self.data / f"{symbol}.csv", index_label="Date")

    def collect(self, frames, downloaded=None):
        output = io.StringIO()
        with patch.object(market_scan, "download_market_data",
                          return_value=batch(frames) if downloaded is None else downloaded), \
             contextlib.redirect_stdout(output):
            result = market_scan.collect_market_frames(list(frames))
        return result, output.getvalue()

    def read(self, symbol):
        return report_metrics.read_price_csv(str(self.data / f"{symbol}.csv"))

    def metrics(self, frame):
        bench = pd.Series([100 * 1.0004 ** i for i in range(300)], index=DATES)
        return report_metrics.compute_stock_metrics(frame, bench)

    def test_short_csv_uses_the_complete_rs_window(self):
        # Flat for its first bars, then rising: dropping the 252-bar return changes the score.
        source = prices()
        source.loc[DATES[:60], ["Open", "High", "Low", "Close"]] *= 2
        self.save("AAA", source.iloc[-251:-1])
        frames, _ = self.collect({"AAA": source})
        self.assertEqual(len(frames["AAA"]), screener_config.MAX_DAYS)
        self.assertEqual(self.metrics(frames["AAA"])["rsScore"], self.metrics(source)["rsScore"])
        self.assertNotEqual(self.metrics(source.iloc[-251:])["rsScore"], self.metrics(source)["rsScore"])
        self.assertEqual(len(pd.read_csv(self.data / "AAA.csv")), 251)  # Permanent rows only gain the new day.

    def test_dividend_adjusted_prefix_is_replaced_for_analysis_only(self):
        source = prices()
        old = source.iloc[-251:-1].copy()
        old.loc[old.index[:120], ["Open", "High", "Low", "Close"]] *= .944
        self.save("HON", old)
        before = (self.data / "HON.csv").read_text().splitlines()
        frames, output = self.collect({"HON": source})
        pd.testing.assert_series_equal(frames["HON"]["Close"], source["Close"].tail(260), check_names=False,
                                       check_freq=False)
        self.assertEqual(self.metrics(frames["HON"])["ytd"], self.metrics(source)["ytd"])
        self.assertIn("改用本次下載 1 檔（HON）", output)
        self.assertEqual((self.data / "HON.csv").read_text().splitlines()[:len(before)], before)
        # The universe reader sees the same basis.
        self.assertEqual(self.read("HON")["Close"].iloc[0], source["Close"].iloc[-260])

    def test_adjusted_block_inside_the_csv_is_replaced_but_a_scale_repair_is_kept(self):
        source = prices()
        for symbol, factor in (("BLOCK", .96), ("SCALE", 10)):
            old = source.iloc[-251:-1].copy()
            old.loc[old.index[100:105], ["Open", "High", "Low", "Close"]] *= factor
            self.save(symbol, old)
        frames, _ = self.collect({"BLOCK": source, "SCALE": source})
        self.assertTrue(frames["BLOCK"].attrs[report_metrics.HISTORY_BASIS_REPLACED])
        self.assertLess(frames["BLOCK"]["Close"].pct_change().abs().max(), .01)
        self.assertFalse(frames["SCALE"].attrs[report_metrics.HISTORY_BASIS_REPLACED])

    def test_split_inside_the_update_window_leaves_no_jump(self):
        source = prices(scale=.5)  # Provider history after a 2:1 split.
        self.save("SPL", prices().iloc[-251:-1])
        frames, _ = self.collect({"SPL": source})
        self.assertLess(frames["SPL"]["Close"].pct_change().abs().max(), .01)

    def test_isolated_repair_and_rounding_keep_the_csv_rows(self):
        source = prices()
        old = source.iloc[-251:-1].round(4)
        old.loc[old.index[0], ["Open", "High", "Low", "Close"]] *= 1.05
        old.loc[old.index[100], ["Open", "High", "Low", "Close"]] *= 1.05
        self.save("FIX", old)
        frames, _ = self.collect({"FIX": source})
        for day in (old.index[0], old.index[100]):
            self.assertAlmostEqual(frames["FIX"].loc[day, "Close"], old.loc[day, "Close"])
        self.assertFalse(frames["FIX"].attrs[report_metrics.HISTORY_BASIS_REPLACED])

    def test_failed_download_keeps_the_csv(self):
        self.save("BAD", prices().iloc[-251:])
        before = (self.data / "BAD.csv").read_bytes()
        with patch.object(market_scan, "download_single_ticker_with_retry", return_value=pd.DataFrame()):
            frames, output = self.collect({"BAD": None}, downloaded=pd.DataFrame())
        self.assertEqual(len(frames["BAD"]), 251)
        self.assertEqual((self.data / "BAD.csv").read_bytes(), before)
        self.assertIn("沿用 CSV 1 檔", output)

    def test_new_listing_keeps_its_short_history(self):
        source = prices(DATES[-80:])
        self.save("NEW", source.iloc[:-1])
        frames, _ = self.collect({"NEW": source})
        self.assertEqual(len(frames["NEW"]), 80)
        self.assertIsNotNone(self.metrics(frames["NEW"])["rsScore"])

    def test_quarantined_later_and_unknown_volume_rows_are_respected(self):
        source = prices()
        source.loc[DATES[45], "Volume"] = float("nan")
        path = str(self.data / "QQQ.csv")
        self.save("QQQ", source.iloc[-251:-1] * [.9, .9, .9, .9, 1])
        report_metrics.register_history(path, source)
        blocked = DATES[60].strftime("%Y-%m-%d")
        with patch.object(kline_integrity, "quarantined_dates", return_value={blocked}):
            frame = self.read("QQQ")
        self.assertNotIn(DATES[60], frame.index)
        self.assertEqual(frame.index[-1], DATES[-2])  # A bar the CSV has not accepted stays out.
        self.assertIn(DATES[45].isoformat(), frame.attrs[report_metrics.UNKNOWN_VOLUME_DATES])

    def test_verified_taiwan_split_view_is_not_replaced(self):
        frame = prices().iloc[-251:]
        path = str(self.data / "1234.TW.csv")
        report_metrics.register_history(path, prices(scale=2))
        self.assertIs(report_metrics.with_history(frame, path, split_adjusted=True), frame)


if __name__ == "__main__":
    unittest.main()
