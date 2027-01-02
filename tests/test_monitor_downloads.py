"""Offline regressions for the history phase of Cloud Run monitoring."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from breakout_alert import market_data_provider as data
from breakout_alert.volume_forecast import trading_calendar


class MonitorDownloads(TestCase):
    def setUp(self):
        self.provider = data.MarketDataProvider()
        self.session = {"US": SimpleNamespace(
            session_type="regular", local_time="2026-12-21T10:30:00-05:00")}
        self.configs = [
            {"ticker": "BRK.B", "market": "US", "ma_list": [1]},
            {"ticker": "BRK-B", "market": "US", "ma_list": [2]},
            {"ticker": "XYZ", "market": "US", "ma_list": [250]},
        ]

    def test_no_usable_quotes_no_history_or_volume_requests(self):
        with patch.object(data.yf, "download") as fetch:
            self.assertEqual(self.provider.build_analytics(
                self.configs, {"XYZ": None}, self.session), {})
            fetch.assert_not_called()

    def test_only_quoted_unique_symbols_and_all_their_periods(self):
        daily = pd.DataFrame({"Close": [11, 13, 90]}, index=pd.to_datetime(
            ["2026-12-17", "2026-12-18", "2026-12-21"]))
        minutes = pd.DataFrame({"Volume": [100, 200]}, index=pd.to_datetime(
            ["2026-12-18 14:30Z", "2026-12-21 14:30Z"]))
        with patch.object(data.yf, "download", side_effect=[daily, minutes]) as fetch:
            result = self.provider.build_analytics(
                self.configs, {"BRK-B": object()}, self.session)
        self.assertEqual(list(result), ["BRK-B"])
        self.assertEqual(result["BRK-B"].ma_values, {"1": 13, "2": 12})
        self.assertEqual(result["BRK-B"].volume_ratio, 2)
        self.assertEqual([c.kwargs["tickers"] for c in fetch.call_args_list],
                         [["BRK-B"], ["BRK-B"]])
        self.assertIs(fetch.call_args_list[1].kwargs["prepost"], False)


    def test_daily_volume_is_reused_and_requires_a_confirmed_close(self):
        daily = pd.DataFrame({"Close": [11, 12, 13, 90], "Volume": [800, 100, 200, 300]}, index=pd.to_datetime(
            ["2026-12-17", "2026-12-18", "2026-12-18", "2026-12-21"]))
        minutes = pd.DataFrame({"Volume": [100, 200]}, index=pd.to_datetime(
            ["2026-12-18 14:30Z", "2026-12-21 14:30Z"]))
        calendar = trading_calendar("US", "2026-12-21")
        closed = calendar["sessions"]["2026-12-21"]["close"]
        meta = {"regularMarketTime": closed, "regularMarketVolume": 300, "regularMarketPrice": 90.0}
        with patch.object(data.yf, "download", side_effect=[daily, minutes]) as fetch:
            with patch.object(data.time, "time", return_value=closed - 1):
                self.provider.build_analytics(self.configs, {"BRK-B": object()}, self.session)
            result = self.provider.get_volume_daily_totals("BRK-B", closed + 60, calendar, meta)
            self.assertEqual(result, {"2026-12-17": 800}) # duplicate day rejected; pre-close snapshot not promoted
            self.assertEqual(fetch.call_count, 2)
        with patch.object(data.yf, "download", side_effect=[daily, minutes]) as fetch:
            with patch.object(data.time, "time", return_value=closed + 60):
                self.provider.build_analytics(self.configs, {"BRK-B": object()}, self.session)
            result = self.provider.get_volume_daily_totals("BRK-B", closed + 60, calendar, meta)
            self.assertEqual(result, {"2026-12-17": 800, "2026-12-21": 300})
            delayed = dict(meta, regularMarketTime=closed + 50)
            self.assertEqual(self.provider.get_volume_daily_totals("BRK-B", closed + 60, calendar, delayed), result)
            for wrong in (dict(meta, regularMarketVolume=299), dict(meta, regularMarketPrice=89.0),
                          dict(meta, postMarketTime=closed), dict(meta, regularMarketTime=closed + 901)):
                self.assertEqual(self.provider.get_volume_daily_totals("BRK-B", closed + 60, calendar, wrong),
                                 {"2026-12-17": 800})
            self.assertEqual(self.provider.get_volume_daily_totals("XYZ", closed + 60, calendar, meta), {})
            self.assertEqual(fetch.call_count, 2)
        self.provider.build_analytics([], {}, {})
        self.assertEqual(self.provider.get_volume_daily_totals("BRK-B", closed + 60, calendar, meta), {})

    def test_bounded_history_downloads_and_batch_timeout(self):
        tickers = [f"S{i}" for i in range(21)]
        configs = [dict(ticker=t, ma_list=[5]) for t in tickers]
        with patch.object(data.yf, "download",
                          side_effect=[TimeoutError(), pd.DataFrame()] * 2) as fetch:
            self.assertEqual(self.provider.get_daily_frames(configs, "TW"), {})
            self.assertEqual(self.provider.get_minute_frames(tickers, "TW"), {})
        calls = [c.kwargs for c in fetch.call_args_list]
        self.assertEqual([c["tickers"] for c in calls], [tickers[:20], tickers[20:]] * 2)
        for c in calls[::2]:
            self.assertGreater(c["threads"], 1)
            self.assertLessEqual(c["threads"], 3)
        for c in calls[1::2]:
            self.assertIs(c["threads"], False)

    def test_out_of_order_responses_keep_symbol_identity(self):
        tickers = ["S0", "S1"]
        configs = [dict(ticker=t, ma_list=[5]) for t in tickers]
        batch = pd.DataFrame([[20, 10]], columns=pd.MultiIndex.from_product(
            [["Close"], ["S1", "S0"]]))
        with patch.object(data.yf, "download", return_value=batch):
            frames = self.provider.get_daily_frames(configs, "TW")
        self.assertEqual([frames[t]["Close"].iloc[0] for t in tickers], [10, 20])


class MonitorHistoryIsolation(TestCase):
    def test_session_cutoff_matches_scalar_dates(self):
        day = pd.Timestamp("2026-11-02").date()
        for market, index in [
            ("TW", pd.to_datetime(["2026-11-01 15:59Z", "2026-11-01 16:00Z", None])),
            ("US", pd.to_datetime(["2026-11-02 04:59Z", "2026-11-02 05:00Z", None])),
            ("US", pd.to_datetime(["2026-10-30", "2026-10-30", "2026-11-02", None])),
            ("TW", pd.Index(["2026-10-30", "not a date", "2026-11-02"])),
        ]:
            with self.subTest(market=market, index=index):
                bars = pd.DataFrame({"Close": range(10, 10 + len(index))}, index=index)
                positions = []
                for i, stamp in enumerate(index):
                    try:
                        local = data.get_timestamp_local_date(stamp, market)
                    except ValueError:
                        continue
                    if local and local < day:
                        positions.append(i)
                self.assertIn(0, positions)
                pd.testing.assert_series_equal(
                    data.clean_daily_close_series(bars, market, day),
                    bars["Close"].iloc[positions],
                )

    def test_symbol_edits_leave_source_unchanged_for_both_column_orders_and_flat(self):
        for columns in (
            pd.MultiIndex.from_product([["Close"], ["A", "B"]]),
            pd.MultiIndex.from_product([["A", "B"], ["Close"]]),
            pd.Index(["Close", "Volume"]),
        ):
            batch = pd.DataFrame([[13, 17]], columns=columns)
            saved = batch.copy()
            selected = data.extract_yfinance_ticker(batch, "A")
            self.assertEqual(selected["Close"].iloc[0], 13)
            selected.iloc[0, 0] = 99
            pd.testing.assert_frame_equal(batch, saved)
