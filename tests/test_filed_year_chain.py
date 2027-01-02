"""Use accession/period facts, not the suggestions in the reproduction CSV."""
from copy import deepcopy
from unittest import TestCase

import _test_paths  # noqa: F401
import filed_year_chain as chain
import fiscal_reconcile as fiscal
from test_fiscal_reconcile import FY, LATER, M, TODAY, fact, setup


def sample(field, stored, tag, actual, *, fourth=True):
    doc, data = setup(field, stored)
    for k, value in enumerate(actual[1:4], 1):
        fact(data, tag, value, k, fp=f"Q{k}")
    fact(data, tag, sum(actual[1:4]), 3, start="2022-01-01", fp="Q3")
    fact(data, tag, actual[0], fp="FY")
    if fourth:
        fact(data, tag, actual[4], 4, fp="FY")
    return doc, data


class FiledYearChainTest(TestCase):
    def test_ens_direct_quarters_and_cdlx_broader_total(self):
        for symbol, amounts, previous, tag in [
            ("ENS", [2474.433, 597.297, 568.847, 643.031, 665.258],
             [2474.433, 634.110, 568.847, 611.578, 811], "SalesRevenueNet"),
            ("CDLX", [309.204, 64.331, 76.701, 79.005, 89.167],
             [309.204, 61, 70, 72, 82.425], "Revenues"),
        ]:
            with self.subTest(symbol=symbol):
                doc, f = sample("revenue", previous, tag, amounts)
                doc["symbol"] = symbol
                if symbol == "CDLX":
                    fact(f, fiscal.EX, sum(previous[1:]), fp="FY")
                result, audit, _ = chain.review(doc, f, TODAY)
                self.assertEqual(result["quarterly"]["values"]["revenue"], [round(x*M) for x in amounts[1:]])
                self.assertEqual(audit[0]["reason"], "filed-same-scope-chain")
                self.assertNotIn("derived", result["quality"]["revisions"][-1])
                self.assertEqual(chain.review(result, f, TODAY)[0], result)
                for r in result["quality"]["revisions"]:
                    self.assertTrue(r["accn"] and r["evidence"] and r["concept"] == tag)
                frozen = deepcopy(doc)
                fiscal.protect(frozen, result)
                self.assertEqual(frozen["quarterly"]["yearBasis"], result["quarterly"]["yearBasis"])

    def test_eix_parent_and_residual_vs_mixed_scope_and_conflicting_nine(self):
        sums = [1197, 310, 354, 155, 378]
        old = [1197, 365, 409, 212, 421]
        doc, f = sample("netIncome", old, chain.COMMON, sums, fourth=False)
        result, _, _ = chain.review(doc, f, TODAY)
        self.assertEqual(result["quarterly"]["values"]["netIncome"], [x*M for x in sums[1:]])
        self.assertEqual(result["quality"]["revisions"][-1]["derived"], "FY-9M")
        fact(f, chain.COMMON, 900, 3, start="2022-01-01", fp="Q3")
        self.assertEqual(chain.review(doc, f, TODAY)[0], doc)

    def test_scope_bridge_does_not_discard_profit_attributable_to_a_different_class(self):
        for symbol, total, minority, actual, q in [
            ("FOX", 1727, 42, 1685, [599, 229, 166, 696]),
            ("FOXA", 1727, 42, 1685, [599, 229, 166, 696]),
            ("CRTO", 149.379, 4.777, 144.602, [22, 36, 37.782, 47.642]),
        ]:
            with self.subTest(symbol=symbol):
                doc, f = setup("netIncome", [total, *q])
                doc["symbol"] = symbol
                for tag, v in [(chain.ALL,total), (chain.MINORITY,minority), (chain.COMMON,actual)]:
                    fact(f, tag, v, fp="FY")
                result, rows, _ = chain.review(doc, f, TODAY)
                self.assertEqual(result, doc)
                self.assertEqual(rows[0]["reason"], "consolidated-vs-parent-unmatched-interims")
                self.assertEqual([r["val"] for r in rows[0]["evidence"]], [round(v*M) for v in [actual,total,minority]])

    def test_fix_year_needs_identifiable_other_line_and_all_interims(self):
        a = [39, 10, 9, 10, 10]
        doc, f = sample("netIncome", [50, *a[1:]], chain.COMMON, a)
        fact(f, chain.PARENT, 50, fp="FY")
        result, rows, _ = chain.review(doc, f, TODAY)
        self.assertEqual(result["annual"]["values"]["netIncome"], [39*M])
        self.assertEqual(result["quarterly"], doc["quarterly"])
        self.assertEqual(rows[0]["reason"], "filed-matching-annual")
        del f["facts"]["us-gaap"][chain.PARENT]
        self.assertEqual(chain.review(doc, f, TODAY)[0], doc)

    def test_two_complete_parent_and_common_scopes_are_not_a_correction(self):
        doc, f = sample("netIncome", [50, 10, 9, 10, 10], chain.COMMON, [39, 10, 9, 10, 10])
        _, parent = sample("netIncome", [50, 10, 9, 10, 10], chain.PARENT, [50, 11, 12, 13, 14])
        f["facts"]["us-gaap"].update(parent["facts"]["us-gaap"])
        result, rows, _ = chain.review(doc, f, TODAY)
        self.assertEqual(result, doc)
        self.assertEqual(rows[0]["reason"], "both-income-scopes-appear-in-interims-and-annual")

    def test_restated_year_only_keeps_original_receipt_no_ge_negative_sales(self):
        doc, f = sample("revenue", [29139, 14000, 16000, 17000, 29555], "Revenues",
                        [76555, 14000, 16000, 17000, 29555])
        fact(f, "Revenues", 29139, accn=LATER, fp="FY")
        result, _, _ = chain.review(doc, f, TODAY)
        self.assertEqual(result["annual"]["values"], doc["annual"]["values"])
        self.assertEqual(result["quarterly"]["values"], doc["quarterly"]["values"])
        self.assertEqual(result["annual"]["firstReported"][0], {"revenue":76555*M, "accession":FY,
                         "filed":"2023-02-10", "restatedBy":LATER})
        self.assertTrue(all(mark.get("revenue") for mark in result["quarterly"]["yearBasis"]))
        self.assertEqual(chain.review(result, f, TODAY)[0], result)

    def test_no_prior_revision_rollback_or_stale_q3_replacement(self):
        for symbol, field, tag in [("WMK", "netIncome", chain.PARENT), ("HOS", "netIncome", chain.PARENT),
                                   ("HIG", "revenue", "Revenues")]:
            with self.subTest(symbol=symbol):
                doc, f = sample(field, [400, 100, 100, 125, 110], tag, [400, 100, 100, 100, 100])
                doc["symbol"] = symbol
                if symbol == "HOS":
                    doc["quality"]["revisions"] = [{"kind":"parent-income", "period":"quarterly", "field":field,
                                    "end":doc["quarterly"]["end"][2], "old":100*M,"new":125*M}]
                else:
                    fact(f, tag, 125, 3, fp="Q3", form="10-Q", filed="2024-11-10", accn=LATER)
                self.assertEqual(chain.review(doc, f, TODAY)[0], doc)

    def test_later_year_not_reverted_to_original_even_if_quarters_match_its_sum(self):
        for symbol in ("ANGX", "DCM", "TGTX"):
            with self.subTest(symbol=symbol):
                doc, f = sample("netIncome", [160, 30, 30, 30, 30], chain.PARENT, [120, 30, 30, 30, 30])
                fact(f, chain.PARENT, 160, accn=LATER, fp="FY")
                result = chain.review(doc, f, TODAY)[0]
                self.assertEqual(result["annual"]["values"], doc["annual"]["values"])
                self.assertEqual(result["quarterly"]["values"], doc["quarterly"]["values"])

    def test_correct_quarters_stay_when_the_stored_annual_is_only_part_of_revenue(self):
        """NJR, OWL and CNNE: the narrower annual's own quarters are filed too, but the statement total is the other line."""
        regulated, total = "RegulatedAndUnregulatedOperatingRevenue", [2592, 812, 866, 435, 479]
        part = [782, 224, 317, 137, 104]
        for other, costs, operating in [(regulated, 2427, 165), ("Revenues", None, None)]:
            with self.subTest(other=other):
                doc, f = sample("revenue", [part[0], *total[1:]], fiscal.EX, part)
                doc["annual"]["yearBasis"] = [{"revenue": "D-incomplete-total"}]
                fact(f, other, total[0], fp="FY")
                for tag, value in [("CostsAndExpenses", costs), ("OperatingIncomeLoss", operating)]:
                    if value is not None:
                        fact(f, tag, value, fp="FY")
                result, rows, _ = chain.review(doc, f, TODAY)
                self.assertEqual(rows[0]["reason"], "filed-statement-revenue-annual")
                self.assertEqual(result["annual"]["values"]["revenue"], [total[0]*M])
                self.assertEqual(result["quarterly"]["values"]["revenue"], [x*M for x in total[1:]])
                self.assertEqual(result["annual"]["yearBasis"], [None])
                self.assertEqual(chain.review(result, f, TODAY)[0], result)

    def test_a_segment_note_that_includes_affiliates_is_not_the_annual(self):
        doc, f = sample("revenue", [2965, 173, 103, 140, 170], "Revenues", [2965, 1090, 689, 334, 852])
        for tag, value in [(fiscal.EX, 586), ("CostsAndExpenses", 774), ("OperatingIncomeLoss", -188)]:
            fact(f, tag, value, fp="FY")
        result, _, _ = chain.review(doc, f, TODAY)
        self.assertEqual(result["annual"]["values"]["revenue"], [586*M])
        self.assertEqual(result["quarterly"]["values"]["revenue"], [x*M for x in (173, 103, 140, 170)])

    def test_a_hedging_loss_or_excise_tax_keeps_the_broader_line_out(self):
        for tag in ("DerivativeInstrumentsNotDesignatedAsHedgingInstrumentsGainLossNet", "ExciseAndSalesTaxes"):
            with self.subTest(tag=tag):
                doc, f = sample("revenue", [75, 30, 30, 30, 31], "Revenues", [75, 18, 19, 19, 19])
                fact(f, fiscal.EX, 121, fp="FY")
                fact(f, tag, -46, fp="FY")
                result, rows, _ = chain.review(doc, f, TODAY)
                self.assertEqual(result, doc)
                self.assertEqual(rows[0]["reason"], "quarters-match-another-filed-total")
