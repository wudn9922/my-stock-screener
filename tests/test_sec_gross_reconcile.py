"""New production US gate: exact receipts and before/after publication safeguards."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
import sec_gross_reconcile as strict
import review_gross_profit as gate
from test_filing_gross_profit import doc, fact, payload, A, B, DAY


def raw(**kw):
    return payload(1839285, **{tag: [fact(value)] if isinstance(value, (int, float)) else value for tag, value in kw.items()})


def process(d, data=None, prior=None, guarded=False):
    return strict.review(d, 1839285, Mock(company_facts=lambda _: data), DAY, prior, guarded)


class StrictGross(unittest.TestCase):
    def test_old_legacy_total_and_hedge_component_are_not_the_same(self):
        d = doc("CLAR", (394000, None, 55564000))
        d["annual"]["values"]["operatingIncome"] = [-2728000]
        filed = raw(Revenues=394000, CashFlowHedgeGainLossReclassifiedToRevenueNet=394000,
                    SalesRevenueGoodsNet=145323000, CostOfGoodsSold=89759000,
                    GrossProfit=55564000, OperatingIncomeLoss=-2728000)
        rows, changed = process(d, filed)
        self.assertTrue(changed)
        self.assertEqual(rows[0]["category"], "revenue-component")
        self.assertEqual(d["annual"]["values"]["revenue"], [145323000])
        self.assertEqual(d["annual"]["values"]["grossProfit"], [55564000])
        self.assertEqual(d["annual"]["values"]["costOfRevenue"], [None])
        original = d["quality"]["revisions"][0]
        self.assertEqual((original["old"], original["new"], original["accession"]),
                         (394000, 145323000, A))
        self.assertEqual(original["inputs"]["SalesRevenueGoodsNet"], 145323000)
        self.assertEqual(original["inputs"]["CostOfGoodsSold"] + original["inputs"]["GrossProfit"], 145323000)
        after = deepcopy(d)
        self.assertFalse(process(d, filed)[1])
        self.assertEqual(d, after)
        d["annual"]["values"]["revenue"][0] = 394000
        self.assertTrue(strict.restore(d))
        self.assertEqual(d, after)
        # Also enforced in the ordinary import's existing protected-value hook.
        d["annual"]["values"]["revenue"][0] = 394000
        fin.keep_filed_loss_signs(d, DAY)
        self.assertEqual(d, after)

    def test_clar_discontinued_scope_with_both_continuing_anchors(self):
        d = doc("CLAR", (394000, None, 55564000))
        d["annual"]["values"]["operatingIncome"] = [-2728000]
        data = raw(Revenues=394000, SalesRevenueGoodsNet=145323000, CostOfGoodsSold=89759000,
                   GrossProfit=55564000, OperatingIncomeLoss=-2728000,
                   DisposalGroupIncludingDiscontinuedOperationRevenue=30554000)
        process(d, data)
        self.assertEqual(d["annual"]["values"]["revenue"], [145323000])
        d = doc("CLAR", (394000, None, 55564000))
        process(d, data)
        self.assertEqual(d["annual"]["values"]["revenue"], [394000])

    def test_mtrn_intersegment_disclosure_does_not_block_exact_total(self):
        d = doc("MTRN", (5607000, None, 187978000))
        result, _ = process(d, raw(Revenues=5607000, RevenuesFromTransactionsWithOtherOperatingSegmentsOfSameEntity=5607000,
                                  SalesRevenueGoodsNet=1166882000, CostOfGoodsSold=978904000, GrossProfit=187978000))
        self.assertEqual((result[0]["category"], d["annual"]["values"]["revenue"]), ("revenue-component", [1166882000]))

    def test_unit_only_when_exact_filed_bridge_and_no_scaled_invention(self):
        d = doc("NGVC", (95831, 67994000, 27837000))
        data = raw(SalesRevenueNet=[fact(95831, B)], SalesRevenueGoodsNet=95831000,
                   CostOfGoodsSold=67994000, GrossProfit=27837000)
        event, _ = process(d, data)
        self.assertEqual(event[0]["category"], "unit")
        self.assertEqual(d["annual"]["values"]["revenue"], [95831000])
        d = doc("NGVC", (95831, None, 27837000))
        del data["facts"]["us-gaap"]["CostOfGoodsSold"]
        event, _ = process(d, data)
        self.assertEqual(event[0]["reason"], "scaled-filing-hint-without-bridge")
        self.assertEqual(d["annual"]["values"]["revenue"], [95831])
        self.assertEqual(d["annual"]["values"]["grossProfit"], [27837000])
        self.assertNotIn("quality", d)

    def test_vani_reject_shrinking_correct_gross_and_fix_both_proved_units(self):
        d = doc("VANI", (1053, 912, 141000))
        d["annual"]["values"].update(operatingIncome=[-5821000], netIncome=[-5816000])
        data = raw(Revenues=[fact(1053, A)],
                   CostOfRevenue=[fact(912, A)], GrossProfit=[fact(141, A), fact(141000, B)],
                   OperatingIncomeLoss=[fact(-5821, A), fact(-5821000, B)],
                   NetIncomeLoss=[fact(-5816, A), fact(-5816000, B)],
                   SalesRevenueGoodsNet=[fact(1053000, B)], CostOfGoodsSold=[fact(912000, B)])
        event, _ = process(d, data)
        self.assertEqual(event[0]["reason"], "same-filing-double-unit-bridge")
        self.assertEqual([d["annual"]["values"][f][0] for f in strict.FIELDS],
                         [1053000, 912000, 141000])
        self.assertEqual(len(d["quality"]["revisions"]), 2)
        self.assertEqual({r["accession"] for r in d["quality"]["revisions"]}, {B})
        before = deepcopy(d)
        self.assertFalse(process(d, data)[1])
        self.assertEqual(d, before)
        # Without the second, independently anchored statement don't lower
        # a correctly scaled gross just to match the malformed older filing.
        d = doc("VANI", (1053, 912, 141000))
        d["annual"]["values"].update(operatingIncome=[-5821000], netIncome=[-5816000])
        process(d, raw(Revenues=1053, CostOfRevenue=912, GrossProfit=141,
                       OperatingIncomeLoss=-5821, NetIncomeLoss=-5816))
        self.assertEqual(d["annual"]["values"]["grossProfit"], [141000])
        self.assertNotIn("quality", d)

    def test_double_unit_witness_rejects_conflicting_restatement_or_currency(self):
        d = doc("VANI", (1053, 912, 141000))
        d["annual"]["values"].update(operatingIncome=[-5821000], netIncome=[-5816000])
        extra = "0001213900-26-060100"
        data = raw(Revenues=[fact(1053, A)], CostOfRevenue=[fact(912, A)],
                   GrossProfit=[fact(141, A), fact(141000, B), fact(141000, extra)],
                   OperatingIncomeLoss=[fact(-5821, A), fact(-5821000, B), fact(-5821000, extra)],
                   NetIncomeLoss=[fact(-5816, A), fact(-5816000, B), fact(-5816000, extra)],
                   SalesRevenueGoodsNet=[fact(1053000, B), fact(1054000, extra)],
                   CostOfGoodsSold=[fact(912000, B), fact(913000, extra)])
        event, _ = process(d, data)
        self.assertEqual(event[0]["reason"], "conflicting-same-period-unit-bridges")
        self.assertEqual(d["annual"]["values"]["revenue"], [1053])
        d = doc("VANI", (1053, 912, 141000))
        d["annual"]["values"].update(operatingIncome=[-5821000], netIncome=[-5816000])
        # The alternative full statement in EUR is not evidence for a USD row.
        for node in data["facts"]["us-gaap"].values():
            vals = node["units"]["USD"]
            node["units"]["EUR"] = [r for r in vals if r["accn"] != A]
            node["units"]["USD"] = [r for r in vals if r["accn"] == A]
        process(d, data)
        self.assertEqual([d["annual"]["values"][f][0] for f in strict.FIELDS], [1053, 912, 141000])

    def test_gross_wrong_from_filed_sales_cost_and_operating_anchor(self):
        d = doc("HCTI", (11696000, 8806000, 1070000000))
        d["annual"]["values"]["operatingIncome"] = [-4751000]
        event, _ = process(d, raw(Revenues=11696000, CostOfRevenue=8806000, GrossProfit=1070000000,
                                  OperatingIncomeLoss=-4751000, OperatingExpenses=7641000))
        self.assertEqual(event[0]["category"], "gross")
        self.assertEqual(d["annual"]["values"]["grossProfit"], [2890000])
        # Operating income merely matching stored income does NOT prove gross
        # wrong; the independent expense bridge is a mandatory witness.
        d = doc("HCTI", (11696000, 8806000, 1070000000))
        d["annual"]["values"]["operatingIncome"] = [-4751000]
        event, _ = process(d, raw(Revenues=11696000, CostOfRevenue=8806000, GrossProfit=1070000000,
                                  OperatingIncomeLoss=-4751000))
        self.assertEqual(event[0]["reason"], "gross-disagrees-no-independent-bridge")
        self.assertEqual(d["annual"]["values"]["grossProfit"], [1070000000])
        self.assertNotIn("quality", d)

    def test_direct_operating_identity_requires_other_anchors(self):
        d = doc("sample", (2, None, 40))
        d["annual"]["values"].update(operatingIncome=[10], netIncome=[5])
        event, _ = process(d, raw(Revenues=2, SalesRevenueNet=100, CostsAndExpenses=90,
                                  OperatingIncomeLoss=10, NetIncomeLoss=5))
        self.assertEqual(event[0]["reason"], "operating-identity")
        self.assertEqual(d["annual"]["values"]["revenue"], [100])
        d = doc("sample", (2, None, 40))
        process(d, raw(Revenues=2, SalesRevenueNet=100, CostsAndExpenses=90, OperatingIncomeLoss=10, NetIncomeLoss=5))
        self.assertEqual(d["annual"]["values"]["revenue"], [2])

    def test_no_cross_period_currency_or_accession_or_conflicting_values(self):
        for difference in ("currency", "start", "end", "accn", "dimensions", "different-issuer", "conflicting-cost"):
            with self.subTest(difference=difference):
                d = doc(vals=(4, 60, 40))
                data = raw(Revenues=4, SalesRevenueNet=100, CostOfRevenue=60, GrossProfit=40)
                costs = data["facts"]["us-gaap"]["CostOfRevenue"]["units"]
                if difference == "currency":
                    costs["EUR"] = costs.pop("USD")
                elif difference == "different-issuer":
                    data["cik"] = 99
                elif difference == "conflicting-cost":
                    costs["USD"].append(fact(50))
                else:
                    costs["USD"][0][difference] = {"start": "2025-02-01", "end": "2025-11-30",
                                                       "accn": B, "dimensions": {"axis":"x"}}[difference]
                before = deepcopy(d["annual"]["values"])
                process(d, data)
                self.assertEqual(d["annual"]["values"], before)
                self.assertEqual(d["annual"]["grossReview"][0]["category"], "revenue-unverified")
                self.assertNotIn("quality", d)
                once = deepcopy(d)
                self.assertFalse(process(d, data)[1])
                self.assertEqual(d, once)

    def test_negative_cost_is_legitimate_if_filed_exactly(self):
        d = doc(vals=(100, -20, 120))
        event, _ = process(d, raw(Revenues=100, CostOfRevenue=-20, GrossProfit=120))
        self.assertEqual(event[0]["reason"], "filed-negative-cost")
        self.assertEqual(d["annual"]["values"]["grossProfit"], [120])
        self.assertFalse(process(d, raw(Revenues=100, CostOfRevenue=-20, GrossProfit=120))[1])

    def test_explicit_partial_can_be_cleared_without_guessing_total(self):
        d = doc(vals=(10, None, 40))
        event, _ = process(d, raw(Revenues=10, InvestmentIncomeNonoperating=10,
                                  SalesRevenueGoodsNet=100, GrossProfit=40))
        self.assertEqual(event[0]["reason"], "filed-part-not-total-no-bridge")
        self.assertIsNone(d["annual"]["values"]["revenue"][0])
        self.assertEqual(d["annual"]["values"]["grossProfit"], [40])
        self.assertEqual(d["quality"]["revisions"][0]["old"], 10)
        before = deepcopy(d)
        process(d, None)
        self.assertEqual(d, before)

    def test_new_unknown_pair_held_instead_of_published_and_prior_values_restored(self):
        previous = doc(vals=(100, 60, 40))
        prior = strict.snapshot(previous)
        new = deepcopy(previous)
        new["annual"]["values"]["revenue"][0] = 5
        process(new, None, prior, True)
        self.assertEqual(new["annual"]["values"], previous["annual"]["values"])
        self.assertNotIn("grossReview", new["annual"])
        self.assertNotIn("quality", new)
        new = doc(vals=(5, 60, 40))
        process(new, None, {}, True)
        self.assertEqual(new["annual"]["values"], {f: [None] for f in strict.FIELDS})
        self.assertNotIn("quality", new)

    def test_a_refuted_old_pair_never_comes_back_over_a_sensible_new_one(self):
        previous = doc(vals=(5, 60, 40))
        prior = strict.snapshot(previous)
        new = deepcopy(previous)
        new["annual"]["values"]["revenue"][0] = 100
        process(new, None, prior, True)
        self.assertEqual(new["annual"]["values"], {"revenue": [100], "costOfRevenue": [60], "grossProfit": [40]})
        # The same when the other review has just proved the revenue or blanked the gross profit.
        for vals in ((100, 60, 40), (5, 60, None)):
            settled = doc(vals=vals)
            process(settled, None, prior, True)
            self.assertEqual(settled["annual"]["values"], doc(vals=vals)["annual"]["values"])
        once = deepcopy(new)
        self.assertFalse(process(new, None, strict.snapshot(new), True)[1])
        self.assertEqual(new, once)

    def test_product_and_services_are_not_guessed_total(self):
        d = doc(vals=(4, 60, 40))
        process(d, raw(SalesRevenueGoodsNet=100, SalesRevenueServicesNet=50,
                       CostOfRevenue=60, GrossProfit=40))
        self.assertEqual(d["annual"]["values"]["revenue"], [4])

    def test_raw_producer_receipt_is_dropped_and_a_total_that_adds_up_is_kept(self):
        from test_revenue_consistency import mini, k
        from sec_parse import extract_periods
        data = mini({"Revenues": [k("2025-03-30", "2025-06-28", 1018308, form="10-Q", filed="2025-08-01")],
                     "CostOfRevenue": [k("2025-03-30", "2025-06-28", 915020000, form="10-Q", filed="2025-08-01")],
                     "GrossProfit": [k("2025-03-30", "2025-06-28", 103288000, form="10-Q", filed="2025-08-01")]})
        item = extract_periods(data).quarterly[0]
        self.assertEqual(item["values"]["revenue"], 1018308000)  # existing parser heuristic preserved for analysis
        received = doc("SAMPLE", (1018308000, 915020000, 103288000), item["end"], "quarterly")
        received["quarterly"]["grossInput"] = [item["extra"]["grossInput"]]
        process(received, None, {}, True)
        self.assertEqual(received["quarterly"]["values"],
                         {"revenue": [1018308000], "costOfRevenue": [915020000], "grossProfit": [103288000]})
        self.assertNotIn("grossInput", received["quarterly"])

    def test_existing_sub_two_percent_is_not_reclassified_but_new_is_checked(self):
        d = doc(vals=(100, None, 101))
        before = deepcopy(d)
        self.assertFalse(process(d)[1])
        self.assertEqual(d, before)
        process(d, None, {}, True)
        self.assertIsNone(d["annual"]["values"]["grossProfit"][0])

    def test_production_entry_and_before_snapshot_order(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = root/"financials"
            files.mkdir()
            p = files/"SAMPLE.json"
            previous = doc("SAMPLE", (100, 60, 40))
            p.write_text(json.dumps(previous))
            snapshot = root/"before.json"
            gate.main(["--report", folder, "--snapshot", str(snapshot)])
            newer = deepcopy(previous)
            newer["annual"]["values"]["revenue"][0] = 5
            p.write_text(json.dumps(newer))
            gate.main(["--report", folder, "--market", "US", "--apply",
                       "--previous-snapshot", str(snapshot)])
            saved = json.loads(p.read_text())
            self.assertEqual(saved["annual"]["values"], previous["annual"]["values"])
            self.assertNotIn("grossReview", saved["annual"])
            first = p.read_bytes()
            gate.main(["--report", folder, "--market", "US", "--apply",
                       "--previous-snapshot", str(snapshot)])
            self.assertEqual(first, p.read_bytes())
            with self.assertRaises(ValueError):
                gate.main(["--report", folder, "--market", "US", "--apply",
                           "--previous-snapshot", str(root/"not-present.json")])
        flow = (Path(__file__).resolve().parents[1]/".github/workflows/financials.yml").read_text()
        self.assertLess(flow.index("--snapshot"), flow.index("scripts/build_financials.py"))
        self.assertLess(flow.index("refresh_financials_foreign.py"), flow.index("--previous-snapshot"))
        self.assertLess(flow.index("--previous-snapshot"), flow.index("generated_branch.py publish financials"))
        self.assertIn("steps.gross_review.outcome == 'success'", flow)
        self.assertNotIn("steps.gross_review.outcome == 'skipped'", flow)

    def test_the_existing_review_keeps_its_answers_and_one_bad_file_does_not_hold_up_the_others(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            files = root/"financials"
            files.mkdir()
            git = ["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@example.com"]
            # Unproved: the existing review blanks the gross profit, the stricter one must not bring it back.
            (files/"SAMPLE.json").write_text(json.dumps(doc("SAMPLE", (5, 60, 40))))
            (files/"BROKEN.json").write_text(json.dumps(doc("BROKEN", (100, 60, 40))))
            for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "published"]):
                subprocess.run([*git, *command], check=True)
            snapshot = root/"before.json"
            gate.main(["--report", folder, "--snapshot", str(snapshot)])
            published = (files/"BROKEN.json").read_bytes()
            for symbol in ("BROKEN", "BRANDNEW"):
                odd = doc(symbol, (90, 60, 30))
                odd["annual"]["grossInput"] = "not a list"
                (files/f"{symbol}.json").write_text(json.dumps(odd))
            gate.main(["--report", folder, "--market", "US", "--apply", "--previous-snapshot", str(snapshot)])
            self.assertEqual((files/"BROKEN.json").read_bytes(), published)
            self.assertFalse((files/"BRANDNEW.json").exists())
            saved = json.loads((files/"SAMPLE.json").read_text())["annual"]["values"]
            self.assertEqual(saved, {"revenue": [5], "costOfRevenue": [60], "grossProfit": [None]})

    def test_publishability_checks_even_producers_not_reached_by_reviewer(self):
        before = doc(vals=(100, 60, 40))
        bad = doc(vals=(5, 60, 40))
        with self.assertRaises(ValueError):
            strict.assert_publishable(bad, strict.snapshot(before))
        bad["annual"]["grossInput"] = [{"invalid": True}]
        with self.assertRaises(ValueError):
            strict.assert_publishable(bad, strict.snapshot(before))
        negative = doc(vals=(100, -20, 120))
        process(negative, raw(Revenues=100, CostOfRevenue=-20, GrossProfit=120), {}, True)
        strict.assert_publishable(negative, {})


if __name__ == "__main__":
    unittest.main()
