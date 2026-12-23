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

    def answer(self, evidence, ratio, number="8.0%", unusual=""):
        fact = q.source_row("earnings-history", q.HISTORY_SOURCE, "https://mops.twse.com.tw/mops/web/t163sb04", END,
                            f"依季報計算：{unusual}假設淨利減少 8.0%。這是歷史幅度。", "8.0%", .08, period="2026Q3")
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="測試 接單")]
        _, sources, _ = pe.build_prompt(dict(public(), companyName="測試", baseline=dict(
            eps=10, basis="ttm", end=END, annualEnd="2025-12-31", currency="TWD", shareBasis="tw", adrRatio=None)),
            q.EvidenceNews(news, [fact]), None)
        return pe.validate_answer(json.dumps(dict(
            concern="美國客戶拉貨放緩", evidence=evidence, affectedEarningsRatio=ratio, confidence="low", news=["N1"],
            segmentEvidence=None, riskEvidence=None, quantitativeEvidence=[{"id": "Q1", "number": number}])), sources, None)

    def test_an_estimate_with_a_broken_citation_uses_the_companys_own_bad_years(self):
        facts = "12月標題：接單放緩。第3季營益率36.2%。"
        for broken in ("Q1：公司過去壞年份的幅度為淨利減8.0%，非已發生。", "假設淨利少45.7%[Q1]。"):
            with self.subTest(broken=broken):
                result = self.answer(facts + broken, .08 if "8.0%" in broken else .457)
                self.assertEqual((result["affectedEarningsRatio"], result["confidence"]), (.08, "low"))
                self.assertEqual([row["id"] for row in result["quantitativeCitations"]], ["Q1"])
                self.assertTrue(result["evidence"].startswith(facts + "假設重演公司過去壞年份的幅度，年度淨利減少8.0%[Q1]；"))
                self.assertNotIn("45.7", result["evidence"])
        self.assertIn("先扣掉近四季可能不會再有的業外收益", self.answer(facts, .08, unusual="業外收益較高，")["evidence"])
        # An answer that chose no estimate keeps none, and a sound citation keeps its own words.
        self.assertIsNone(self.answer(facts + "假設需求轉弱。", None)["affectedEarningsRatio"])
        sound = facts + "假設重演壞年份，淨利減少8.0%[Q1]。"
        self.assertEqual(self.answer(sound, .08)["evidence"], sound)

    def test_a_broken_citation_of_a_supplied_scenario_keeps_that_scenario(self):
        url = "https://mops.twse.com.tw/mops/web/t163sb04"
        history = q.source_row("earnings-history", q.HISTORY_SOURCE, url, END,
                               "依季報計算：假設淨利減少 8.0%。這是歷史幅度。", "8.0%", .08, period="2026Q3")
        margin = q.source_row("margin-now", "official-quarterly-margin", url, END,
                              "依季報計算：最近一季毛利率 10.6%；假設接下來一年毛利率都停在最近一季、營收不變，淨利約少 24.0%。回測。",
                              "24.0%", .24, period="2026Q3")
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="測試 接單")]
        with patch.object(pe, "reported_trend", return_value=None):
            _, sources, _ = pe.build_prompt(dict(public(), companyName="測試", baseline=dict(
                eps=10, basis="ttm", end=END, annualEnd="2025-12-31", currency="TWD", shareBasis="tw", adrRatio=None)),
                q.EvidenceNews(news, [margin, history]), None)
        ids = {row["kind"]: row["id"] for row in sources.quantitative}
        for ratio, kind in ((.24, "margin-now"), (.3, "earnings-history")):
            with self.subTest(ratio=ratio):
                result = pe.validate_answer(json.dumps(dict(
                    concern="毛利率下滑，若持續一年淨利約少24%", evidence="第3季毛利率10.6%。", affectedEarningsRatio=ratio,
                    confidence="low", news=["N1"], segmentEvidence=None, riskEvidence=None,
                    quantitativeEvidence=[{"id": ids["margin-now"], "number": "24.0%"}])), sources, None)
                self.assertEqual([row["id"] for row in result["quantitativeCitations"]], [ids[kind]])
                self.assertEqual(result["affectedEarningsRatio"], {"margin-now": .24, "earnings-history": .08}[kind])
        self.assertIn(f"假設接下來一年毛利率都停在最近一季、營收不變，淨利約少 24.0%[{ids['margin-now']}]；這是假設",
                      pe.validate_answer(json.dumps(dict(
                          concern="毛利率下滑", evidence="第3季毛利率10.6%。", affectedEarningsRatio=.24, confidence="low",
                          news=["N1"], segmentEvidence=None, riskEvidence=None, quantitativeEvidence=[])),
                          sources, None)["evidence"])

    def test_a_one_segment_companys_whole_income_is_not_a_size(self):
        text = "single reportable segment; consolidated operating income 462,887,000 USD"
        url = "https://www.sec.gov/Archives/edgar/data/1/000000000126000028/x-20260626.htm"
        segments = dict(url=url, date="2026-08-18", periodEnd="2026-06-26", facts={text: 1.0}, riskFactors=[])
        history = q.source_row("earnings-history", q.HISTORY_SOURCE, url, "2026-08-18",
                               "依季報計算：假設淨利減少 8.0%。這是歷史幅度。", "8.0%", .08, period="2026Q3")
        news = [dict(url="https://news.google.com/rss/articles/a", date="2026-12-20", title="Test orders")]
        for facts, expected in (([history], .08), ([], None)):
            company = dict(symbol="TEST", market="US", companyName="Test Inc.", baseline=dict(
                eps=10, basis="ttm", end=END, annualEnd="2025-12-31", currency="USD", shareBasis="us-reported", adrRatio=None))
            with patch.object(pe, "reported_trend", return_value=None):
                _, sources, included = pe.build_prompt(company, q.EvidenceNews(news, facts), segments)
            row, = (row for row in sources.quantitative if row["kind"] == "segment")
            answer = dict(concern="主要客戶減少下單", evidence=f"營業利益462,887,000美元[{row['id']}]。假設客戶下單放緩，淨利下滑。",
                          affectedEarningsRatio=.5, confidence="low", news=["N1"], segmentEvidence=None, riskEvidence=None,
                          quantitativeEvidence=[{"id": row["id"], "number": row["number"]}])
            result = pe.validate_answer(json.dumps(answer), sources, included)
            self.assertEqual(result["affectedEarningsRatio"], expected)

    def test_a_revenue_dip_smaller_than_a_bad_year_is_not_offered_as_a_size(self):
        row = lambda kind, source, cap: dict(kind=kind, source=source, cap=cap)  # noqa: E731
        history, dip = row("earnings-history", q.HISTORY_SOURCE, .5), row("revenue-proxy", "official-monthly", .07)
        plunge, article = row("revenue-proxy", "official-quarterly", .6), row("revenue-proxy", "article", .05)
        self.assertEqual(q.without_small_revenue_dips([history, dip, plunge, article]), [history, plunge, article])
        self.assertEqual(q.without_small_revenue_dips([dip]), [dip])


if __name__ == "__main__":
    unittest.main()
