"""TPEx 11633, live corroboration, and the isolated historical import."""
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from breakout_alert.cash_dividend_basis import tw_tick
from breakout_alert.cash_evidence_reader import parse_action
from scripts.analytical_cash_series import local_ledger, metric_frame, signal_frame
from scripts.backfill_tw_cash import FIELDS, backfill
from scripts.collect_tw_cash_evidence import public_receipt
from scripts.tw_cash_decision import session_date, tpex_book, tpex_row

DAY = date(2026, 12, 29)
PREV = date(2026, 12, 28)
NOW = datetime.fromisoformat("2026-12-29T08:35:00+08:00")
LATER = NOW + timedelta(days=1)


def result(**kwargs):
    # 11633, 6488, 2026-12-29. Other scenarios below are synthetic.
    return {"代號": "6488", "除權息日期": "1151229", "除權息前收盤價": "532.00",
            "除權息參考價": "526.00", "現金股利": "6.00000000", "息值": "6.000000",
            "開始交易基準價": "526.00", "權或息": "除息", "權值加息值": "6.000000",
            "每仟股無償配股": "0", "現金增資股數": "0", "按持股比例仟股認購": "0",
            "現金增資認購價": "0", **kwargs}


def mixed():
    return result(代號="1234", 權或息="除權息", 除權息前收盤價="100", 除權息參考價="80.25",
                  現金股利="8", 息值="8", 開始交易基準價="80", 權值加息值="19.75",
                  每仟股無償配股="150", 現金增資股數="5000", 原股東認購股數="4000",
                  公開承銷股數="500", 員工認購股數="500", 按持股比例仟股認購="40", 現金增資認購價="86")


def live(ref):
    plan = {"股票代號": ref["代號"], "除權息日期": "115/12/29",
            "除權息": ref["權或息"], "現金股利": ref["現金股利"]}
    trade = {ref["代號"] + ".TWO": (PREV, D(ref["除權息前收盤價"]))}
    book = tpex_book(DAY, PREV, NOW, [plan], [ref], trade)
    event = public_receipt(book, [])["events"][0]
    factor = parse_action(event).verified_factor("TPEX", PREV)
    assert event["decisionFactor"] == (str(factor) if factor else None)
    return factor


class ReferenceTests(unittest.TestCase):
    def test_etf_grid_and_auction_are_distinct_from_calculation(self):
        self.assertEqual(tw_tick(D("49.99"), etf=True), D(".01"))
        self.assertEqual(tw_tick(D("50"), etf=True), D(".05"))
        self.assertEqual(tw_tick(D("50"), etf=False), D(".1"))
        ref = result(代號="00697B", 除權息日期="20261229", 除權息前收盤價="35.93", 除權息參考價="35.597",
                     現金股利="0.333", 息值="0.333", 權值加息值="0.333", 開始交易基準價="35.60")
        self.assertEqual(live(ref), D("35.597")/D("35.93"))
        self.assertIsNone(live(dict(ref, 代號="1234")))
        self.assertIsNone(live(dict(ref, 代號="00687C")))
        self.assertIsNone(live(dict(ref, 開始交易基準價="35.59")))
        over = result(代號="00697B", 除權息前收盤價="56.05", 除權息參考價="50.05", 開始交易基準價="50.05")
        self.assertEqual(live(over), D("50.05")/D("56.05"))
        self.assertIsNone(live(dict(over, 開始交易基準價="50.00")))

    def test_mixed_reference_and_opening_only_apply_cash(self):
        self.assertEqual(live(mixed()), D(".92"))
        ref = dict(mixed(), 現金增資股數="0", 現金增資認購價="0", 按持股比例仟股認購="0",
                   原股東認購股數="0", 公開承銷股數="0", 員工認購股數="0", 除權息參考價="80", 權值加息值="20")
        self.assertEqual(live(ref), D(".92"))
        for field in ("除權息參考價", "除權息前收盤價", "每仟股無償配股", "按持股比例仟股認購",
                      "現金增資認購價", "現金增資股數", "員工認購股數"):
            with self.subTest(field=field):
                self.assertEqual(tpex_row({**mixed(), field: ""}, PREV).kind, "pending")
        self.assertIsNone(live(dict(mixed(), 除權息參考價="80")))
        self.assertIsNone(live(dict(mixed(), 原股東認購股數="5000")))
        self.assertIsNone(live(dict(mixed(), 權或息="除息")))

    def test_live_notice_cannot_contradict_result_rates(self):
        plan = {"股票代號": "1234", "除權息日期": "1151229", "除權息": "除權息", "現金股利": "8",
                "每股無償配股率": "0.15", "現金增資配股率": "0.05", "現金增資認購價": "86"}
        for rate, kind in (("0.05", "mixed"), ("0.04", "pending")):
            book = tpex_book(DAY, PREV, NOW, [dict(plan, 現金增資配股率=rate)], [mixed()],
                             {"1234.TWO": (PREV, D(100))})
            self.assertEqual(book.events[0].kind, kind)

    def test_rounding_requires_independent_adjustment_value(self):
        ref = result(除權息前收盤價="100", 現金股利="1.234", 息值="1.234", 開始交易基準價="98.8",
                     除權息參考價="98.77", 權值加息值="1.234000")
        self.assertEqual(live(ref), D(".98766"))
        self.assertIsNone(live(dict(ref, 權值加息值="")))
        self.assertIsNone(live(dict(ref, 權值加息值="1.24")))
        self.assertIsNone(live(dict(ref, 除權息參考價="98.76")))

    def test_daily_placeholder_does_not_certify_absence(self):
        self.assertEqual(session_date("20261229"), DAY)
        plan = {"股票代號": "6488", "除權息日期": "1151229", "除權息": "息", "現金股利": "6"}
        book = tpex_book(DAY, PREV, NOW, [plan], [{"代號": "", "除權息日期": "20261229"}], {})
        self.assertFalse(book.complete)
        self.assertIsNone(public_receipt(book, [])["events"][0]["decisionFactor"])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(local_ledger.cache_clear)
        root = Path(tmp.name)
        self.source, self.archive, self.out = root / "inputs", root / "archive", root / "out"
        self.source.mkdir()
        self.symbol = "1234.TWO"
        self.file = self.out / "tw" / "tpex-2026-12-29.json"
        self.bars = self.archive / "tw" / self.symbol / "2026.csv"
        self.bars.parent.mkdir(parents=True)
        # Deliberately already split-adjusted: do not divide 8 by 50.
        self.bars.write_text("Date,Close,Volume\n2026-12-28,50,1200\n2026-12-29,46,1500\n")
        (self.archive / "manifest.json").write_text(json.dumps({"markets": {"tw": {
            "firstDate": "2017-12-26", "lastDate": "2026-12-29"}}}))
        self.frame = pd.DataFrame({"Close": [50., 46.], "Volume": [1200, 1500]}, index=pd.to_datetime([PREV, DAY]))
        self.write(mixed())

    def write(self, row):
        with (self.source / "daily.csv").open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(row))
            writer.writeheader()
            writer.writerow(row)

    def import_at(self, published=None, now=LATER):
        dates = {"daily.csv": published} if published else {}
        return backfill(self.source, self.archive, self.out, dates, clock=lambda: now)

    def test_idempotent_import_no_fake_publication_or_duplicate_capital(self):
        original = self.bars.read_bytes()
        self.assertEqual(self.import_at()["mixed"], 1)
        first = self.file.read_bytes()
        self.assertEqual(self.import_at(now=LATER + timedelta(days=1))["written"], 0)
        self.assertEqual(self.file.read_bytes(), first)
        ledger = local_ledger(self.out)
        self.assertEqual(ledger.for_close(self.symbol, PREV, DAY), ({}, []))
        self.assertEqual(ledger.as_traded(self.symbol, PREV, LATER.date()), ({}, []))
        after = self.frame.copy()
        after.loc[pd.Timestamp(LATER.date())] = [47, 1600]
        adjusted, info = metric_frame(after, self.symbol, "tw", ledger)
        self.assertEqual(list(adjusted.Close), [46, 46, 47])
        self.assertEqual(info["status"], "已核實現金除息")
        pd.testing.assert_series_equal(after.Volume, adjusted.Volume)
        self.assertEqual(self.bars.read_bytes(), original)
        self.assertFalse((self.out / "tw-recent.json").exists())
        self.write(dict(mixed(), 現金股利="1"))
        with self.assertRaises(ValueError):
            self.import_at()
        self.assertEqual(self.file.read_bytes(), first)

    def test_proven_public_date_is_for_replay_only_and_live_has_priority(self):
        self.import_at(NOW.isoformat())
        data = json.loads(self.file.read_bytes())
        self.assertEqual(datetime.fromisoformat(data["knownAt"]), LATER)
        self.assertEqual(data["events"][0]["publishedAt"], NOW.isoformat())
        ledger = local_ledger(self.out)
        self.assertEqual(ledger.for_close(self.symbol, PREV, DAY), ({}, []))
        stream, cuts = signal_frame(self.frame, self.symbol, "tw", ledger)
        self.assertEqual(cuts, ())
        self.assertAlmostEqual(stream.Close.iloc[-1], 50)
        self.assertEqual(list(self.frame.Close), [50, 46])
        ledger.add(self.symbol, DAY, LATER, D(".94"))
        self.assertEqual(ledger.as_traded(self.symbol, PREV, DAY), ({DAY: D(".92")}, []))
        self.assertEqual(ledger.as_traded(self.symbol, PREV, LATER.date())[1], [LATER.date()])

    def test_late_publication_no_retroactive_action_or_untraded_prior(self):
        self.import_at(LATER.isoformat())
        ledger = local_ledger(self.out)
        self.assertEqual(ledger.as_traded(self.symbol, PREV, DAY), ({}, []))
        self.bars.write_text("Date,Close,Volume\n2026-12-28,50,0\n2026-12-29,46,1500\n")
        self.out = self.out.parent / "untraded"
        self.assertEqual(self.import_at()["pending"], 1)
        self.assertEqual(local_ledger(self.out).for_close(self.symbol, PREV, LATER.date()), ({}, [DAY]))

    def test_wrong_publication_clock_or_duplicate_conflict_fails_closed(self):
        for at in ("2026-12-28T08:00:00+08:00", "2026-12-31T09:00:00+08:00", "2026-12-29T01:00:00"):
            with self.assertRaises(ValueError):
                self.import_at(at)
        other = {k: mixed().get(v, "") for k, v in FIELDS.items()}
        other["CashDivdend"] = "7"
        (self.source / "second.json").write_text(json.dumps([other]))
        with self.assertRaises(ValueError):
            self.import_at()
        self.assertFalse(self.file.exists())
