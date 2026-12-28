import json
import random
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_breakout_warning as bw  # noqa: E402
import build_full_market_breakouts as full  # noqa: E402


def write_symbol(root, market, symbol, frame, kind="stock"):
    folder = Path(root) / market / symbol
    folder.mkdir(parents=True, exist_ok=True)
    for year, part in frame.groupby(frame.index.year):
        part.to_csv(folder / f"{year}.csv", index_label="Date")
    index = Path(root) / "index" / market
    index.mkdir(parents=True, exist_ok=True)
    (index / f"{symbol.replace('^', '%5E')}.json").write_text(json.dumps({"kind": kind, "symbol": symbol}))


def trend_frame(days, seed, drift=0.001):
    rng = np.random.default_rng(seed)
    close = 50 * np.exp(np.cumsum(drift + rng.normal(0, 0.02, len(days))))
    return pd.DataFrame({"Open": close * (1 + rng.normal(0, 0.005, len(days))), "High": close * 1.015,
                         "Low": close * 0.985, "Close": close, "Volume": 1_000_000.0}, index=days)


class RateSeriesTest(unittest.TestCase):
    def test_window_uses_signals_with_complete_five_day_outcomes(self):
        days = pd.bdate_range("2024-01-01", periods=60)
        events = [(days[i], "ema20", i % 2 == 0) for i in range(60) for _ in range(2)]
        rate, n = bw.rate_series(events, list(days), "ema20")
        t = 40  # signals on t-20 .. t-5 → 16 days × 2 = 32
        self.assertEqual(n.iloc[t], 32)
        self.assertAlmostEqual(rate.iloc[t], 0.5)
        self.assertTrue(np.isnan(n.iloc[19]))     # window t-20 .. t-5 not yet complete
        self.assertTrue(np.isnan(rate.iloc[19]))

    def test_too_few_signals_gives_no_rate(self):
        days = pd.bdate_range("2024-01-01", periods=40)
        events = [(days[i], "ema20", True) for i in range(40)]  # 16 per window → rate
        rate, _ = bw.rate_series(events, list(days), "ema20")
        self.assertAlmostEqual(rate.iloc[30], 1.0)
        rate, n = bw.rate_series(events[::2], list(days), "ema20")  # 8 per window < 15
        self.assertEqual(n.iloc[30], 8)
        self.assertTrue(np.isnan(rate.iloc[30]))

    def test_other_methods_are_ignored(self):
        days = pd.bdate_range("2024-01-01", periods=40)
        events = [(days[i], "swing", True) for i in range(30) for _ in range(3)]
        rate, n = bw.rate_series(events, list(days), "ema20")
        self.assertTrue(rate.isna().all())
        self.assertEqual(float(n.fillna(0).max()), 0.0)


class PercentileAndEpisodesTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(bw.PARAMS)
        bw.PARAMS.update(percentileWindow=10, percentileMinValid=4, episodeGapDays=20)

    def tearDown(self):
        bw.PARAMS.clear(); bw.PARAMS.update(self.saved)

    def test_percentile_counts_strictly_lower_past_values_and_skips_gaps(self):
        values = pd.Series([0.5, np.nan, 0.6, 0.7, 0.8, 0.4, 0.9])
        pct = bw.trailing_percentile(values)
        self.assertTrue(np.isnan(pct.iloc[3]))          # 3 valid values incl. today < 4
        self.assertAlmostEqual(pct.iloc[4], 100.0)      # 0.8 > 0.5, 0.6, 0.7
        self.assertAlmostEqual(pct.iloc[5], 0.0)        # 0.4 lowest
        self.assertAlmostEqual(pct.iloc[6], 100.0)

    def test_episodes_merge_starts_within_twenty_sessions(self):
        flags = pd.Series([False] * 100)
        for i in (5, 6, 15, 30, 60, 61):
            flags.iloc[i] = True
        # 5 starts; 15 is 10 sessions after the last flagged run → merged; 30 is 15 after 15 → merged; 60 → new
        self.assertEqual(bw.episode_starts(flags), [5, 60])

    def test_forward_drawdown_needs_a_full_horizon(self):
        saved = bw.PARAMS["horizonDays"]
        bw.PARAMS["horizonDays"] = 3
        try:
            close = pd.Series([100, 100, 100, 100, 100.0])
            low = pd.Series([100, 95, 90, 99, 100.0])
            dd = bw.forward_drawdown(close, low)
            self.assertAlmostEqual(dd.iloc[0], -0.10)
            self.assertAlmostEqual(dd.iloc[1], -0.10)
            self.assertTrue(np.isnan(dd.iloc[2]))
        finally:
            bw.PARAMS["horizonDays"] = saved

    def test_method_payload_streak_and_stats(self):
        days = pd.bdate_range("2024-01-01", periods=8)
        rate = pd.Series([.6, .6, .6, .6, .2, .2, .6, .1], index=days)
        n = pd.Series([20.0] * 8, index=days)
        pct = pd.Series([50, 50, 50, 50, 5, 5, 50, 0.0], index=days)
        dd = pd.Series([-.02, -.02, -.02, -.02, -.10, -.03, np.nan, np.nan], index=days)
        bw.PARAMS["episodeGapDays"] = 2                  # days 4 and 7 are separate episodes
        outcomes = pd.DataFrame({k: (dd <= -.07).where(dd.notna()) for k in bw.OUTCOMES}).assign(drawdown=dd)
        context = [{"fromHigh60": None, "margin": None}] * len(days)
        out = bw.method_payload(rate, n, pct, outcomes, "x", "tw", context)
        self.assertEqual(out["latest"]["lowDays"], 1)
        self.assertTrue(out["latest"]["low"])
        self.assertEqual(out["stats"]["episodes"], 1)    # the 7th-day start lacks an outcome → pending
        self.assertEqual(out["stats"]["pending"], 1)
        self.assertEqual(out["stats"]["hits"], 1)
        self.assertAlmostEqual(out["stats"]["baseHitRate"], 1 / 6, places=4)


class WarningOutcomesTest(unittest.TestCase):
    def test_price_and_dow_boundaries(self):
        t = 20
        days = pd.bdate_range("2024-01-02", periods=t + 42)
        frame = pd.DataFrame({"High": 1.1, "Low": 1., "Close": 1.}, index=days)
        frame.loc[days[t - 20], "Low"] = .5  # outside the 20-day lookback
        frame.loc[days[t - 19], "Low"] = .93
        frame.loc[days[t + 40], "Low"] = .93
        swing, trend = [1] * len(days), [1] * len(days)
        swing[t] = swing[t + 1] = trend[t + 40] = -1
        def flags():
            with patch.object(bw, "compute_dow_states", side_effect=[swing, trend]) as dow:
                result = bw.forward_outcomes(frame)
            self.assertEqual([call.args[3:] for call in dow.call_args_list], [(5,), (30, 756)])
            return result
        out = flags()
        self.assertEqual(out.iloc[t][list(bw.OUTCOMES)].tolist(), [True, False, True, False, True])
        self.assertAlmostEqual(out.iloc[t].drawdown, -.07)
        frame.loc[days[t + 40], "Low"] = .92
        swing[t + 40] = -1
        trend[t] = -1
        self.assertEqual(flags().iloc[t][list(bw.OUTCOMES)].tolist(), [True, True, True, True, False])
        frame.loc[days[t + 40], "Low"] = np.nextafter(.93, 1.)
        frame.loc[days[t + 41], "Low"] = .1  # excluded
        swing[t + 1] = swing[t + 40] = trend[t] = trend[t + 40] = 1
        swing[t + 41] = trend[t + 41] = -1
        out = flags()
        self.assertEqual(out.iloc[t][list(bw.OUTCOMES)].tolist(), [False] * 5)
        self.assertTrue(out.iloc[t + 2:].isna().all().all())

    def test_episode_clock_and_censored_denominators(self):
        days = pd.bdate_range("2024-01-02", periods=120).delete(27)
        frame = trend_frame(days, 7)
        pct = pd.Series(50., index=days)
        first = 60
        pct.iloc[[first, first + 12]] = 5.
        context = bw.market_context(frame.Close, None)
        for market, age, active in [("tw", 1, True), ("tw", 20, True), ("tw", 21, False),
                                    ("us", 40, True), ("us", 41, False)]:
            with self.subTest(market=market, age=age):
                end = first + age
                ref = pct.iloc[:end]
                outcomes = bw.forward_outcomes(frame.iloc[:end])
                result = bw.method_payload(ref / 100, ref, ref, outcomes, "x", market, context[:end])
                latest, stats = result["latest"], result["stats"]
                self.assertEqual(latest["episodeStart"], days[first].strftime("%Y-%m-%d"))
                self.assertEqual((latest["episodeDay"], latest["active"]), (age, active))
                self.assertEqual((latest["low"], latest["lowDays"]), (age == 1, int(age == 1)))
                self.assertEqual(len(stats["list"]), 1)
                self.assertEqual(stats["byDay"][0]["n"], int(age >= 41))
                self.assertTrue(all(r["n"] == 0 for r in stats["byDay"][1:]))
                self.assertEqual(stats["base"]["n"], end - 19 - 40)
                if age < 41:
                    for key in ("hit", *bw.OUTCOMES[1:], "drawdown"):
                        self.assertIsNone(stats["list"][0][key])
        ref = pct.iloc[:first]
        result = bw.method_payload(ref, ref, ref, bw.forward_outcomes(frame.iloc[:first]), "x", "tw", context[:first])
        self.assertIsNone(result["latest"]["episodeStart"])
        self.assertIsNone(result["latest"]["episodeDay"])
        self.assertFalse(result["latest"]["active"])

    def test_start_context_partitions_use_unrounded_high_and_same_day_margin(self):
        days = pd.bdate_range("2024-01-02", periods=110)
        close = pd.Series(100., index=days)
        close.iloc[59:62] = [90., 90.01, 89.99]
        cold = {"state": "cold", "coldMdd": -.3, "heatPct": 20.}
        context = bw.market_context(close, pd.Series([cold], index=[days[60]]))
        self.assertIsNone(context[58]["fromHigh60"])
        self.assertIsNone(context[59]["margin"])
        self.assertEqual(context[59]["fromHigh60"], -.1)
        self.assertEqual(context[60]["margin"], cold)
        frame = pd.DataFrame({"High": 100., "Low": close, "Close": close})
        rows = bw.by_start(bw.forward_outcomes(frame), [59, 60, 61, 90], context)
        self.assertEqual({r["group"]: r["n"] for r in rows},
                         {"hot": 0, "neutral": 0, "cold": 2, "above-10": 1, "at-or-below-10": 2})

    def test_future_balance_cannot_change_missing_week(self):
        dates = pd.date_range("2018-01-05", periods=107, freq="W-FRI")
        index = [{"date": d.date().isoformat(), "close": "100"} for d in dates]
        past = [{"date": r["date"], "mrg_amt": str(100 + i)} for i, r in enumerate(index[:-2])]
        close = pd.Series(100., index=[dates[-2], dates[-1] - pd.Timedelta(days=1), dates[-1]])
        for future in (20, 400):
            weekly = bw.weekly_margins(index, past + [{"date": index[-1]["date"], "mrg_amt": str(future)}])
            context = bw.market_context(close, weekly)
            self.assertEqual(context[0]["margin"], {"heatPct": 100., "coldMdd": 0., "state": "hot"})
            self.assertEqual(context[0]["margin"], context[1]["margin"])
            final = context[2]["margin"]
            self.assertEqual(final["state"], "cold" if future == 20 else "hot")
            self.assertAlmostEqual(final["coldMdd"], min(0., future / 204 - 1))

    def test_dow_states_matches_pre_extraction_results(self):
        # Transition positions recorded from index_trend.py at 543e0f0 on these bars.
        rng = random.Random(121)
        close = [100.]
        for _ in range(850):
            close.append(close[-1] + rng.uniform(-2, 2))
        close = close[1:]
        high, low = [], []
        for price in close:
            high.append(price + rng.random())
            low.append(price - rng.random())
        for params, transitions in [((5, 0), [30, 185, 229, 259, 285, 323, 481, 531, 555, 625, 643, 754, 779]),
                                    ((30, 756), [131, 376, 566])]:
            states = bw.compute_dow_states(high, low, close, *params)
            expected = [(-1) ** sum(i >= pos for pos in transitions) for i in range(len(close))]
            self.assertEqual(states, expected)


class EndToEndTest(unittest.TestCase):
    def test_same_run_tw_stock_and_index_are_replayed_without_mutating_archive(self):
        import kline_archive as archive

        days = pd.bdate_range(end="2026-12-15", periods=420)
        with tempfile.TemporaryDirectory() as tmp, patch.object(bw, "MIN_STOCKS", 1), patch.dict(bw.PARAMS, minSignals=1):
            root, staged, out = Path(tmp) / "archive", Path(tmp) / "payload", Path(tmp) / "tw.json"
            (staged / "tw").mkdir(parents=True)
            plan = {"version": 1, "mode": "daily", "symbols": []}
            for symbol, seed, kind in (("^TWII", 1, "index"), ("2330.TW", 15, "stock")):
                frame = trend_frame(days, seed)
                frame["High"] = frame[["High", "Open"]].max(axis=1)
                frame["Low"] = frame[["Low", "Open"]].min(axis=1)
                write_symbol(root, "tw", symbol, frame, kind)
                for path in (root / "tw" / symbol).glob("*.csv"):
                    path.write_text(archive.csv_text(archive.read_rows(path)))
            args = ["--archive-dir", str(root), "--markets", "tw", "--out", str(out), "--workers", "1",
                    "--staged-payload", str(staged)]
            for symbol in ("^TWII", "2330.TW"):
                name = f"tw/{symbol}.csv"
                body = archive.csv_text([archive.normalize(("2026-12-16", 100, 104, 95, 102, 500000))]).encode()
                (staged / name).write_bytes(body)
                plan["symbols"].append(dict(symbol=symbol, file=name, sha256=archive.digest(body), correction=None))
                (staged / "operations.json").write_text(json.dumps(plan))
                code = bw.main(args)
                if symbol == "^TWII":
                    self.assertEqual(code, 1)
                    self.assertFalse(out.exists())
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.read_text())["markets"]["tw"]["asOf"], "2026-12-16")
            self.assertEqual(bw.load_bars(root, "tw", "2330.TW").index[-1], days[-1])

    def test_same_run_accepted_stock_and_index_bars_advance_us_warning_without_mutating_archive(self):
        import kline_archive as archive

        days = pd.bdate_range(end="2026-12-10", periods=420)
        with tempfile.TemporaryDirectory() as tmp, patch.object(bw, "MIN_STOCKS", 1), patch.dict(bw.PARAMS, minSignals=1):
            root = Path(tmp) / "archive"
            staged = Path(tmp) / "payload"
            (staged / "us").mkdir(parents=True)
            out = Path(tmp) / "warning.json"
            args = ["--archive-dir", str(root), "--markets", "us", "--out", str(out), "--workers", "1"]
            for symbol, seed, kind in (("^GSPC", 1, "index"), ("AAPL", 15, "stock")):
                frame = trend_frame(days, seed)
                frame["High"] = frame[["High", "Open"]].max(axis=1)
                frame["Low"] = frame[["Low", "Open"]].min(axis=1)
                write_symbol(root, "us", symbol, frame, kind)
                for path in (root / "us" / symbol).glob("*.csv"):
                    path.write_text(archive.csv_text(archive.read_rows(path)))
            self.assertEqual(bw.main(args), 0)
            prior = out.read_bytes()
            self.assertEqual(json.loads(prior)["markets"]["us"]["asOf"], "2026-12-10")
            plan = {"version": 1, "mode": "daily", "symbols": []}
            for symbol in ("^GSPC", "AAPL"):
                name = f"us/{symbol}.csv"
                body = archive.csv_text([archive.normalize(("2026-12-11", 100, 104, 95, 102, 500000))]).encode()
                (staged / name).write_bytes(body)
                plan["symbols"].append(dict(symbol=symbol, file=name, sha256=archive.digest(body), correction=None))
                (staged / "operations.json").write_text(json.dumps(plan))
                code = bw.main([*args, "--staged-payload", str(staged)])
                if symbol == "^GSPC":
                    self.assertEqual(code, 1)  # A new index alone is not current equity evidence.
                    self.assertEqual(out.read_bytes(), prior)
            self.assertEqual(code, 0)
            report = json.loads(out.read_text())["markets"]["us"]
            self.assertEqual(report["asOf"], "2026-12-11")
            self.assertEqual(report["closes"][-1], {"date": "2026-12-11", "close": 102.0})
            for symbol in ("^GSPC", "AAPL"):
                self.assertEqual(bw.load_bars(root, "us", symbol).index[-1], days[-1])

    def test_builds_configured_methods_and_keeps_old_market_on_failure(self):
        days = pd.bdate_range("2021-01-04", periods=420)
        with tempfile.TemporaryDirectory() as tmp:
            write_symbol(tmp, "us", "^GSPC", trend_frame(days, 1), "index")
            # Enough coincident, completed signals for each configured method,
            # even though neither method needs enough history for a percentile.
            for i in range(bw.PARAMS["minSignals"]):
                write_symbol(tmp, "us", f"S{i}", trend_frame(days, 15))
            out = Path(tmp) / "breakout-warning.json"
            old = {"version": 1, "markets": {"tw": {"asOf": "2026-01-02", "methods": {}}}}
            out.write_text(json.dumps(old))
            saved = bw.MIN_STOCKS
            bw.MIN_STOCKS = 5
            try:
                code = bw.main(["--archive-dir", tmp, "--out", str(out), "--workers", "1"])
            finally:
                bw.MIN_STOCKS = saved
            data = json.loads(out.read_text())
            self.assertEqual(code, 1)                                  # tw has no archive → reported
            self.assertEqual(data["markets"]["tw"], old["markets"]["tw"])   # previous tw kept
            us = data["markets"]["us"]
            self.assertEqual(sorted(us["methods"]), ["ema20", "swing"])
            self.assertEqual(us["asOf"], days[-1].strftime("%Y-%m-%d"))
            self.assertEqual(us["stocks"], bw.PARAMS["minSignals"])
            self.assertEqual(data["version"], 1)
            self.assertEqual(data["params"]["activeDays"], {"tw": 20, "us": 40})
            self.assertIsNone(us["context"]["margin"])
            self.assertTrue(us["closes"])
            for key, method in us["methods"].items():
                self.assertTrue(method["rows"])
                self.assertEqual(method["latest"]["date"], method["rows"][-1]["date"])
                self.assertEqual(set(method["stats"]), {"episodes", "hits", "avgDrawdown", "baseHitRate",
                                                        "baseAvgDrawdown", "pending", "list", "byDay", "base"})
                self.assertEqual([r["day"] for r in method["stats"]["byDay"]], [1, 6, 11, 21, 31, 41])
                events = method["stats"]["list"]
                start = us["context"]["byMethod"][key]
                self.assertEqual(start, {"fromHigh60": events[-1]["fromHigh60"], "margin": None} if events else None)

    def test_one_empty_method_cannot_replace_a_readable_snapshot(self):
        days = pd.bdate_range("2021-01-04", periods=420)
        # Seed 15 has completed swing and EMA events; seed 10 has EMA only.
        # Use the actual stock reader, signal builder, and CLI publication path.
        with tempfile.TemporaryDirectory() as tmp, patch.object(bw, "MIN_STOCKS", 1), patch.dict(bw.PARAMS, minSignals=1):
            write_symbol(tmp, "us", "^GSPC", trend_frame(days, 1), "index")
            write_symbol(tmp, "us", "S0", trend_frame(days, 15))
            out = Path(tmp) / "warning.json"
            args = ["--archive-dir", tmp, "--markets", "us", "--out", str(out), "--workers", "1"]
            self.assertEqual(bw.main(args), 0)
            before = out.read_bytes()
            write_symbol(tmp, "us", "S0", trend_frame(days, 10))
            candidate = bw.build_market(tmp, "us", 1)
            self.assertEqual((candidate["evaluated"], candidate["failedStocks"]), (1, 0))
            self.assertTrue(candidate["methods"]["ema20"]["rows"])
            self.assertFalse(candidate["methods"]["swing"]["rows"])
            self.assertIsNone(candidate["methods"]["swing"]["latest"])
            self.assertEqual(bw.main(args), 1)
            self.assertEqual(out.read_bytes(), before)

    def test_delisted_stocks_keep_their_history_but_are_not_a_coverage_gap(self):
        days = pd.bdate_range(end="2026-12-10", periods=420)
        signals = bw.PARAMS["minSignals"]
        with tempfile.TemporaryDirectory() as tmp, patch.object(bw, "MIN_STOCKS", 1), \
                patch.dict(full.MIN_LIST, US=1), patch.object(bw, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 11, tzinfo=timezone.utc)
            write_symbol(tmp, "us", "^GSPC", trend_frame(days, 1), "index")
            for i in range(signals):
                write_symbol(tmp, "us", f"S{i}", trend_frame(days, 15))
            for i in range(3):  # 15/18 active is below 90%; all three left the exchange
                write_symbol(tmp, "us", f"GONE{i}", trend_frame(days, 15).iloc[:-40])
            out, cache = Path(tmp) / "warning.json", Path(tmp) / "cache"
            cache.mkdir()
            args = ["--archive-dir", tmp, "--markets", "us", "--out", str(out), "--workers", "1"]
            self.assertEqual(bw.main(args), 1)
            self.assertFalse(out.exists())

            def listed(*extra, fetched="2026-12-11"):
                items = {symbol: {} for symbol in [*(f"S{i}" for i in range(signals)), *extra]}
                (cache / "lists.json").write_text(json.dumps({"US": {"fetchedAt": fetched, "items": items}}))
                return bw.main([*args, "--cache-dir", str(cache)])

            # A stale listing cannot shrink the denominator.
            self.assertEqual(listed(fetched="2026-11-01"), 1)
            # Listed stocks that lack current bars, or any bars, still count as gaps.
            self.assertEqual(listed("GONE0", "GONE1", "NEVER"), 1)
            self.assertFalse(out.exists())
            self.assertEqual(listed("NEVER"), 0)
            us = json.loads(out.read_text())["markets"]["us"]
            self.assertEqual((us["stocks"], us["evaluated"], us["failedStocks"]), (signals + 1, signals, 1))
            self.assertEqual((us["liquidity"]["listed"], us["liquidity"]["coverageUniverse"],
                              us["liquidity"]["evaluated"]), (signals + 1, signals + 1, signals))
            everything = bw.build_market(tmp, "us", 1)["methods"]["ema20"]["rows"]
            self.assertEqual(us["methods"]["ema20"]["rows"], everything)
            self.assertEqual(max(row["n"] for row in everything) % (signals + 3), 0)

    def test_stock_bars_older_than_the_index_do_not_change_the_result(self):
        days = pd.bdate_range("2021-01-04", periods=420)
        older = pd.bdate_range(end="2020-12-31", periods=260)
        with tempfile.TemporaryDirectory() as tmp, patch.object(bw, "MIN_STOCKS", 1):
            write_symbol(tmp, "tw", "^TWII", trend_frame(days, 1), "index")
            for i in range(bw.PARAMS["minSignals"]):
                write_symbol(tmp, "tw", f"{1101 + i}.TW", trend_frame(days, 15))
            expected = bw.build_market(tmp, "tw", 1)
            self.assertTrue(expected["methods"]["ema20"]["rows"])
            for i in range(bw.PARAMS["minSignals"]):
                write_symbol(tmp, "tw", f"{1101 + i}.TW", trend_frame(older, 15))
            write_symbol(tmp, "tw", "9999.TW", trend_frame(older, 15))
            deeper = bw.build_market(tmp, "tw", 1)
            self.assertEqual(deeper.pop("stocks"), expected.pop("stocks") + 1)
            # Only the stock without a single bar in the index's own years is a gap.
            self.assertEqual((expected.pop("failedStocks"), deeper.pop("failedStocks")), (0, 1))
            for result in (expected, deeper):
                result.pop("liquidity")
            self.assertEqual(deeper, expected)

    def test_both_markets_failing_keeps_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "breakout-warning.json"
            out.write_text('{"keep": true}')
            self.assertEqual(bw.main(["--archive-dir", tmp, "--out", str(out), "--workers", "1"]), 1)
            self.assertEqual(json.loads(out.read_text()), {"keep": True})


class CoverageGateTest(unittest.TestCase):
    def test_market_gate_before_write_and_legacy_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "breakout-warning.json"
            old = {"generatedAt": "old", "markets": {"tw": {"stocks": 200, "failedStocks": 0}, "us": {"stocks": 200, "failedStocks": 0}}}
            raw = json.dumps(old, indent=2).encode()
            args = ["--out", str(out), "--workers", "1"]
            def candidate(market, evaluated, failed):
                row = {"date": "2026-11-27", "rate": .5, "n": 20, "pct": None, "low": False}
                methods = {key: {"rows": [row], "latest": {**row, "lowDays": 0}}
                           for key in bw.MARKETS[market]["methods"]}
                return {"asOf": row["date"], "stocks": evaluated + failed, "evaluated": evaluated,
                        "failedStocks": failed, "methods": methods, "closes": [{"date": row["date"], "close": 100}]}
            for evaluated, failed in [(0, 200), (169, 0), (180, 21)]:
                out.write_bytes(raw)
                with patch.object(bw, "build_market", side_effect=lambda root, market, workers, listing, evaluated=evaluated, failed=failed: candidate(market, evaluated, failed) if market == "tw" else candidate(market, 200, 0)):
                    self.assertEqual(bw.main(args), 1)
                self.assertEqual(out.read_bytes(), raw)
            out.write_bytes(raw)
            with patch.object(bw, "build_market", side_effect=lambda root, market, workers, listing: candidate(market, 170, 0) if market == "tw" else candidate(market, 180, 20)):
                self.assertEqual(bw.main(args), 0)
            self.assertEqual(json.loads(out.read_text())["markets"]["tw"]["evaluated"], 170)
            self.assertEqual(json.loads(out.read_text())["markets"]["us"]["failedStocks"], 20)

    def test_verified_us_coverage_hold_does_not_block_current_taiwan_nightly_inputs(self):
        def candidate(key, date, active, low):
            row = {"date": date, "rate": .5, "n": 20, "pct": None, "low": False}
            methods = {name: {"rows": [row], "latest": {**row, "lowDays": 0}}
                       for name in bw.MARKETS[key]["methods"]}
            cohort = bw.liquidity.coverage(pd.Series([1] * (200 - low) + [-1] * low), 200, key, date)
            cohort["evaluated"] = active
            return {"asOf": date, "stocks": 200, "evaluated": 200, "failedStocks": 0,
                    "methods": methods, "closes": [{"date": date, "close": 100}], "liquidity": cohort}

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "breakout-warning.json"
            args = ["--archive-dir", tmp, "--out", str(target), "--workers", "1"]
            old_us = candidate("us", "2026-12-14", 171, 10)  # 171/190 == 90%
            old_tw = candidate("tw", "2026-12-14", 179, 2)
            prior = {"version": bw.VERSION, "params": bw.PARAMS, "generatedAt": "2026-12-14T23:00:00Z",
                     "markets": {"us": old_us, "tw": old_tw}}
            current = {"tw": candidate("tw", "2026-12-15", 180, 1),
                       "us": candidate("us", "2026-12-15", 179, 0)}  # 179/200 < 90%
            with patch.object(bw, "build_market", side_effect=lambda _, key, *__: current[key]):
                target.write_text(json.dumps(prior))
                self.assertEqual(bw.main(args), 0)
                markets = json.loads(target.read_text())["markets"]
                self.assertEqual(markets["tw"], current["tw"])
                held = markets["us"]
                update = held.pop("update")
                self.assertEqual(held, old_us)
                self.assertEqual(update["status"], "retained")
                self.assertIn("179/200", update["reason"])
                self.assertEqual(update["generatedAt"], prior["generatedAt"])

                for old_bad in (
                    {**old_us, "liquidity": {**old_us["liquidity"], "asOf": "2026-12-15"}},
                    {**old_us, "liquidity": {**old_us["liquidity"], "coverageUniverse": 189}},
                    {**old_us, "liquidity": {**old_us["liquidity"], "market": "tw"}},
                    {**old_us, "liquidity": {**old_us["liquidity"], "evaluated": 170}},
                    {**old_us, "failedStocks": 50, "evaluated": 150},
                ):
                    target.write_text(json.dumps({**prior, "markets": {"tw": old_tw, "us": old_bad}}))
                    self.assertEqual(bw.main(args), 1)
                target.write_text(json.dumps({**prior, "markets": {"tw": old_tw}}))
                self.assertEqual(bw.main(args), 1)

            target.write_text(json.dumps(prior))
            with patch.object(bw, "build_market", side_effect=[current["tw"], ValueError("bad source")]):
                self.assertEqual(bw.main(args), 1)
            current["tw"]["liquidity"]["evaluated"] = 100
            target.write_text(json.dumps(prior))
            before = target.read_bytes()
            with patch.object(bw, "build_market", side_effect=lambda _, key, *__: current[key]):
                self.assertEqual(bw.main(args), 1)
            self.assertEqual(target.read_bytes(), before)

    def test_no_signals_are_evaluated_not_failed(self):
        days = pd.bdate_range("2026-01-01", periods=5)
        with patch.object(bw, "load_bars", return_value=trend_frame(days, 1)), patch.object(bw, "archive_symbols", return_value=[f"S{i}" for i in range(200)]), patch.object(bw, "_work", return_value=(days[-1], [], 0, True)):
            with tempfile.TemporaryDirectory() as tmp, patch.object(bw.margin_temperature, "DATA", Path(tmp)):
                market = bw.build_market(".", "tw", 1)
        self.assertIsNone(market["longHistory"])
        self.assertIsNone(market["context"]["margin"])
        self.assertIsNone(market["context"]["byMethod"]["ema20"])
        self.assertEqual(market["evaluated"], 200)
        self.assertEqual(market["failedStocks"], 0)
        self.assertEqual(market["liquidity"]["unknown"], 200)
        self.assertEqual(market["liquidity"]["coverageUniverse"], 200)
        # This is an evaluated cohort, but not a publishable report. Atlas
        # requires index closes, rows, and latest, including on first publish.
        with self.assertRaises(bw.OutputRejected):
            bw.validate_market("tw", market, {})


if __name__ == "__main__":
    unittest.main()
