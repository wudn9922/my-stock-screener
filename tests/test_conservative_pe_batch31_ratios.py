"""Batch 31: isolate the COVID adjustment from the other sizing and growth rules."""
from calendar import monthrange
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import conservative_pe_quantitative as q

TODAY = date(2026, 12, 25)


def company(market, cap_date):
    return {"symbol": "TEST" if market == "US" else "1234.TW", "market": market,
            "baseline": {"basis": "ttm", "end": cap_date.isoformat()}}


class MarginYearTest(unittest.TestCase):
    def row(self, *, market="US", service=False, extreme_in_pandemic=True, cutoff_day=None, extreme_start=(2020, 6)):
        if cutoff_day:
            days = [date(year + (month == 1), month, cutoff_day) for year in range(2016, 2027)
                    for month in (4, 7, 10, 1)][:43]
            normal = ((2018, 4), (2018, 7), (2018, 10), (2019, 1))
        else:
            days = [date(year, month, monthrange(year, month)[1]) for year in range(2016, 2027)
                    for month in (3, 6, 9, 12)][:43]
            normal = ((2018, 3), (2018, 6), (2018, 9), (2018, 12))
        if extreme_in_pandemic:
            first = next(i for i, d in enumerate(days) if (d.year, d.month) == extreme_start)
        else:
            first = next(i for i, d in enumerate(days) if (d.year, d.month) == (2023, 6))
        n = len(days)
        revenue, gross, net = [100] * n, [50] * n, [16] * n
        for i, d in enumerate(days):
            if (d.year, d.month) in normal:
                gross[i], net[i] = 45, 12
            if first <= i < first + 4:
                gross[i], net[i] = 25, -24
        pretax = [x - 20 for x in gross] if service else [20] * n
        if service:
            gross = [None] * n
        columns = (gross[-5:], [None] * 5, [300] * 5, [100] * 5)
        with patch.object(q, "quarter_columns", return_value=(days[-5:], columns)), \
                patch.object(q, "quarter_history", return_value=(days, (revenue, gross, net, pretax))):
            row, = q.margin_year_receipts(company(market, days[-1]), TODAY)
        return row

    def test_adjust_only_us_gross_margin_instead_of_deleting_pandemic_points(self):
        # Forty quarters have 39 valid comparisons. The bottom fifth is 2 points.
        # Four COVID declines of 250% become 20% (2/25); four others of 25% stay 25%.
        # The adjusted median of 22.5% exceeds the raw 10% size. Removing COVID points
        # would instead give 25%, and doing nothing would hit the 50% cap.
        row = self.row()
        self.assertEqual((row["kind"], row["number"], row["cap"]), ("margin-year", "22.5%", .225))
        self.assertIn("8 個時點，淨利的中位數實際年減 22.5%", row["excerpt"])
        self.assertIn("其中 4 個時點在 2020 年疫情期間", row["excerpt"])
        for kwargs, kind in (({"market": "TW"}, "margin-year"), ({"service": True}, "pretax-year")):
            with self.subTest(kwargs=kwargs):
                row = self.row(**kwargs)
                self.assertEqual((row["kind"], row["number"], row["cap"]), (kind, "50.0%", .5))
                self.assertNotIn("疫情", row["excerpt"])

    def test_no_pandemic_points_keeps_the_original_receipt(self):
        row = self.row(extreme_in_pandemic=False)
        self.assertEqual(row, q.source_row(
            "margin-year", q.MARGIN_YEAR_SOURCE, q.trend_url(company("US", date(2026, 9, 30))),
            "2026-09-30",
            "依公司截至 2026-09-30 的季報計算（程式計算）：近四季毛利率 50.0%；"
            "過去 39 次「近四季毛利率和前一年相比」中，最差的五分之一少 2.0 個百分點以上，"
            "最近一次是截至 2024 年第 1 季，由 50.0% 降到 25.0%；"
            "公司過去這樣的 8 個時點，淨利的中位數實際年減 137.5%；"
            "假設再發生一次，淨利約少 50.0%（以五成為上限）。這是假設，不代表毛利率已經下滑。",
            "50.0%", .5, period="2026Q3"))

    def test_pandemic_date_cutoffs_are_inclusive(self):
        for day, start, count in ((14, (2020, 4), 3), (15, (2020, 4), 4),
                                  (14, (2020, 7), 4), (15, (2020, 7), 3)):
            with self.subTest(day=day, start=start):
                row = self.row(cutoff_day=day, extreme_start=start)
                self.assertIn(f"其中 {count} 個時點在 2020 年疫情期間", row["excerpt"])


class DemandGrowthTest(unittest.TestCase):
    def row(self, market, latest, months=None):
        ends = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
        public = company(market, date.fromisoformat(ends[-1]))
        statements = {"quarterly": {"end": ends, "values": {
            "revenue": [100] * 4 + [latest], "grossProfit": [50] * 5,
            "pretaxIncome": [20] * 5, "netIncome": [16] * 5}}}
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, public["symbol"] + ".json").write_text(json.dumps(statements))
            row, = q.demand_receipts(public, TODAY, financials=folder, months=months)
        return row

    def test_growth_boundary_adds_context_but_does_not_change_the_existing_ratio(self):
        for market, cap, probabilities in (("US", .125, (7, 26)), ("TW", .325, (15, 28))):
            with self.subTest(market=market):
                stable = self.row(market, 100)
                below = self.row(market, 119.9)
                threshold = self.row(market, 120)
                self.assertEqual((below["cap"], threshold["cap"], stable["cap"]), (cap, cap, cap))
                self.assertEqual(below, stable)
                self.assertNotIn("currentRevenueGrowthPct", below)
                self.assertEqual(threshold["currentRevenueGrowthPct"], 20.0)
                self.assertIn("公司營收目前年增 20.0%", threshold["excerpt"])
                self.assertIn(f"真的這樣下滑的約 {probabilities[0]}%，毛利率壞年份重演的約 {probabilities[1]}%", threshold["excerpt"])
                # The trusted field survives source numbering, for the draft gate; it's not model output.
                supplied, = q.prompt_facts(q.EvidenceNews([], [threshold]), None)
                self.assertEqual((supplied["id"], supplied["currentRevenueGrowthPct"]), ("Q1", 20.0))
                self.assertTrue(q.contextual_number(supplied["excerpt"], supplied["number"]))

    def test_newer_taiwan_monthly_growth_is_used_not_quarterly_growth(self):
        months = {"2026-09": "19.0%", "2026-10": "20.0%", "2026-11": "21.0%"}
        row = self.row("TW", 100, months)
        self.assertEqual((row["currentRevenueGrowthPct"], row["cap"]), (20, .325))
        self.assertIn("最近三個月月營收平均", row["excerpt"])
        below = self.row("TW", 120, dict(months, **{"2026-11": "20.7%"}))
        self.assertNotIn("currentRevenueGrowthPct", below)
        self.assertEqual(below["cap"], .325)


if __name__ == "__main__":
    unittest.main()
