"""Batch 32: the non-operating-income guard and precise history/margin wording."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from scripts import conservative_pe_quantitative as q


END = "2026-09-30"
TODAY = date(2026, 12, 25)
QUARTERS = [f"{year}-{day}" for year in range(2016, 2027)
            for day in ("03-31", "06-30", "09-30", "12-31")][:-1]
ALL_CAUSES = "這個幅度是所有原因合計，不是單一原因造成的。"


class Batch32QuantTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, ends, values, market="TW"):
        symbol = "1234.TW" if market == "TW" else "TEST"
        (self.folder / f"{symbol}.json").write_text(
            json.dumps({"quarterly": {"end": ends, "values": values}}), encoding="utf-8")
        return {"symbol": symbol, "market": market,
                "baseline": {"basis": "ttm", "end": ends[-1]}}

    def unusual(self, count, ordinary_quarters=0, ordinary_operating=20):
        # Last quarter earns an extra 30 outside operations. TTM pretax=70,
        # ordinary non-operating income=36, so absent the guard the gain is 30/70.
        # Each high-operating quarter at the start excludes one TTM comparison.
        days = [date.fromisoformat(day) for day in QUARTERS[-count:]]
        pretax = [10] * (count - 1) + [40]
        operating = [1] * count
        operating[:ordinary_quarters] = [ordinary_operating] * ordinary_quarters
        net = [p * .8 for p in pretax]
        return q.unusual_gain(days, net, pretax, operating)

    def test_ninety_percent_non_operating_history_inclusive(self):
        # 23 quarters -> 20 TTM windows, 18/20 have op < pretax/2.
        self.assertEqual(self.unusual(23, 2), 0)
        # 17/20, including equality as not "less than half".
        self.assertAlmostEqual(self.unusual(23, 3), 30 / 70)
        self.assertAlmostEqual(self.unusual(23, 3, ordinary_operating=17), 30 / 70)

    def test_at_least_sixteen_comparable_positive_pretax_windows(self):
        self.assertEqual(self.unusual(19), 0)  # 16 comparable
        self.assertAlmostEqual(self.unusual(18), 30 / 70)  # 15 comparable
        # A missing operating quarter removes four comparable windows without
        # changing the recent income or making missing data count as a low ratio.
        days = [date.fromisoformat(day) for day in QUARTERS[-22:]]
        pre = [10] * 21 + [40]
        op = [1] * 22
        op[5] = None
        self.assertAlmostEqual(q.unusual_gain(days, [x * .8 for x in pre], pre, op), 30 / 70)

    def test_guard_examines_only_recent_twenty_and_keeps_ordinary_companies(self):
        pre = [10] * (len(QUARTERS) - 1) + [40]
        net = [x * .8 for x in pre]
        days = [date.fromisoformat(day) for day in QUARTERS]
        # A past operating business that now earns principally from outside operations.
        nonop = [12] * (len(days) - 23) + [1] * 23
        self.assertEqual(q.unusual_gain(days, net, pre, nonop), 0)
        # Ordinary business still deducts the excess from the base.
        ordinary = [8] * len(days)
        self.assertAlmostEqual(q.unusual_gain(days, net, pre, ordinary), 30 / 70)
        plain_share = q.history_downside(days, net, [100] * len(days))[0]
        for operating, expected in ((nonop, plain_share),
                                    (ordinary, q.without_unusual(plain_share, 30 / 70))):
            info = self.write(QUARTERS, dict(revenue=[100] * len(days), netIncome=net,
                                             pretaxIncome=pre, operatingIncome=operating))
            row, = q.earnings_history_receipts(info, TODAY, financials=self.folder)
            self.assertEqual(row["cap"], round(min(q.HISTORY_CAP, expected), 3))
            self.assertIn(ALL_CAUSES, row["excerpt"])
            self.assertEqual("先扣掉" in row["excerpt"], operating == ordinary)

    def test_margin_now_probability_uses_gross_amount_not_margin_rate(self):
        for market in ("TW", "US"):
            for last_gross, last_sales, words in (
                    (48, 100, "一年後約一半的淨利實際跌得更多"),
                    (53, 110, "毛利金額仍在增加，這種公司一年後約三分之一的淨利實際跌得更多"),
                    (50, 104, "毛利金額沒有年減，這種公司一年後約三分之一的淨利實際跌得更多")):
                with self.subTest(market=market, amount=last_gross):
                    gross, revenue = [50] * 4 + [last_gross], [100] * 4 + [last_sales]
                    info = self.write(QUARTERS[-5:], dict(revenue=revenue, grossProfit=gross,
                                                          netIncome=[16] * 5, pretaxIncome=[20] * 5), market)
                    row, = q.margin_receipts(info, TODAY, financials=self.folder)
                    previous_formula = round(min(q.HISTORY_CAP, (sum(gross[1:])
                                             - gross[-1] / revenue[-1] * sum(revenue[1:])) * .8 / 64), 3)
                    self.assertEqual(row["cap"], previous_formula)
                    self.assertEqual(row["number"], f"{previous_formula * 100:.1f}%")
                    self.assertIn(words, row["excerpt"])
                    self.assertNotIn("四成五", row["excerpt"])

    def test_large_margin_drop_keeps_the_original_text_and_size(self):
        info = self.write(QUARTERS[-5:], dict(revenue=[100] * 5, grossProfit=[50] * 4 + [40],
                                              netIncome=[16] * 5, pretaxIncome=[20] * 5))
        row, = q.margin_receipts(info, TODAY, financials=self.folder)
        self.assertEqual(row["cap"], .375)
        self.assertTrue(row["excerpt"].endswith("。回測中，毛利率這樣下滑後，約四分之三下一季仍低於原本水準；"
                                                "一年後約有四成實際比這個算法更差。"))


if __name__ == "__main__":
    unittest.main()
