"""Sizes for a company's own risk: a lower gross margin that stays, and one product that is no longer sold."""
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q

ENDS = ["2025-09-30", "2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
TODAY = date(2026, 12, 23)
TENK = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000026/aapl.htm"
SALES = {"url": TENK, "date": "2026-02-12", "periodEnd": "2025-12-31", "revenue": 1e9,
         "products": {"Dermatology": 2e8, "Pain And Sedation": 1e8, "Vaccines": 3e8, "Diagnostics": 2.5e8, "Tiny": 1e6}}


def company(symbol="TEST", market="US", **baseline):
    return {"symbol": symbol, "market": market, "companyName": "Test Inc.", "baseline": dict(
        dict(eps=10, basis="ttm", end=ENDS[-1], annualEnd="2025-12-31", currency="USD", shareBasis="us-reported",
             adrRatio=None), **baseline)}


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def write(self, symbol="TEST", ends=ENDS, **values):
        values = dict(dict(revenue=[100] * 5, grossProfit=[50] * 5, netIncome=[16] * 5, pretaxIncome=[20] * 5), **values)
        Path(self.folder, f"{symbol}.json").write_text(json.dumps({"quarterly": {"end": list(ends), "values": values}}))


class MarginTest(Base):
    def receipts(self, today=TODAY, **baseline):
        return q.margin_receipts(company(**baseline), today, financials=self.folder)

    def test_a_margin_that_just_dropped_is_sized_as_a_year_at_that_margin(self):
        self.write(grossProfit=[50, 50, 50, 50, 40])
        row, = self.receipts()
        # 190 of gross profit becomes 160; four fifths of the 30 lost would have reached net income of 64.
        self.assertEqual((row["kind"], row["cap"], row["number"], row["period"]), ("margin-now", .375, "37.5%", "2026Q3"))
        self.assertTrue(q.contextual_number(row["excerpt"], "37.5%"))
        self.assertIn("40.0%", row["excerpt"])

    def test_no_row_without_a_clear_and_recent_drop(self):
        for case in (dict(grossProfit=[50, 50, 50, 50, 47]),  # small
                     dict(grossProfit=[38, 50, 50, 50, 40]),  # the same season was no better a year ago
                     dict(grossProfit=[95, 95, 95, 95, 80]),  # a service company
                     dict(grossProfit=[50, 50, None, 50, 40]), dict(netIncome=[16, -60, 16, 16, 16], grossProfit=[50] * 4 + [40]),
                     dict(grossProfit=[50] * 4 + [40], ends=[ENDS[0], "2025-10-31", *ENDS[2:]])):
            self.write(**case)
            self.assertEqual(self.receipts(), [], case)
        self.write(grossProfit=[50] * 4 + [40])
        self.assertEqual(self.receipts(today=date(2027, 3, 1)), [])
        self.assertEqual(self.receipts(end="2026-06-30"), [])
        self.write(grossProfit=[50] * 4 + [10])
        row, = self.receipts()
        self.assertEqual(row["cap"], .5)
        self.assertIn("上限", row["excerpt"])


class ProductTest(Base):
    def receipts(self, *texts, sales=SALES, **baseline):
        return q.product_receipts(company(**baseline), sales, texts, financials=self.folder)

    def test_products_the_evidence_mentions_come_first_and_lose_their_gross_profit(self):
        self.write()
        rows = self.receipts("Pain injection safety letter", "dermatology rivals")
        self.assertEqual([row["excerpt"].split("）：")[1].split(" 全年")[0] for row in rows], ["Dermatology", "Vaccines", "Diagnostics"])
        rows = self.receipts("Sedation")
        self.assertIn("Pain And Sedation", rows[0]["excerpt"])
        # A tenth of sales takes 20 of 200 gross profit, over 80 of pre-tax income.
        self.assertEqual((rows[0]["number"], rows[0]["cap"], rows[0]["period"]), ("25.0%", .25, "2025FY"))
        self.assertTrue(q.contextual_number(rows[0]["excerpt"], "25.0%"))

    def test_nothing_without_sales_profit_or_dollars(self):
        self.write()
        self.assertEqual(self.receipts(sales=None), [])
        self.assertEqual(self.receipts(currency="TWD"), [])
        self.write(grossProfit=[None] * 5)
        self.assertEqual(self.receipts(), [])

    def answer(self, concern, evidence, ratio):
        self.write()
        facts = self.receipts("sedation")[:1]
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="Test pain drug")]
        with patch.object(pe, "reported_trend", return_value=None):
            prompt, sources, _ = pe.build_prompt(company(), q.EvidenceNews(news, facts), None)
        self.assertIn("A product-loss quantitativeSource", prompt)
        return pe.validate_answer(json.dumps(dict(
            concern=concern, evidence=evidence, affectedEarningsRatio=ratio, confidence="low", news=["N1"],
            segmentEvidence=None, riskEvidence=None, quantitativeEvidence=[{"id": "Q1", "number": "25.0%"}])), sources, None)

    def test_the_whole_product_counts_only_when_the_product_itself_is_threatened(self):
        whole = "假設完全停賣，淨利減少25.0%[Q1]。"
        self.assertEqual(self.answer("止痛針副作用爭議恐讓產品停用", whole, .25)["affectedEarningsRatio"], .25)
        milder = self.answer("對手降價搶走止痛針訂單", "假設完全沒有銷售，淨利減少25.0%[Q1]。", .25)
        self.assertEqual(milder["affectedEarningsRatio"], .125)
        self.assertTrue(milder["evidence"].endswith("這裡只假設流失其中約 50%，年度淨利約少 12.5%。"))
        said = "假設流失三分之一，完全沒有銷售會少25.0%[Q1]；淨利少8.3%。"
        self.assertEqual(self.answer("對手降價搶走止痛針訂單", said, .083)["evidence"], said)


class ProductSalesParserTest(unittest.TestCase):
    revenue = "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax"

    @staticmethod
    def context(name, *members, end="2025-12-31"):
        dims = "".join(f'<xbrldi:explicitMember dimension="{axis}">{member}</xbrldi:explicitMember>' for axis, member in members)
        return (f'<xbrli:context id="{name}"><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>{end}</xbrli:endDate>'
                f'{dims}</xbrli:context>')

    def fact(self, context, value):
        return f'<ix:nonFraction name="{self.revenue}" contextRef="{context}" unitRef="u" scale="6">{value}</ix:nonFraction>'

    def parse(self, *parts):
        return pe.product_sales(('<html><xbrli:unit id="u"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>'
                                 + "".join(parts) + "</html>").encode(), "2025-12-31", "USD")

    def test_reads_named_products_of_the_whole_year_only(self):
        axis, c, f = "srt:ProductOrServiceAxis", self.context, self.fact
        parts = [c("t"), c("d", (axis, "test:DermatologyMember")), c("p", (axis, "test:PainAndSedationMember")),
                 c("o", (axis, "test:OtherPharmaceuticalsMember")), c("s", (axis, "us-gaap:ServiceMember")),
                 c("x", (axis, "test:VaccinesMember"), (pe.SEGMENT_AXIS, "test:USMember")),
                 c("old", (axis, "test:OldMember"), end="2024-12-31"),
                 f("t", "1,000"), f("d", 200), f("p", 100), f("o", 50), f("s", 60), f("x", 70), f("old", 80)]
        sales = self.parse(*parts)
        self.assertEqual(sales, {"revenue": 1e9, "products": {"Dermatology": 2e8, "Pain And Sedation": 1e8}})
        self.assertTrue(pe.valid_product_sales(sales))
        self.assertEqual(self.parse(*parts[1:7], *parts[8:]), {})  # no company total to compare with
        self.assertEqual(self.parse(c("t"), f("t", 1000)), {})
        for broken in ({}, None, {"revenue": 1, "products": {"A": 2}}, {"revenue": 2, "products": {}}):
            self.assertFalse(pe.valid_product_sales(broken))


class CashContextTest(Base):
    def test_profit_without_cash_and_jumping_debt_are_shown(self):
        base = dict(costOfRevenue=[50] * 5, operatingIncome=[20] * 5)
        self.write(**base, operatingCashFlow=[16, 10, 10, 10, -5], totalDebt=[50, 60, 70, 80, 100])
        latest = pe.reported_trend("TEST", self.folder)[0]
        self.assertEqual((latest["fourQuarterOperatingCashToNetIncome"], latest["totalDebtYoY"]), ("39%", "+100.0%"))
        self.write(**base, operatingCashFlow=[16] * 5, totalDebt=[50] * 5)
        latest = pe.reported_trend("TEST", self.folder)[0]
        self.assertFalse({"fourQuarterOperatingCashToNetIncome", "totalDebtYoY"} & latest.keys())


if __name__ == "__main__":
    unittest.main()
