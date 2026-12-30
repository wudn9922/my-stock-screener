"""Offline QA of arithmetic identities, source association and narrower segment estimates."""
import json
from pathlib import Path
import unittest

from scripts import build_conservative_pe as pe
from scripts import conservative_pe_quantitative as q
from scripts.conservative_pe_citation_numbers import cited_number, expected_measure, normalized_reference
from test_conservative_pe_ai import ANSWER, NEWS, PUBLIC, SEGMENT_EXCERPT, SEGMENTS


def amount(number="1,234,567", valid_url=True):
    return q.source_row("revenue-proxy", "official-quarterly",
                        "https://mops.twse.com.tw/mops/web/t163sb04" if valid_url else "https://127.0.0.1/capture",
                        "2026-11-17", f"2026Q3 累計營收 {number} 千元；去年同期 2,345,678 千元",
                        number, .1, period="2026Q3")


def receipt(number, body, *, key="Q1", news=(), risk=None, segment=None, ratio=.06):
    return json.dumps(dict(ANSWER, news=[{"url": n["url"], "date": n["date"]} for n in news],
                           affectedEarningsRatio=ratio, segmentEvidence=segment, riskEvidence=risk,
                           evidence=body, quantitativeEvidence=[{"id": key, "number": number}]))


SHARED_CASES = Path(__file__).resolve().parents[1] / "atlas/tests/fixtures/quant-citation-cases.json"


class CitationContractTests(unittest.TestCase):
    def test_shared_normalized_number_cases_match_the_atlas_validator(self):
        # atlas/tests/conservative-pe-ai.test.ts runs the same rows through quantCitationNumber.ts.
        cases = json.loads(SHARED_CASES.read_text(encoding="utf-8"))["cases"]
        self.assertGreaterEqual(len(cases), 40)
        self.assertTrue(any(c["expected"] for c in cases) and not all(c["expected"] for c in cases))
        for case in cases:
            with self.subTest(text=case["text"]):
                row = case["receipt"]
                self.assertEqual(cited_number(row, row["number"], case["text"]), case["expected"])

    def test_structured_reference_folds_width_and_needs_a_currency_for_bare_scales(self):
        row = {"id": "Q1", "number": "263,000,000,000", "excerpt": "當月營收 263,000,000,000 TWD",
               "source": "official-monthly", "date": "2026-12-10", "period": "2026-11"}
        target = expected_measure(row)
        for ref, expected in (("NT$2,630億", True), ("２,６３０億元", True), ("新台幣 2630 億", True),
                              ("263,000,000,000", True), ("2,630億", False), ("NT$2,630億股", False),
                              ("-263,000,000,000", False), ("US$2,630億", False), ("2,630百分點", False)):
            with self.subTest(ref=ref):
                self.assertEqual(normalized_reference(row, ref, target), expected)

    def bounded(self, rows=(), news=NEWS, segments=None, **kwargs):
        return pe.build_prompt(PUBLIC, q.EvidenceNews(news, rows, **kwargs), segments)[1:]

    def test_given_facts_only_and_clickable_risk_need_real_authority(self):
        offered, none = self.bounded([amount()])
        contradictory = json.loads(receipt("1,234,567", "假設但沒引用"))
        contradictory["quantitativeEvidence"] = []
        with self.assertRaisesRegex(pe.ProviderInvalid, "missing-clickable-source"):
            pe.validate_answer(json.dumps(contradictory), offered, none)
        text = "大客戶取消合約可能影響營運。"
        secured = SEGMENTS | {"riskFactors": [text]}
        result = pe.validate_answer(json.dumps(contradictory | {"riskEvidence": text}), offered, secured)
        self.assertEqual(result["riskSource"], dict(url=SEGMENTS["url"], date=SEGMENTS["date"],
                                                   periodEnd=SEGMENTS["periodEnd"], source="official-sec-filing"))
        unlinked = secured | {"url": "https://unverified.example.org/public/annual.htm"}
        with self.assertRaisesRegex(pe.ProviderInvalid, "missing-clickable-source"):
            pe.validate_answer(json.dumps(contradictory | {"riskEvidence": text}), offered, unlinked)
        # The actual RSS href is distinct from just having a news item supplied.
        fallback = pe.validate_answer(json.dumps(contradictory | {"news": [{"url": NEWS[0]["url"], "date": NEWS[0]["date"]}]}), offered, none)
        self.assertEqual(fallback["news"], NEWS)
        self.assertEqual(fallback["affectedEarningsRatio"], None)

    def test_exact_units_correct_marker_and_period(self):
        offered, none = self.bounded([amount(), amount("999,999")])
        for ref, body in (
            ("1234567", "假設 2026Q3 的 [Q1] 1234567 千元受到影響。"),
            ("1,234.567 百萬元", "2026Q3 [Q1] 1,234.567 百萬元（假設保守）。"),
            ("1234567000 TWD", "2026 年第三季假設 [Q1] 1,234,567,000 TWD。"),
        ):
            with self.subTest(ref=ref):
                result = pe.validate_answer(receipt(ref, body), offered, none)
                self.assertEqual(result["affectedEarningsRatio"], .06)
                self.assertEqual(result["quantitativeCitations"][0]["number"], "1,234,567")
        for ref, body, key in (
            ("1,234.568 百萬元", "假設 2026Q3 [Q1] 1,234.567 百萬元。", "Q1"),
            ("1,234.567 百萬元", "假設 2026Q3 [Q1] 1,234.567 千元。", "Q1"),
            ("1,234.567 百萬元", "假設 2026Q3 [Q1] 1,234.567 百萬美元。", "Q1"),
            ("1,234.567 百萬元", "假設 2026Q3 [Q1] -1,234.567 百萬元。", "Q1"),
            ("1,234.567 百萬元", "假設 2025Q3 [Q1] 1,234.567 百萬元。", "Q1"),
            ("1,234.567 百萬元", "假設 2026 年第 4 季 [Q1] 1,234.567 百萬元。", "Q1"),
            ("1,234.567 百萬元", "假設 Q4 2026 [Q1] 1,234.567 百萬元。", "Q1"),
            ("1,234.567 百萬元", "假設 [Q1] 1,234.567，不附金額單位。", "Q1"),
            ("1,234.567 百萬元", "假設 [q1] 1,234.567 百萬元。", "q1"),
            ("1,234.567 百萬元", "[Q1] 假設資料如下；[Q2] 1,234.567 百萬元。", "Q1"),
            ("1,234.567 百萬元", "假設 [Q2] 1,234.567 百萬元。", "Q2"),
            ("1,234.567 百萬元", "假設 [Q1] 1,234.567 百萬元於 2025-11-17。", "Q1"),
        ):
            with self.subTest(ref=ref, text=body, key=key):
                result = pe.validate_answer(receipt(ref, body, key=key, news=NEWS), offered, none)
                self.assertIsNone(result["affectedEarningsRatio"])
                self.assertFalse(result["quantitativeCitations"])
                self.assertEqual(result["news"], NEWS)

    def test_percentage_fraction_requires_explicit_dimension_and_bad_citation_keeps_good(self):
        fraction = q.source_row("product", "official-issuer-release", "https://www.deltaww.com/zh-TW/press/41275",
                                "2026-12-09", "34% 營收占比", "34%", .34, period="2026-11")
        offered, none = self.bounded([fraction, amount()])
        proven = receipt("比例 0.34", "假設 [Q1] 比例 0.34。")
        self.assertEqual(pe.validate_answer(proven, offered, none)["affectedEarningsRatio"], .06)
        for evidence in ("假設 [Q1] 0.34。", "假設 [Q1] 34 個百分點。", "假設原比例 [Q1] 35%。"):
            with self.subTest(evidence=evidence), self.assertRaisesRegex(pe.ProviderInvalid, "missing-clickable-source"):
                pe.validate_answer(receipt("34%", evidence), offered, none)
        two = json.loads(proven)
        two["quantitativeEvidence"].append({"id": "Q2", "number": "1234567"})
        report = pe.validate_answer(json.dumps(two), offered, none)
        self.assertIsNone(report["affectedEarningsRatio"])
        self.assertEqual([row["id"] for row in report["quantitativeCitations"]], ["Q1"])

    def test_a_parenthesized_source_id_and_echoed_fields_still_cite(self):
        fraction = q.source_row("product", "official-issuer-release", "https://www.deltaww.com/zh-TW/press/41275",
                                "2026-12-09", "34% 營收占比", "34%", .34, period="2026-11")
        offered, none = self.bounded([fraction])
        raw = json.loads(receipt("34%", "假設營收占比 34%（Q1）；（Q9）不是來源。"))
        raw["quantitativeEvidence"] = [{"id": "Q1", "number": "34%", "period": "2026-11"}]
        report = pe.validate_answer(json.dumps(raw), offered, none)
        self.assertEqual(report["affectedEarningsRatio"], .06)
        self.assertIn("34% [Q1]", report["evidence"].replace("34%[Q1]", "34% [Q1]"))
        self.assertIn("（Q9）", report["evidence"])

    def test_bare_source_ids_after_a_semicolon_are_read_as_marks(self):
        fraction = q.source_row("product", "official-issuer-release", "https://www.deltaww.com/zh-TW/press/41275",
                                "2026-12-09", "34% 營收占比", "34%", .34, period="2026-11")
        offered, none = self.bounded([fraction])
        raw = receipt("34%", "標題稱 Q3；Q4 展望保守；N1。假設營收占比 34%；Q1。")
        report = pe.validate_answer(raw, offered, none)
        self.assertEqual(report["affectedEarningsRatio"], .06)
        self.assertEqual(report["evidence"], "標題稱 Q3；Q4 展望保守。假設營收占比 34%[Q1]。")

    def test_annual_only_half_cap_unless_a_distinct_verified_downside_is_cited(self):
        filing = SEGMENTS | {"facts": {SEGMENT_EXCERPT: .08}}
        adverse = q.source_row("revenue-proxy", "article", "https://publisher.example.com/reporting/issuer",
                               "2026-11-25", "issuer revenue declined 8%", "8%", .08,
                               period="2026-11-25", corroborates=True)
        for ratio in (.0399, .04, .0401):
            offered, segments = self.bounded([adverse], segments=filing)
            raw = receipt("40", "假設 [Q1] 40 USD。", news=NEWS, segment=SEGMENT_EXCERPT, ratio=ratio)
            result = pe.validate_answer(raw, offered, segments)
            self.assertEqual(result["affectedEarningsRatio"], ratio if ratio <= .04 else None)
        for url, supplier, expected in ((adverse["url"], "article", .08),
                                        (SEGMENTS["url"] + "#same", "article", None),
                                        ("https://mops.twse.com.tw/mops/web/t163sb04", "official-quarterly", .08),
                                        ("https://publisher.example.com/false-label", "official-monthly", None)):
            offered, segments = self.bounded([adverse | {"url": url, "source": supplier, "corroborates": supplier == "article"}], segments=filing)
            answer = json.loads(receipt("40", "假設 [Q1] 40 USD；獨立資料 [Q2] 8%。", segment=SEGMENT_EXCERPT, ratio=.08))
            answer["quantitativeEvidence"].append({"id":"Q2","number":"8%"})
            report = pe.validate_answer(json.dumps(answer), offered, segments)
            self.assertEqual(report["affectedEarningsRatio"], expected)
