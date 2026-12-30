"""Offline editorial rules for monthly/counter-evidence and aggregate past losses."""
import datetime as dt
import json
import unittest
from unittest.mock import patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q

DAY = dt.date(2026, 12, 25)
BASE = dict(eps=2, basis="ttm", end="2026-09-30", annualEnd="2025-12-31", currency="TWD",
            shareBasis="tw-restated", adrRatio=None)
URL = "https://example.com/statement"
TW = dict(symbol="0000.TW", market="TW", companyName="Example", baseline=BASE)
HISTORY = dict(q.source_row("earnings-history", "official-quarterly-history", URL, BASE["end"],
                            "過去壞年份淨利約少21.5%。", "21.5%", .215), id="Q1")


class Batch32EditorTests(unittest.TestCase):
    def company(self, growth="+61.8%", prior="+25.4%", three="+37.2%"):
        return TW | {"monthlyRevenue": {"yoy": {"2026-11": growth, "2026-10": prior, "2026-09": "+15.6%"},
                                         "threeMonthYoY": three}}

    def faults(self, text, company=None, citations=None):
        answer = dict(concern="近期成本承壓", evidence=text, news=[],
                      affectedEarningsRatio=.215 if citations else None,
                      quantitativeCitations=citations or [])
        return pe.draft_faults(answer, [], json.dumps({"company": company or {}, "quantitativeSources": citations or []},
                                                       ensure_ascii=False), today=DAY)

    def test_signed_inclusive_month_gate_and_allowed_roundings(self):
        cases = (
            ("+19.9%", "未指出最新營收。", False),
            ("-19.9%", "未指出最新營收。", False),
            ("+20.0%", "未指出最新營收。", True),
            ("-20.0%", "未指出最新營收。", True),
            ("+61.8%", "11月營收年增61.82%。", False),
            ("+61.8%", "營收11月年增61.82%。", False),
            ("+61.8%", "11月營收年增約62%。", False),
            ("+61.8%", "10月營收較去年同期增25.4%。", False),
            ("+61.8%", "前一個月營收較去年同期增25.4%。", False),
            ("+61.8%", "最近三個月營收合計年增37.2%。", False),
            ("+61.8%", "9至11月營收合計年增37.2%。", False),
            ("+61.8%", "8至10月營收合計年增37.2%。", True),
            ("+61.8%", "3月營收年增37.2%。", True),
            ("+61.8%", "9月營收年增15.6%。", True),
            ("+61.8%", "8月營收年增61.8%。", True),
            ("+61.8%", "上一季營收年增61.8%。", True),
            ("+61.8%", "假設營收年增61.8%。", True),
            ("+61.8%", "營收月增61.8%。", True),
            ("+61.8%", "11月毛利率提高61.8%。", True),
            ("+61.8%", "營收達標、淨利成長61.8%。", True),
            ("+61.8%", "11月營收年減61.8%。", True),
            ("-44.4%", "11月營收年減44.4%。", False),
            ("-44.4%", "11月營收比去年同月少44%。", False),
            ("-44.4%", "11月營收仍年增44.4%。", True),
            ("-44.4%", "未指出最新營收。", True),
        )
        for growth, sentence, rejected in cases:
            with self.subTest(growth=growth, sentence=sentence):
                faults = self.faults(sentence, self.company(growth))
                self.assertEqual(any("latest/prior monthly" in f for f in faults), rejected, faults)
                if not rejected and abs(float(growth.rstrip("%"))) >= 20:
                    self.assertFalse(any("not in the input" in f for f in faults), faults)

    def test_month_rounding_is_not_a_generic_numeric_exemption(self):
        faults = self.faults("11月營收年增61.82%。毛利率成長61.82%。", self.company())
        self.assertFalse(any("latest/prior monthly" in f for f in faults), faults)
        self.assertTrue(any("not in the input" in f and "61.82%" in f for f in faults), faults)

    def test_latest_month_or_quarter_provides_current_counterfact(self):
        no_counter = "目前沒有看到相反的證據。"
        for growth, rejected in (("+19.9%", False), ("+20.0%", True), ("-44.4%", False)):
            with self.subTest(growth=growth):
                faults = self.faults(no_counter, self.company(growth))
                self.assertEqual(any("no counterfact" in f and "monthly" in f for f in faults), rejected)
        for market in ("TW", "US"):
            for growth, rejected in (("+19.9%", False), ("+20.0%", True)):
                company = {"market": market, "reportedTrend": [
                    {"end": "2026-09-30", "revenueYoY": growth},
                    {"end": "2026-06-30", "revenueYoY": "+52.0%"}]}
                faults = self.faults(no_counter, company)
                self.assertEqual(any("no counterfact" in f and "quarterly" in f for f in faults), rejected)
        faults = self.faults(no_counter, self.company() | {"reportedTrend": [{"end": "2026-09-30", "revenueYoY": "+23.0%"}]})
        joined = " ".join(faults)
        self.assertIn("+61.8%", joined)
        self.assertIn("+23.0%", joined)
        self.assertFalse(any("no counterfact" in f for f in self.faults("不過11月營收年增61.8%。", self.company())))

    def test_raised_full_year_guidance_not_projected_growth_nor_acquisition(self):
        examples = (
            (["The Company raised its full-year diluted EPS guidance to $5.10 from $4.90."], True),
            (["We are increasing fiscal 2027 guidance.", "Revenue of $1.82 billion to $1.92 billion."], True),
            (["Fiscal 2027 Outlook", "Revenue guidance was increased to $100 million."], True),
            (["We raised our full-year adjusted EPS target to $5.10."], True),
            (["The Company raised its next quarter revenue guidance to $100 million."], False),
            (["We are raising our fiscal 2027 revenue guidance to $1.92 billion.",
              "The increase reflects the contribution from the acquired business."], False),
            (["We raise our fiscal 2027 revenue outlook following the acquisition to $1.9 billion."], False),
            (["The Company expects full-year revenue to increase by 10%."], False),
            (["The Company expects full-year revenue to increase under its prior guidance by 10%."], False),
            (["The Company expects to raise full-year revenue guidance to $100 million."], False),
            (["The Company raises full-year capital spending guidance to $100 million."], False),
        )
        for lines, rejected in examples:
            with self.subTest(lines=lines):
                company = {"market": "US", "guidance": {"date": "2026-12-18", "lines": lines}}
                faults = self.faults("目前沒有看到相反的證據。", company)
                self.assertEqual(any("no counterfact" in f and "guidance" in f for f in faults), rejected, faults)
                if rejected:
                    self.assertIn("$", next(f for f in faults if "no counterfact" in f))
        self.assertFalse(any("no counterfact" in f for f in self.faults("目前沒有看到相反的證據。")))

    def test_history_fallback_is_not_the_size_of_a_single_cause(self):
        clauses = (
            ("假設毛利率像過去壞年份那樣再降一次，淨利約少21.5%[Q1]。", True),
            ("假設利差收窄，全年淨利少21.5%[Q1]。", True),
            ("若折舊增加，淨利少21.5%[Q1]。", True),
            ("需求萎縮導致全年淨利少21.5%[Q1]。", True),
            ("淨利約少21.5%[Q1]，原因是客戶減少。", True),
            ("假設淨利像公司過去壞年份那樣減少21.5%[Q1]。", False),
            ("公司的毛利率仍有壓力。假設淨利像公司過去壞年份那樣減少21.5%[Q1]。", False),
            ("毛利率有壓力，假設淨利像公司過去壞年份那樣減少21.5%[Q1]。", False),
            ("假設淨利像公司過去壞年份那樣減少21.5%[Q1]，毛利率也承壓。", False),
            ("假設淨利像公司過去壞年份那樣減少21.5%[Q1]，這個跌幅是因毛利率下滑。", True),
            ("以過去壞年份淨利年減21.5%[Q1]作為風險幅度，這是所有原因合計。", False),
            ("假設毛利率下滑、淨利減少。另引用歷史淨利少21.5%[Q1]。", False),
        )
        for text, rejected in clauses:
            with self.subTest(text=text):
                faults = self.faults(text, {}, [HISTORY])
                self.assertEqual(any("earnings-history combines" in f for f in faults), rejected, faults)
        self.assertFalse(pe.history_causal_misuse(clauses[0][0], [HISTORY, HISTORY | {"kind": "margin-year", "id": "Q2"}]))
        self.assertFalse(pe.history_causal_misuse(clauses[0][0].replace("[Q1]", "[Q2]"), [HISTORY]))

    def test_prompt_adds_rule_without_new_scenario_size_and_uses_actual_input(self):
        sources = q.EvidenceNews([], [HISTORY])
        monthly = self.company()["monthlyRevenue"]
        with patch.object(pe, "monthly_revenue", return_value=monthly):
            prompt, trimmed, _ = pe.build_prompt(TW, sources, None, {"id": pe.GEMINI_AA_ROUTE, "type": "gemini",
                                                                      "secret": "GEMINI_API_KEY"})
        self.assertIn("raised full-year guidance is a counterfact", prompt)
        self.assertIn("Its size combines all causes", prompt)
        self.assertIn("latest three months' combined revenue YoY", prompt)
        supplied = prompt.split(" Input:\n", 1)[1]
        self.assertEqual(json.loads(supplied)["company"]["monthlyRevenue"], monthly)
        self.assertEqual(trimmed.quantitative[0]["cap"], .215)
        faults = pe.draft_faults(dict(concern="近期成本承壓",
                                      evidence="假設淨利像過去壞年份那樣減少21.5%[Q1]。目前沒有看到相反的證據。",
                                      news=[], affectedEarningsRatio=.215, quantitativeCitations=[HISTORY]),
                                 trimmed, supplied, today=DAY)
        self.assertTrue(any("latest/prior monthly" in f for f in faults))
        self.assertTrue(any("no counterfact" in f for f in faults))


if __name__ == "__main__":
    unittest.main()
