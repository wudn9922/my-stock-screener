"""K 線型態清單與快突破通知；只用合成資料。"""
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
from breakout_alert.web_push import Delivery
from scripts import build_chart_patterns as build
from scripts import chart_patterns as cp
from scripts import notify_chart_patterns as notify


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
        self.assertEqual(cp._edge_touches([10, 7, 10, 7], [8, 5, 8, 5], 10, 5, 0.25), 4)
        self.assertEqual(cp._edge_touches([10, 10, 7, 7], [8, 8, 5, 5], 10, 5, 0.25), 2)  # 只是由上往下滑
        self.assertEqual(cp._edge_touches([10, 10], [5, 5], 10, 5, 0.25), 0)  # 一根長 K 不算兩邊
        weeks = cp.weekly(self.flat_frame())
        with mock.patch.dict(cp.FLAT, min_touches=99):
            self.assertIsNone(cp.detect_flat(weeks, len(weeks) - 1))

    def test_flat_breakout_is_found_on_any_day_after_the_week(self):
        data = self.flat_frame()
        self.assertEqual(build.flat_rows(data)[0]["status"], "forming")
        while pd.Timestamp(data.Date.iloc[-1]).dayofweek != 4:
            data = data.iloc[:-1]
        extra = frame([30.5, 30.5, 32.5, 35], spread=0.2, start=str(pd.Timestamp(data.Date.iloc[-1]).date() + pd.Timedelta(days=3)))
        row = build.flat_rows(pd.concat([data, extra], ignore_index=True))[0]
        self.assertEqual((row["status"], row["days"]), ("broken", 1))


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


def near(symbol, dist=1.0, pattern="w", level=50.0, **extra):
    return {"symbol": symbol, "pattern": pattern, "status": "forming", "level": level, "distPct": dist, "near": True, **extra}


class NotifyTests(unittest.TestCase):
    NOW = datetime(2026, 12, 24, 10, 30, tzinfo=timezone.utc)  # 台北週四 18:30

    def report(self, tw="2026-12-24", us="2026-12-23", rows=None):
        return {"markets": {"TW": {"asOf": tw, "rows": rows if rows is not None else [near("2317.TW")]},
                            "US": {"asOf": us, "rows": [near("MSFT", pattern="vbox")]}}}

    def test_only_markets_that_just_closed(self):
        day = notify.session_day(self.NOW)
        self.assertEqual(day, date(2026, 12, 24))
        self.assertEqual(notify.session_day(datetime(2026, 12, 24, 20, tzinfo=timezone.utc)), day)  # 延遲到半夜
        self.assertEqual(notify.fresh_markets(self.report(), day, True), ["TW", "US"])
        self.assertEqual(notify.fresh_markets(self.report(tw="2026-12-23"), day, True), [])
        self.assertEqual(notify.fresh_markets(self.report(tw="2026-12-23"), day, False), ["US"])
        self.assertEqual(notify.fresh_markets(self.report(us="2026-12-18"), day, True), ["TW"])

    def test_body_fits_the_push_limit(self):
        rows = [near(f"{1000 + i}.TWO", i / 10, "vbox", 1234.56) for i in range(30)]
        report = self.report(rows=[*rows, {**near("9999.TW"), "near": False}])
        report["markets"]["US"]["rows"] = [near(f"ABCD{i}", 1, "vbox", 1234.56) for i in range(30)]
        message = notify.compose(report, ["TW", "US"], {row["symbol"]: "測試股份名稱很長" for row in rows})
        self.assertEqual(message["title"], "收盤後快突破 60 檔")
        self.assertLessEqual(len(message["body"]), 400)
        self.assertIn("1000 測試股份名稱 V轉小箱 1234.56", message["body"])
        self.assertIn("另有 23 檔", message["body"])
        self.assertNotIn("9999", message["body"])

    def test_sends_one_stable_event_and_stays_quiet_without_candidates(self):
        client = mock.Mock()
        client.notify.return_value = Delivery.ACCEPTED
        with mock.patch.dict(os.environ, {"SUPABASE_USER_ID": "owner"}), redirect_stdout(io.StringIO()):
            with mock.patch.object(notify, "read_json", side_effect=[self.report(), None, self.report(), None]):
                self.assertEqual(notify.main(self.NOW, client, True), 0)
                self.assertEqual(notify.main(self.NOW.replace(hour=14), client, True), 0)
            first, second = (call.args[1] for call in client.notify.call_args_list)
            self.assertEqual(first["eventId"], second["eventId"])
            self.assertEqual(first["sessionStartAt"], "2026-12-23T16:00:00.000Z")
            self.assertTrue(first["stableDelivery"])
            client.reset_mock()
            empty = self.report(us="2026-12-18", rows=[])
            with mock.patch.object(notify, "read_json", side_effect=[empty, None]):
                self.assertEqual(notify.main(self.NOW, client, True), 0)
            client.notify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
