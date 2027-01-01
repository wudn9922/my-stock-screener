"""K 線型態清單；只用合成資料。"""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from scripts import build_chart_patterns as build
from scripts import chart_patterns as cp


def frame(closes, spread=0.5, volume=1_000_000, start="2025-01-01"):
    closes = np.asarray(closes, float)
    days = pd.bdate_range(start, periods=len(closes)).strftime("%Y-%m-%d")
    return pd.DataFrame({"Date": days, "Open": closes, "High": closes + spread, "Low": closes - spread,
                         "Close": closes, "Volume": np.full(len(closes), float(volume))})


def box_closes(cycles=3):
    """先漲上來，再於 100～110 之間來回。"""
    swing = list(np.linspace(100, 110, 7)) + list(np.linspace(110, 100, 7))[1:-1]
    return list(np.linspace(60, 100, 120))[:-1] + swing * cycles + [105.0]


class DetectorTests(unittest.TestCase):
    def test_box_needs_two_tops_and_two_bottoms_on_level_lines(self):
        hit = cp.scan_frame(frame(box_closes()))["box"]
        self.assertAlmostEqual(hit.level, 110.5)
        self.assertAlmostEqual(hit.low, 99.5)
        self.assertNotIn("box", cp.scan_frame(frame(box_closes(1))))

    def test_only_past_bars_are_used(self):
        rng = np.random.default_rng(7)
        checked = 0
        for _ in range(12):
            data = frame(100 * np.exp(np.cumsum(rng.normal(0, 0.03, 320))), spread=1)
            atr = cp.atr(data, 14)
            for t in range(150, 320, 17):
                known = cp.scan_frame(data.iloc[:t + 1].reset_index(drop=True))
                self.assertEqual(cp.scan_frame(data, t, atr), known)
                checked += len(known)
        self.assertGreater(checked, 0)

    def test_v_turn_back_at_the_60_day_average_is_not_low(self):
        rebound = [66, 70, 74, 77, 77.2, 76.9, 77.1, 77]
        data = frame(list(np.linspace(80, 100, 90)) + list(np.linspace(100, 64, 40)) + rebound, spread=0.6)
        found = cp.scan_frame(data)
        self.assertTrue({"v", "vbox"} & set(found))
        with mock.patch.dict(cp.PARAMS, vb_below_ma60_atr=50):
            self.assertFalse({"v", "vbox"} & set(cp.scan_frame(data)))

    def test_unadjusted_split_is_not_judged(self):
        closes = box_closes()
        closes[:60] = [value * 5 for value in closes[:60]]
        self.assertEqual(cp.scan_frame(frame(closes)), {})

    def flat_frame(self, quiet=100_000, peak=60):
        up = np.concatenate([np.linspace(20, peak, 150), np.linspace(peak, 32, 100)])
        flat = 30 + np.sin(np.arange(400) / 6)
        data = frame(np.concatenate([np.full(200, 20.0) + np.sin(np.arange(200)) * 0.2, up, flat]), spread=0.2, start="2023-01-02")
        data["Volume"] = np.concatenate([np.full(200, 300_000.0), np.full(250, 5_000_000.0), np.full(400, float(quiet))])
        return data

    def test_flat_line_needs_a_doubled_past_and_a_quarter_of_the_volume(self):
        def detect(data):
            weeks = cp.weekly(data)
            return cp.detect_flat(weeks, len(weeks) - 1)
        self.assertIsNotNone(detect(self.flat_frame()))
        self.assertIsNone(detect(self.flat_frame(quiet=2_000_000)))
        self.assertIsNone(detect(self.flat_frame(peak=36)))

    def test_flat_line_must_be_thin_on_the_whole_chart_and_no_longer_falling(self):
        def detect(data):
            weeks = cp.weekly(data)
            return cp.detect_flat(weeks, len(weeks) - 1)
        data = self.flat_frame()
        with mock.patch.dict(cp.FLAT, thickness=0.05):
            self.assertIsNone(detect(data))
        closes = data.Close.to_numpy().copy()
        closes[-65:] = np.linspace(31.5, 27.5, 65)  # 最近 13 週緩跌，但仍在 20% 的箱子裡
        data[["Open", "Close"]] = np.column_stack([closes, closes])
        data["High"], data["Low"] = closes + 0.2, closes - 0.2
        self.assertIsNone(detect(data))
        with mock.patch.dict(cp.FLAT, recent_fall=1, min_touches=0):
            self.assertIsNotNone(detect(data))

    def test_flat_line_needs_two_tops_and_two_bottoms_like_a_box(self):
        self.assertEqual(len(cp._edge_touches([10, 7, 10, 7], [8, 5, 8, 5], 10, 5, 0.25)), 4)
        self.assertEqual(len(cp._edge_touches([10, 10, 7, 7], [8, 8, 5, 5], 10, 5, 0.25)), 2)  # 只是由上往下滑
        self.assertEqual(len(cp._edge_touches([10, 10], [5, 5], 10, 5, 0.25)), 0)  # 一根長 K 不算兩邊
        weeks = cp.weekly(self.flat_frame())
        with mock.patch.dict(cp.FLAT, min_touches=99):
            self.assertIsNone(cp.detect_flat(weeks, len(weeks) - 1))

    def test_flat_line_box_that_is_one_dip_and_rebound_is_not_flat(self):
        data = self.flat_frame()
        closes = data.Close.to_numpy().copy()
        closes[-85:] = np.concatenate([np.linspace(34, 29, 60), np.linspace(29, 33.5, 25)])  # 只跌一次、彈一次
        closes[-105:-85] = 38
        data[["Open", "Close"]] = np.column_stack([closes, closes])
        data["High"], data["Low"] = closes + 0.1, closes - 0.1
        weeks = cp.weekly(data)
        T = len(weeks) - 1
        self.assertIsNone(cp.detect_flat(weeks, T))
        with mock.patch.dict(cp.FLAT, min_touches=3, half_year=1):
            self.assertIsNotNone(cp.detect_flat(weeks, T))

    def test_flat_line_box_starts_after_the_fall_into_it(self):
        weeks = cp.weekly(self.flat_frame())
        high, low, close = (weeks[name].values.copy() for name in ("High", "Low", "Close"))
        T, start = len(weeks) - 1, len(weeks) - 60
        close[start - 8:start] = 36
        high[start:start + 3], low[start:start + 3], close[start:start + 3] = 31.9, 31, 31.5
        begin, top, _ = cp._two_sided_box(high, low, close, start, T, 31.9, 28.5, cp.FLAT)
        self.assertGreater(begin, start + 2)
        self.assertLess(top, 31.5)

    def test_flat_line_needs_a_quiet_half_year(self):
        weeks = cp.weekly(self.flat_frame())
        with mock.patch.dict(cp.FLAT, half_year=0.01):
            self.assertIsNone(cp.detect_flat(weeks, len(weeks) - 1))

    def test_pre_flat_is_a_past_runner_lying_still_at_a_three_year_low(self):
        closes = np.concatenate([np.full(300, 20.0), np.linspace(20, 60, 200), np.linspace(60, 30, 300), np.linspace(30, 15, 40), np.full(40, 15.0)])
        data = frame(closes, spread=0.1, start="2022-01-03")
        row = build.pre_flat_rows(data)[0]
        self.assertEqual((row["pattern"], row["status"]), ("preflat", "forming"))
        self.assertNotIn("level", row)
        self.assertEqual(build.flat_rows(data), [])
        self.assertEqual(build.pre_flat_rows(data.iloc[:-38]), [])  # 還在跌
        for name, value in (("pump", 9), ("below_peak", 0.1), ("low_zone", -1)):
            with mock.patch.dict(cp.PRE_FLAT, {name: value}):
                self.assertEqual(build.pre_flat_rows(data), [])

    def test_flat_breakout_is_found_on_any_day_after_the_week(self):
        data = self.flat_frame()
        self.assertEqual(build.flat_rows(data)[0]["status"], "forming")
        while pd.Timestamp(data.Date.iloc[-1]).dayofweek != 4:
            data = data.iloc[:-1]
        extra = frame([30.5, 30.5, 32.5, 35], spread=0.2, start=str(pd.Timestamp(data.Date.iloc[-1]).date() + pd.Timedelta(days=3)))
        row = build.flat_rows(pd.concat([data, extra], ignore_index=True))[0]
        self.assertLess(row["level"], 32)  # 上緣是橫盤本身的，不含最前面跌進來那幾週
        self.assertEqual((row["status"], row["days"]), ("broken", 2))


class QuotedHitTests(unittest.TestCase):
    def level(self, raw, market="TW"):
        return build.quoted_hit(cp.Hit("box", raw, 7, "fixture"), market).level

    def test_tick_ladder_exact_levels_and_upward_crossings(self):
        for same in [9.99, 10, 49.95, 50, 99.9, 100, 499.5, 500, 999, 1000, 1005]:
            with self.subTest(same=same):
                self.assertEqual(self.level(same), same)
        for raw, expected in [(9.991, 10), (10.001, 10.05), (24.025, 24.05), (49.951, 50),
                              (50.001, 50.1), (99.901, 100), (100.001, 100.5), (174.25, 174.5),
                              (499.51, 500), (500.01, 501), (958.5, 959), (999.01, 1000), (1000.01, 1005)]:
            with self.subTest(raw=raw):
                self.assertEqual(self.level(raw), expected)
                self.assertGreaterEqual(self.level(raw), raw)
        self.assertEqual(self.level(64.795, "US"), 64.80)
        self.assertEqual(self.level(64.8, "US"), 64.80)
        self.assertEqual(self.level(cp.median_price([24.10, 24.20])), 24.15)
        self.assertEqual(self.level(10.00000000000001), 10.05)
        self.assertIsNone(self.level(None))

    def test_scanner_uses_quoted_price_for_distance_and_half_atr_boundary(self):
        data = frame([23.54] * 101, spread=0.5)
        raw = cp.Hit("box", 24.025, 23, "")
        with mock.patch.object(cp, "scan_frame", return_value={"box": raw}):
            row = build.daily_rows(data, "TW")[0]
        self.assertEqual(row["level"], 24.05)
        self.assertEqual(row["close"], 23.54)
        self.assertEqual(row["distPct"], round((24.05 / 23.54 - 1) * 100, 2))
        self.assertFalse(row["near"])  # 23.54 is within half an ATR of the raw median only.


class TrackTests(unittest.TestCase):
    HIT = cp.Hit("w", 110.0, 100.0, "")

    def track(self, closes, hits=None, highs=None, **options):
        closes = np.asarray(closes, float)
        return build.track("w", hits or {0: self.HIT}, closes, np.asarray(highs or closes, float), np.full(len(closes), 4.0), **options)

    def test_near_is_half_an_atr(self):
        self.assertTrue(self.track([108])["near"])
        self.assertFalse(self.track([107.9])["near"])

    def test_breakout_day_counts_from_one(self):
        self.assertEqual(self.track([109, 111])["days"], 1)
        self.assertEqual(self.track([109, 111, 109, 112])["days"], 3)

    def test_removed_only_after_a_close_in_the_lower_half(self):
        self.assertEqual(self.track([109, 111, 105])["status"], "broken")
        self.assertIsNone(self.track([109, 111, 104.9]))

    def test_an_intraday_touch_keeps_the_pattern_three_days(self):
        self.assertEqual(self.track([109, 109], highs=[109, 110.5])["status"], "forming")
        self.assertIsNone(self.track([109] * 5, highs=[109, 110.5, 109, 109, 109]))
        self.assertIsNone(self.track([109, 109]))  # 沒碰到就消失 = 型態不成立

    def test_unformed_v_has_no_breakout(self):
        hit = cp.Hit("v", None, 90.0, "")
        self.assertNotIn("near", self.track([100], {0: hit}))
        self.assertIsNone(self.track([100, 120], {0: hit}))


class ReportTests(unittest.TestCase):
    def test_a_quiet_stock_keeps_its_weekly_pattern_for_a_week(self):
        found = [{"pattern": "flat", "note": "橫盤"}, {"pattern": "box", "note": "箱"}]
        results = [("1101.TW", "2026-12-31", found), ("1102.TW", "2026-12-31", []), ("1103.TW", "2026-12-28", found), ("1104.TW", "2026-12-18", found)]
        with mock.patch.dict(build.MIN_CURRENT, {"TW": 1}), mock.patch.object(build, "MIN_CURRENT_SHARE", 0):
            rows = build.market_block("TW", [(s, d, [{"symbol": s, **row} for row in f]) for s, d, f in results])["rows"]
        self.assertEqual([(row["symbol"], row["pattern"], row["note"]) for row in rows],
                         [("1101.TW", "box", "箱"), ("1101.TW", "flat", "橫盤"), ("1103.TW", "flat", "橫盤，最近成交 2026-12-28")])

    def test_build_lists_box_and_keeps_a_failed_market(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(build.MIN_CURRENT, {"TW": 1, "US": 1}), \
                redirect_stdout(io.StringIO()):
            bars = Path(folder) / "bars"
            bars.mkdir()
            frame(box_closes()).to_csv(bars / "AAA.csv", index=False)
            out = Path(folder) / "out.json"
            old = {"asOf": "2025-01-02", "scanned": 9, "rows": []}
            out.write_text(json.dumps({"markets": {"TW": old}}))
            self.assertEqual(build.main(["--cache-dir", folder, "--out", str(out)]), 1)
            result = json.loads(out.read_text())
        self.assertEqual(result["markets"]["TW"], old)
        row = result["markets"]["US"]["rows"][0]
        self.assertEqual((row["symbol"], row["pattern"], row["status"], row["level"]), ("AAA", "box", "forming", 110.5))


if __name__ == "__main__":
    unittest.main()
