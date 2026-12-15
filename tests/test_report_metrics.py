"""
F2 screener metrics: report_metrics.py and the main.py report plumbing.

Run: python3 -m unittest discover -s tests
Synthetic prices only; downloaders are injected or replaced by fixtures.
"""
import json
import os
import tempfile
import unittest

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)

import index_history  # noqa: E402
import market_scan  # noqa: E402
import report_json  # noqa: E402
import report_metrics  # noqa: E402
import report_universe  # noqa: E402
import screener_config  # noqa: E402

UNIVERSE_FIELDS = [
    "symbol", "name", "close", "changePct", "volume", "r5", "r21", "r63",
    "ma20", "ma50", "ma200", "ema20", "ma20Slope5", "trend", "hi52", "fromHi52", "hiBars",
    "rs21", "rs63", "rsRank", "volVsPrev", "turnover20", "asOf", "volumeAvg20",
    "rsScore", "atrPct", "range20", "r126", "ytd",
]


def make_prices(closes, volumes=None, highs=None, end="2026-10-09", lows=None):
    closes = [float(value) for value in closes]
    index = pd.bdate_range(end=end, periods=len(closes))
    volumes = volumes if volumes is not None else [1000.0] * len(closes)
    highs = highs if highs is not None else closes
    lows = lows if lows is not None else closes
    return pd.DataFrame(
        {
            "Open": closes,
            "High": [float(value) for value in highs],
            "Low": [float(value) for value in lows],
            "Close": closes,
            "Volume": [float(value) for value in volumes],
        },
        index=index,
    )


def geometric(start, ratio, count):
    return [start * ratio ** i for i in range(count)]


def bench_series(closes, end="2026-10-09"):
    return pd.Series(
        [float(value) for value in closes],
        index=pd.bdate_range(end=end, periods=len(closes)),
    )


def write_csv(directory, symbol, df):
    df = df.copy()
    df.index.name = "Date"
    df.to_csv(os.path.join(directory, f"{symbol}.csv"))


def strict_json(value):
    return json.loads(json.dumps(value, allow_nan=False))


class ComputeStockMetricsTest(unittest.TestCase):
    def test_industry_long_returns(self):
        frame = make_prices(range(1, 301))
        metrics = report_metrics.compute_stock_metrics(frame)
        self.assertAlmostEqual(metrics["r126"], round((300 / 174 - 1) * 100, 2))
        prior = frame.loc[frame.index.year == 2025, "Close"].iloc[-1]
        self.assertAlmostEqual(metrics["ytd"], round((300 / prior - 1) * 100, 2))

    def test_tw_trade_statistics_exclude_only_observed_flat_zero_and_keep_missing_unknown(self):
        df = make_prices([100] * 24, volumes=[1000] * 24, highs=[102] * 24, lows=[98] * 24)
        no_trade = df.index[[5, 16, 23]]
        df.loc[no_trade, ["High", "Low", "Volume"]] = [100, 100, 0]
        real = df.drop(index=no_trade)
        tw = report_metrics.compute_stock_metrics(df, market="TW")
        control = report_metrics.compute_stock_metrics(real, market="TW")
        self.assertEqual(tw["bars"], len(df))
        self.assertEqual(tw["volumeAvg20"], 1000)
        self.assertIsNone(tw["volVsPrev"])
        for field in ("atrPct", "range20", "turnover20"):
            self.assertEqual(tw[field], control[field], field)
        self.assertLess(report_metrics.compute_stock_metrics(df)["volumeAvg20"], 1000)
        df.loc[no_trade[1], "Volume"] = float("nan")
        self.assertIsNone(report_metrics.compute_stock_metrics(df, market="TW")["volumeAvg20"])
        self.assertIsNone(report_metrics.compute_stock_metrics(df, market="TW")["turnover20"])

    def test_rising_stock(self):
        df = make_prices(geometric(100, 1.01, 260))
        metrics = report_metrics.compute_stock_metrics(df, None, "SPY")

        self.assertEqual(metrics["bars"], 260)
        self.assertAlmostEqual(metrics["r5"], round((1.01 ** 5 - 1) * 100, 2))
        self.assertAlmostEqual(metrics["r21"], round((1.01 ** 21 - 1) * 100, 2))
        self.assertAlmostEqual(metrics["r63"], round((1.01 ** 63 - 1) * 100, 2))

        close = df["Close"]
        for window in (20, 50, 200):
            expected = round((close.iloc[-1] / close.tail(window).mean() - 1) * 100, 2)
            self.assertAlmostEqual(metrics["ma"][str(window)], expected)
        self.assertTrue(0 < metrics["ma"]["20"] < metrics["ma"]["50"] < metrics["ma"]["200"])

        ma20_now = close.tail(20).mean()
        ma20_prev = close.iloc[-25:-5].mean()
        self.assertAlmostEqual(metrics["ma20Slope5"], round((ma20_now / ma20_prev - 1) * 100, 2))
        self.assertEqual(metrics["trend"], "up")
        self.assertEqual(metrics["hiBars"], 252)
        self.assertAlmostEqual(metrics["hi52"], round(close.iloc[-1], 2))
        self.assertEqual(metrics["fromHi52"], 0)
        self.assertEqual(metrics["rsBench"], "SPY")
        self.assertIsNone(metrics["rs21"])
        self.assertIsNone(metrics["rsRank"])
        self.assertEqual(metrics["volVsPrev"], 1.0)
        self.assertNotIn("volRatio", metrics)
        # EMA20 reacts faster than SMA20, so a steady riser sits closer to its EMA
        self.assertGreater(metrics["ema20"], 0)
        self.assertLess(metrics["ema20"], metrics["ma"]["20"])
        self.assertEqual(
            metrics["turnover20"],
            round(float((df["Close"] * df["Volume"]).tail(20).mean())),
        )

    def test_flat_stock(self):
        metrics = report_metrics.compute_stock_metrics(make_prices([50] * 120), None, "^TWII")

        self.assertEqual(metrics["r5"], 0)
        self.assertEqual(metrics["ma"]["20"], 0)
        self.assertEqual(metrics["ma"]["50"], 0)
        self.assertIsNone(metrics["ma"]["200"])
        self.assertEqual(metrics["ma20Slope5"], 0)
        self.assertEqual(metrics["trend"], "mixed")
        self.assertEqual(metrics["fromHi52"], 0)
        self.assertEqual(metrics["hiBars"], 120)
        self.assertEqual(metrics["rsBench"], "^TWII")

    def test_falling_stock(self):
        closes = geometric(200, 0.99, 300)
        df = make_prices(closes)
        metrics = report_metrics.compute_stock_metrics(df, None, "SPY")

        self.assertEqual(metrics["trend"], "down")
        self.assertLess(metrics["ma20Slope5"], 0)
        # 52-week window = last 252 bars; the high is the first close in that window
        window_high = closes[-252]
        self.assertAlmostEqual(metrics["hi52"], round(window_high, 2))
        self.assertAlmostEqual(
            metrics["fromHi52"], round((closes[-1] / window_high - 1) * 100, 2)
        )
        self.assertLess(metrics["fromHi52"], 0)

    def test_hi52_uses_high_column(self):
        closes = [100.0] * 60
        highs = [101.0] * 60
        highs[10] = 130.0
        metrics = report_metrics.compute_stock_metrics(
            make_prices(closes, highs=highs), None, "SPY"
        )
        self.assertEqual(metrics["hi52"], 130.0)
        self.assertAlmostEqual(metrics["fromHi52"], round((100 / 130 - 1) * 100, 2))

    def test_ema20_hand_calculated(self):
        # 19 flat closes of 10 then 20: EMA = 10 + (20 - 10) * 2/21 = 10.952381
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10] * 19 + [20]), None, "SPY"
        )
        self.assertEqual(metrics["ema20"], 82.61)  # (20 / 10.952381 - 1) * 100
        # the SMA distance is a different number: (20 / 10.5 - 1) * 100
        self.assertEqual(metrics["ma"]["20"], 90.48)

    def test_ema20_matches_recursion(self):
        closes = [100 + (i % 7) * 3 - i * 0.5 for i in range(60)]
        alpha = 2 / 21
        ema = closes[0]
        for value in closes[1:]:
            ema = alpha * value + (1 - alpha) * ema
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), None, "SPY")
        self.assertAlmostEqual(metrics["ema20"], round((closes[-1] / ema - 1) * 100, 2))

    def test_ema20_flat_and_insufficient_history(self):
        flat = report_metrics.compute_stock_metrics(make_prices([50] * 30), None, "SPY")
        self.assertEqual(flat["ema20"], 0)
        short = report_metrics.compute_stock_metrics(make_prices([50] * 19), None, "SPY")
        self.assertIsNone(short["ema20"])
        strict_json(short)

    def test_vol_vs_prev_uses_previous_session_only(self):
        # Only yesterday matters: 20-day history of 1000 does not dilute the 4000 day
        volumes = [1000.0] * 38 + [4000.0, 6000.0]
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10] * 40, volumes=volumes), None, "SPY"
        )
        self.assertEqual(metrics["volVsPrev"], 1.5)

    def test_average_volume_uses_exactly_latest_twenty_sessions(self):
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10] * 30, volumes=[50000.0] * 10 + [1000.0] * 19 + [3000.0]),
            None, "SPY",
        )
        self.assertEqual(metrics["volumeAvg20"], 1100.0)
        self.assertEqual(metrics["turnover20"], 11000)
        short = report_metrics.compute_stock_metrics(make_prices([10] * 19), None, "SPY")
        self.assertIsNone(short["volumeAvg20"])
        self.assertIsNone(short["turnover20"])
        zero_day = report_metrics.compute_stock_metrics(
            make_prices([10] * 20, volumes=[1000.0] * 19 + [0.0]), None, "SPY",
        )
        self.assertEqual(zero_day["volumeAvg20"], 950.0)
        self.assertEqual(zero_day["turnover20"], 9500)
        all_zero = report_metrics.compute_stock_metrics(make_prices([10] * 20, volumes=[0.0] * 20))
        self.assertEqual(all_zero["turnover20"], 0)

    def test_average_volume_rejects_unknown_volume_without_confusing_real_zero(self):
        for missing in (None, float("nan"), float("inf"), float("-inf"), -1):
            with self.subTest(missing=missing):
                frame = make_prices([10] * 20)
                frame.iloc[-1, frame.columns.get_loc("Volume")] = missing
                self.assertIsNone(report_metrics.compute_stock_metrics(frame)["volumeAvg20"])
                self.assertIsNone(report_metrics.compute_stock_metrics(frame)["turnover20"])
                # The report/universe pipeline may clean a frame before computing metrics.
                cleaned = report_metrics.clean_prices(frame)
                self.assertIsNone(report_metrics.compute_stock_metrics(cleaned)["volumeAvg20"])
                self.assertIsNone(report_metrics.compute_stock_metrics(cleaned)["turnover20"])
        old_gap = make_prices([10] * 21, volumes=[float("nan")] + [1000.0] * 20)
        self.assertEqual(report_metrics.compute_stock_metrics(old_gap)["volumeAvg20"], 1000.0)
        self.assertEqual(report_metrics.compute_stock_metrics(old_gap)["turnover20"], 10000)

    def test_turnover_rejects_unknown_volume_at_start_of_twenty_bar_window(self):
        frame = make_prices([10] * 30)
        frame.attrs[report_metrics.UNKNOWN_VOLUME_DATES] = (frame.index[-20].isoformat(),)
        self.assertIsNone(report_metrics.compute_stock_metrics(frame)["turnover20"])

    def test_average_volume_csv_roundtrip_preserves_unknown_volume(self):
        frame = make_prices([10] * 20, volumes=[1000.0] * 19 + [float("nan")])
        with tempfile.TemporaryDirectory() as directory:
            write_csv(directory, "TEST", frame)
            loaded = report_metrics.read_price_csv(os.path.join(directory, "TEST.csv"))
            self.assertIsNone(report_metrics.compute_stock_metrics(loaded)["volumeAvg20"])
            self.assertIsNone(report_metrics.compute_stock_metrics(loaded)["turnover20"])

    def test_vol_vs_prev_spike_and_drop(self):
        spike = report_metrics.compute_stock_metrics(
            make_prices([10] * 41, volumes=[1000.0] * 40 + [3000.0]), None, "SPY"
        )
        self.assertEqual(spike["volVsPrev"], 3.0)
        low = report_metrics.compute_stock_metrics(
            make_prices([10] * 31, volumes=[2000.0] * 30 + [500.0]), None, "SPY"
        )
        self.assertEqual(low["volVsPrev"], 0.25)

    def test_vol_vs_prev_works_with_two_bars(self):
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10, 10], volumes=[800.0, 1200.0]), None, "SPY"
        )
        self.assertEqual(metrics["volVsPrev"], 1.5)

    def test_zero_previous_volume_gives_none(self):
        volumes = [0.0] * 30 + [500.0]
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10] * 31, volumes=volumes), None, "SPY"
        )
        self.assertIsNone(metrics["volVsPrev"])

    def test_last_bar_without_volume_gives_none(self):
        for last in (0.0, float("nan")):
            volumes = [1000.0] * 30 + [last]
            metrics = report_metrics.compute_stock_metrics(
                make_prices([10] * 31, volumes=volumes), None, "SPY"
            )
            self.assertIsNone(metrics["volVsPrev"], last)

    def test_missing_previous_volume_gives_none(self):
        volumes = [1000.0] * 29 + [float("nan"), 500.0]
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10] * 31, volumes=volumes), None, "SPY"
        )
        self.assertIsNone(metrics["volVsPrev"])

    def test_short_history(self):
        metrics = report_metrics.compute_stock_metrics(
            make_prices(geometric(10, 1.01, 30)), bench_series([100] * 30), "SPY"
        )
        self.assertEqual(metrics["bars"], 30)
        self.assertIsNotNone(metrics["r21"])
        self.assertIsNone(metrics["r63"])
        self.assertIsNotNone(metrics["ma"]["20"])
        self.assertIsNotNone(metrics["ema20"])
        self.assertIsNone(metrics["ma"]["50"])
        self.assertIsNone(metrics["ma"]["200"])
        self.assertIsNotNone(metrics["ma20Slope5"])
        self.assertIsNone(metrics["trend"])  # MA50 not available
        self.assertEqual(metrics["hiBars"], 30)
        self.assertIsNotNone(metrics["rs21"])
        self.assertIsNone(metrics["rs63"])
        strict_json(metrics)

    def test_single_bar_and_empty(self):
        metrics = report_metrics.compute_stock_metrics(make_prices([10]), None, "SPY")
        self.assertEqual(metrics["bars"], 1)
        self.assertEqual(metrics["hiBars"], 1)
        for key in ("r5", "r21", "r63", "ma20Slope5", "trend", "ema20", "volVsPrev", "turnover20", "volumeAvg20",
                    "rsScore", "atrPct", "range20"):
            self.assertIsNone(metrics[key], key)
        self.assertEqual(metrics["ma"], {"20": None, "50": None, "200": None})
        strict_json(metrics)

        self.assertIsNone(report_metrics.compute_stock_metrics(pd.DataFrame(), None, "SPY"))
        self.assertIsNone(report_metrics.compute_stock_metrics(None, None, "SPY"))

    def test_nan_and_bad_rows_never_leak(self):
        df = make_prices(geometric(10, 1.01, 80))
        df.iloc[5, df.columns.get_loc("Close")] = float("nan")
        df.iloc[6, df.columns.get_loc("Volume")] = float("nan")
        df.iloc[7, df.columns.get_loc("High")] = float("inf")
        metrics = report_metrics.compute_stock_metrics(df, None, "SPY")
        self.assertEqual(metrics["bars"], 78)  # NaN close row and inf high row dropped
        strict_json(metrics)

    def test_zero_close_is_safe(self):
        closes = [10.0] * 70
        closes[-64] = 0.0
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), None, "SPY")
        strict_json(metrics)
        # A non-positive close is bad data: the row is dropped instead of dividing by zero
        self.assertEqual(metrics["bars"], 69)
        self.assertEqual(metrics["r63"], 0)

    def test_relative_strength(self):
        stock = [100.0] * 100
        stock[-1] = 110.0
        bench = [400.0] * 100
        bench[-1] = 420.0
        metrics = report_metrics.compute_stock_metrics(
            make_prices(stock), bench_series(bench), "SPY"
        )
        self.assertAlmostEqual(metrics["rs21"], round((1.10 / 1.05 - 1) * 100, 2))
        self.assertAlmostEqual(metrics["rs63"], round((1.10 / 1.05 - 1) * 100, 2))

    def test_relative_strength_aligns_by_date(self):
        # Benchmark misses the stock's last session: use the latest benchmark close on/before it
        stock = make_prices([100.0] * 99 + [120.0])
        bench = bench_series([200.0] * 98 + [210.0], end=stock.index[-2])
        metrics = report_metrics.compute_stock_metrics(stock, bench, "^TWII")
        self.assertAlmostEqual(metrics["rs21"], round((1.20 / 1.05 - 1) * 100, 2))

    def test_stale_benchmark_gives_none(self):
        stock = make_prices([100.0] * 100)
        bench = bench_series([200.0] * 100, end="2026-08-01")
        metrics = report_metrics.compute_stock_metrics(stock, bench, "SPY")
        self.assertIsNone(metrics["rs21"])
        self.assertIsNone(metrics["rs63"])


class RsScoreTest(unittest.TestCase):
    """rsScore：63／126／189／252 根相對報酬 40／20／20／20% 加權，缺的期間依可用期間重新分配權重。"""

    @staticmethod
    def steps(count, moves):
        # moves：{距最後一根的根數: 從該根起的收盤}，其餘維持前值；回傳由舊到新的收盤
        closes = []
        value = 100.0
        for offset in range(count - 1, -1, -1):
            value = moves.get(offset, value)
            closes.append(value)
        return closes

    def test_weighted_blend_of_four_horizons(self):
        # 個股在 252／189／126／63 根前之後各漲一次，基準不動：各期間相對報酬可手算
        closes = self.steps(300, {251: 110.0, 188: 121.0, 125: 133.1, 62: 146.41})
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), bench_series([50.0] * 300), "SPY")
        relative = {63: 10.0, 126: 21.0, 189: 33.1, 252: 46.41}
        expected = 0.4 * relative[63] + 0.2 * (relative[126] + relative[189] + relative[252])
        self.assertAlmostEqual(metrics["rsScore"], round(expected, 2))
        self.assertAlmostEqual(metrics["rs63"], 10.0)

    def test_benchmark_moves_are_removed_per_horizon(self):
        closes = self.steps(300, {62: 120.0})
        # 基準 100 → 252 根前之後 90 → 63 根前之後 99：63／126／189 根基準 +10%，252 根基準 −1%
        bench = self.steps(300, {251: 90.0, 62: 99.0})
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), bench_series(bench), "SPY")
        rel_mid = (1.20 / 1.10 - 1) * 100
        rel252 = (1.20 / 0.99 - 1) * 100
        self.assertAlmostEqual(metrics["rs63"], round(rel_mid, 2))
        self.assertAlmostEqual(metrics["rsScore"], round(0.8 * rel_mid + 0.2 * rel252, 2))

    def test_short_history_renormalises_weights(self):
        # 150 根：只有 63 與 126 根可用 → 權重 0.4 : 0.2 重新分配為 2/3 : 1/3
        closes = self.steps(150, {125: 110.0, 62: 132.0})
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), bench_series([50.0] * 300), "SPY")
        expected = (0.4 * 20.0 + 0.2 * 32.0) / 0.6
        self.assertAlmostEqual(metrics["rsScore"], round(expected, 2))

    def test_only_63_bar_horizon_equals_rs63(self):
        closes = self.steps(100, {62: 115.0})
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), bench_series([50.0] * 300), "SPY")
        self.assertAlmostEqual(metrics["rsScore"], metrics["rs63"])
        self.assertAlmostEqual(metrics["rsScore"], 15.0)

    def test_benchmark_without_long_history_renormalises(self):
        # 個股有 300 根，基準只有 100 根：126 根以上的期間基準不足 → 只用 63 根
        closes = self.steps(300, {251: 50.0, 62: 115.0})
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), bench_series([50.0] * 100), "SPY")
        self.assertAlmostEqual(metrics["rsScore"], metrics["rs63"])

    def test_needs_the_63_bar_horizon(self):
        metrics = report_metrics.compute_stock_metrics(
            make_prices([100.0] * 60), bench_series([50.0] * 300), "SPY"
        )
        self.assertIsNone(metrics["rs63"])
        self.assertIsNone(metrics["rsScore"])
        no_bench = report_metrics.compute_stock_metrics(make_prices([100.0] * 300), None, "SPY")
        self.assertIsNone(no_bench["rsScore"])
        self.assertIsNone(report_metrics.rs_score_from_relatives({63: None, 126: 5.0}))
        self.assertAlmostEqual(report_metrics.rs_score_from_relatives({63: 3.0, 252: 9.0}), (0.4 * 3 + 0.2 * 9) / 0.6)


class TrendAndVolatilityTest(unittest.TestCase):
    def test_uptrend_requires_close_above_ma200_when_available(self):
        # 長期下跌後近期反彈：收盤 > MA20 > MA50 且 MA20 上彎，但仍低於 MA200 → mixed
        closes = geometric(300, 0.995, 220) + geometric(300 * 0.995 ** 219, 1.004, 60)
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), None, "SPY")
        self.assertGreater(metrics["ma"]["20"], 0)
        self.assertGreater(metrics["ma"]["50"], metrics["ma"]["20"])
        self.assertGreater(metrics["ma20Slope5"], 0)
        self.assertLess(metrics["ma"]["200"], 0)
        self.assertEqual(metrics["trend"], "mixed")
        # 同一段反彈但歷史不足 200 根（沒有 MA200）：維持原規則 → up
        short = report_metrics.compute_stock_metrics(make_prices(closes[-150:]), None, "SPY")
        self.assertIsNone(short["ma"]["200"])
        self.assertEqual(short["trend"], "up")

    def test_downtrend_requires_close_below_ma200_when_available(self):
        closes = geometric(100, 1.005, 220) + geometric(100 * 1.005 ** 219, 0.996, 60)
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), None, "SPY")
        self.assertLess(metrics["ma20Slope5"], 0)
        self.assertLess(metrics["ma"]["50"], metrics["ma"]["20"])
        self.assertLess(metrics["ma"]["20"], 0)
        self.assertGreater(metrics["ma"]["200"], 0)
        self.assertEqual(metrics["trend"], "mixed")
        short = report_metrics.compute_stock_metrics(make_prices(closes[-150:]), None, "SPY")
        self.assertIsNone(short["ma"]["200"])
        self.assertEqual(short["trend"], "down")

    def test_steady_trends_keep_their_labels(self):
        rising = report_metrics.compute_stock_metrics(make_prices(geometric(100, 1.01, 260)), None, "SPY")
        falling = report_metrics.compute_stock_metrics(make_prices(geometric(200, 0.99, 260)), None, "SPY")
        self.assertEqual((rising["trend"], falling["trend"]), ("up", "down"))

    def test_atr_pct_wilder_hand_calculated(self):
        # 16 根：前 14 個真實區間平均為初始 ATR，第 15 個以 Wilder 平滑
        closes = [10.0 + 0.1 * i for i in range(16)]
        highs = [value + 0.5 for value in closes]
        lows = [value - 0.5 for value in closes]
        highs[-1] = closes[-1] + 2.0  # 最後一根真實區間 = 高 − 低 = 2.5
        true_ranges = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
                       for i in range(1, 16)]
        atr = sum(true_ranges[:14]) / 14
        atr = (atr * 13 + true_ranges[14]) / 14
        metrics = report_metrics.compute_stock_metrics(make_prices(closes, highs=highs, lows=lows), None, "SPY")
        self.assertAlmostEqual(metrics["atrPct"], round(atr / closes[-1] * 100, 2))
        self.assertAlmostEqual(report_metrics.wilder_atr(highs, lows, closes), atr)

    def test_atr_uses_gaps_from_previous_close(self):
        # 高 = 低 = 收：只有最後一根的跳空形成真實區間
        metrics = report_metrics.compute_stock_metrics(make_prices([10.0] * 14 + [12.0]), None, "SPY")
        self.assertAlmostEqual(metrics["atrPct"], round(2.0 / 14 / 12.0 * 100, 2))

    def test_atr_needs_fifteen_bars(self):
        metrics = report_metrics.compute_stock_metrics(
            make_prices([10.0] * 14, highs=[11.0] * 14, lows=[9.0] * 14), None, "SPY"
        )
        self.assertIsNone(metrics["atrPct"])
        self.assertIsNone(report_metrics.wilder_atr([1.0] * 14, [1.0] * 14, [1.0] * 14))

    def test_range20_uses_last_twenty_highs_and_lows(self):
        closes = [10.0] * 30
        highs = [10.5] * 30
        lows = [9.5] * 30
        highs[5] = 50.0  # 近 20 根以外，不算
        lows[5] = 1.0
        highs[-3] = 12.0
        lows[-10] = 8.0
        metrics = report_metrics.compute_stock_metrics(make_prices(closes, highs=highs, lows=lows), None, "SPY")
        self.assertAlmostEqual(metrics["range20"], round((12.0 - 8.0) / 8.0 * 100, 2))

    def test_range20_needs_twenty_bars(self):
        self.assertIsNone(report_metrics.compute_stock_metrics(make_prices([10.0] * 19), None, "SPY")["range20"])
        self.assertEqual(report_metrics.compute_stock_metrics(make_prices([10.0] * 20), None, "SPY")["range20"], 0)

    def test_ma20_slope5_helper_matches_metric(self):
        closes = geometric(100, 1.003, 40)
        metrics = report_metrics.compute_stock_metrics(make_prices(closes), None, "SPY")
        self.assertAlmostEqual(round(report_metrics.ma20_slope5(closes), 2), metrics["ma20Slope5"])
        self.assertIsNone(report_metrics.ma20_slope5(closes[:24]))


class RsRankTest(unittest.TestCase):
    def test_percentile_ranks(self):
        rows = [{"rs63": float(value)} for value in range(11)] + [{"rs63": None}]
        distribution = report_metrics.assign_rs_rank(rows)

        self.assertEqual(distribution, [float(value) for value in range(11)])
        ranks = [row["rsRank"] for row in rows]
        self.assertIsNone(ranks[-1])
        self.assertEqual(ranks[0], 5)   # (0 + 0.5) / 11
        self.assertEqual(ranks[5], 50)
        self.assertEqual(ranks[10], 95)
        self.assertEqual(ranks[:-1], sorted(ranks[:-1]))
        for rank in ranks[:-1]:
            self.assertTrue(1 <= rank <= 99)

    def test_ties_share_rank(self):
        rows = [{"rs63": 1.0} for _ in range(12)]
        report_metrics.assign_rs_rank(rows)
        self.assertEqual({row["rsRank"] for row in rows}, {50})

    def test_small_population_gets_no_rank(self):
        rows = [{"rs63": 1.0}, {"rs63": 2.0}]
        report_metrics.assign_rs_rank(rows)
        self.assertEqual([row["rsRank"] for row in rows], [None, None])

    def test_ranks_by_rs_score_when_present(self):
        # rsScore 與 rs63 排序相反：目前的指標以 rsScore 排名
        rows = [{"rsScore": float(value), "rs63": float(-value)} for value in range(11)]
        distribution = report_metrics.assign_rs_rank(rows)
        self.assertEqual(distribution, [float(value) for value in range(11)])
        self.assertEqual(rows[10]["rsRank"], 95)
        self.assertEqual(report_metrics.rs_rank_field(rows), "rsScore")

    def test_rows_without_rs_score_rank_by_rs63(self):
        # 舊資料（沒有 rsScore）整批改用 rs63，不混用
        rows = [{"rsScore": float(value), "rs63": float(-value)} for value in range(10)] + [{"rs63": 50.0}]
        self.assertEqual(report_metrics.rs_rank_field(rows), "rs63")
        report_metrics.assign_rs_rank(rows)
        self.assertEqual(rows[-1]["rsRank"], 95)
        self.assertEqual(rows[0]["rsRank"], 86)

    def test_rank_from_distribution(self):
        distribution = [float(value) for value in range(20)]
        self.assertEqual(report_metrics.rs_rank_from_distribution(100.0, distribution), 99)
        self.assertEqual(report_metrics.rs_rank_from_distribution(-100.0, distribution), 1)
        self.assertEqual(report_metrics.rs_rank_from_distribution(9.5, distribution), 50)
        self.assertIsNone(report_metrics.rs_rank_from_distribution(None, distribution))
        self.assertIsNone(report_metrics.rs_rank_from_distribution(1.0, [1.0]))


class LoadBenchmarkTest(unittest.TestCase):
    def test_uses_cache_when_long_enough(self):
        cache = make_prices(geometric(100, 1.001, report_metrics.BENCH_RS_BARS))

        def downloader(symbol):
            raise AssertionError("should not download")

        close = report_metrics.load_benchmark("^TWII", cache_df=cache, downloader=downloader)
        self.assertEqual(len(close), report_metrics.BENCH_RS_BARS)
        self.assertAlmostEqual(close.iloc[-1], cache["Close"].iloc[-1])

    def test_downloads_when_cache_missing_or_short(self):
        calls = []

        def downloader(symbol):
            calls.append(symbol)
            frame = make_prices(geometric(400, 1.001, 200))
            frame.columns = pd.MultiIndex.from_product([frame.columns, [symbol]])
            return frame

        close = report_metrics.load_benchmark(
            "SPY", cache_df=make_prices([1] * 10), downloader=downloader
        )
        self.assertEqual(calls, ["SPY"])
        # 快取不足 252 根＋餘裕（RS 綜合分數最長期間）也改為下載；下載期間 2 年涵蓋
        report_metrics.load_benchmark(
            "SPY", cache_df=make_prices([1] * (report_metrics.BENCH_RS_BARS - 1)), downloader=downloader
        )
        self.assertEqual(calls, ["SPY", "SPY"])
        self.assertGreater(report_metrics.BENCH_RS_BARS, 252)
        self.assertEqual(report_metrics.BENCH_DOWNLOAD_PERIOD, "2y")
        self.assertEqual(len(close), 200)
        self.assertIsInstance(close, pd.Series)

    def test_download_failure_returns_none(self):
        def downloader(symbol):
            raise RuntimeError("offline")

        self.assertIsNone(report_metrics.load_benchmark("SPY", downloader=downloader))

        def empty(symbol):
            return pd.DataFrame()

        self.assertIsNone(report_metrics.load_benchmark("SPY", downloader=empty))


class UniverseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        # 12 TW stocks with increasing momentum, one stale CSV, one listed without CSV
        for i in range(12):
            write_csv(
                self.dir, f"{1101 + i}.TW",
                make_prices(geometric(50, 1 + i * 0.001, 260), volumes=[2e6] * 260),
            )
        write_csv(self.dir, "9999.TW", make_prices([10] * 100, end="2026-08-01"))
        write_csv(self.dir, "AAPL", make_prices(geometric(200, 1.002, 260)))
        # 120 根只有 63 根期間：63 根相對報酬要遠高於名單內最強股票的綜合分數
        write_csv(self.dir, "CUSTOM.TWO", make_prices(geometric(30, 1.05, 120)))
        self.tw_bench = {"symbol": "^TWII", "close": bench_series([100.0] * 300)}
        self.us_bench = {"symbol": "SPY", "close": None}
        self.tw_tickers = [f"{1101 + i}.TW" for i in range(12)] + ["9999.TW", "0000.TW"]

    def tearDown(self):
        self.tmp.cleanup()

    def build(self):
        tw = report_metrics.build_universe(
            self.tw_tickers, "TW", self.dir, self.tw_bench,
            name_fn=lambda symbol: f"N{symbol[:4]}",
        )
        us = report_metrics.build_universe(["AAPL", "MSFT"], "US", self.dir, self.us_bench)
        return {"TW": tw, "US": us}

    def test_build_universe(self):
        universes = self.build()
        tw = universes["TW"]
        self.assertEqual(tw["benchmark"], "^TWII")
        self.assertEqual(tw["asOf"], "2026-10-09")
        symbols = [record["symbol"] for record in tw["records"]]
        self.assertEqual(len(symbols), 12)
        self.assertNotIn("9999.TW", symbols)  # stale
        self.assertNotIn("0000.TW", symbols)  # no CSV
        first = tw["records"][0]
        self.assertEqual(first["name"], "N1101")
        self.assertEqual(first["volume"], 2000000)
        self.assertIsNotNone(first["metrics"]["rsRank"])
        ranks = [record["metrics"]["rsRank"] for record in tw["records"]]
        self.assertEqual(ranks, sorted(ranks))
        self.assertGreater(ranks[-1], ranks[0])

        us = universes["US"]
        self.assertEqual(us["benchmark"], "SPY")
        self.assertEqual([record["symbol"] for record in us["records"]], ["AAPL"])
        self.assertEqual(us["records"][0]["name"], "")
        self.assertIsNone(us["records"][0]["metrics"]["rs63"])

    def test_payload_fields_and_strict_json(self):
        payload = report_metrics.build_universe_payload(
            self.build(), generated_at="2026-10-09T10:00:00+00:00", report_date="2026-10-09"
        )
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["fields"], UNIVERSE_FIELDS)
        self.assertEqual(payload["reportDate"], "2026-10-09")
        self.assertEqual(set(payload["markets"]), {"TW", "US"})
        tw = payload["markets"]["TW"]
        self.assertEqual(tw["benchmark"], "^TWII")
        self.assertEqual(tw["universe"], "台股上市／上櫃資料名單（收集不限股數；LINE 全市場潛伏清單另需當日成交≥100萬股、MA20上彎）")
        self.assertEqual(payload["markets"]["US"]["universe"], "S&P 500 成分股")
        self.assertEqual(tw["scope"], "liquid")
        self.assertEqual(payload["markets"]["US"]["benchmark"], "SPY")
        for row in tw["rows"]:
            self.assertEqual(len(row), len(UNIVERSE_FIELDS))
        row = dict(zip(UNIVERSE_FIELDS, tw["rows"][0], strict=False))
        self.assertEqual(row["symbol"], "1101.TW")
        self.assertEqual(row["hiBars"], 252)
        self.assertEqual(row["volumeAvg20"], 2000000)
        self.assertIn(row["trend"], ("up", "down", "mixed"))
        strict_json(payload)

        with tempfile.TemporaryDirectory() as out:
            path = report_metrics.write_universe_json(payload, out)
            self.assertEqual(os.path.basename(path), "universe.json")
            with open(path, encoding="utf-8") as file:
                self.assertEqual(json.load(file), strict_json(payload))

    def test_payload_with_missing_market(self):
        universes = self.build()
        payload = report_metrics.build_universe_payload({"TW": universes["TW"]})
        self.assertEqual(payload["markets"]["US"]["rows"], [])
        self.assertIsNone(payload["markets"]["US"]["asOf"])
        strict_json(payload)

    def test_write_rejects_nan(self):
        payload = {"value": float("nan"), "nested": [float("inf")]}
        with tempfile.TemporaryDirectory() as out:
            path = report_metrics.write_universe_json(payload, out)
            with open(path, encoding="utf-8") as file:
                self.assertEqual(json.load(file), {"value": None, "nested": [None]})

    def test_lookup(self):
        universes = self.build()
        lookup = report_metrics.make_lookup(
            universes, self.dir, {"TW": self.tw_bench, "US": self.us_bench}
        )
        in_universe = lookup("1112.tw")
        self.assertEqual(
            in_universe, universes["TW"]["records"][-1]["metrics"]
        )
        custom = lookup("CUSTOM.TWO")
        self.assertEqual(custom["rsBench"], "^TWII")
        self.assertEqual(custom["bars"], 120)
        self.assertEqual(custom["rsRank"], 99)  # far stronger than the universe
        self.assertEqual(lookup("AAPL")["rsBench"], "SPY")
        self.assertIsNone(lookup("NOPE"))
        self.assertIsNone(lookup(""))
        strict_json(custom)

class MainPlumbingTest(unittest.TestCase):
    def item(self):
        candles = [
            {"time": "2026-10-08", "open": 9, "high": 10, "low": 9, "close": 10},
            {"time": "2026-10-09", "open": 10, "high": 11, "low": 10, "close": 11},
        ]
        return {
            "ticker": "2330.TW",
            "name": "台積電",
            "volume": 1234567,
            "ma_list": [20],
            "chart_data": {
                "candles": candles,
                "moving_averages": [
                    {"window": 20, "data": [{"time": "2026-10-09", "value": 10.5}]}
                ],
                "title_suffix": "(現價:11.00)",
            },
        }

    def test_constants(self):
        self.assertEqual(screener_config.MAX_DAYS, 260)
        self.assertIs(screener_config.BACKFILL_ENABLED, False)

    def test_group_item_without_lookup_is_unchanged(self):
        result = report_json.build_report_group_item(self.item(), "TW")
        self.assertEqual(
            result,
            {
                "symbol": "2330.TW",
                "name": "台積電",
                "maList": [20],
                "close": 11.0,
                "changePct": 10.0,
                "maValues": {"20": 10.5},
                "note": "現價:11.00",
                "volume": 1234567,
                "asOf": "2026-10-09",
            },
        )

    def test_group_item_with_lookup(self):
        seen = []

        def lookup(symbol):
            seen.append(symbol)
            return {"bars": 5}

        result = report_json.build_report_group_item(self.item(), "TW", metrics_lookup=lookup)
        self.assertEqual(seen, ["2330.TW"])
        self.assertEqual(result["metrics"], {"bars": 5})

        def broken(symbol):
            raise ValueError("boom")

        result = report_json.build_report_group_item(self.item(), "TW", metrics_lookup=broken)
        self.assertIn("metrics", result)
        self.assertIsNone(result["metrics"])

    def test_payload_passes_lookup(self):
        def analyze(*args, **kwargs):
            return None

        args = (
            "2026-10-09",
            {"tw_all": [self.item()]},
            {"tw_all": {"name": "台股", "market": "tw"}},
            ["tw_all"],
            {},
            {},
            {},
            {},
            {},
        )
        plain = report_json.build_report_payload(*args, analyze=analyze)
        self.assertNotIn("metrics", plain["groups"][0]["items"][0])

        payload = report_json.build_report_payload(
            *args, analyze=analyze, metrics_lookup=lambda symbol: {"bars": 1}
        )
        self.assertEqual(payload["groups"][0]["items"][0]["metrics"], {"bars": 1})

    def test_report_universe_end_to_end(self):
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as out:
            for i in range(12):
                write_csv(data_dir, f"{2301 + i}.TW", make_prices(geometric(50, 1.001 + i / 1000, 260)))
            write_csv(data_dir, "AAPL", make_prices(geometric(100, 1.001, 260)))
            tw_index = make_prices(geometric(20000, 1.0005, 500))
            original_cache = dict(index_history.INDEX_HISTORY_CACHE)
            index_history.INDEX_HISTORY_CACHE["^TWII"] = {"df": tw_index, "source": "Yahoo"}
            try:
                universes, lookup = report_universe.build_report_universe(
                    [f"{2301 + i}.TW" for i in range(12)],
                    ["AAPL"],
                    data_dir=data_dir,
                    downloader=lambda symbol: make_prices(geometric(500, 1.0004, 500)),
                    report_dir=out,
                )
            finally:
                index_history.INDEX_HISTORY_CACHE.clear()
                index_history.INDEX_HISTORY_CACHE.update(original_cache)

            self.assertEqual(len(universes["TW"]["records"]), 12)
            self.assertIsNotNone(lookup("2301.TW")["rs63"])
            self.assertIsNotNone(lookup("AAPL")["rs63"])
            path = report_universe.write_report_universe(universes, "2026-10-09", report_dir=out)
            with open(path, encoding="utf-8") as file:
                document = json.load(file)
            self.assertEqual(document["reportDate"], "2026-10-09")
            self.assertEqual(len(document["markets"]["TW"]["rows"]), 12)
            self.assertEqual(len(document["markets"]["US"]["rows"]), 1)

    def test_backfill_short_csvs(self):
        with tempfile.TemporaryDirectory() as data_dir:
            write_csv(data_dir, "SHORT", make_prices([10.0] * 50))
            write_csv(data_dir, "SHORTER", make_prices([10.0] * 20))
            write_csv(data_dir, "FULL", make_prices([10.0] * 250))
            requested = []

            def fake_download(tickers, period, max_attempts=3):
                requested.append((list(tickers), period))
                frames = {}
                for ticker in tickers:
                    frames[ticker] = make_prices([9.0] * 300, end="2026-10-08")
                return pd.concat(frames, axis=1).swaplevel(0, 1, axis=1)

            original = market_scan.download_market_data
            market_scan.download_market_data = fake_download
            try:
                updated = market_scan.backfill_short_csvs(
                    ["SHORT", "SHORTER", "FULL", "MISSING"], max_per_run=1, data_dir=data_dir
                )
            finally:
                market_scan.download_market_data = original

            # Shortest first, limited by max_per_run, full and missing CSVs ignored
            self.assertEqual(requested, [(["SHORTER"], "1y")])
            self.assertEqual(updated, ["SHORTER"])
            df = pd.read_csv(os.path.join(data_dir, "SHORTER.csv"), index_col=0, parse_dates=True)
            self.assertEqual(len(df), screener_config.MAX_DAYS)
            self.assertFalse(df.index.duplicated().any())
            # Local rows win over downloaded rows for the same date
            self.assertEqual(df["Close"].iloc[-1], 10.0)
            self.assertEqual(
                len(pd.read_csv(os.path.join(data_dir, "SHORT.csv"))), 50
            )


if __name__ == "__main__":
    unittest.main()
