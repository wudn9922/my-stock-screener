"""Small deterministic cash-dividend incidence fixtures; never query a provider."""
import copy
from datetime import date, timedelta
import unittest

from scripts.audit_cash_dividend_signals import cash_events, scan


def tape(prices):
    dates = []
    day = date(2025, 1, 1)
    while len(dates) < len(prices):
        if day.weekday() < 5:
            dates.append(day.isoformat())
        day += timedelta(days=1)
    return list(zip(dates, prices, strict=True))


class CashDividendReplayTest(unittest.TestCase):
    def test_raw_false_break_is_not_a_downside_alert_and_no_mutation(self):
        bars = tape([100.0] * 20 + [103, 96, 96.5, 97])
        old = copy.deepcopy(bars)
        day = bars[21][0]
        rows, skipped = scan(bars, {day: 8}, day, bars[-1][0])
        self.assertFalse(skipped)
        row, = rows
        self.assertTrue(row["break"])
        self.assertTrue(row["falseBreak"])
        self.assertTrue(row["divergent3"])
        self.assertFalse(row["adjustedBelowBand"])
        self.assertTrue(row["rawBreakNoLongerBelowBand"])
        self.assertEqual(bars, old)
        expected = (100 + 3 * 2 / 21) * (103 - 8) / 103
        self.assertAlmostEqual(row["cashEMA"], expected + (96 - expected) * 2 / 21)

    def test_genuine_downside_remains_and_future_ex_date_does_not_change_it(self):
        bars = tape([100.0] * 20 + [103, 88, 88, 85, 92, 90])
        day, later = bars[21][0], bars[25][0]
        row = scan(bars, {day: 8}, day, bars[-1][0])[0][0]
        self.assertTrue(row["break"])
        self.assertFalse(row["falseBreak"])
        self.assertTrue(row["adjustedBelowBand"])
        self.assertFalse(row["rawBreakNoLongerBelowBand"])
        self.assertEqual(row, scan(bars, {day: 8, later: 4}, day, bars[-1][0])[0][0])
        self.assertEqual(row, scan(bars, {day: 8, later: 4}, day, bars[23][0])[0][0])

    def test_second_dividend_compounds_without_reapplying_the_first(self):
        bars = tape([100.0] * 20 + [103, 96, 105, 99, 100, 101])
        a, b = bars[21][0], bars[23][0]
        rows, _ = scan(bars, {a: 8, b: 6}, a, bars[-1][0])
        one, two = rows
        expected = one["cashEMA"] + (105 - one["cashEMA"]) * 2 / 21
        expected *= (105 - 6) / 105
        self.assertAlmostEqual(two["cashEMA"], expected + (99 - expected) * 2 / 21)

    def test_suspended_preclose_or_no_ex_day_is_not_imputed(self):
        bars = tape([100.0] * 20 + [103, 96, 97, 98])
        day = bars[21][0]
        positions = {d: i for i, (d, _) in enumerate(bars)}
        for i in range(21, len(bars)):
            positions[bars[i][0]] += 1
        rows, skipped = scan(bars, {day: 8, "2025-02-22": 4}, day, "2025-02-28", positions)
        self.assertFalse(rows)
        self.assertEqual(skipped["nonadjacent_preclose"], 1)
        self.assertEqual(skipped["ex_date_without_trade"], 1)

    def test_missing_followup_is_not_three_trading_days(self):
        bars = tape([100.0] * 20 + [103, 96, 96.5, 97])
        day = bars[21][0]
        positions = {d: i for i, (d, _) in enumerate(bars)}
        positions[bars[-1][0]] += 1
        row = scan(bars, {day: 8}, day, bars[-1][0], positions)[0][0]
        self.assertTrue(row["falseBreak"])
        self.assertFalse(row["followupKnown"])
        self.assertFalse(row["divergent3"])

    def test_separate_cash_and_stock_distributions_and_reject_conflicts(self):
        first = {"exDate": "2025-06-17", "perShare": 2, "year": "113Q1"}
        second = {**first, "perShare": 1, "year": "113Q2"}
        doc = {"stockDividends": {"events": [{"exDate": first["exDate"], "perShare": 6}],
                                  "cashEvents": [first, first, second]}}
        self.assertEqual(cash_events(doc), {"2025-06-17": 3.0})
        self.assertIsNone(cash_events({}))
        self.assertEqual(cash_events({"stockDividends": {"cashEvents": []}}), {})
        doc["stockDividends"]["cashEvents"].append({**first, "perShare": 6})
        with self.assertRaises(ValueError):
            cash_events(doc)
