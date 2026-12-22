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

    LULU_ENDS = ["2024-10-27", "2025-02-02", "2025-05-04", "2025-08-03", "2025-11-02",
                 "2026-02-01", "2026-05-03", "2026-08-02", "2026-11-01"]
    LULU_BODY = """Net revenue decreased 9% to $2.3 billion.
Gross margin decreased 170 basis points to 53.9%. This includes $85.5 million of tariff refunds (1) which increased gross margin by 360 basis points.
Income from operations decreased 39% to $266.2 million and operating margin decreased 560 basis points to 11.4%. The tariff refunds (1) of $85.5 million increased operating margin by 360 basis points.
For 2026, the Company now expects net revenue to be in the range of $10.260 billion to $10.360 billion. Diluted earnings per share are now expected to be in the range of $9.34 to $9.59 for the year, or $9.56 to $9.78 excluding the costs associated with the exit of the footwear category."""

    def lulu(self, body=LULU_BODY, day="2026-12-08", eps=(4.97, 1.69, 2.92, 1.74)):
        write(self.folder, "LULU", [490.661e6, 1042.168e6, 438.625e6, 523.814e6, 435.9e6, 812.29e6, 276.946e6, 453.653e6, 266.2e6],
              [351.87e6, 748.403e6, 314.572e6, 370.905e6, 306.835e6, 586.871e6, 195.048e6, 329.223e6, 191.5e6], ends=self.LULU_ENDS)
        path = Path(self.folder, "LULU.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["quarterly"]["values"]["epsDiluted"] = [2.87, 6.08, 2.6, 3.1, 2.59, *eps]
        path.write_text(json.dumps(data), encoding="utf-8")
        row, = q.earnings_trend_receipts(public("LULU", "US", "2026-11-01"), date(2026, 12, 23), financials=self.folder,
                                         releases=[dict(date=day, body=body, url="https://www.sec.gov/x")])
        return row

    def test_a_tariff_refund_is_taken_out_of_the_latest_quarter_first(self):
        row = self.lulu()
        self.assertIn("營業利益分別年減 58.5%、年減 13.4%", row["excerpt"])
        self.assertIn("已扣除公司新聞稿所列一次性收益 85.5 百萬美元", row["excerpt"])
        self.assertEqual(row["number"], "19.8%")
        self.assertIn("財測低標 9.34 美元低於近四季合計，但幅度較小，兩者不相加", row["excerpt"])

    def test_lower_guidance_replaces_the_carry_and_is_not_added(self):
        row = self.lulu(self.LULU_BODY.replace("$9.34", "$8.00"))
        self.assertEqual(row["number"], f"{(1 - 8 / 11.32) * 100:.1f}%")
        self.assertIn("因此採用財測，兩者不相加", row["excerpt"])

    def test_a_release_for_another_quarter_or_another_period_changes_nothing(self):
        plain = self.lulu("")
        self.assertIn("年減 38.9%", plain["excerpt"])
        self.assertEqual(self.lulu(day="2026-09-03"), plain)
        self.assertEqual(self.lulu("In the first three quarters, tariff refunds of $250.0 million increased operating margin."), plain)
        self.assertEqual(self.lulu("Operating income, excluding tariff refunds of $85.5 million, decreased."), plain)
        self.assertEqual(self.lulu("Adjusted diluted earnings per share are expected to be $7.00 to $7.20 for the year."), plain)


if __name__ == "__main__":
    unittest.main()
