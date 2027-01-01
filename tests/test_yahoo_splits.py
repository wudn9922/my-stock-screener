"""Offline Yahoo chart contract, based on FCHL's verified Nasdaq reverse split."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import build_universe_full as bu
import kline_archive as archive
import universe_cache as uc
import universe_sources as src

# Raw rows from the public archive and 1:200 effective 2026-12-03 from Nasdaq
# Trader ECA2026-888. The surrounding mocked Yahoo envelope is not a live capture.
# https://www.nasdaqtrader.com/TraderNews.aspx?id=ECA2026-888
PRE = ("2026-12-02", .007, .008, .006, .007, 248484800)
POST = ("2026-12-03", 1.34, 1.75, 1.12, 1.48, 4961700)


def stamp(day):
    return int(datetime.fromisoformat(day + "T14:30:00+00:00").timestamp())


def payload(before=PRE, after=POST, *, events=None, symbol="FCHL"):
    rows = (before, after)
    quote = {key: [r[idx] for r in rows]
             for idx, key in enumerate(("open", "high", "low", "close", "volume"), 1)}
    return {"chart": {"error": None, "result": [{
        "meta": {"symbol": symbol, "exchangeTimezoneName": "America/New_York", "dataGranularity": "1d"},
        "timestamp": [stamp(row[0]) for row in rows], "indicators": {"quote": [quote]},
        "events": {"splits": events if events is not None else {"effective": {
            "date": stamp(POST[0]), "numerator": 1, "denominator": 200, "splitRatio": "1:200",
        }}},
    }]}}


class YahooSplitsTest(unittest.TestCase):
    def run_for(self, tmp, source, now=None):
        net = Mock()
        net.chart.return_value = net.chart_period.return_value = source
        job = bu.Run(bu.parse_args(["--markets", "US", "--cache-dir", tmp]), net=net,
                     now=now or datetime(2026, 12, 4, 10, tzinfo=timezone.utc), log=lambda *_: None)
        job.closures = {"us": {}}
        return job

    def test_reverse_split_used_by_universe_and_archive_on_same_daily_source(self):
        with TemporaryDirectory() as tmp:
            job = self.run_for(tmp, payload())
            regular = job.fetch_chart("FCHL", "2y")
            bounded = job.fetch_chart("FCHL", (datetime(2026, 12, 2, tzinfo=timezone.utc), job.now))
            self.assertAlmostEqual(float(regular.Close.iloc[0]), 1.40)
            self.assertAlmostEqual((regular.Close.iloc[-1] / regular.Close.iloc[0] - 1) * 100, 5.7142857)
            rows = archive.frame_rows(bounded)
            self.assertEqual(rows[0], ("2026-12-02", "1.4000", "1.6000", "1.2000", "1.4000", ""))
            self.assertEqual(rows[1], ("2026-12-03", "1.3400", "1.7500", "1.1200", "1.4800", "4961700"))
            self.assertEqual(archive.frame_rows(regular), rows)
            path = uc.bars_path(tmp, "FCHL")
            uc.write_bars(path, regular, now=job.now)
            self.assertEqual(archive.frame_rows(uc.read_bars(path)), rows)

    def test_not_applied_to_already_adjusted_prices_missing_events_or_malformed_events(self):
        bad = {"a": {"date": stamp(POST[0]), "numerator": 1, "denominator": 200, "splitRatio": "1:100"}}
        duplicates = {str(n): {"date": stamp(POST[0]), "numerator": 1, "denominator": n} for n in (100, 200)}
        with TemporaryDirectory() as tmp:
            for doc, first in ((payload(before=(PRE[0], 1.4, 1.6, 1.2, 1.4, 1242424)), 1.4),
                               (payload(events={}), .007), (payload(events=bad), .007),
                               (payload(events=duplicates), .007)):
                self.assertEqual(float(self.run_for(tmp, doc).fetch_raw_chart_once("FCHL", "2y").Close.iloc[0]), first)
            with self.assertRaisesRegex(src.SourceFormatError, "split event identity mismatch"):
                self.run_for(tmp, payload(symbol="OTHER")).fetch_raw_chart_once("FCHL", "2y")

    def test_future_split_does_not_change_prior_prices(self):
        with TemporaryDirectory() as tmp:
            job = self.run_for(tmp, payload(), now=datetime(2026, 12, 3, 15, tzinfo=timezone.utc))
            self.assertEqual(float(job.fetch_raw_chart_once("FCHL", "2y").Close.iloc[0]), .007)

    def test_reverse_split_stale_quote_does_not_bypass_existing_chart_fetch(self):
        calendar = uc.TradingCalendar([PRE[0], POST[0]])
        stale_quoted_reference = {"date": POST[0], "close": POST[4], "previousClose": PRE[4]}
        entry = {"last": PRE[0], "close": PRE[4]}
        self.assertEqual(uc.snapshot_action(entry, stale_quoted_reference, calendar, "US")[0], "adjusted")
        self.assertEqual(uc.snapshot_action(entry, stale_quoted_reference, calendar, "US", check_reference=False)[0], "adjusted")
        self.assertEqual(uc.snapshot_action({**entry, "close": 1.4}, stale_quoted_reference,
                                           calendar, "US", check_reference=False)[0], "append")

    def test_chart_parameters_request_canonical_splits_event_in_both_modes(self):
        with TemporaryDirectory():
            net = bu.Network()
            net.get_json = Mock(return_value={})
            for symbol, expected in (("FCHL", "div,splits"), ("2330.TW", "splits"), ("6488.TWO", "splits")):
                with self.subTest(symbol=symbol):
                    net.get_json.reset_mock()
                    net.chart(symbol, "2y")
                    net.chart_period(symbol, datetime(2026, 12, 2, tzinfo=timezone.utc),
                                     datetime(2026, 12, 4, tzinfo=timezone.utc))
                    events = [c.args[1]["events"] for c in net.get_json.call_args_list]
                    self.assertEqual(events, [expected, expected])
                    for value in events:
                        self.assertEqual(value.split(",").count("splits"), 1)


if __name__ == "__main__":
    unittest.main()
