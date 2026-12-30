"""Offline fiscal-duration, source and negative-evidence regressions for old US sales."""

from copy import deepcopy
from datetime import date, timedelta
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import _test_paths  # noqa: F401
from build_financials import PROVEN_KINDS
from fill_us_legacy_revenue import run
from sec_client import FactsArchive
import sec_legacy_total_sales as s


CIK, SYM = 42, "TEST"
A, B, C = (f"0000000042-16-{i:06}" for i in range(1, 4))
Y = ("2015-01-01", "2015-12-31")
Q = ("2015-04-01", "2015-06-30")
G, V = s.LEGACY[:2]


def point(ab, v, acc=A, **extra):
    return {
        "start": ab[0],
        "end": ab[1],
        "val": v,
        "accn": acc,
        "form": "10-K" if s.frequency(*ab) == "annual" else "10-Q",
        "filed": (date.fromisoformat(ab[1]) + timedelta(days=65)).isoformat(),
        **extra,
    }


def payload(*entries):
    g = {}
    for tag, p in entries:
        u = p.get("unit", "USD")
        g.setdefault(tag, {"units": {}})["units"].setdefault(u, []).append(p)
    return {"cik": CIK, "facts": {"us-gaap": g}}


def doc(*periods):
    d = {"version": 1, "symbol": SYM, "market": "US", "currency": "USD", "foreignReporter": False, "quality": {}}
    for k in ("annual", "quarterly"):
        ab = [x for x in periods if s.frequency(*x) == k]
        n = len(ab)
        d[k] = {
            "end": [p[1] for p in ab],
            "src": ["sec"] * n,
            "values": {"revenue": [None] * n, "netIncome": [5] * n},
        }
    return d


def fill(d, p):
    return s.fill(d, CIK, p, list(s.positions(d)), PROVEN_KINDS)


def evidence(ab=Q, tag=G, acc=A):
    return [(tag, point(ab, 100, acc)), ("NetIncomeLoss", point(ab, 5, acc))]


class LegacyTotalRevenueTests(unittest.TestCase):
    def test_each_proof_names_the_actual_filing_and_does_not_need_today_s_tag(self):
        cases = [
            ("other-filing", [("SalesRevenueNet", point(Q, 100, B))]),
            ("gross-identity", [("CostOfRevenue", point(Q, 75)), ("GrossProfit", point(Q, 25))]),
            ("operating-identity", [("CostsAndExpenses", point(Q, 87)), ("OperatingIncomeLoss", point(Q, 13))]),
        ]
        for tag in s.LEGACY:
            for method, rows in cases:
                with self.subTest(tag=tag, method=method):
                    d = doc(Q)
                    before = deepcopy(d)
                    proof = fill(d, payload(*evidence(tag=tag), *rows))[0][2]
                    self.assertEqual(
                        (proof["tag"], proof["method"], proof["accn"], proof["value"]), (tag, method, A, 100)
                    )
                    self.assertEqual(
                        d["quarterly"]["values"]["netIncome"], before["quarterly"]["values"]["netIncome"]
                    )
                    self.assertEqual(d["quarterly"][s.SOURCE][0], proof)
                    self.assertEqual(d["quarterly"]["fieldSrc"], [{"revenue": "sec"}])
                    if method == "other-filing":
                        self.assertEqual(proof["witnessAccn"], B)
                    snapshot = deepcopy(d)
                    self.assertEqual(fill(d, payload(*rows)), [])
                    self.assertEqual(snapshot, d)

    def test_other_filing_has_to_be_another_accession_same_issuer_start_currency_and_duration(self):
        for kwargs in (
            {"accn": A},
            {"start": "2015-01-01"},
            {"unit": "CAD"},
            {"segment": "services"},
            {"dimensions": {"a": "b"}},
            {"form": "8-K"},
            {"form": "20-F"},
        ):
            other = {**point(Q, 100, B), **kwargs}
            d = doc(Q)
            self.assertIsNone(fill(d, payload(*evidence(), ("Revenues", other)))[0][2])
        d = doc(Q)
        bad = payload(*evidence(), ("Revenues", point(Q, 100, B)))
        bad["cik"] = 43
        self.assertIsNone(fill(d, bad)[0][2])

    def test_arithmetic_needs_exact_same_accession_currency_and_untampered_other_lines(self):
        cases = [
            [(s.GROSS, point(Q, 25)), ("CostOfRevenue", point(Q, 75, B))],
            [(s.GROSS, point(Q, 25)), ("CostOfRevenue", point(Q, 75, unit="EUR"))],
            [(s.GROSS, point(Q, 25)), ("CostOfRevenue", point(Q, 74.99))],
            [("OperatingIncomeLoss", point(Q, 13, B)), (s.EXPENSE, point(Q, 87))],
            [("OperatingIncomeLoss", point(Q, 13)), ("SellingGeneralAndAdministrativeExpense", point(Q, 87))],
            [(s.GROSS, point(Q, 25)), ("CostOfRevenue", point(Q, 75)), ("Revenues", point(Q, 105, B))],
            [(s.GROSS, point(Q, 25)), ("CostOfRevenue", point(Q, 75)), (G, point(Q, 101, C))],
        ]
        for rows in cases:
            self.assertIsNone(fill(doc(Q), payload(*evidence(), *rows))[0][2])

    def test_smaller_sibling_is_not_total_goods_service_NEO_and_zero_is_not_a_component(self):
        for other in [
            (V, 1),
            (V, 100),
            ("OilAndGasRevenue", 2),
            ("FranchiseRevenue", 2),
            ("OilAndGasSalesRevenue", 1),
        ]:
            self.assertEqual(
                fill(doc(Q), payload(*evidence(), (other[0], point(Q, other[1])), ("Revenues", point(Q, 100, B))))[
                    0
                ][3],
                "other-revenue-components",
            )
        p = payload(*evidence(), (V, point(Q, 0)), ("Revenues", point(Q, 100, B)))
        # A separate candidate zero is still ambiguous, so abstention is valid; a zero other royalty is harmless.
        self.assertIsNone(fill(doc(Q), p)[0][2])
        self.assertIsNotNone(
            fill(doc(Q), payload(*evidence(), ("RoyaltyRevenue", point(Q, 0)), ("Revenues", point(Q, 100, B))))[0][
                2
            ]
        )

    def test_proceeds_from_selling_a_business_are_cash_flow_not_a_revenue_component(self):
        for tag in (
            "ProceedsFromSalesOfBusinessAffiliateAndProductiveAssets",
            "ProceedsFromSalesOfPropertyPlantAndEquipment",
        ):
            p = payload(*evidence(), ("Revenues", point(Q, 100, B)), (tag, point(Q, 3)))
            self.assertEqual(fill(doc(Q), p)[0][2]["method"], "other-filing")

    def test_DVA_2015Q1_and_NEO_FY2015_filing_values_not_heuristic_proceeds_prefix(self):
        q1 = ("2015-01-01", "2015-03-31")
        # DVA, comparative 10-Q 0001564590-16-017688, both income totals
        # and investing proceeds are reported for the same quarter.
        d = doc(q1)
        d["quarterly"]["values"] = {"revenue": [None], "operatingIncome": [-64_156_000]}
        rows = [
            ("HealthCareOrganizationRevenue", point(q1, 3_287_965_000)),
            ("CostsAndExpenses", point(q1, 3_352_121_000)),
            ("OperatingIncomeLoss", point(q1, -64_156_000)),
            ("ProceedsFromSalesOfBusinessAffiliateAndProductiveAssets", point(q1, 2_565_000)),
        ]
        self.assertEqual(fill(deepcopy(d), payload(*rows))[0][2]["method"], "operating-identity")
        for unknown in ("ProceedsFromDepositsOnRealEstateSales", "ProceedsFromPossibleSalesRevenue"):
            self.assertEqual(
                fill(deepcopy(d), payload(*rows, (unknown, point(q1, 100))))[0][3], "other-revenue-components"
            )
        # NEO FY2015 10-K 0001564590-16-014868: goods plus services.
        # Neither as-reported subline can become total revenue.
        d = doc(Y)
        d["annual"]["values"] = {"revenue": [None], "grossProfit": [43_756_000]}
        neo = payload(
            (G, point(Y, 5_000_000)),
            (V, point(Y, 99_802_000)),
            ("GrossProfit", point(Y, 43_756_000)),
            ("OperatingIncomeLoss", point(Y, -5_635_000)),
        )
        self.assertEqual(fill(d, neo)[0][3], "other-revenue-components")
        self.assertEqual(d["annual"]["values"]["revenue"], [None])

    def test_industry_subtotal_is_not_a_sibling_but_needs_independent_full_company_total(self):
        tag = "HealthCareOrganizationRevenue"
        p = evidence(tag=tag) + [("HealthCareOrganizationOtherRevenue", point(Q, 15))]
        self.assertIsNone(fill(doc(Q), payload(*p))[0][2])
        p += [("CostsAndExpenses", point(Q, 87)), ("OperatingIncomeLoss", point(Q, 13))]
        self.assertEqual(fill(doc(Q), payload(*p))[0][2]["method"], "operating-identity")
        p.append(("HealthCareOrganizationRevenueNetOfPatientServiceRevenueProvisions", point(Q, 75)))
        self.assertIsNone(fill(doc(Q), payload(*p))[0][2])

    def test_same_filing_convenience_translation_not_used(self):
        p = payload(*evidence(), (G, point(Q, 91, unit="EUR")), ("Revenues", point(Q, 100, B)))
        self.assertEqual(fill(doc(Q), p)[0][3], "ambiguous-currency")

    def test_nearby_independent_direct_periods_not_repeated_filings_can_prove_extension(self):
        q1 = ("2015-01-01", "2015-03-31")
        q3 = ("2015-07-01", "2015-09-30")
        p = evidence()
        for ab, ac in ((q1, A), (q3, C)):
            p += evidence(ab, acc=ac) + [("GrossProfit", point(ab, 25, ac)), ("CostOfRevenue", point(ab, 75, ac))]
        proof = fill(doc(Q), payload(*p))[0][2]
        self.assertEqual(proof["method"], "other-proven-periods")
        self.assertEqual([v["end"] for v in proof["witnesses"]], ["2015-03-31", "2015-09-30"])
        no = payload(*p, ("Revenues", point(q1, 40, B)))
        self.assertIsNone(fill(doc(Q), no)[0][2])
        for extra in (("RevenueFromParts", point(Q, 7)), ("Revenues", point(Q, 97, B))):
            self.assertIsNone(fill(doc(Q), payload(*p, extra))[0][2])

    def test_noninterest_interest_or_any_bank_revenue_component_is_not_sales(self):
        rows = [("NoninterestIncome", point(Q, 31)), ("InterestIncomeExpenseNet", point(Q, 69))]
        self.assertIsNone(fill(doc(Q), payload(*rows))[0][2])
        self.assertEqual(
            fill(doc(Q), payload(*evidence(), *rows, ("Revenues", point(Q, 100, B))))[0][3], "bank-income-scope"
        )

    def test_q4_is_not_computed_from_restated_fy_and_old_nine_months(self):
        q4 = ("2015-10-01", "2015-12-31")
        d = doc(q4, Y)
        old9 = ("2015-01-01", "2015-09-30")
        p = payload(*evidence(Y), (G, point(Y, 120, C)), (G, point(old9, 75, B)), ("Revenues", point(Y, 100, B)))
        records = fill(d, p)
        self.assertEqual(
            [(r[2], r[3]) for r in records], [(None, "no-direct-period"), (None, "conflicting-versions")]
        )
        self.assertIsNone(d["quarterly"]["values"]["revenue"][0])

    def test_refuted_by_earlier_review_or_protected_basis_stays_blank(self):
        p = payload(*evidence(), ("Revenues", point(Q, 100, B)))
        d = doc(Q)
        d["quality"]["revisions"] = [
            {
                "kind": "filed-revenue",
                "old": 100,
                "new": None,
                "period": "quarterly",
                "field": "revenue",
                "end": Q[1],
            }
        ]
        self.assertEqual(fill(d, p)[0][3], "previously-refuted")
        for k in s.PROTECTED:
            d = doc(Q)
            d["quarterly"][k] = [True]
            self.assertEqual(fill(d, p)[0][3], "protected-row")
        d = doc(Q)
        d["quarterly"]["secFilingBasis"] = [{"accn": B}]
        self.assertEqual(fill(d, p)[0][3], "stored-basis-not-confirmed")
        d = doc(Q)
        d["quarterly"]["values"]["netIncome"] = [50]
        self.assertEqual(fill(d, p)[0][3], "stored-basis-not-confirmed")

    def test_offline_scheduled_entry_reads_zip_us_only_and_second_run_writes_nothing(self):
        d = doc(Q, Y)
        d["annual"]["values"]["revenue"] = [200]
        with TemporaryDirectory() as tmp, patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            base = Path(tmp)
            sym = base / "TEST.json"
            sym.write_text(json.dumps(d))
            p = base / "bulk.zip"
            with ZipFile(p, "w") as z:
                z.writestr(f"CIK{CIK:010}.json", json.dumps(payload(*evidence(), ("Revenues", point(Q, 100, B)))))
            bulk = FactsArchive(p)
            try:
                out = StringIO()
                m = {SYM: str(CIK)}
                self.assertEqual(run(base, bulk, m, True, out)["changedCompanies"], 1)
                one = sym.read_bytes()
                self.assertEqual(json.loads(one)["annual"], d["annual"])
                self.assertEqual(run(base, bulk, m, True)["changedCompanies"], 0)
                self.assertEqual(one, sym.read_bytes())
                self.assertEqual(json.loads(out.getvalue())["proof"]["accn"], A)
            finally:
                bulk.members.close()
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/financials.yml").read_text()
        self.assertLess(
            workflow.index("download_sec_facts.py"), workflow.index("fill_us_legacy_revenue.py --apply")
        )
        self.assertLess(workflow.index("fill_us_legacy_revenue.py --apply"), workflow.index("Verify gross profit"))
