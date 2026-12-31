"""Synthetic actions only. The real, fixed KO assertion is in audit_us_cash_decisions."""

from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from breakout_alert import yahoo_cash as cash
from breakout_alert.breakout_engine import BreakoutEngine
from breakout_alert.market_data_provider import MarketDataProvider
from scripts.analytical_cash_series import metric_frame, signal_frame
from scripts import us_decision_cache as cache
from scripts.build_universe_full import Network, RateLimited
import report_metrics


def candles():
    days = pd.to_datetime(["2022-04-06", "2022-04-07", "2022-04-08", "2022-04-11", "2022-04-12"])
    return pd.DataFrame(
        dict(
            Open=50.0,
            High=51.0,
            Low=49.0,
            Close=[50.0, 50.0, 50.0, 45.0, 44.0],
            Volume=123,
            Dividends=[0.0, 0.0, 0.0, 5.0, 1.0],
            **{"Stock Splits": [0, 0, 0, 1.324, 0]},
        ),
        index=days,
    )


def packet(*payments, ticker="ABC"):
    df = candles()
    dates = [int(ts.tz_localize("America/New_York").timestamp()) for ts in df.index]
    events = {str(i): dict(date=dates[3], amount=value) for i, value in enumerate(payments)}
    meta = dict(currency="USD", symbol=ticker, dataGranularity="1d", exchangeTimezoneName="America/New_York")
    return {
        "chart": {
            "result": [
                dict(
                    meta=meta,
                    timestamp=dates,
                    events=dict(dividends=events, splits={"split": {"date": dates[3], "splitRatio": "4:1"}}),
                    indicators=dict(quote=[dict(close=df.Close.tolist(), volume=df.Volume.tolist())]),
                )
            ],
            "error": None,
        }
    }


class Decisions(unittest.TestCase):
    def test_same_day_sum_future_cash_split_and_spinoff_are_not_extra_adjustments(self):
        df = candles()
        saved = df.copy()
        adjusted, _ = metric_frame(df, "T", "us")
        self.assertAlmostEqual(adjusted.Close.iloc[0], 44)
        self.assertAlmostEqual(adjusted.High.iloc[0], 51 * 0.9 * 44 / 45)
        self.assertEqual(adjusted.Low.iloc[-1], 49)
        self.assertEqual(adjusted.Open.iloc[-1], 50)
        self.assertTrue(adjusted.Volume.equals(saved.Volume))
        pd.testing.assert_frame_equal(df, saved)
        previous, _ = metric_frame(df.iloc[:-1], "T", "US")
        self.assertEqual(previous.Close.tolist(), [45.0] * 4)
        stream, cuts = signal_frame(df, "T", "US")
        self.assertFalse(cuts)
        for n in (3, 4):
            prefix, _ = signal_frame(df.iloc[:n], "T", "US")
            pd.testing.assert_frame_equal(prefix, stream.iloc[:n], check_dtype=False)
        record = cash.from_chart(packet(3, 2), "ABC")
        self.assertEqual(record["factors"], {"2022-04-11": "0.9"})
        self.assertEqual(cash.from_chart(packet(2, 3, -1), "ABC")["factors"], {"2022-04-11": None})
        self.assertIsNone(cash.from_chart(packet(5), "DEF"))

    def test_bad_amount_missing_source_or_session_is_advisory_and_private(self):
        raw = candles().drop(columns=["Dividends"])
        for value in (0, -1, float("nan"), float("inf"), None, 50, 51):
            record = cash.from_chart(packet(value), "ABC")
            raw.attrs[cash.ATTR] = record
            adjusted, info = metric_frame(raw, "ABC", "US")
            self.assertIs(adjusted, raw)
            self.assertEqual(info["status"], "除息未確認")
            self.assertNotIn("2022-04", json.dumps(info))
            self.assertEqual(signal_frame(raw, "ABC", "US")[1], ())
        for missing in (None, {}, {"through": "2022-04-11"}, {"through": "bad"}):
            raw.attrs[cash.ATTR] = missing
            result, meta = metric_frame(raw, "ABC", "US")
            self.assertIs(result, raw)
            self.assertEqual(meta["status"], "除息未確認")
        suspended = candles().iloc[[0, 1, 3]]
        self.assertEqual(metric_frame(suspended, "T", "US")[1]["status"], "除息未確認")
        self.assertIs(metric_frame(raw, "2330.TW", "TW")[0], raw)

    def test_live_uses_same_response_even_without_sec_reader(self):
        frame = candles().iloc[:-1]
        table = pd.concat({"ABC": frame}, axis=1).swaplevel(0, 1, axis=1)
        stamp = "2022-04-11T10:00:00-04:00"
        session = NS(
            session_type="regular",
            local_time=stamp,
            session_date=stamp[:10],
            slot_key="1",
            interval_minutes=1,
        )
        cfg = dict(ticker="ABC", market="US", group_id="g", group_name="group", ma_list=[3])
        provider = MarketDataProvider()
        provider.get_minute_frames = Mock(return_value={})
        with patch("breakout_alert.market_data_provider.yf.download", return_value=table) as download:
            q = NS(price=45.0, display_name="", quoted_at=stamp, source="offline")
            analytics = provider.build_analytics([cfg], {"ABC": q}, {"US": session})["ABC"]
            download.assert_called_once()
            self.assertTrue(download.call_args.kwargs["actions"])
            self.assertFalse(download.call_args.kwargs["auto_adjust"])
        self.assertEqual(analytics.ma_values["3"], 45)
        self.assertEqual(analytics.metadata["cashDecision"]["3"]["previousToCurrent"], "0.9")
        for price, sent in [(45, 0), (42, 1)]:
            store, notifier = Mock(), Mock()
            store.get_states_for_stock.return_value = [
                dict(
                    ma_period=3,
                    previous_side="above",
                    last_price=50.0,
                    metadata={"session_date": "2022-04-08"},
                )
            ]
            notifier.send_breakout.return_value = True
            q.price = price
            with patch("breakout_alert.breakout_engine.is_state_stale", return_value=False):
                BreakoutEngine(store, notifier).process_config(
                    config=cfg, quote=q, analysis=analytics, decision=session
                )
            self.assertEqual(notifier.send_breakout.call_count, sent)
            self.assertNotIn(
                "previousToCurrent", store.upsert_alert_state.call_args.kwargs["metadata"]["cashDecision"]
            )

    def test_scan_preserves_raw_history_and_turnover(self):
        raw = candles().iloc[:-1]
        raw = raw.assign(Low=40.0)
        prior = pd.DataFrame(
            dict(Open=50.0, Close=50.0, High=51.0, Low=49.0, Volume=123, Dividends=0.0),
            index=pd.bdate_range(end="2022-04-05", periods=65),
        )
        raw = pd.concat([prior, raw])
        with TemporaryDirectory() as tmp, patch.dict(report_metrics.ANALYSIS_HISTORY, clear=True):
            path = Path(tmp) / "ABC.csv"
            raw[report_metrics.PRICE_COLUMNS].to_csv(path, index_label="Date")
            original = path.read_bytes()
            report_metrics.register_history(path, raw)
            bars = report_metrics.read_price_csv(path)
            result = report_metrics.compute_stock_metrics(bars, symbol="ABC")
            self.assertEqual(result["ma"]["20"], 0)
            self.assertEqual(result["r63"], 0)
            spy = raw.copy()
            spy["Close"] = 50.0
            spy["Dividends"] = 0.0
            spy.loc[spy.index[-1], ["Close", "Dividends"]] = [48.0, 2.0]
            report_metrics.attach_benchmark(spy, cash.from_frame(spy))
            paired = report_metrics.compute_stock_metrics(bars, spy.Close, symbol="ABC")
            self.assertEqual(paired["cashDecision"]["relativeStrength"], "cash-vs-cash")
            self.assertEqual(paired["rs21"], 0)
            raw_spy = pd.Series(spy.Close.to_numpy(), index=spy.index)
            both_raw = report_metrics.compute_stock_metrics(bars, raw_spy, symbol="ABC")
            self.assertEqual(both_raw["cashDecision"]["relativeStrength"], "price-vs-price")
            self.assertAlmostEqual(both_raw["rs21"], -6.25)
            self.assertEqual(result["turnover20"], round(raw.Close.tail(20).mean() * 123))
            self.assertNotIn("Dividends", bars)
            self.assertEqual(path.read_bytes(), original)
            self.assertNotIn("factors", json.dumps(result))
            self.assertEqual(bars.Close.iloc[0], 50)


class Cache(unittest.TestCase):
    def test_snapshot_hint_updates_only_due_symbols_and_reuses_cache(self):
        with TemporaryDirectory() as tmp:
            update = cache.Update(tmp)
            update.chart("ABC", packet(1), full=True)
            update.chart("DEF", packet(2, ticker="DEF"), full=True)
            update.records["ABC"].update(through="2022-04-08", checked="2022-04-08", factors={})
            day = "2022-04-12"
            stamp = int(datetime(2022, 4, 11, tzinfo=timezone.utc).timestamp())
            update.quotes(
                {"quoteResponse": {"result": [dict(symbol=k, exDividendDate=stamp) for k in ("ABC", "DEF")]}}
            )
            self.assertEqual(update.hints["ABC"], "2022-04-11")
            bars = {k: {"date": day} for k in ("ABC", "DEF")}
            job = NS(
                net=Mock(),
                time_left=lambda: 500,
                clock=lambda: 0,
                sleep=Mock(),
                log=Mock(),
                chart_stopped=None,
                snapshots={"US": {"bars": bars}},
                listing={"US": bars},
                today=day,
            )
            job.net.cash_chart.return_value = packet(2, 3)
            update.finish(job, 0.3, RateLimited)
            cache.Update(tmp).finish(job, 0.3, RateLimited)
            job.net.cash_chart.assert_called_once_with("ABC")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], [cache.NAME])
            frame = candles().drop(columns="Dividends")
            cache.attach(frame, "ABC", tmp)
            self.assertEqual(metric_frame(frame, "ABC", "us")[0].Close.iloc[0], 45)
            update.chart("ABC", packet(1), full=True)
            self.assertEqual(update.records["ABC"]["factors"], {"2022-04-11": "0.98"})

    def test_cached_actions_filter_ex_dates_and_stale_hint(self):
        with TemporaryDirectory() as tmp:
            update = cache.Update(tmp)
            update.chart("ABC", packet(2, 3), full=True)
            update.hints["ABC"] = "2022-04-11"
            self.assertFalse(update.plan({"ABC": {"date": "2022-04-13"}}))
            record = update.records["ABC"]
            self.assertEqual(record["through"], "2022-04-13")
            self.assertEqual(cash.select(record, date(2022, 4, 6), date(2022, 4, 8)), ({}, []))
            self.assertEqual(
                cash.select(record, date(2022, 4, 6), date(2022, 4, 12))[0],
                {date(2022, 4, 11): Decimal(".9")},
            )
            update.hints["ABC"] = "2022-04-14"
            self.assertEqual(update.plan({"ABC": {"date": "2022-04-14"}}), ["ABC"])
            self.assertTrue(cash.select(record, date(2022, 4, 6), date(2022, 4, 14))[1])

    def test_quote_request_and_split_only_taiwan(self):
        net = Network.__new__(Network)
        net.crumb = None
        net.get_json = Mock()
        net.chart("ABC", "2y")
        self.assertEqual(net.get_json.call_args.args[1]["events"], "div,splits")
        net.chart("2330.TW", "2y")
        self.assertEqual(net.get_json.call_args.args[1]["events"], "splits")
        net.quote(["ABC"])
        self.assertIn("exDividendDate", net.get_json.call_args.args[1]["fields"])

    def test_missing_ex_day_amount_remains_pending_even_on_fresh_chart(self):
        with TemporaryDirectory() as tmp:
            update = cache.Update(tmp)
            update.hints["ABC"] = "2022-04-12"
            update.chart("ABC", packet(5), full=True)
            bars = {"ABC": {"date": "2022-04-12"}}
            self.assertEqual(update.plan(bars), ["ABC"])
            record = update.records["ABC"]
            self.assertEqual(cash.select(record, date(2022, 4, 6), date(2022, 4, 12))[1], [date(2022, 4, 12)])
            self.assertEqual(cash.select(record, date(2022, 4, 6), date(2022, 4, 11))[1], [])
            job = NS(
                net=Mock(),
                time_left=lambda: 60,
                clock=lambda: 0,
                sleep=Mock(),
                log=Mock(),
                chart_stopped=None,
                snapshots={"US": {"bars": bars}},
                listing={"US": bars},
                today="2022-04-12",
            )
            update.finish(job, 0.3, RateLimited)
            job.net.cash_chart.assert_not_called()
            self.assertEqual(cache.Update(tmp).records, update.records)

    def test_future_snapshot_does_not_create_or_apply_a_distribution(self):
        with TemporaryDirectory() as tmp:
            update = cache.Update(tmp)
            update.hints["ABC"] = "2022-04-14"
            update.chart("ABC", packet(5), full=True)
            self.assertEqual(update.plan({"ABC": {"date": "2022-04-13"}}), [])
            self.assertEqual(update.records["ABC"]["factors"], {"2022-04-11": "0.9"})
            self.assertEqual(update.plan({"ABC": {"date": "2022-04-14"}}), ["ABC"])
            net = Network.__new__(Network)
            net.crumb = None
            net.get_json = Mock()
            net.chart("^TWII", "2y")
            self.assertEqual(net.get_json.call_args.args[1]["events"], "splits")
