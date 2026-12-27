"""Accession-level proofs, offline replay and calculation gates for conflicting fiscal years."""
from copy import deepcopy
from datetime import date
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import build_financials as fin
import build_growth as growth
import build_valuation_us as valuation
import fiscal_reconcile as fiscal
from review_fiscal_years import run
from scripts.conservative_pe_quantitative import comparable_statement
import sec_merge
from sec_restatements import same_basis
from test_sec_quarter_append import CIK, QUARTER_ENDS, quarter, stored, year

M = 1_000_000
TODAY = "2026-12-26"
FY, LATER = "0000000042-23-000010", "0000000042-24-000010"


def setup(field, amounts):
    y, *parts = [round(x * M) for x in amounts]
    rows = [quarter("2022-" + end, **{field: x}) for x, end in zip(parts, QUARTER_ENDS, strict=True)]
    return stored(rows, [{**year(2022), field: y}]), {"cik": 42, "facts": {"us-gaap": {}}}


def fact(payload, tag, millions, q=0, accn=None, **overrides):
    unit = "USD/shares" if tag == fiscal.EPS else "USD"
    rows = payload["facts"]["us-gaap"].setdefault(tag, {"units": {unit: []}})["units"][unit]
    annual = q in (0, 4) or accn == LATER
    p = dict(accn=accn or (FY if annual else f"0000000042-22-00000{q}"),
             start="2022-" + ("01-01" if not q else f"{3*q-2:02d}-01"),
             end="2022-" + QUARTER_ENDS[q-1], form="10-K" if annual else "10-Q",
             filed="2024-02-10" if accn == LATER else "2023-02-10" if annual else f"2022-{q*3+2:02d}-07",
             val=millions if tag == fiscal.EPS else round(millions * M))
    rows.append({**p, **overrides})
    return rows[-1]


class FiscalComparison(unittest.TestCase):
    def replay(self, d, facts, expected):
        before = deepcopy(d)
        updated, audit = fiscal.reconcile(d, facts, TODAY)
        self.assertEqual(d, before)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["reason"], expected)
        self.assertEqual(fiscal.reconcile(updated, facts, TODAY)[0], updated)
        for kind in ("annual", "quarterly"):
            for name, col in before[kind]["values"].items():
                if name != audit[0]["field"]:
                    self.assertEqual(updated[kind]["values"][name], col)
        return updated

    def test_threshold_max_quarter_absolute_floor_and_incomplete(self):
        for amounts in ([1, .4, .2, 0, 0], [100, 50, 20, 20, 7], [-1, -100, 98, 1, -2]):
            doc, _ = setup("netIncome", amounts)
            self.assertFalse(list(fiscal.gaps(doc)))
        doc, _ = setup("netIncome", [-1, -100, 98, 1, -4.1])
        self.assertTrue(list(fiscal.gaps(doc)))
        doc["quarterly"]["values"]["netIncome"][2] = None
        self.assertFalse(list(fiscal.gaps(doc)))

    def test_ppg_and_ste_keep_both_versions_and_block_mixed_calculations(self):
        for amounts in ([16242, 4380, 4872, 4644, 4350], [4223.403, 968.422, 1196.985, 1208.971, 1210.686]):
            doc, f = setup("revenue", amounts)
            fact(f, fiscal.TOTAL, sum(amounts[1:]))
            fact(f, fiscal.TOTAL, amounts[0], accn=LATER)
            updated = self.replay(doc, f, "A-recast-annual")
            self.assertEqual(doc["annual"]["values"], updated["annual"]["values"])
            self.assertEqual(doc["quarterly"]["values"], updated["quarterly"]["values"])
            self.assertTrue(all(updated["quarterly"]["yearBasis"]))
            self.assertEqual(valuation.trailing_quarters(updated), (4, True))
            self.assertEqual(valuation.quarters_of_year(updated, "2022-12-31"), [1]*4)
            view = comparable_statement(updated)["quarterly"]["values"]
            self.assertEqual(view["revenue"], [None]*4)
            self.assertEqual(view["netIncome"], [100*M]*4)
            self.assertTrue(same_basis({"extra": {"yearBasis": updated["annual"]["yearBasis"][0]}}, []))
            periods = growth.read_periods(updated["quarterly"], True, "US")
            prior = [dict(p, fy=2021, day=p["day"].replace(year=2021), mixed=False) for p in periods]
            block = growth.yoy_series(prior + periods, True, 4, [], date(2023, 1, 3), 270)
            self.assertFalse(block["rev"])
            self.assertEqual(block["eps"], [0]*4)
            updated["quarterly"]["values"]["epsDiluted"][3] = None
            fin.repair_q4_document(updated)
            self.assertEqual(updated["quarterly"]["values"]["epsDiluted"][3], 1)

    def test_sales_only_never_gate_disagreeing_eps_or_block_a_new_derived_value(self):
        doc, facts = setup("revenue", [16242, 4380, 4872, 4644, 4350])
        fact(facts, fiscal.TOTAL, 18246)
        fact(facts, fiscal.TOTAL, 16242, accn=LATER)
        doc["annual"]["values"]["epsDiluted"] = [10]
        updated = self.replay(doc, facts, "A-recast-annual")
        self.assertEqual(valuation.trailing_quarters(updated), (4, True))
        old = fin.read_sections(updated)["quarterly"]
        incoming = deepcopy(old)
        incoming[-1]["extra"]["derived"] = 1
        incoming[-1]["values"].update(revenue=999, epsDiluted=2)
        result = sec_merge._merge_section(old, incoming, "quarterly", TODAY)[0]
        self.assertEqual(result[-1]["values"]["revenue"], 4350*M)
        self.assertEqual(result[-1]["values"]["epsDiluted"], 2)

    def test_net_income_mark_checks_diluted_eps_independently_and_can_recover(self):
        for annual, last, blocked in [(4, 1, False), (4, 1.2, False), (4, 1.21, True),
                                     (-.1, -3.05, False), (0, -2.94, True), (None, 1, True), (4, None, True)]:
            with self.subTest(annual=annual, last=last):
                doc, facts = setup("netIncome", [477, -93, -74, -185, -139])
                fact(facts, "NetIncomeLoss", -491)
                fact(facts, "NetIncomeLoss", 477, accn=LATER)
                doc["annual"]["values"]["epsDiluted"] = [annual]
                q = doc["quarterly"]["values"]
                q.update(cash=[50]*4, totalDebt=[60]*4)
                q["epsDiluted"][-1] = last
                updated = self.replay(doc, facts, "B-unsupported-change")
                self.assertEqual(valuation.trailing_quarters(updated) is None, blocked)
                self.assertEqual(not valuation.quarters_of_year(updated, "2022-12-31"), blocked)
                self.assertEqual(same_basis({"extra": {"yearBasis": updated["annual"]["yearBasis"][0]}}, []), not blocked)
                for mark in updated["quarterly"]["yearBasis"]:
                    self.assertEqual("epsDiluted" in mark, blocked)
                view = comparable_statement(updated)["quarterly"]["values"]
                self.assertEqual(view["netIncome"], [None]*4)
                self.assertEqual(view["epsDiluted"], [None]*4 if blocked else q["epsDiluted"])
                for field in ("revenue", "cash", "totalDebt"):
                    self.assertEqual(view[field], q[field])
                periods = growth.read_periods(updated["quarterly"], True, "US")
                prior = [dict(p, fy=2021, day=p["day"].replace(year=2021), mixedEps=False) for p in periods]
                block = growth.yoy_series(prior + periods, True, 4, [], date(2023, 1, 3), 270)
                self.assertEqual(block["rev"], [0]*4)
                self.assertEqual(not block["eps"], blocked)
                updated["annual"]["values"]["epsDiluted"] = [4]
                updated["quarterly"]["values"]["epsDiluted"][-1] = 1
                recovered = self.replay(updated, facts, "B-unsupported-change")
                self.assertEqual(valuation.trailing_quarters(recovered), (4, True))
                self.assertTrue(all("epsDiluted" not in m for m in recovered["quarterly"]["yearBasis"]))

    def test_mixed_eps_prevents_q4_fill_even_if_missing_amount_would_balance(self):
        doc, facts = setup("netIncome", [400, 51, 98, 101, 100])
        fact(facts, "NetIncomeLoss", 350)
        fact(facts, "NetIncomeLoss", 400, accn=LATER)
        doc["quarterly"]["values"]["epsDiluted"][-1] = None
        updated = self.replay(doc, facts, "A-recast-annual")
        fin.repair_q4_document(updated)
        self.assertIsNone(updated["quarterly"]["values"]["epsDiluted"][-1])
        fin.repair_q4_document(doc)
        self.assertEqual(doc["quarterly"]["values"]["epsDiluted"][-1], 1)

    def test_complete_recast_requires_every_quarter_in_that_filing(self):
        doc, f = setup("revenue", [1600, 490, 510, 500, 505])
        fact(f, fiscal.TOTAL, 2005)
        fact(f, fiscal.TOTAL, 1600, accn=LATER)
        for i in range(1, 4):
            fact(f, fiscal.TOTAL, 400, i, LATER)
        held = self.replay(doc, f, "A-recast-annual")
        fact(f, fiscal.TOTAL, 400, 4, LATER)
        changed = self.replay(held, f, "A-complete-recast")
        self.assertEqual(changed["quarterly"]["values"]["revenue"], [400*M]*4)
        self.assertFalse(any(changed["quarterly"]["yearBasis"]))
        self.assertEqual(len(changed["quality"]["revisions"]), 4)
        self.assertIs(fiscal.guard_comparatives(f), f)

    def test_mbi_requires_cofiled_attribution_and_quarter_tie(self):
        doc, f = setup("netIncome", [477, -93, -74, -185, -139])
        fact(f, "NetIncomeLoss", -491)
        fact(f, "NetIncomeLoss", 477, accn=LATER)
        self.replay(doc, f, "B-unsupported-change")
        clean = fiscal.guard_comparatives(f)
        self.assertEqual(len(clean["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"]), 1)
        fact(f, "ProfitLoss", -487, accn=LATER)
        fact(f, fiscal.NCI, 4, accn=LATER)
        fact(f, fiscal.EPS, -10.18, accn=LATER)
        changed = self.replay(doc, f, "B-contradicted-sign")
        self.assertEqual(changed["annual"]["values"]["netIncome"], [-491*M])
        self.assertEqual(changed["quality"]["revisions"][0]["old"], 477*M)
        doc["quarterly"]["values"]["netIncome"][0] += M
        self.replay(doc, f, "B-unsupported-change")
        f["facts"]["us-gaap"]["ProfitLoss"]["units"]["USD"][0]["val"] = 481*M
        self.assertIs(fiscal.guard_comparatives(f), f)

    def test_tap_tax_bridge_is_required_and_refuted_amount_cannot_return(self):
        d, f = setup("revenue", [12807.5, 2214.6, 2921.7, 2935.2, 2629.5])
        fact(f, fiscal.EX, 12807.5)
        fact(f, fiscal.INC, 10701)
        self.assertEqual(fiscal.reconcile(d, f, TODAY)[0]["annual"]["values"], d["annual"]["values"])
        fact(f, fiscal.TAX, 2106.5)
        fixed = self.replay(d, f, "C-excise-inversion")
        self.assertEqual(fixed["annual"]["values"]["revenue"], [10701*M])
        self.assertEqual(fin.keep_filed_loss_signs(d, TODAY, fixed), fixed)
        d["annual"]["values"]["revenue"][0] = 12345*M
        self.assertEqual(fin.keep_filed_loss_signs(d, TODAY, fixed)["annual"]["values"]["revenue"], [12345*M])

    def test_fbrt_no_balancing_quarter_or_mixed_recast(self):
        d, f = setup("revenue", [206.834, 2.312, 2.312, 2.312, 2.719])
        d["quarterly"]["values"]["netIncome"] = [97*M, 98*M, 101*M, 104*M]
        fact(f, fiscal.EX, 9.655)
        fact(f, fiscal.TOTAL, 201.652)
        fact(f, fiscal.TOTAL, 206.834, accn=LATER)
        for q, value in enumerate([55.09, 39.718, 50.286], 1):
            fact(f, fiscal.TOTAL, value, q)
            fact(f, fiscal.EX, 2.312, q)
        updated = self.replay(d, f, "D-recast-and-subtotal")
        self.assertEqual(updated["quarterly"]["values"], d["quarterly"]["values"])
        self.assertTrue(updated["annual"]["yearBasis"][0])
        old = fin.read_sections(updated)["quarterly"]
        incoming = deepcopy(old)
        incoming[1]["values"]["revenue"] = 39718000
        merged = sec_merge._merge_section(old, incoming, "quarterly", TODAY)[0]
        self.assertEqual(merged[1]["values"]["revenue"], 2312000)

    def test_verified_subtotal_needs_disclosed_q4_and_independent_bridge(self):
        d, f = setup("revenue", [206.834, 55.09, 2.312, 50.286, 61.74])
        fact(f, fiscal.TOTAL, 206.834)
        for q, value in enumerate([55.09, 39.718, 50.286], 1):
            fact(f, fiscal.TOTAL, value, q)
        fact(f, fiscal.EX, 2.312, 2)
        fact(f, "InterestIncomeExpenseNet", 37.406, 2)
        self.assertEqual(fiscal.reconcile(d, f, TODAY)[0]["quarterly"]["values"], d["quarterly"]["values"])
        fact(f, fiscal.TOTAL, 61.74, 4)
        result = self.replay(d, f, "D-subtotal")
        self.assertEqual(result["quarterly"]["values"]["revenue"][1], 39718000)

    def test_extreme_revenue_needs_operating_identity(self):
        _, f = setup("revenue", [3906, 900, 970, 1000, 1036])
        fact(f, fiscal.TOTAL, 3906)
        fact(f, fiscal.TOTAL, 100.469, accn=LATER)
        fact(f, "OperatingExpenses", 212.694, accn=LATER)
        self.assertIsNot(fiscal.guard_comparatives(f), f)
        fact(f, "OperatingIncomeLoss", -112.225, accn=LATER)
        self.assertIs(fiscal.guard_comparatives(f), f)

    def test_disjoint_or_wrong_unit_evidence_never_changes_a_value(self):
        d, f = setup("revenue", [12807.5, 2214.6, 2921.7, 2935.2, 2629.5])
        fact(f, fiscal.EX, 12807.5)
        fact(f, fiscal.INC, 10701)
        fact(f, fiscal.TAX, 2106.5, accn=LATER)
        fact(f, fiscal.TAX, 2106.5, segment="other")
        fact(f, fiscal.TAX, 2106.5, start="2022-01-02")
        f["facts"]["us-gaap"][fiscal.TAX]["units"]["EUR"] = [dict(fact(f, fiscal.TAX, 1), val=2106500000)]
        self.assertEqual(fiscal.reconcile(d, f, TODAY)[0]["annual"]["values"], d["annual"]["values"])

    def test_duplicate_and_other_year_are_quarantined(self):
        d, f = setup("revenue", [500, 120, 110, 100, 90])
        fact(f, fiscal.TOTAL, 420)
        fact(f, fiscal.TOTAL, 500, accn=LATER)
        fact(f, fiscal.TOTAL, 500, accn="0000000042-24-000008",
             start="2023-01-01", end="2023-12-31", filed="2024-02-01")
        self.assertEqual(self.replay(d, f, "adjacent-year-review"), d)
        d["quarterly"]["values"]["revenue"][1] = 120*M
        self.assertEqual(self.replay(d, f, "duplicate-period-review"), d)

    def test_reyn_direct_table_cannot_promote_sales_across_an_excise_bridge(self):
        d, f = setup("revenue", [3263, 691, 798, 811, 847])
        fact(f, fiscal.TOTAL, 3263)
        fact(f, fiscal.EX, 3147)
        for q, value in enumerate([730, 822, 823, 888], 1):
            fact(f, fiscal.TOTAL, value, q)
            if q != 4:
                fact(f, fiscal.TOTAL, value, q, FY, form="10-K", filed="2023-02-10")
        changed = self.replay(d, f, "D-disclosed-table")
        self.assertEqual(sum(changed["quarterly"]["values"]["revenue"]), 3263*M)
        fact(f, fiscal.TAX, 116)
        self.assertEqual(fiscal.reconcile(d, f, TODAY)[0]["quarterly"]["values"], d["quarterly"]["values"])
        fact(f, fiscal.INC, 3147)
        corrected = self.replay(d, f, "C-excise-inversion")
        self.assertEqual(corrected["annual"]["values"]["revenue"], [3147*M])

    def test_recast_from_later_quarterlies_needs_the_same_nine_month_number(self):
        d, f = setup("revenue", [1600, 490, 510, 500, 505])
        fact(f, fiscal.TOTAL, 2005)
        fact(f, fiscal.TOTAL, 1600, accn=LATER)
        fact(f, fiscal.TOTAL, 400, 4, LATER)
        for q in range(1, 4):
            fact(f, fiscal.TOTAL, 400, q, filed=f"2023-{3*q+2:02d}-07")
        self.replay(d, f, "A-recast-annual")
        fact(f, fiscal.TOTAL, 1200, 3, filed="2023-11-07", start="2022-01-01")
        result = self.replay(d, f, "A-complete-recast")
        self.assertEqual(result["quarterly"]["values"]["revenue"], [400*M]*4)

    def test_alternate_growth_cannot_fill_gated_slots(self):
        block = dict(end="2024-12-31", eps=[1, 2, 3], rev=[1, 2, 3], mask=7, latestEpsPair=[1, 2])
        a = {"end": ["2023-12-31"], "yearBasis": [{"revenue": "A-recast-annual"}]}
        gated = growth.screen_mixed(block, a, False)
        self.assertEqual(gated["eps"], [1, 2, 3])
        self.assertEqual(gated["rev"], [None, None, 3])
        self.assertEqual(gated["mask"], 7)
        self.assertEqual(gated["latestEpsPair"], [1, 2])
        a["yearBasis"] = [{"netIncome": "quarter-versions", "epsDiluted": "inconsistent"}]
        gated = growth.screen_mixed(block, a, False)
        self.assertEqual(gated["eps"], [None, None, 3])
        self.assertEqual(gated["rev"], [1, 2, 3])
        self.assertEqual(gated["mask"], 4)
        self.assertIsNone(gated["latestEpsPair"])
        self.assertEqual(block["eps"], [1, 2, 3])

    def test_recent_held_sales_do_not_silence_comparable_older_earnings(self):
        periods = [dict(day=date(y, 12, 31), end=f"{y}-12-31", fy=y, fq=None, src="sec",
                        epsD=1 if y < 2020 else None, epsB=None, rev=10, shares=10, mixed=y >= 2021)
                   for y in range(2018, 2024)]
        annual = growth.yoy_series(periods, False, 10, [], date(2024, 1, 3), 560)
        candidate = ("good", None, annual)
        row = growth.merge_candidates("TEST", [candidate])
        self.assertEqual(row[7], [None]*4 + [0])
        self.assertEqual(row[8], [None]*3 + [0, 0])
        other = (None, None, dict(src="frames", end=annual["end"], eps=[12], rev=[], mask=0))
        self.assertEqual(growth.merge_candidates("TEST", [candidate, other])[7], [12])

    def test_offline_audit_and_wrong_issuer(self):
        d, f = setup("revenue", [12807.5, 2214.6, 2921.7, 2935.2, 2629.5])
        for tag, number in [(fiscal.EX, 12807.5), (fiscal.INC, 10701), (fiscal.TAX, 2106.5)]:
            fact(f, tag, number)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "TEST.json"
            path.write_text(json.dumps(d))
            archive = Mock()
            archive.company_facts.return_value = f
            self.assertEqual(run(path.parent, archive, {"TEST": "0000000077"}, TODAY, apply=True)["changedCells"], 0)
            out = StringIO()
            self.assertEqual(run(path.parent, archive, {"TEST": CIK}, TODAY, audit=out)["changedCells"], 1)
            self.assertEqual(json.loads(path.read_bytes()), d)
            self.assertEqual(json.loads(out.getvalue())["evidence"][0]["accn"], FY)
            run(path.parent, archive, {"TEST": CIK}, TODAY, apply=True)
            self.assertEqual(run(path.parent, archive, {"TEST": CIK}, TODAY, apply=True).get("files", 0), 0)
