"""Offline: the production evidence → prompt → validated draft path; no model or SEC calls."""
import datetime as dt
import json
import unittest
from unittest.mock import Mock, patch

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q
from scripts import conservative_pe_sec_releases as releases

DAY = dt.date(2026, 12, 25)
NOW = dt.datetime(2026, 12, 25, tzinfo=dt.timezone.utc)
BASE = dict(eps=2, basis="ttm", end="2026-09-30", annualEnd="2025-12-31", currency="USD",
            shareBasis="sec", adrRatio=None)
COMPANY = dict(symbol="ZZTEST", market="US", companyName="Example", baseline=BASE)
URL = "https://www.sec.gov/Archives/edgar/data/123/example-ex991.htm"


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.supplied = json.dumps({"company": {"baseline": BASE}})

    def test_dated_counterfact_only_not_other_dated_evidence(self):
        def rejected(sentence, today=DAY, end="2026-09-30"):
            supplied = json.dumps({"company": {"baseline": {"end": end}}})
            evidence = "公司12月8日說訂單轉弱。假設全年營收減10%。" + sentence
            answer = dict(concern="營收", evidence=evidence, affectedEarningsRatio=None,
                          quantitativeCitations=[], news=[])
            return any("predates" in text for text in pe.draft_faults(answer, [], supplied, today=today))

        cases = (("反證是7月15日的第二季成績；若訂單回升就不成立。", True),
                 ("但8月的預測看好旺季。若營收回升，風險就不成立。", True),
                 ("不過2026/09/01及9月28日均有新訂單。", True),
                 ("然而9/28與9/30都有新訂單。", False),
                 ("反證是2026-11-02收到新訂單。", False),
                 ("目前沒有看到相反的證據。若訂單回升，代表風險未發生。", False),
                 ("不過訂單仍成長。", False))
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(rejected(text), expected)
        january = dt.date(2027, 1, 3)
        self.assertTrue(rejected("反證是12/12的訂單成長。", january, "2026-12-31"))
        self.assertFalse(rejected("反證是12月31日的訂單成長。", january, "2026-12-31"))
        self.assertFalse(rejected("但1月2日的最新訂單回升。", january, "2026-12-31"))

    def test_no_opposing_evidence_is_an_explicit_accepted_counterpoint(self):
        evidence = "甲。乙。丙。丁。目前沒有看到相反的證據。應觀察客戶下季是否恢復下單。"
        answer = dict(concern="訂單", evidence=evidence, affectedEarningsRatio=None,
                      quantitativeCitations=[], news=[])
        faults = pe.draft_faults(answer, [], self.supplied, today=DAY)
        self.assertFalse(any("against this risk" in f or "predates" in f for f in faults))

    def test_only_cited_fast_demand_needs_its_own_actual_growth_figure(self):
        receipt = q.source_row("demand-drop", q.DEMAND_SOURCE, URL, BASE["end"],
                               "假設營收轉弱，全年淨利約少 10.0%。公司營收目前年增 27.0%。", "10.0%", .1)
        evidence = q.EvidenceNews([], [dict(receipt, currentRevenueGrowthPct=27.0)])
        prompt, sources, included = pe.build_prompt(COMPANY, evidence, None)
        self.assertIn("actual customer termination", prompt)
        self.assertNotIn("actual customer termination", pe.build_prompt(COMPANY, q.EvidenceNews([], [receipt]), None)[0])
        raw = dict(concern="營收下降時淨利承壓。", evidence="假設營收轉弱，全年淨利約少10.0%[Q1]。", confidence="low",
                   affectedEarningsRatio=.1, news=[], quantitativeEvidence=[dict(id="Q1", number="10.0%")])
        output = pe.validate_answer(json.dumps(raw), sources, included)
        self.assertEqual(output["affectedEarningsRatio"], .1)
        self.assertNotIn("currentRevenueGrowthPct", output["quantitativeCitations"][0])

        def missing(extra, **changes):
            result = dict(output, evidence=output["evidence"] + extra) | changes
            return any("still growing" in f for f in pe.draft_faults(result, sources, self.supplied, today=DAY))

        self.assertTrue(missing(""))
        self.assertTrue(missing("營收仍成長，毛利率年增27%。"))
        self.assertTrue(missing("假設營收年增27%，則風險不成立。"))
        self.assertTrue(missing("去年營收年增27%，本季需求轉弱。"))
        self.assertTrue(missing("營收年增22.0%。"))
        self.assertFalse(missing("公司營收仍年增27.0%。"))
        self.assertFalse(missing("本季營收年增率仍為 27%。"))
        self.assertFalse(missing("公司營收同比成長達到27%。"))
        self.assertFalse(missing("", quantitativeCitations=[]))

    def test_current_growth_natural_wording_and_half_point_tolerance_through_editor(self):
        receipt = q.source_row("demand-drop", q.DEMAND_SOURCE, URL, BASE["end"],
                               "假設營收轉弱，全年淨利約少 10.0%。公司營收目前年增 27.1%。", "10.0%", .1)
        sources = q.EvidenceNews([], [dict(receipt, id="Q1", currentRevenueGrowthPct=27.1)])
        supplied = json.dumps({"company": {"baseline": BASE}, "quantitative": sources.quantitative}, ensure_ascii=False)
        examples = (
            ("營收仍在成長 27.1%", True), ("營收年增約 27%", True), ("營收目前仍比去年同期多 27.1%", True),
            ("若營收成長 27.1%", False), ("去年營收成長 27.1%", False), ("營收年增 25%", False),
            ("營收去年成長 27.1%", False), ("營收上一季成長27.1%", False), ("上一季營收成長27.1%", False),
            ("營收預計成長 27.1%", False), ("營收年增26.6%", True), ("營收成長27.6%", True),
            ("營收年增26.5%", False), ("營收成長27.7%", False),
        )
        for sentence, valid in examples:
            with self.subTest(sentence=sentence):
                self.assertEqual(pe.states_revenue_growth(sentence, 27.1), valid)
                answer = dict(concern="需求轉弱", evidence=sentence + "。假設營收轉弱，全年淨利約少10.0%。",
                              affectedEarningsRatio=.1, quantitativeCitations=[dict(receipt, id="Q1")], news=[])
                faults = pe.draft_faults(answer, sources, supplied, today=DAY)
                self.assertEqual(not any("still growing" in f for f in faults), valid)
                if valid:
                    self.assertFalse(any("not in the input" in f for f in faults))
        self.assertTrue(any("not in the input" in f and "27.6%" in f for f in pe.draft_faults(
            dict(concern="需求轉弱", evidence="營收成長27.6%。毛利率減27.6%。",
                 affectedEarningsRatio=.1, quantitativeCitations=[dict(receipt, id="Q1")], news=[]),
            sources, supplied, today=DAY)))

    def test_full_body_guidance_reaches_bounded_prompt_after_old_headlines_drop(self):
        # A synthetic exhibit verifies plumbing; the PR identifies the separate real SEC replays.
        outlook = "Including the acquired business, we now expect fiscal 2027 revenue of $45 million, up from $40 million."
        body = ("Example Industries announced its quarterly results and presented its business review.\n" * 35
                + outlook)
        release = dict(url=URL, date="2026-12-18", body=body, excerpt=releases.excerpt(body))
        self.assertNotIn("$45", release["excerpt"])
        headlines = [dict(url=f"https://example.com/story/{n}", date="2026-12-10",
                          title="An older headline. " * 55, publisher="Wire") for n in range(7)]
        sec = Mock()
        sec.company_name.return_value, sec.segments.return_value = "Example", None
        with patch.object(releases, "load", return_value=[release]), \
             patch.object(pe, "news_items", return_value=headlines), \
             patch("scripts.conservative_pe_research.research_for_repository", return_value=[]):
            public, news, segments = pe.evidence_for(COMPANY, Mock(), sec, NOW)
        prompt, trimmed, _ = pe.build_prompt(public, news, segments)
        document = json.loads(prompt.split(" Input:\n", 1)[1])
        source = document["company"]["guidance"]
        self.assertEqual(source, {"date": release["date"], "sourceId": "N1", "lines": [outlook]})
        self.assertIn("not organic improvement", prompt)
        self.assertIn("old and new figures", prompt)
        self.assertNotIn("guidance", document["news"][0])
        self.assertEqual(trimmed[0]["url"], URL)
        self.assertLess(len(trimmed), len(news))
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)

    def test_bank_rule_requires_verified_lender_context(self):
        bank = dict(url=URL + "#mdna", date="2026-10-26", excerpt="Commercial real estate loans were 45% of loans.",
                    title="Example management's discussion", publisher="SEC EDGAR")
        with_bank = pe.build_prompt(COMPANY, q.EvidenceNews([bank], bank_discussion=bank), None)[0]
        without_bank = pe.build_prompt(COMPANY, q.EvidenceNews([bank]), None)[0]
        self.assertIn("specific loan/deposit category", with_bank)
        self.assertIn("a high share only means exposure", with_bank)
        self.assertNotIn("specific loan/deposit category", without_bank)

    def test_bank_budget_keeps_complete_numeric_source_at_end(self):
        credit = "Commercial real estate loans represented 45% of loans, compared to 39% a year earlier."
        old = "\n".join(f"Borrowing costs increased by {n}% due to higher interest rates and lower margins."
                        for n in range(40))
        row = dict(url=URL + "#mdna", date="2026-10-26", excerpt=old + "\n" + credit,
                   title="Example management's discussion", publisher="SEC EDGAR")
        bank = row | {"bankExcerpt": credit}
        prompt, trimmed, _ = pe.build_prompt(COMPANY, q.EvidenceNews([row], bank_discussion=bank), None)
        self.assertLessEqual(len(prompt.encode()), pe.MAX_PROMPT_BYTES)
        self.assertLess(len(trimmed[0]["excerpt"]), len(row["excerpt"]))
        self.assertTrue(trimmed[0]["excerpt"].endswith(credit))
        self.assertTrue(all(line in row["excerpt"].splitlines() for line in trimmed[0]["excerpt"].splitlines()))
        self.assertEqual(json.loads(prompt.split(" Input:\n", 1)[1])["news"][0]["excerpt"], trimmed[0]["excerpt"])

    def test_four_bank_sentences_survive_ranked_1500_char_excerpt_and_serialized_model_input(self):
        from scripts import conservative_pe_sec_discussion as discussion
        credit = ["Commercial real estate loans represented 45% of total loans at quarter end.",
                  "Nonaccrual loans increased to $31 million from $25 million at year-end.",
                  "Uninsured deposits represented 22% of customer deposits at the end of the quarter.",
                  "Net charge-offs for the third quarter amounted to $1.4 million."]
        ordinary = [f"Revenue decreased by {n}% this quarter due to fewer orders and lower sales volumes."
                    for n in range(1, 41)]
        paragraphs = "".join(f"<p>{s}</p>" for s in [*ordinary, *credit])
        body, bank = discussion.discussion_parts(
            "<p>Item 2. Management's Discussion and Analysis</p>" + paragraphs
            + "<p>Item 3. Quantitative and Qualitative Disclosures About Market Risk</p>", "6022")
        self.assertGreater(len(body), 1500)
        self.assertEqual(bank.splitlines(), credit)
        self.assertLessEqual(len(bank), 700)
        excerpt = discussion.discussion_excerpt(body, bank=bank)
        self.assertLessEqual(len(excerpt), 1500)
        self.assertTrue(excerpt.startswith(ordinary[0]))
        self.assertTrue(excerpt.endswith(bank))
        self.assertTrue(all(part in ordinary + credit for part in excerpt.splitlines()))
        row = dict(url=URL + "#mdna", date="2026-10-26", excerpt=excerpt,
                   title="Example management's discussion", publisher="SEC EDGAR")
        prompt, _, _ = pe.build_prompt(COMPANY, q.EvidenceNews([row], bank_discussion=row | {"bankExcerpt": bank}), None)
        final_excerpt = json.loads(prompt.split(" Input:\n", 1)[1])["news"][0]["excerpt"]
        self.assertLessEqual(len(final_excerpt), 1500)
        self.assertEqual(final_excerpt.splitlines()[-4:], credit)
