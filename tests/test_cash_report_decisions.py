"""Offline contracts covering actual market warning / general builder / screener metrics."""
from datetime import date, datetime, time
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import report_metrics as metrics
from scripts import analytical_cash_series as cash
from scripts import build_breakouts as bo
from scripts import audit_cash_decision_metrics as diagnostic
from scripts import build_breakout_warning as warning
from scripts.collect_tw_cash_evidence import install_receipts
from scripts.tw_cash_decision import ORIGINS, action
from breakout_alert.cash_dividend_basis import SessionBook


def frame(count=92):
    days = pd.bdate_range("2025-01-06", periods=count)
    closes = np.full(count, 100.)
    if count > 70:
        closes[70] = 104.
        closes[71:] = 94.
    return pd.DataFrame({"Open":closes, "High":closes+1, "Low":closes-1, "Close":closes,
                         "Volume":np.full(count, 2_000_000)}, index=days)


def when(day, hour=8):
    return datetime.combine(day, time(hour, 40), cash.TZ)


def receipt(df, ticker="2330.TW"):
    prev, day = tuple(d.date() for d in df.index[70:72])
    a = action(ticker,D("10"),"cash",D("104"),D("94"),prev,origin=ORIGINS["TWSE"])
    return SessionBook("TWSE",day,when(day),False,(a,))


class CashReportTests(unittest.TestCase):
    def test_tw_paired_replay_uses_retrospective_ledger(self):
        raw = frame()
        ex = raw.index[71].date()
        for factors in ({}, {ex: D("0.9")}):
            with self.subTest(factors=factors):
                adjusted, info = cash.metric_frame(
                    raw, "2330.TW", "TW", diagnostic.Retrospective(factors)
                )
                pd.testing.assert_frame_equal(adjusted, cash.scaled(raw, factors, forward=False))
                self.assertEqual(info and info["effectiveSessions"], [ex.isoformat()] if factors else None)

    def test_collected_document_and_archive_consumer_agree_and_dont_mutate_input(self):
        raw = frame()
        original = raw.copy()
        book = receipt(raw)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_receipts(root, book.effective, [(book, [])])
            ledger = cash.local_ledger(root)
            snapshot, info = cash.metric_frame(raw, "2330.TW", "tw", ledger)
            stream, cuts = cash.signal_frame(raw, "2330.TW", "tw", ledger)
        self.assertEqual(cuts, ())
        self.assertEqual(info["effectiveSessions"], [book.effective.isoformat()])
        self.assertAlmostEqual(snapshot.Close.iloc[70],94)
        self.assertAlmostEqual(snapshot.Close.iloc[71],94)
        self.assertEqual(stream.Close.iloc[70],104)
        self.assertAlmostEqual(stream.Close.iloc[71],104)
        pd.testing.assert_frame_equal(raw, original)
        pd.testing.assert_series_equal(snapshot.Volume, raw.Volume)
        # Future ex-day/knowledge cannot alter a prefix, including scale/float values.
        p,_ = cash.signal_frame(raw.iloc[:71], "2330.TW", "tw", ledger)
        pd.testing.assert_frame_equal(p, raw.iloc[:71])
        for symbol, market in [("2317.TW","TW"),("^TWII","TW"),("AAPL","US")]:
            self.assertIs(cash.signal_frame(raw,symbol,market,ledger)[0],raw)

    def test_five_day_barrier_and_live_monthly_engine_use_the_same_causal_units(self):
        raw = frame(85)
        book = receipt(raw)
        ledger = cash.Ledger()
        ledger.add("2330.TW", book.effective, book.known_at, D(94)/D(104))
        adjusted, _ = cash.signal_frame(raw,"2330.TW","tw",ledger)
        calendar = list(raw.index)
        signal = calendar[70]
        self.assertIn((signal,"ema20",False), warning.stock_events(raw,calendar,"tw",["ema20"]))
        self.assertIn((signal,"ema20",True), warning.stock_events(adjusted,calendar,"tw",["ema20"]))
        def calculate(book):
            p = bo.build_market({"2330.TW":raw},"offline","tw",as_of=raw.index[-1],
                                strategy_specs=warning.EMA_SPEC,window_specs=(("1m",21,"test"),),cash_ledger=book)
            return p["windows"]["1m"]["strategies"]["ema20"]["comparison"]["rules"]["hold5"]
        self.assertEqual(calculate(cash.Ledger())["wins"],0)
        self.assertEqual(calculate(ledger)["wins"],1)

    def test_unknown_crossing_not_counted_as_a_failure_no_future_knowledge_on_a_late_release(self):
        raw = frame(85)
        dates = [d.date() for d in raw.index]
        ex = dates[71]
        ledger = cash.Ledger()
        ledger.add("2330.TW", ex, when(dates[68]), None)
        ledger.add("2330.TW", ex, when(dates[73]), D(94)/D(104))
        stream, cuts = cash.signal_frame(raw,"2330.TW","TW",ledger)
        self.assertEqual(cuts,(pd.Timestamp(ex),pd.Timestamp(dates[73])))
        self.assertNotIn(raw.index[70], {d for d,_,_ in warning.stock_events(stream,list(raw.index),"tw",
                         ["ema20"],cash_boundaries=cuts)})
        on_ex, info = cash.metric_frame(raw.iloc[:72],"2330.TW","TW",ledger)
        self.assertEqual(info["status"],"除息未確認")
        self.assertEqual(on_ex.Close.iloc[70],104)
        late,info = cash.metric_frame(raw,"2330.TW","TW",ledger)
        self.assertEqual(info["status"],"已核實現金除息")
        self.assertAlmostEqual(late.Close.iloc[70],94)

    def test_actual_quotes_turnover_volume_and_price_index_relative_strength_are_unchanged(self):
        raw = frame()
        issuer, other = "2330.TW","2317.TW"
        book = receipt(raw)
        ledger = cash.Ledger()
        ledger.add(issuer,book.effective,book.known_at,D(94)/D(104))
        bench = pd.Series(np.linspace(100,110,len(raw)),index=raw.index)
        def values(sym, store):
            return metrics.compute_stock_metrics(raw,bench,"^TWII",market="TW",symbol=sym,cash_ledger=store)
        base, new = values(issuer,cash.Ledger()), values(issuer,ledger)
        self.assertNotEqual(base["ma"],new["ma"])
        self.assertNotEqual(base["fromHi52"],new["fromHi52"])
        self.assertNotEqual(base["r21"],new["r21"])
        for field in ("r5","r63","r126","ytd","rs21","rs63","rsScore","turnover20","volumeAvg20","volVsPrev","atrPct","range20"):
            self.assertEqual(base[field],new[field],field)
        self.assertEqual(new["cashDecision"]["relativeStrength"],"price-vs-price")
        self.assertEqual(values(other,cash.Ledger()), values(other,ledger))
        self.assertEqual(values("^TWII",cash.Ledger()),values("^TWII",ledger))

    def test_unreadable_evidence_falls_back_to_price_only_instead_of_stopping_the_market(self):
        raw = frame()
        for error in (ValueError("cash history date mismatch"), KeyError("venue"), OSError("unreadable")):
            cash.published_ledger.cache_clear()
            self.addCleanup(cash.published_ledger.cache_clear)
            with patch.object(cash, "local_ledger", side_effect=error) as read, patch("builtins.print") as log:
                self.assertIs(cash.signal_frame(raw, "2330.TW", "tw")[0], raw)
                self.assertEqual(cash.metric_frame(raw, "2317.TW", "TW"), (raw, None))
            read.assert_called_once_with()
            self.assertIn("::warning::", log.call_args.args[0])

    def test_expired_compact_does_not_erase_immutable_history(self):
        raw = frame(85)
        b = receipt(raw)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_receipts(root, b.effective, [(b, [])])
            (root / "tw-recent.json").unlink()
            ledger = cash.local_ledger(root)
            fs, pending = ledger.for_close("2330.TW",date(2025,1,1),date(2028,1,1))
            self.assertEqual(fs, {b.effective:D(94)/D(104)})
            self.assertFalse(pending)

    def test_vector_audit_is_the_production_five_day_rule_not_a_second_definition(self):
        raw = frame(86)
        dates = list(raw.index)
        position = {d:i for i,d in enumerate(dates)}
        b=receipt(raw)
        views=(raw,cash.scaled(raw,{b.effective:D(94)/D(104)},forward=True))
        for bars in views:
            for source in (bars, bars.drop(index=dates[76])):
                atr=pd.Series(np.full(len(source),1.),index=source.index)
                level=np.full(len(source),99.)
                eligible=np.ones(len(source),dtype=bool)
                eligible[62]=False
                hits=[61,62,64,68,70,72,74,len(source)-3]
                outcomes=[bo.evaluate_attempt(source,idx,level[idx],atr,dates,position)
                          for idx in hits if eligible[idx]]
                out=diagnostic.count_hold(source,np.asarray([position[d] for d in source.index]),eligible,
                                          hits,level,atr.to_numpy(),source.index[55])
                self.assertEqual(out["signals"],len(outcomes))
                self.assertEqual(out["complete"],sum(v["status"]=="complete" for v in outcomes))
                self.assertEqual(out["held"],sum(v["wins"].get("hold5",False) for v in outcomes))

    def test_correction_for_dividend_before_first_input_cannot_cut_an_already_post_ex_window(self):
        raw=frame(85)
        dates=[d.date() for d in raw.index]
        ledger=cash.Ledger()
        ex=dates[5]
        ledger.add("2330.TW",ex,when(ex),None)
        ledger.add("2330.TW",ex,when(dates[45]),D("0.9"))
        segment=raw.iloc[10:]
        result,cuts=cash.signal_frame(segment,"2330.TW","TW",ledger)
        self.assertIs(result,segment)
        self.assertEqual(cuts,())
