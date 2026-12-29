"""Direct filing evidence and the publication gate for interest expense."""
from collections import Counter
from copy import deepcopy
from datetime import date
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
import build_financials_tw_finmind as tw
import interest_expense as ie
import review_interest
import sec_parse

TODAY = "2026-12-29"
A = "0000000001-25-000001"
B = "0000000001-25-000002"
F = ie.FIELD
Q1, Q2, Q3, Q4 = ("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31")


def statement(data, start, end, lines, accn=A, unit="USD", **extra):
    for tag, value in lines.items():
        row = dict(start=start, end=end, val=value, accn=accn, form="10-Q", filed="2025-11-01")
        row.update(extra)
        data["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(row)


def document(values, year=None, market="US"):
    source = "sec" if market == "US" else "finmind"
    n = len(values)
    return dict(symbol="TEST", version=1, market=market, currency="USD" if market == "US" else "TWD",
                quality={"level": "A"}, quarterly=dict(end=[Q1, Q2, Q3, Q4][:n], fy=[2025]*n,
                fq=list(range(1, n+1)), values={F: values, "revenue": [90]*n}, src=[source]*n),
                annual=dict(end=[Q4], fy=[2025], values={F: [year]}, src=[source]))


class InterestReview(TestCase):
    def setUp(self):
        self.data = {"cik": 1, "facts": {"us-gaap": {}}}

    def test_dis_signed_annual_does_not_prove_q4(self):
        doc = document([487, 471, 438, -3208], -1812)
        for start, end, amount in zip(("2025-01-01", "2025-04-01", "2025-07-01"),
                                      (Q1, Q2, Q3), (487, 471, 438), strict=True):
            statement(self.data, start, end, {ie.GROSS: amount, ie.INCOME[0]: 12})
        statement(self.data, "2025-01-01", Q4, {ie.GROSS: -1812, ie.INVEST: 246,
                  ie.PENSION: -261, ie.NET[0]: -1305}, form="10-K", filed="2026-02-01", accn=B)
        published = deepcopy(doc)
        events = ie.review(published, self.data, TODAY)
        self.assertEqual(published["annual"]["values"][F], [1812])
        self.assertEqual(published["quarterly"]["values"][F], [487, 471, 438, None])
        self.assertEqual(events[-1]["reason"], "mixed-period-difference")
        self.assertEqual(events[-1]["evidence"]["prior"], [487, 471, 438])
        self.assertEqual([r["old"] for r in ie.revisions(published)], [-1812, -3208])
        self.assertEqual(fin.keep_filed_loss_signs(doc, TODAY, published), published)

    def test_axsm_and_positive_sibling_without_direct_evidence(self):
        doc = document([5258, -4086, 9999])
        statement(self.data, "2025-01-01", Q1, {ie.GROSS: 5258, ie.INCOME[0]: 2827})
        statement(self.data, "2025-04-01", Q2, {ie.GROSS: -4086, ie.OP: -36714,
                  ie.INCOME[0]: 2252, ie.OTHER: -10385, ie.BEFORE[0]: -48933})
        ie.review(doc, self.data, TODAY)
        self.assertEqual(doc["quarterly"]["values"][F], [5258, 4086, None])
        self.assertEqual(doc["quarterly"]["values"]["revenue"], [90]*3)

    def test_no_cross_filing_unit_context_or_future_proof(self):
        for kwargs in (dict(accn=B), dict(unit="CAD"), dict(segment="business"),
                       dict(filed="2027-02-01"), dict(start="2025-01-02")):
            with self.subTest(kwargs=kwargs):
                data = deepcopy(self.data)
                statement(data, "2025-01-01", Q1, {ie.GROSS: -23})
                statement(data, kwargs.pop("start", "2025-01-01"), Q1,
                          {ie.NET[1]: -20, ie.INCOME[0]: 3}, **kwargs)
                doc = document([-23])
                self.assertIsNone(ie.review(doc, data, TODAY)[0]["new"])

    def test_net_label_conflicts_and_credit_are_distinct(self):
        for row, value, reason in (
            ({ie.GROSS: -10, ie.NET[0]: -10}, None, "indistinguishable-net"),
            ({ie.GROSS: -10, ie.INCOME[0]: 3, ie.NET[0]: 13}, -10, "filed-credit"),
            ({ie.GROSS: -10, ie.INCOME[0]: 3, ie.NET[0]: -7}, 10, "expense-debit"),
            ({ie.GROSS: -10, ie.INCOME[0]: 3, ie.NET[0]: -7, ie.NET[1]: 13}, None, "conflicting-sign"),
            ({ie.GROSS: -10, "InterestPaid": 10}, None, "gross-unverified"),
        ):
            with self.subTest(row=row):
                self.assertEqual(ie.assess({"facts": row})[:2], (value, reason))

    def test_net_presentation_vetoes_exact_operating_to_pretax_tie(self):
        facts = {ie.GROSS: -50, ie.OP: 150, ie.BEFORE[0]: 100}
        self.assertEqual(ie.assess(dict(facts=facts, presentation=[["Interest expense, net", "0"]]))[0], None)
        self.assertEqual(ie.assess(dict(facts=facts, presentation=[["Other expenses", "0"]]))[0], None)
        self.assertEqual(ie.assess(dict(facts=facts))[0], None)
        self.assertEqual(ie.assess(dict(facts=facts, presentation=[["Interest expense", "0"]]))[0], 50)
        self.assertEqual(ie.assess(dict(facts={ie.GROSS: -50}, presentation=[["Interest expense", "1"]]))[0], None)

    def test_wrong_cik_waits_then_recovers_and_second_pass_is_byte_identical(self):
        statement(self.data, "2025-01-01", Q1, {ie.GROSS: -10, ie.INCOME[0]: 3, ie.NET[0]: -7})
        archive = Mock()
        archive.company_facts.return_value = self.data
        with TemporaryDirectory() as directory:
            path = Path(directory) / "TEST.json"
            path.write_text(json.dumps(document([-10])))
            audit = StringIO()

            def replay(cik):
                return review_interest.run(path.parent, archive, {"TEST": cik}, today=TODAY, apply=True, audit=audit)

            self.assertEqual(replay("2")["changed"], 1)
            self.assertEqual(json.loads(audit.getvalue())["reason"], "source-unavailable")
            self.assertEqual(replay("1")["changed"], 1)
            previous = path.read_bytes()
            self.assertEqual(json.loads(previous)["quarterly"]["values"][F], [10])
            self.assertEqual(replay("1")["changed"], 0)
            self.assertEqual(path.read_bytes(), previous)

    def test_sec_reader_rejects_positive_residual_from_negative_prior(self):
        statement(self.data, "2025-01-01", Q1, {ie.GROSS: -12, "Revenues": 100})
        statement(self.data, "2025-01-01", Q2, {ie.GROSS: 22, "Revenues": 211}, accn=B)
        reader = sec_parse._Facts(self.data)
        end = date.fromisoformat(Q2)
        self.assertIsNone(reader.quarter_value(ie.GROSS, end))
        self.assertEqual(reader.quarter_value("Revenues", end), (111, True))

    def test_sec_reader_keeps_the_recast_of_a_positive_first_quarter(self):
        """CMS 2020: the next year's 10-Q recast the half-year for a business it was selling (137 -> 121)."""
        for sign, expected in ((1, (121, True)), (-1, (137, False))):
            data = {"cik": 1, "facts": {"us-gaap": {}}}
            statement(data, "2025-01-01", Q1, {ie.GROSS: 137}, filed="2025-05-01")
            statement(data, "2025-01-01", Q2, {ie.GROSS: 270}, filed="2025-08-01", accn=B)
            statement(data, "2025-01-01", Q2, {ie.GROSS: 241 * sign}, filed="2026-08-01", accn="0000000001-26-000003")
            statement(data, "2025-04-01", Q2, {ie.GROSS: 120 * sign}, filed="2026-08-01", accn="0000000001-26-000003")
            with self.subTest(sign=sign):
                reader = sec_parse._Facts(data)
                self.assertEqual(reader.quarter_value(ie.GROSS, date.fromisoformat(Q1)), expected)

    def test_tw_finmind_wrong_label_and_affected_year_including_later_positive(self):
        for label in ("其他費用", "財務成本淨額", "收取之利息"):
            self.assertEqual(tw.hits_of("cf", "InterestExpense", label), [])
        for raw in ([484858, 910879, 576062], [49289, 95669, 31293, 42502]):
            doc = document([None]*len(raw), market="TW")
            amounts = tw.interest_periods({f"2025Q{i}": {F: n} for i, n in enumerate(raw, 1)})
            self.assertTrue(tw.merge_interest(doc, amounts, Counter()))
            self.assertEqual(doc["quarterly"]["values"][F], [raw[0]] + [None]*(len(raw)-1))
            self.assertEqual(doc["annual"]["values"][F], [raw[3] if len(raw) == 4 else None])
            before = deepcopy(doc)
            self.assertFalse(tw.merge_interest(doc, amounts, Counter()))
            self.assertEqual(doc, before)

    def test_missing_evidence_reports_null_and_protects_only_the_same_period(self):
        current = document([-20, 22])
        statement(self.data, "2025-01-01", Q1, {ie.GROSS: -20})
        statement(self.data, "2025-04-01", Q2, {ie.GROSS: 22, ie.INCOME[0]: 1})
        ie.review(current, self.data, TODAY)
        self.assertEqual(current["quarterly"]["values"][F], [None, 22])
        self.assertEqual(ie.revisions(current)[0]["reason"], "gross-unverified")
        vendor = document([-20, 22])
        ie.protect(vendor, current)
        self.assertEqual(current, vendor)
        for foreign in (dict(symbol="DIFFERENT"), dict(currency="EUR")):
            next_doc = dict(document([-20, 22]), **foreign)
            ie.protect(next_doc, current)
            self.assertEqual(next_doc["quarterly"]["values"][F][0], -20)
        shifted = document([-20, 22])
        shifted["quarterly"]["secEnd"] = ["2025-04-03", None]
        ie.protect(shifted, current)
        self.assertEqual(shifted["quarterly"]["values"][F][0], -20)

    def test_finmind_future_positive_residual_does_not_escape_a_reviewed_year(self):
        doc = document([10, -2, None], market="TW")
        ie.review(doc, None, TODAY)
        tw.merge_interest(doc, {"quarterly": {(2025, 3): 12}}, Counter())
        self.assertEqual(doc["quarterly"]["values"][F], [10, None, None])

    def test_captions_are_matched_only_by_accession_and_tag_without_embedded_amounts(self):
        import interest_captions
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "pre.txt"
            path.write_text("".join(f"{id_}\t1\t2\tIS\t0\tH\t{tag}\tus-gaap/2025\t{label}\t1\n"
                                   for id_, tag, label in ((A, ie.GROSS, "Interest expense, net of $144"),
                                                           (B, ie.GROSS, "Interest expense"),
                                                           (A, ie.NET[1], "Net expense"))))
            got = interest_captions.collect([json.dumps(dict(evidence=dict(accn=A)))], [path])
            self.assertEqual(got, {A: [["Interest expense, net of …", "1"]]})

    def test_duplicate_amounts_in_one_report_and_annual_as_quarter_are_not_usable(self):
        for kw in ({}, dict(form="10-K", filed="2026-02-01")):
            data = deepcopy(self.data)
            statement(data, "2025-01-01", Q1, {ie.GROSS: -23, ie.NET[1]: -20, ie.INCOME[0]: 3}, **kw)
            if not kw:
                statement(data, "2025-01-01", Q1, {ie.GROSS: -25})
            else:
                statement(data, "2025-01-01", Q4, {ie.GROSS: -23}, **kw)
            self.assertIsNone(ie.review(document([-23]), data, TODAY)[0]["new"])

    def test_explicit_reversal_requires_matching_display_direction_and_survives_refresh(self):
        from unittest.mock import patch
        for text, flag in (("Interest expense (reversal)", "0"), ("Interest expense reversal (expense)", "1")):
            data = deepcopy(self.data)
            statement(data, "2025-01-01", Q1, {ie.GROSS: -8})
            current = document([-8])
            with patch.object(ie, "presentation", return_value={A: [[text, flag]]}):
                self.assertEqual(ie.review(current, data, TODAY)[0]["reason"], "filed-credit")
            self.assertEqual(current["quarterly"]["values"][F], [-8])
            previous = deepcopy(current)
            ie.review(current, None, TODAY)
            self.assertEqual(current, previous)
            with patch.object(ie, "presentation", return_value={A: [[text, str(1-int(flag))]]}):
                self.assertIsNone(ie.review(document([-8]), data, TODAY)[0]["new"])

    def test_late_us_supplement_cannot_restore_bad_year_arithmetic(self):
        statement(self.data, "2025-01-01", Q1, {ie.GROSS: -12, ie.INCOME[0]: 2, ie.NET[1]: -10})
        data = document([-12, None])
        ie.review(data, self.data, TODAY)
        data["quarterly"]["values"][F][1] = 1234
        ie.review(data, self.data, TODAY)
        self.assertEqual(data["quarterly"]["values"][F], [12, None])
        before = deepcopy(data)
        ie.review(data, self.data, TODAY)
        self.assertEqual(before, data)
