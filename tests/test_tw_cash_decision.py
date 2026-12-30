"""TWSE public 89748/11873 rows from December 30 and TPEx schema boundary cases."""
from datetime import date, datetime
from decimal import Decimal as D
import unittest

from breakout_alert.cash_dividend_basis import basis_for
from scripts.tw_cash_decision import csv_rows, number, session_date, tpex_book, twse_book

DAY = date(2026, 12, 30)
PREV = date(2026, 12, 29)
NOW = datetime.fromisoformat("2026-12-30T08:35:00+08:00")


def twplan(code, flag, amount):
    return {"Code": code, "Date": "1151230", "Exdividend": flag, "CashDividend": amount}


def twref(code, close, opening, previous="115/12/29"):
    return {"證券代號": code, "前日收盤價": close, "本日開盤競價基準": opening, "最近成交日": previous}


class LicensedCashSourceTests(unittest.TestCase):
    def test_listed_official_opening_benchmark_rounds_to_the_stock_tick(self):
        plans = [twplan("1707", "息", "1.9"), twplan("2247", "息", "5"), twplan("7631", "息", "1.986552")]
        refs = [twref("1707", "78.70", "76.80"), twref("2247", "207.50", "202.50"),
                twref("7631", "99.80", "97.80"), twref("2382", "280", "280")]
        book = twse_book(DAY, PREV, NOW, plans, refs, {"1707", "2247", "7631", "2382"})
        for code, prior, amount in (("1707", "78.70", "1.9"), ("2247", "207.5", "5"), ("7631", "99.80", "1.986552")):
            result = basis_for(code + ".TW", "TWSE", NOW, [PREV, DAY], [book])
            self.assertTrue(result.downside_allowed)
            self.assertEqual(result.factor(PREV), (D(prior) - D(amount)) / D(prior))
        self.assertTrue(basis_for("2382.TW", "TWSE", NOW, [PREV, DAY], [book]).downside_allowed)
        self.assertFalse(basis_for("9999.TW", "TWSE", NOW, [PREV, DAY], [book]).downside_allowed)

    def test_missing_cash_rights_mismatch_or_no_previous_trade_is_not_zero(self):
        plans = [twplan("1234", "權", 0), twplan("1707", "息", ""), twplan("2247", "息", 5),
                 twplan("7631", "權息", 1), twplan("1238", "息", 2)]
        refs = [twref("1707", "80", "79"), twref("2247", "207.5", "204"),
                twref("7631", "99.8", "97.8"), twref("1238", "60", "58", "115/12/24")]
        book = twse_book(DAY, PREV, NOW, plans, refs, {"1707", "2247", "7631", "1238"})
        for code in ("1707", "2247", "7631", "1238"):
            b = basis_for(code + ".TW", "TWSE", NOW, [PREV, DAY], [book])
            self.assertEqual(b.events, ())
            self.assertFalse(b.downside_allowed, code)
        self.assertTrue(basis_for("1234.TW", "TWSE", NOW, [PREV, DAY], [book]).downside_allowed)
        self.assertIsNone(number(""))
        self.assertEqual(number(0), 0)

    def test_wrong_session_incomplete_roster_block_duplicate_or_denial_fail_closed(self):
        p, r = twplan("1707", "息", "1.9"), twref("1707", "78.7", "76.8")
        for pp, rr, ids in (([p, p], [r], {"1707"}), ([p], [r, r], {"1707"}), ([], [r], {"1707"}),
                            ([p], [r], {"1707", "2382"}), ([p], [dict(r, 最近成交日="115/12/28")], {"1707"})):
            with self.assertRaises(ValueError):
                twse_book(DAY, PREV, NOW, pp, rr, ids)
        with self.assertRaises(ValueError):
            twse_book(DAY, PREV, NOW.replace(hour=9), [p], [r], {"1707"})
        for invalid in ("<html>block</html>", "foo,bar\n1,2", "A,B\n1", "A,B,B\n1,2,3"):
            with self.assertRaises(ValueError):
                csv_rows(invalid, ("A", "B"))
        self.assertEqual(csv_rows("\ufeff標題\nA,B\n1,2", ("A", "B")), [{"A": "1", "B": "2"}])
        self.assertEqual(session_date("1151230"), DAY)
        self.assertEqual(session_date("115年12月30日"), DAY)

    def test_otc_sources_and_independent_preclose_are_all_required(self):
        plan = {"股票代號": "9999", "除權息日期": "115/12/30", "除權息": "息", "現金股利": "3"}
        ref = {"代號": "9999", "除權息日期": "115/12/30", "除權息前收盤價": "45",
               "除權息參考價": "42", "權或息": "息", "息值": "3.0", "現金股利": "3"}

        def b(refs, prior):
            return basis_for("9999.TWO", "TPEX", NOW, [PREV, DAY],
                             [tpex_book(DAY, PREV, NOW, [plan], refs, prior)])

        self.assertTrue(b([ref], {"9999.TWO": (PREV, D(45))}).downside_allowed)
        for refs, closes in (([], {}), ([ref], {}), ([ref], {"9999.TWO": (PREV, D(44))}),
                             ([dict(ref, 息值="2.90")], {"9999.TWO": (PREV, D(45))})):
            self.assertFalse(b(refs, closes).downside_allowed)
