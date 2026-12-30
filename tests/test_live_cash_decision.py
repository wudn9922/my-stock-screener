"""Real MA and alert-state code, with an offline public receipt and fake deliveries."""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import unittest

import pandas as pd

from breakout_alert.breakout_engine import BreakoutEngine
from breakout_alert.cash_evidence_reader import IssuerIndex, PublicCashReader
from breakout_alert.drawing_alerts import MESSAGE_MAX_LENGTH, annotate_packed, pack_alert_messages
from breakout_alert.market_data_provider import MarketDataProvider
from breakout_alert.web_push import drawing_message
from scripts.collect_tw_cash_evidence import compact_live, public_receipt, save
from scripts.tw_cash_decision import ORIGINS, action
from breakout_alert.cash_dividend_basis import SessionBook

PREV = date(2026,12,29)
DAY = date(2026,12,30)
NOW = datetime(2026,12,30,1,5,tzinfo=timezone.utc)


def bundle(kind="cash", at=NOW, issuer="1707.TW"):
    a = action(issuer,D(5),kind,D(100),D(95),PREV,origin=ORIGINS["TWSE"],
               reference_kind="auction",tick=D(".1"))
    book = SessionBook("TWSE",DAY,at,False,(a,))
    row = public_receipt(book, [])
    return {"version":1,"scope":"positive-evidence-only","through":DAY.isoformat(),
            "sessions":{DAY.isoformat():[row]}}, book


class FakeStore:
    def __init__(self, state):
        self.state = state

    def get_states_for_stock(self, group, ticker):
        return [self.state] if self.state else []

    def upsert_alert_state(self, **kw):
        self.state = kw


class LiveCashDecisionTests(unittest.TestCase):
    def test_runner_opt_in_preserves_zero_arg_replacements_without_public_io(self):
        from breakout_alert.drawing_alerts import DrawingAlertEngine
        from breakout_alert.runner import connect_cash_reader

        class LegacyQuotes:
            pass

        reader = Mock()
        drawing = DrawingAlertEngine(store=FakeStore(None), notifier=Mock())
        self.assertIsNone(connect_cash_reader(drawing, connect_cash_reader(LegacyQuotes(), reader)))
        self.assertIsNone(drawing.cash_reader)
        real = MarketDataProvider()
        self.assertIs(connect_cash_reader(drawing, connect_cash_reader(real, reader)), reader)
        self.assertIs(real.cash_reader, reader)
        self.assertIs(drawing.cash_reader, reader)
        reader.read.assert_not_called()

    def test_web_factor_is_from_the_same_reference_proof(self):
        doc, _ = bundle()
        item = doc["sessions"][DAY.isoformat()][0]["events"][0]
        self.assertEqual(item["decisionFactor"], "0.95")
        doc, _ = bundle(kind="pending")
        self.assertIsNone(doc["sessions"][DAY.isoformat()][0]["events"][0]["decisionFactor"])

    def observe(self, ticker, price, doc, old):
        fetch = Mock(return_value=doc)
        rd = PublicCashReader(fetch=fetch,clock=lambda: 1000.,previous=lambda _: PREV)
        provider = MarketDataProvider(cash_reader=rd)
        bars = pd.DataFrame({"Close":[100.,100.,100.,100.]},
                            index=pd.to_datetime(["2026-12-23","2026-12-24","2026-12-28","2026-12-29"]))
        provider.get_daily_frames = Mock(return_value={ticker:bars})
        provider.get_minute_frames = Mock(return_value={})
        cfg = {"ticker":ticker,"market":"TW","group_id":"g","group_name":"group","ma_list":[3]}
        quotes = {ticker:NS(price=price,display_name="",source="offline",quoted_at=NOW.isoformat())}
        decision = NS(session_type="regular", local_time=NOW.isoformat(), session_date=DAY.isoformat(),slot_key="1",interval_minutes=1)
        analysis = provider.build_analytics([cfg],quotes,{"TW":decision})[ticker]
        store, notifier = FakeStore(old), Mock()
        notifier.send_breakout.return_value = True
        with patch("breakout_alert.breakout_engine.is_state_stale",return_value=False):
            result = BreakoutEngine(store,notifier).process_config(config=cfg,quote=quotes[ticker],analysis=analysis,decision=decision)
        return analysis, store, notifier, result

    def test_basis_change_never_delivers_but_real_ex_day_break_still_can(self):
        old = {"ma_period":3,"previous_side":"below","last_price":100.,"metadata":{"session_date":PREV.isoformat()}}
        doc, _ = bundle()
        a, store, notifier, result = self.observe("1707.TW",95.,doc,old)
        self.assertEqual(a.ma_values, {"3":95.})
        self.assertEqual(store.state["metadata"]["cashDecision"]["previousToCurrent"], "0.95")
        notifier.send_breakout.assert_not_called()
        self.assertNotEqual(result[0].action,"alert_sent")
        _, _, notifier, result = self.observe("1707.TW",92.,doc,old)
        notifier.send_breakout.assert_called_once()
        self.assertEqual(result[0].direction, "breakout_down")

    def test_known_pending_only_suppresses_same_ticker_session_downside_not_other_alerts(self):
        doc, _ = bundle(kind="pending")
        old = {"ma_period":3,"previous_side":"above","last_price":101.,"metadata":{"session_date":PREV.isoformat()}}
        a, store, note, outcome = self.observe("1707.TW",90.,doc,old)
        self.assertEqual(a.ma_values,{"3":100.})
        self.assertIn("除息未確認",outcome[0].message)
        self.assertEqual(store.state["previous_side"],"above")
        note.send_breakout.assert_not_called()
        _, _, note, outcome = self.observe("2382.TW",90.,doc,old)
        note.send_breakout.assert_called_once()
        self.assertEqual(outcome[0].direction,"breakout_down")

    def test_future_or_late_filing_cannot_change_earlier_decision(self):
        doc, _ = bundle(at=NOW.replace(hour=3))
        reader = PublicCashReader(fetch=lambda:doc, clock=lambda:1, previous=lambda _:PREV)
        self.assertIsNone(reader.read("1707.TW",NOW,PREV).today_cash)
        self.assertEqual(reader.read("1707.TW",NOW.replace(hour=4),PREV).today_cash,5)
        self.assertIsNone(reader.read("^TWII",NOW))
        self.assertIsNone(reader.read("AAPL",NOW))
        zero = reader.read("2382.TW",NOW,PREV)
        self.assertFalse(zero.today_pending)
        self.assertEqual(zero.basis.factor(PREV),1)

    def test_web_notifications_annotate_only_and_live_file_is_immutable_and_anonymous(self):
        kwargs = dict(ticker="1707.TW",symbol="1707.TW",display_name="",label="水平線",level=98,price=95,
                      direction="breakout_down",timeframe="1D")
        raw = drawing_message(**kwargs)
        actual = drawing_message(**kwargs,cash_note="今日除息 5 元")
        self.assertEqual(actual["title"],raw["title"])
        self.assertEqual(actual["body"],raw["body"]+"｜今日除息 5 元")
        self.assertIn("95.00",actual["body"])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"d.json"
            out = Path(d)/"live.json"
            doc, b = bundle()
            self.assertTrue(save(p, DAY,[(b,[])]))
            self.assertTrue(compact_live(out,p,DAY))
            self.assertFalse(compact_live(out,p,DAY))
            calls = Mock(return_value=doc)
            reader = PublicCashReader(fetch=calls,clock=lambda:3,previous=lambda _:PREV)
            reader.read("1707.TW",NOW,PREV)
            reader.read("2382.TW",NOW,PREV)
            calls.assert_called_once_with()

    def test_earlier_notice_protects_only_targeted_day_if_morning_reference_missing(self):
        doc, _ = bundle()
        doc["sessions"] = {PREV.isoformat():[{"session":PREV.isoformat(),"venue":"TWSE","source":ORIGINS["TWSE"],
                            "knownAt":"2026-12-29T00:35:00+00:00","events":[],"unavailable":[],
                            "announced":[[DAY.isoformat(),"1707.TW"]]}]}
        ticks = iter((1.,1.,1.,302.))
        rd = PublicCashReader(fetch=lambda:deepcopy(doc),clock=lambda:next(ticks),previous=lambda _:PREV)
        self.assertTrue(rd.read("1707.TW",NOW,PREV).today_pending)
        self.assertFalse(rd.read("2382.TW",NOW,PREV).today_pending)
        self.assertFalse(rd.read("1707.TW",NOW.replace(day=29),PREV).today_pending)
        doc["sessions"][DAY.isoformat()] = [{"session":DAY.isoformat(),"venue":"TWSE","source":ORIGINS["TWSE"],
                                            "knownAt":NOW.isoformat(),"events":[],"unavailable":[],
                                            "cleared":["1707.TW"]}]
        self.assertFalse(rd.read("1707.TW",NOW,PREV).today_pending)

    def test_drawing_note_does_not_create_an_extra_message_or_change_raw_line(self):
        block = "📐 1707.TW｜Atlas 畫線\n🚨 向上突破 96.50｜現價 97.00\n上方最近畫線 " + "A" * 180
        original = pack_alert_messages([block] * 13)
        annotated = [(annotate_packed(msg, ["1707.TW 今日除息 1.9 元"]), ids) for msg, ids in original]
        self.assertEqual([i for _, i in original], [i for _, i in annotated])
        for msg, _ in annotated:
            self.assertIn("今日除息 1.9 元", msg)
            self.assertIn("96.50｜現價 97.00", msg)
            self.assertLessEqual(len(msg), MESSAGE_MAX_LENGTH)

    def test_malformed_or_retracted_latest_bundle_does_not_erase_last_good_event(self):
        good, _ = bundle()
        broken = {**good, "sessions":{DAY.isoformat():[{"venue":"TWSE"}]}}
        erased = {**good, "sessions":{}}
        clock = iter((1.,303.,605.))
        reader = PublicCashReader(fetch=Mock(side_effect=[good,broken,erased]),clock=lambda:next(clock),previous=lambda _:PREV)
        for _ in range(3):
            self.assertEqual(reader.read("1707.TW",NOW,PREV).today_cash,D(5))

    def test_per_holding_lookups_do_not_rescan_other_issuers_or_years(self):
        doc,_=bundle()
        day=DAY.isoformat()
        row=doc["sessions"][day][0]
        row["announced"]=[["2027-01-05","2382.TW"]]
        idx=IssuerIndex(doc)
        single=idx.view("1707.TW",DAY)["sessions"][day]
        self.assertEqual(sum(len(r["events"]) for r in single),1)
        self.assertFalse(any(r.get("announced") for r in single))
        other=idx.view("2382.TW",DAY)["sessions"][day]
        self.assertEqual(sum(len(r["events"]) for r in other),0)
        self.assertTrue(any(r.get("announced") for r in other))
        unrelated=idx.view("2330.TW",DAY)["sessions"]
        self.assertEqual(list(unrelated),[day])
        self.assertFalse(any(r["events"] or r.get("announced") for r in unrelated[day]))

    def test_pending_day_failure_is_not_released_as_a_false_alert_next_morning(self):
        empty,_=bundle(issuer="1707.TW")
        for price, expects in ((90.,False),(102.,True)):
            # 2382's prior ex-day downward signal was withheld. Now there is
            # no new event for that ticker; only a fresh, actual crossing counts.
            old={"ma_period":3,"previous_side":"above","last_price":price,
                 "metadata":{"session_date":PREV.isoformat(),"cashDecision":{"tag":"","todayPending":True}}}
            _,_,note,_=self.observe("2382.TW",90.,empty,old)
            self.assertEqual(note.send_breakout.called,expects)
