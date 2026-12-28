"""Published holds, as opposed to a fresh anomaly on tonight's import."""
from copy import deepcopy
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import filing_gross_profit as gp
import fiscal_reconcile
import foreign_filing_basis as foreign
import review_gross_profit as gate
import sec_gross_reconcile as strict
import sec_ifrs
from test_filing_gross_profit import doc, fact, payload
from test_fiscal_reconcile import setup as fiscal_year, fact as fiscal_fact, LATER
from test_foreign_filing_basis import facts, put
from scripts.revenue_comparison import denominator, observation


def published(symbol, cik, end, vals, op, ni, reason, all_filings):
    d = doc(symbol, (*vals[:2], None), end, "quarterly")
    sec = d["quarterly"]
    sec["values"].update(operatingIncome=[op], netIncome=[ni])
    sec["grossReview"] = [{"category": "unverified", "original": vals[2], "reason": reason}]
    d["quality"] = {"revisions": [{"kind": gp.KIND, "period": "quarterly", "end": end,
        "field": "grossProfit", "old": vals[2], "new": None, "decision": "unverified", "reason": reason,
        "observed": list(vals), "asOf": end, "currency": "USD"}]}
    tags = {}
    for acc, start, filed, terms in all_filings:
        for tag, val in terms.items():
            tags.setdefault(tag, []).append(fact(val, acc, start, end, form="10-Q", filed=filed))
    return d, Mock(company_facts=lambda key: payload(cik, **tags))


def run(d, archive, cik):
    prior = strict.snapshot(d)
    gate.review(d, "", cik, archive, {}, "2026-12-28")
    rows, _ = strict.review(d, cik, archive, "2026-12-28", prior, True, incoming=prior)
    strict.assert_publishable(d, prior)
    return rows


VANI = ("0001615774-17-002130", "2016-01-01", "2017-05-05",
        {"SalesRevenueGoodsNet": 1053000, "CostOfGoodsSold": 912000, "GrossProfit": 141000,
         "OperatingIncomeLoss": -5821000, "NetIncomeLoss": -5816000})
AHRT = ("0001569187-21-000068", "2021-04-01", "2021-08-03",
        {"Revenues": 65786000, "RevenueFromContractWithCustomerExcludingAssessedTax": 18408000,
         "CostsAndExpenses": 56053000, "OperatingIncomeLoss": 9733000, "NetIncomeLoss": 7026000,
         "ProfitLoss": 8455000, "GrossProfit": 30898000})


class AfterGrossHold(unittest.TestCase):
    def test_production_null_gross_does_not_hide_proved_vani_revenue_and_cost(self):
        original = ("0001615774-16-005226", "2016-01-01", "2016-05-09",
                    {"Revenues": 1053, "CostOfRevenue": 912, "GrossProfit": 141,
                     "OperatingIncomeLoss": -5821, "NetIncomeLoss": -5816})
        d, a = published("VANI", 1266806, "2016-03-31", (1053, 912, 141000), -5821000, -5816000,
                         "conflicting-filings", [original, VANI])
        run(d, a, 1266806)
        self.assertEqual(strict.row_values(d["quarterly"], 0), (1053000, 912000, None))
        self.assertEqual({r["accession"] for r in d["quality"]["revisions"][1:]}, {VANI[0]})
        fixed = deepcopy(d)
        run(d, a, 1266806)
        self.assertEqual(d, fixed)
        d["quarterly"]["values"]["revenue"][0] = 1053
        d["quarterly"]["values"]["costOfRevenue"][0] = 912
        self.assertTrue(strict.restore(d, 1266806))
        self.assertEqual(d, fixed)

    def test_ahrt_uses_original_total_and_operating_identity_not_unproved_gross(self):
        later = ("0001569187-22-000083", AHRT[1], "2022-08-03", AHRT[3])
        d, a = published("AHRT", 1569187, "2021-06-30", (18408000, None, 30898000), 9733000, 7026000,
                         "no-matching-filing-scope", [AHRT, later])
        run(d, a, 1569187)
        self.assertEqual(strict.row_values(d["quarterly"], 0), (65786000, None, None))
        self.assertEqual(d["quality"]["revisions"][-1]["accession"], AHRT[0])
        self.assertEqual(d["quality"]["revisions"][-1]["inputs"]["NetIncomeLoss"], 7026000)

    def test_unproved_or_mismatched_receipt_never_changes_current_values(self):
        for change in ("parent", "currency", "asOf", "cost", "different-sales", "conflict", "missing-bulk"):
            with self.subTest(change=change):
                filings = [AHRT]
                if change == "conflict":
                    filings.append(("0001569187-22-000083", AHRT[1], "2022-08-03",
                                    {**AHRT[3], "Revenues": 67786000, "CostsAndExpenses": 58053000}))
                d, a = published("AHRT", 1569187, "2021-06-30", (18408000, None, 30898000), 9733000,
                                 7026001 if change == "parent" else 7026000, "no-matching-filing-scope", filings)
                r = d["quality"]["revisions"][0]
                if change in ("currency", "asOf"):
                    r[change] = "CAD" if change == "currency" else "2021-09-30"
                if change == "different-sales":
                    d["quarterly"]["values"]["revenue"][0] += 100
                if change == "cost":
                    d["quarterly"]["values"]["costOfRevenue"][0] = 33
                if change == "missing-bulk":
                    a = Mock(company_facts=lambda _: None)
                before = deepcopy(d["quarterly"]["values"])
                run(d, a, 1569187)
                self.assertEqual(d["quarterly"]["values"], before)

    def test_next_yearly_gate_has_no_followup_writes_after_a_proved_partial_repair(self):
        d, f = fiscal_year("revenue", [206.834, 21.90, 35.32, 10.11, 31.23])
        fiscal_fact(f, fiscal_reconcile.TOTAL, 201.652)
        fiscal_fact(f, fiscal_reconcile.TOTAL, 206.834, accn=LATER)
        for q, v in enumerate([21.90, 35.32, 10.11], 1):
            fiscal_fact(f, fiscal_reconcile.TOTAL, v, q)
        canonical, reasons = fiscal_reconcile.reconcile(d, f, "2026-12-28")
        self.assertEqual(reasons[0]["reason"], "A-recast-partial")
        for k in ("annual", "quarterly"):
            d[k]["yearBasis"] = [{"revenue": "D-recast-and-subtotal"} for _ in d[k]["end"]]
        before = {k: deepcopy(d[k]["values"]) for k in ("annual", "quarterly")}
        self.assertTrue(strict.refresh_existing_year_holds(d, f, "2026-12-28", {2022}))
        self.assertEqual(d, canonical)
        self.assertEqual({k: d[k]["values"] for k in before}, before)
        self.assertEqual(fiscal_reconcile.reconcile(d, f, "2026-12-29")[0], d)

    def test_gsun_off_roster_only_confirmed_annual_unit_not_adjusted_eps(self):
        p, start, end = facts(), "2021-10-01", "2022-09-30"
        amount = {"Revenues": 10814656, "CostOfRevenue": 6003258, "GrossProfit": 4811398,
                  "NetIncomeLoss": -2139320, "OperatingIncomeLoss": -1540421, "Assets": 23438586,
                  "LiabilitiesAndStockholdersEquity": 23438586}
        for a, factor, filed in (("0001213900-23-011643", 1, "2023-02-14"),
                                 ("0001213900-24-011180", 1, "2024-02-07"),
                                 ("0001213900-25-013985", 1000, "2025-02-14")):
            for n, v in amount.items():
                put(p, n, v*factor, None if n in ("Assets", "LiabilitiesAndStockholdersEquity") else start,
                    end, a, filed=filed)
        # Two years of independent anchors against a reused, retired ticker.
        for yr, ac in ((2020, "0001213900-21-011642"), (2021, "0001213900-22-011644")):
            for name, v in (("OperatingIncomeLoss", yr), ("GrossProfit", 10*yr)):
                put(p, name, v, f"{yr-1}-10-01", f"{yr}-09-30", ac, filed=f"{yr+1}-02-14")
        orig = doc("GSUN", (10814656000, 6003258000, 4811398000), end)
        orig["foreignReporter"] = True
        orig["annual"]["values"].update(operatingIncome=[-1540421000], netIncome=[-2139320000],
                                       totalAssets=[23438586000], epsDiluted=[-1.48])
        sec = orig["annual"]
        for y in (2021, 2020):
            sec["end"].insert(0, f"{y}-09-30")
            sec["src"].insert(0, "sec")
            for field, v in sec["values"].items():
                v.insert(0, y if field == "operatingIncome" else y*10 if field == "grossProfit" else None)
        # The original 2023 total and the later continuing-operations figure are both
        # printed, but not on one perimeter with 2022 in the later filing.
        for a, value, cost, gross, filed in (
                ("0001213900-24-011180", 6155593, 4363124, 1792469, "2024-02-08"),
                ("0001213900-26-015723", 2592989, 1314935, 1278054, "2026-02-13")):
            for n, v in (("Revenues", value), ("CostOfRevenue", cost), ("GrossProfit", gross)):
                put(p, n, v, "2022-10-01", "2023-09-30", a, filed=filed)
        put(p, "IncomeLossFromDiscontinuedOperationsNetOfTax", -3075991, "2022-10-01", "2023-09-30",
            "0001213900-26-015723", filed="2026-02-13")
        sec["end"].append("2023-09-30")
        sec["src"].append("sec")
        for field, column in sec["values"].items():
            column.append(2592989 if field == "revenue" else None)
        for confirmed in (False, True):
            d, pp = deepcopy(orig), deepcopy(p)
            if not confirmed:
                pp["facts"]["us-gaap"]["LiabilitiesAndStockholdersEquity"]["units"]["USD"] = []
            results = foreign.apply(d, pp, sec_ifrs.US_GAAP_FOREIGN_BASIS, 1, "2026-12-28", archived_attribution=True)
            if not confirmed:
                self.assertEqual((results, d), ([], orig))
                continue
            self.assertEqual({r["field"] for r in results},
                             {"revenue", "costOfRevenue", "grossProfit", "totalAssets", "operatingIncome", "netIncome"})
            self.assertEqual(d["annual"]["values"]["netIncome"][2], -2139320)
            self.assertEqual(d["annual"]["values"]["epsDiluted"][2], -1.48)
            series = d["annual"]
            self.assertIsNone(denominator(observation(series, 3), observation(series, 2)))
            self.assertEqual(series["values"]["revenue"][3], 2592989)  # never overwrite a genuine recast
            prior = deepcopy(d)
            d["annual"].pop("yearBasis")
            foreign.retain(d)
            self.assertEqual(d, prior)
            before = deepcopy(d)
            self.assertFalse(foreign.apply(d, pp, sec_ifrs.US_GAAP_FOREIGN_BASIS, 1,
                                           "2026-12-29", archived_attribution=True))
            self.assertEqual(d, before)
