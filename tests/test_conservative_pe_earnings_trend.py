import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts import conservative_pe_quantitative as q

ENDS = ["2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30",
        "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]


def write(folder, symbol, operating, net, ends=ENDS):
    Path(folder, f"{symbol}.json").write_text(json.dumps(
        {"quarterly": {"end": ends, "values": {"operatingIncome": operating, "netIncome": net}}}), encoding="utf-8")


def public(symbol="1234.TW", market="TW", end="2026-09-30"):
    return {"symbol": symbol, "market": market, "baseline": {"basis": "ttm", "end": end}}


class EarningsTrendTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def receipts(self, *args, today=date(2026, 12, 22), **kwargs):
        return q.earnings_trend_receipts(public(*args, **kwargs), today, financials=self.folder)

    def test_two_declines_carry_three_quarters_of_the_latest(self):
        # Operating income: 2026Q2 60 vs 100 (-40%), 2026Q3 50 vs 100 (-50%).
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 80, 60, 50], [80] * 9)
        row, = self.receipts()
        # Next quarter keeps 75% of the latest -50% on last year's 80: 30 of a 320 TTM.
        self.assertAlmostEqual(.75 * .5 * 80 / 320, .09375)
        self.assertEqual(row["cap"], .094)  # the printed 9.4%, so a ratio copied from it is not over the cap
        self.assertEqual((row["kind"], row["source"], row["number"], row["period"], row["date"]),
                         ("earnings-trend", "official-quarterly-trend", "9.4%", "2026Q3", "2026-09-30"))
        self.assertIn("營業利益分別年減 50.0%、年減 40.0%", row["excerpt"])
        self.assertTrue(q.contextual_number(row["excerpt"], row["number"]))
        self.assertEqual(row["url"], "https://mops.twse.com.tw/mops/web/t163sb04")

    def test_a_single_decline_or_a_mild_one_is_not_carried(self):
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 100, 95, 50], [80] * 9)
        self.assertEqual(self.receipts(), [])
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 100, 95, 92], [80] * 9)
        self.assertEqual(self.receipts(), [])

    def test_it_ends_when_the_next_report_is_due_or_the_baseline_differs(self):
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 80, 60, 50], [80] * 9)
        self.assertEqual(self.receipts(today=date(2027, 2, 15)), [])
        self.assertEqual(self.receipts(end="2026-06-30"), [])

    def test_a_turn_to_loss_is_worded_as_one_and_net_income_is_the_fallback(self):
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 80, 60, -5], [80] * 9)
        row, = self.receipts()
        self.assertIn("由盈轉虧", row["excerpt"])
        write(self.folder, "1234.TW", [None] * 9, [100, 100, 100, 100, 100, 100, 80, 60, 50])
        row, = self.receipts()
        self.assertIn("稅後淨利", row["excerpt"])

    def test_missing_quarters_or_a_loss_making_base_give_nothing(self):
        gap = ENDS[:4] + ENDS[5:] + ["2026-12-31"]
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 80, 60, 50], [80] * 9, ends=gap)
        self.assertEqual(self.receipts(end="2026-12-31", today=date(2027, 1, 5)), [])
        write(self.folder, "1234.TW", [100, 100, 100, 100, 100, 100, 80, 60, 50], [80, 80, 80, 80, 80, -400, 80, 80, 80])
        self.assertEqual(self.receipts(), [])

    def test_us_rows_link_to_the_company_filings(self):
        write(self.folder, "LULU", [100, 100, 100, 100, 100, 100, 80, 60, 50], [80] * 9)
        row, = self.receipts("LULU", "US")
        self.assertEqual(row["url"], "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=LULU&type=10-Q")


if __name__ == "__main__":
    unittest.main()
