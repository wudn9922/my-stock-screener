import json
from pathlib import Path
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q

QUARTERS = [f"{year}-{end}" for year in range(2017, 2027) for end in ("03-31", "06-30", "09-30", "12-31")][:39]
END = "2026-09-30"


def public(symbol="1234.TW", market="TW", end=END, basis="ttm"):
    return {"symbol": symbol, "market": market, "baseline": {"basis": basis, "end": end}}


class EarningsHistoryTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def write(self, net, revenue=None, ends=QUARTERS, symbol="1234.TW"):
        values = {"netIncome": net} | ({"revenue": revenue} if revenue else {})
        Path(self.folder, f"{symbol}.json").write_text(json.dumps({"quarterly": {"end": ends, "values": values}}))

    def receipts(self, *args, today=date(2026, 12, 22), **kwargs):
        return q.earnings_history_receipts(public(*args, **kwargs), today, financials=self.folder)

    def test_size_averages_own_bad_years_and_the_margin_then_leans_on_the_market(self):
        # Profit halves in calendar 2019 and 2024; revenue is flat, and the last quarters earn 10 on 100.
        net = [5 if end[:4] in ("2019", "2024") else 10 for end in QUARTERS]
        self.write(net, [100] * len(QUARTERS))
        row, = self.receipts()
        share, own, margin, now, low, count = q.history_downside([q.iso_day(e) for e in QUARTERS], net, [100] * 39)
        self.assertEqual(count, 32)
        self.assertLess(own, 0)
        self.assertAlmostEqual((now, low / now - 1)[0], .10)
        self.assertAlmostEqual(share, .8 * (-own - margin) / 2 + .2 * .4)
        self.assertEqual((row["kind"], row["source"], row["date"], row["period"], row["cap"]),
                         ("earnings-history", "official-quarterly-history", END, "2026Q3", round(share, 3)))
        self.assertEqual(row["number"], f"{row['cap'] * 100:.1f}%")
        self.assertTrue(q.contextual_number(row["excerpt"], row["number"]))
        self.assertIn("不代表風險已經發生", row["excerpt"])

    def test_the_past_only_and_the_cap(self):
        net = [1 if int(end[:4]) % 2 else 100 for end in QUARTERS]
        net[-4:] = [100] * 4
        self.write(net)
        row, = self.receipts()
        self.assertEqual((row["cap"], row["number"]), (.5, "50.0%"))
        self.assertIn("上限", row["excerpt"])
        self.assertNotIn("淨利率", row["excerpt"])

    def test_steady_growth_still_gets_the_small_market_wide_size(self):
        self.write([10 + i for i in range(39)], [100 + 10 * i for i in range(39)])
        row, = self.receipts()
        self.assertIn("也沒有明顯衰退", row["excerpt"])
        self.assertGreaterEqual(row["cap"], .08)

    def test_unusually_high_non_operating_income_comes_off_before_the_bad_year(self):
        operating = [10] * 39
        def write(last, *, with_operating=True):
            pretax = [11] * 38 + [11 + last]
            values = {"netIncome": [p * .8 for p in pretax], "revenue": [100] * 39, "pretaxIncome": pretax}
            values |= {"operatingIncome": operating} if with_operating else {}
            Path(self.folder, "1234.TW.json").write_text(json.dumps({"quarterly": {"end": QUARTERS, "values": values}}))
            return self.receipts()[0]

        self.assertNotIn("業外收益", write(0)["excerpt"])
        self.assertNotIn("業外收益", write(4)["excerpt"])  # 4 of 48: under a tenth
        row = write(20)  # 20 of 64 pre-tax: 31.25% of net income
        self.assertIn("稅後約占淨利 31.2%", row["excerpt"])
        self.assertTrue(q.contextual_number(row["excerpt"], row["number"]))
        plain = write(20, with_operating=False)
        self.assertNotIn("業外收益", plain["excerpt"])
        self.assertAlmostEqual(row["cap"], 1 - (1 - plain["cap"]) * (1 - 20 / 64), places=2)
        self.assertEqual(write(400)["cap"], .5)

    def test_nothing_without_a_fresh_matching_profitable_ttm_or_enough_history(self):
        good = [10] * 39
        self.write(good)
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(self.receipts(end="2026-06-30"), [])
        self.assertEqual(self.receipts(basis="annual"), [])
        self.assertEqual(self.receipts(today=date(2027, 5, 1)), [])
        self.write(good[:-1] + [-100])
        self.assertEqual(self.receipts(), [])
        self.write(good[:18], ends=QUARTERS[-18:])
        self.assertEqual(self.receipts(), [])
        self.write(good[:-1], ends=QUARTERS[:-2] + QUARTERS[-1:])  # one quarter of the last four is missing
        self.assertEqual(self.receipts(), [])

    def test_annual_statements_fill_in_when_the_quarters_have_holes(self):
        years = [f"{year}-12-31" for year in range(2014, 2026)]
        def save(quarters, net=(10, 10, 5, 10, 10, 10, 5, 10, 10, 10, 10, 10), ends=years):
            Path(self.folder, "1234.TW.json").write_text(json.dumps({
                "quarterly": {"end": QUARTERS, "values": {"netIncome": quarters}},
                "annual": {"end": ends, "values": {"netIncome": list(net), "revenue": [100] * len(ends)}}}))
        holes = [10] * 38 + [None]
        save(holes)
        row, = self.receipts()
        share = q.annual_downside([q.iso_day(e) for e in years], [10, 10, 5, 10, 10, 10, 5, 10, 10, 10, 10, 10], [100] * 12)[0]
        self.assertEqual((row["date"], row["period"], row["cap"]), ("2025-12-31", "2025FY", round(share, 3)))
        self.assertIn("年報", row["excerpt"])
        self.assertTrue(q.contextual_number(row["excerpt"], row["number"]))
        self.assertEqual(len(self.receipts(basis="annual")), 1)
        save([10] * 39)  # whole quarters come first
        self.assertEqual(self.receipts()[0]["period"], "2026Q3")
        for case in (([10] * 38 + [-100],), (holes, [10] * 11 + [-1]), (holes, [10] * 5, years[-5:]),
                     (holes, [10] * 11, years[:-1])):  # losing money now, last year or too little history, too old
            save(*case)
            self.assertEqual(self.receipts(), [], case)

    def test_prompt_offers_it_as_the_fallback_size_and_the_answer_is_accepted(self):
        self.write([10] * 39)
        fact, = self.receipts()
        company = dict(public(), companyName="測試", baseline=dict(
            eps=10, basis="ttm", end=END, annualEnd="2025-12-31", currency="TWD", shareBasis="tw", adrRatio=None))
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="測試 接單")]
        with patch.object(pe, "reported_trend", return_value=None):
            prompt, sources, included = pe.build_prompt(company, q.EvidenceNews(news, [fact]), None)
            plain, _, _ = pe.build_prompt(company, q.EvidenceNews(news, []), None)
        self.assertIn("An earnings-history quantitativeSource", prompt)
        self.assertNotIn("An earnings-history quantitativeSource", plain)
        rows, valid = q.cited_facts([{"id": "Q1", "number": fact["number"]}], sources.quantitative,
                                    f"假設遇到壞年份，淨利減少 {fact['number']} [Q1]。", fact["cap"], None)
        self.assertTrue(valid)
        self.assertEqual(q.supported_cap(None, rows), fact["cap"])
        bare = fact["number"][:-1]
        for number, accepted in ((bare, True), (float(bare), True), ("1" + bare, False), (None, False)):
            _, valid = q.cited_facts([{"id": "Q1", "number": number}], sources.quantitative,
                                     f"假設遇到壞年份，淨利減少 {fact['number']} [Q1]。", fact["cap"], None)
            self.assertEqual(valid, accepted, number)


if __name__ == "__main__":
    unittest.main()
