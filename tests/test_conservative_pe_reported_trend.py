"""No network: made-up quarterly statements, not an issuer's real numbers."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import build_conservative_pe as pe

ENDS = ["2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
BASELINE = dict(eps=8, basis="ttm", end="2026-09-30", annualEnd="2025-12-31", currency="TWD",
                shareBasis="tw-restated", adrRatio=None)


def statements(**values):
    return {"quarterly": {"end": ENDS, "values": values}}


class ReportedTrend(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def write(self, symbol, data):
        (self.root / f"{symbol}.json").write_text(json.dumps(data))

    def test_latest_previous_and_year_ago_quarters(self):
        self.write("1234.TW", statements(
            revenue=[100, 100, 110, 120, 130, 131], grossProfit=[35, 36, 37, 40, 44, 41],
            operatingIncome=[15, 16, 16, 17, 19, 18], capex=[5, 5, 6, 7, 8, 9.1]))
        trend = pe.reported_trend("1234.TW", self.root)
        self.assertEqual([row["end"] for row in trend], ["2026-09-30", "2026-06-30", "2025-09-30"])
        self.assertEqual(trend[0], dict(end="2026-09-30", revenueYoY="+31.0%", grossMargin="31.3%",
                                        operatingMargin="13.7%", capexToRevenue="6.9%", capexYoY="+82.0%"))
        self.assertNotIn("revenueYoY", trend[2])  # no quarter a year before it

    def test_service_margins_small_capex_and_missing_files_are_left_out(self):
        self.write("SVC", statements(revenue=[100] * 6, grossProfit=[95] * 6, operatingIncome=[10] * 6,
                                     capex=[-1, -1, -1, -1, -1, -2]))
        trend = pe.reported_trend("SVC", self.root)
        self.assertNotIn("grossMargin", trend[0])
        self.assertNotIn("capexYoY", trend[0])
        self.assertEqual(trend[0]["capexToRevenue"], "2.0%")
        self.assertIsNone(pe.reported_trend("NONE", self.root))
        self.write("BAD", {"quarterly": {"end": ENDS[:3], "values": {}}})
        self.assertIsNone(pe.reported_trend("BAD", self.root))

    def capex_trend(self, capex, *, symbol="1234.TWO", ends=None, revenue=None):
        ends = ends or ["2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31",
                        "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31"]
        values = dict(revenue=[100] * len(ends) if revenue is None else revenue,
                      operatingIncome=[15] * len(ends), capex=capex)
        self.write(symbol, {"quarterly": {"end": ends, "values": values}})
        return pe.reported_trend(symbol, self.root)

    def test_tw_negative_q4_is_not_an_individual_outlay(self):
        trend = self.capex_trend([6, 8, 10, 4, 10, 12, -4, 13])
        q4 = trend[1]
        self.assertEqual(q4["end"], "2025-12-31")
        self.assertNotIn("capexToRevenue", q4)
        self.assertNotIn("capexYoY", q4)
        self.assertEqual(q4["fourQuarterCapexToRevenue"], "5.5%")
        self.assertNotIn("fourQuarterCapexYoY", q4)  # only 3 available quarters in the base
        self.assertEqual(trend[0]["capexToRevenue"], "13.0%")  # ordinary quarter untouched
        self.assertEqual(trend[0]["capexYoY"], "+225.0%")

    def test_tw_latest_negative_uses_both_complete_windows_across_years(self):
        # Latest trailing window is Q2-Q4 2025 + Q1 2026, not a calendar-year total.
        latest = self.capex_trend([6, 8, -2, 4, 10, 12, 14, -4])[0]
        self.assertNotIn("capexToRevenue", latest)
        self.assertNotIn("capexYoY", latest)
        self.assertEqual(latest["fourQuarterCapexToRevenue"], "8.0%")  # (10+12+14-4)/400
        self.assertEqual(latest["fourQuarterCapexYoY"], "+100.0%")  # 32/16−1

    def test_tw_negative_base_does_not_turn_into_quarterly_growth(self):
        latest = self.capex_trend([6, 8, 10, -4, 10, 12, -4, 13])[0]
        self.assertEqual(latest["capexToRevenue"], "13.0%")
        self.assertNotIn("capexYoY", latest)
        self.assertEqual(latest["fourQuarterCapexToRevenue"], "7.8%")
        self.assertEqual(latest["fourQuarterCapexYoY"], "+55.0%")

    def test_tw_missing_quarter_or_amount_does_not_create_a_total(self):
        for latest in (
            self.capex_trend([6, 8, -2, 4, 10, None, 14, -4])[0],
            self.capex_trend([6, 8, -2, 4, 10, 14, -4], ends=[
                "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31",
                "2025-06-30", "2025-12-31", "2026-03-31"])[0],
            self.capex_trend([6, 8, -2, 4, 10, 12, 14, -4], revenue=[100] * 6 + [None, 100])[0],
            self.capex_trend([6, 8, -2, 4, 10, 12, 14, -4], ends=[
                "2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31",
                "2025-06-30", "2025-06-30", "2025-12-31", "2026-03-31"])[0],
        ):
            with self.subTest(latest=latest):
                self.assertFalse(any("capex" in key.lower() for key in latest))
        latest = self.capex_trend([6, None, -2, 4, 10, 12, 14, -4])[0]
        self.assertEqual(latest["fourQuarterCapexToRevenue"], "8.0%")
        self.assertNotIn("fourQuarterCapexYoY", latest)

    def test_tw_exactly_four_quarters_need_no_year_ago_filing_for_the_total(self):
        latest = self.capex_trend([10, 12, 14, -4], ends=[
            "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31"])[0]
        self.assertEqual(latest["fourQuarterCapexToRevenue"], "8.0%")
        self.assertNotIn("fourQuarterCapexYoY", latest)

    def test_tw_negative_total_is_not_a_spending_ratio(self):
        latest = self.capex_trend([6, 8, 10, 4, 1, 2, 3, -10])[0]
        self.assertFalse(any("capex" in key.lower() for key in latest))

    def test_us_sign_convention_and_quarterly_growth_are_unchanged(self):
        latest = self.capex_trend([-6, -8, -10, -4, -10, -12, -14, -8], symbol="US")[0]
        self.assertEqual(latest["capexToRevenue"], "8.0%")
        self.assertEqual(latest["capexYoY"], "+100.0%")
        self.assertFalse(any(key.startswith("fourQuarterCapex") for key in latest))

    def test_tw_prompt_never_treats_the_signed_total_as_a_quarter_or_loss_size(self):
        self.capex_trend([6, 8, -2, 4, 10, 12, 14, -4], symbol="1234.TW")
        public = dict(symbol="1234.TW", market="TW", companyName="Example", baseline=BASELINE)
        news = [{"url": "https://news.google.com/rss/articles/x", "date": "2026-12-10", "title": "Example headline"}]
        with patch.object(pe, "FINANCIALS", self.root):
            prompt, _, _ = pe.build_prompt(public, news, None)
        sent = json.loads(prompt.split(" Input:\n")[1])
        trend = sent["company"]["reportedTrend"][0]
        self.assertNotIn("capexToRevenue", trend)
        self.assertNotIn("capexYoY", trend)
        self.assertEqual(trend["fourQuarterCapexToRevenue"], "8.0%")
        self.assertEqual(sent["quantitativeSources"], [])

    def test_the_lines_that_moved_net_income_are_named(self):
        def file(symbol, currency="TWD", **latest):
            old = dict(grossProfit=10e8, operatingIncome=5e8, pretaxIncome=7e8, netIncome=6e8)
            self.write(symbol, statements(**{key: [old[key]] * 5 + [latest.get(key, old[key])] for key in old}) | {"currency": currency})
            return pe.net_income_move(symbol, self.root)

        self.assertEqual(file("A.TW", grossProfit=11.2e8, operatingIncome=5.8e8, pretaxIncome=6.2e8, netIncome=5.2e8),
                         "2026-09-30 這一季淨利 5.20 億元，淨利比去年同季少 8,000 萬元：毛利多 1.20 億元、營業費用多 4,000 萬元、"
                         "業外收支淨額少 1.60 億元；本業的營業利益其實增加。")
        self.assertIn("淨利 9.00 億美元，淨利比去年同季多 3.00 億美元：毛利多 3.00 億美元。",
                      file("B", "USD", grossProfit=13e8, operatingIncome=8e8, pretaxIncome=10e8, netIncome=9e8))
        self.assertIn("這一季虧損 4.00 億元，淨利比去年同季少 10.0 億元：業外收支淨額少 10.0 億元。",
                      file("L.TW", pretaxIncome=-3e8, netIncome=-4e8))
        self.assertIsNone(file("C", "JPY", netIncome=9e8))
        self.assertIsNone(pe.net_income_move("NONE", self.root))

    def test_trend_goes_to_the_prompt_as_reported_context(self):
        self.write("1234.TW", statements(revenue=[100, 100, 110, 120, 130, 131], operatingIncome=[15] * 6))
        public = dict(symbol="1234.TW", market="TW", companyName="Example", baseline=BASELINE)
        news = [{"url": "https://news.google.com/rss/articles/x", "date": "2026-12-10", "title": "Example headline"}]
        with patch.object(pe, "FINANCIALS", self.root):
            prompt, _, _ = pe.build_prompt(public, news, None)
        self.assertIn("reportedTrend is the company's own quarterly statements", prompt)
        sent = json.loads(prompt.split(" Input:\n")[1])
        self.assertEqual(sent["company"]["reportedTrend"][0]["operatingMargin"], "11.5%")


if __name__ == "__main__":
    unittest.main()
