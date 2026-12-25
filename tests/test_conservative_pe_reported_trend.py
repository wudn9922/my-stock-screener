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
