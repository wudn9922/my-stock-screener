"""Offline exact-period monetary evidence; no network, ticker-based rule or live financial file."""
import json
import unittest
from copy import deepcopy
from datetime import date
from unittest import mock

import _test_paths  # noqa: F401
import foreign_filing_basis as guard
import refresh_financials_foreign as job
import sec_ifrs as sec
import test_refresh_financials_foreign as base
from test_refresh_financials_foreign import NOW, company, stored


def facts(cik=1):
    return {"cik": cik, "facts": {}}


def put(p, tag, value, start, end, a="1", *, filed="2026-03-01", form="20-F", unit="USD", ns="us-gaap", **extra):
    f = {"end": end, "val": value, "accn": a, "filed": filed, "form": form, **extra}
    if start:
        f["start"] = start
    p["facts"].setdefault(ns, {}).setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(f)


def doc(end, fields, *, frequency="annual", currency="USD", foreign=True):
    return {"symbol": "EXAMPLE", "market": "US", "foreignReporter": foreign, "currency": currency,
            "quality": {"issues": []}, frequency: {"end": [end], "values": {k: [v] for k, v in fields.items()}}}


def apply(d, p, basis=sec.US_GAAP_FOREIGN_BASIS):
    return guard.apply(d, p, basis, p["cik"], "2026-12-26")


class FilingEvidenceTest(unittest.TestCase):
    def test_nio_total_uses_three_20f_not_partial_revenues(self):
        end, start, p = "2021-12-31", "2021-01-01", facts()
        total, old = 36136423000, 57901000
        for a in ("A", "B", "C"):
            for tag, v in {"RevenueFromContractWithCustomerExcludingAssessedTax": total,
                           "GrossProfit": 6821433000, "CostOfGoodsAndServicesSold": 29314990000}.items():
                put(p, tag, v, start, end, a, unit="CNY")
        put(p, "Revenues", old, start, end, "C", unit="CNY")
        d = doc(end, {"revenue": old}, currency="CNY")
        changes = apply(d, p)
        self.assertEqual([(r["old"], r["new"], r["accessions"]) for r in changes], [(old, total, ["A", "B", "C"])])
        before = deepcopy(d)
        self.assertEqual(apply(d, p), [])
        self.assertEqual(d, before)
        self.assertEqual(guard.apply(d, p, sec.US_GAAP_FOREIGN_BASIS, 2, "2026-12-26"), [])

    def test_gsun_order_units_and_every_affected_cell_needs_its_own_evidence(self):
        p, start, end = facts(), "2021-10-01", "2022-09-30"
        terms = {"Revenues": 10814656, "CostOfRevenue": 6003258, "GrossProfit": 4811398,
                 "NetIncomeLoss": -2139320, "Assets": 23438586, "LiabilitiesAndStockholdersEquity": 23438586}
        for a, factor, filed in (("a", 1, "2023-02-01"), ("b", 1, "2024-02-01"), ("c", 1000, "2025-02-01")):
            for n, v in terms.items():
                put(p, n, v * factor, None if n in ("Assets", "LiabilitiesAndStockholdersEquity") else start,
                    end, a, filed=filed)
        d = doc(end, {"revenue": 10814656000, "totalAssets": 23438586000, "netIncome": -2139320000,
                      "costOfRevenue": 6003258000, "grossProfit": 4811398000, "cash": 12000000})
        self.assertEqual({r["field"]: r["new"] for r in apply(d, p)}, {"revenue": 10814656, "totalAssets": 23438586,
                         "costOfRevenue": 6003258, "grossProfit": 4811398, "netIncome": -2139320})
        self.assertEqual(d["annual"]["values"]["cash"], [12000000])
        # Unvetted later comparative amounts must not be a reason to inflate a corroborated original.
        orig = doc(end, {"totalAssets": 23438586})
        put(p, "Assets", 23438586000, None, end, "D", filed="2026-04-01")
        put(p, "LiabilitiesAndStockholdersEquity", 23438586000, None, end, "D", filed="2026-04-01")
        self.assertEqual(apply(orig, p), [])

    def test_ambiguous_gsun_like_conflict_is_null_not_divided_by_1000(self):
        p, start, end = facts(), "2021-10-01", "2022-09-30"
        for a, x, filed in (("first", 1, "2023-01-31"), ("late", 1000, "2025-01-31")):
            for tag, value in {"Revenues": 11, "CostOfRevenue": 6, "GrossProfit": 5, "Assets": 25,
                               "LiabilitiesAndStockholdersEquity": 25}.items():
                put(p, tag, value*x, None if tag in ("Assets", "LiabilitiesAndStockholdersEquity") else start,
                    end, a, filed=filed)
        d = doc(end, {"revenue": 11000, "totalAssets": 25000})
        self.assertEqual({r["field"]: r["new"] for r in apply(d, p)}, {"revenue": None, "totalAssets": None})
        self.assertEqual(apply(d, p), [])

    def test_bch_bank_subline_and_comparable_net_operating_income(self):
        p, end, start = facts(), "2021-12-31", "2021-01-01"
        for a in ("A", "B"):
            for tag, v in {"RevenueFromContractsWithCustomers": 103000000,
                           "RevenueAndOperatingIncome": 2224871000000, "InterestRevenueExpense": 1930000000000,
                           "FeeAndCommissionIncomeExpense": 503000000000}.items():
                put(p, tag, v, start, end, a, unit="CLP", ns="ifrs-full")
        d = doc(end, {"revenue": 103000000}, currency="CLP")
        self.assertEqual(apply(d, p, sec.IFRS_BASIS), [])
        d["quality"]["issues"] = ["financial-sector-format"]
        self.assertEqual(apply(d, p, sec.IFRS_BASIS)[0]["new"], 2224871000000)

    def test_bte_eqx_discontinued_quarter_no_like_for_like_prior(self):
        for amount, cost, profit in ((-1128709000, -933618000, -195091000), (95821000, -73141000, 168962000)):
            with self.subTest(amount=amount):
                end, p = "2025-12-31", facts()
                put(p, "ProfitLossFromDiscontinuedOperations", -326934000, "2025-01-01", end, ns="ifrs-full")
                put(p, "Revenue", 1480815000, "2025-01-01", end, ns="ifrs-full")
                put(p, "Revenue", 2000000000, "2025-01-01", "2025-09-30", "another", ns="ifrs-full")
                d = doc(end, {"revenue": amount, "costOfRevenue": cost, "grossProfit": profit, "totalAssets": 3},
                        frequency="quarterly")
                changed = apply(d, p, sec.IFRS_BASIS)
                self.assertEqual({r["field"] for r in changed}, set(guard.TRADING))
                self.assertTrue(all(r["new"] is None for r in changed))
                self.assertEqual(d["quarterly"]["values"]["totalAssets"], [3])
                # A daily vendor re-merge cannot resurrect the disputed quantity, but genuine new figures can arrive.
                d["quarterly"]["values"]["revenue"] = [amount]
                guard.retain(d)
                self.assertEqual(d["quarterly"]["values"]["revenue"], [None])
                d["quarterly"]["values"]["revenue"] = [400000000]
                guard.retain(d)
                self.assertEqual(d["quarterly"]["values"]["revenue"], [400000000])

    def test_same_vintage_difference_positive_and_not_across_currency_scope_or_issuer(self):
        for variant, expected in (("same", 80), ("currency", None), ("scope", None), ("ambiguous", None)):
            with self.subTest(variant=variant):
                p, end, start = facts(), "2025-12-31", "2025-01-01"
                put(p, "Revenues", 160, start, "2025-09-30", "old", filed="2025-10-01", form="6-K")
                put(p, "Revenues", 300, start, end, "annual")
                # An orphaned FY − stale nine months looks positive (140), and still cannot be used.
                put(p, "Revenues", 220, start, "2025-09-30", "annual",
                    unit="EUR" if variant == "currency" else "USD")
                if variant in ("currency", "scope", "ambiguous"):
                    put(p, "IncomeLossFromDiscontinuedOperations", -5, start, end, "annual")
                if variant == "ambiguous":
                    put(p, "Revenues", 10, "2025-10-01", end, "annual")
                    put(p, "Revenues", 50, "2025-10-01", end, "annual")
                d = doc(end, {"revenue": 140}, frequency="quarterly")
                self.assertEqual(apply(d, p)[0]["new"], expected)
        # A directly reported within-accession 3M value takes priority; dimensioned/foreign currency facts cannot win.
        put(p, "SalesRevenueNet", 170, "2025-10-01", end, "annual")
        put(p, "SalesRevenueNet", 130, "2025-10-01", end, "annual", segment={"axis": "Europe"})
        put(p, "SalesRevenueNet", 180, "2025-10-01", end, "annual", unit="CAD")
        d = doc(end, {"revenue": 140}, frequency="quarterly")
        self.assertEqual(apply(d, p)[0]["new"], 170)

    def test_currency_mix_without_scope_signal_is_never_a_subtraction_or_a_conversion(self):
        p, start, end = facts(), "2025-01-01", "2025-12-31"
        put(p, "Revenues", 300000, start, end, "a")
        put(p, "Revenues", 160000, start, "2025-09-30", "old", unit="CAD", filed="2025-10-01")
        d = doc(end, {"revenue": 140000}, frequency="quarterly")
        change = apply(d, p)[0]
        self.assertEqual((change["why"], change["new"], change["incompatibleCurrencies"]),
                         ("cross-currency-subtraction", None, ["CAD"]))

    def test_untagged_6k_rejects_vendor_without_inventing_exact_3m_or_faking_cost(self):
        for cik, end, bad, currency in [(1578453, "2026-06-30", -39365000, "USD"),
                                         (1866501, "2026-09-30", -29417000, "EUR"),
                                         (1866501, "2025-09-30", -40450000, "EUR")]:
            with self.subTest(cik=cik, end=end):
                d = doc(end, {"revenue": bad, "grossProfit": -400, "costOfRevenue": 100},
                        frequency="quarterly", currency=currency)
                results = apply(d, facts(cik))
                self.assertIsNone(results[0]["new"])
                self.assertIn("/Archives/edgar/data/", results[0]["source"])
                if cik == 1578453:
                    self.assertEqual(d["quarterly"]["values"]["costOfRevenue"], [100])

    def test_legitimate_financial_losses_one_off_revenue_and_pre_spinoff_assets_are_not_filters(self):
        for ticker, field, v, freq, foreign in [
                ("STKE", "revenue", -14475692, "quarterly", True), ("DEFT", "revenue", -41816444, "quarterly", True),
                ("BUR", "revenue", -1720374000, "quarterly", False), ("LKFT", "revenue", 900822000, "quarterly", True),
                ("CMDB", "totalAssets", 2106000, "annual", True)]:
            with self.subTest(ticker=ticker):
                d = doc("2024-12-31", {field: v}, frequency=freq, foreign=foreign)
                d["symbol"] = ticker
                p = facts()
                put(p, "Assets", 2106000, None, "2024-12-31")
                put(p, "LiabilitiesAndStockholdersEquity", 2106000, None, "2024-12-31")
                put(p, "Assets", 1150000000, None, "2025-12-31")
                before = deepcopy(d)
                self.assertEqual(apply(d, p), [])
                self.assertEqual(d, before)

    def test_foreign_seed_and_archive_revisit_and_repeat(self):
        p = company()
        start, end = "2021-01-01", "2021-12-31"
        for a in ("A", "B"):
            for tag, val in {"RevenueFromContractsWithCustomers": 150000000, "CostOfSales": 130000000,
                             "GrossProfit": 20000000}.items():
                put(p, tag, val, start, end, a, ns="ifrs-full")
        put(p, "Revenue", 150000, start, end, "latest", filed="2026-04-01", ns="ifrs-full")
        d = stored(p)
        self.assertEqual(d["annual"]["values"]["revenue"][d["annual"]["end"].index(end)], 150000000)
        d["annual"]["values"]["revenue"][d["annual"]["end"].index(end)] = 150000
        d["quality"].pop("revisions", None)
        checked, changes = job.apply_basis(d, p, "0000000777", NOW.date())
        self.assertEqual(changes[0]["new"], 150000000)
        self.assertIsNone(job.apply_basis(checked, p, "0000000777", NOW.date()))
        self.assertEqual(guard.Ledger(p, sec.IFRS_BASIS, "USD").quarter(date(2021, 12, 31), "revenue", {"missing"}), None)


class RotationTest(unittest.TestCase):
    setUp, files = base.RunTest.setUp, base.RunTest.files

    def test_actual_rotation_repairs_once_and_does_not_republish_or_retry(self):
        p, start, end = company(), "2021-01-01", "2021-12-31"
        for accession in ("A", "B"):
            for tag, value in {"RevenueFromContractsWithCustomers": 150000000, "CostOfSales": 130000000,
                               "GrossProfit": 20000000}.items():
                put(p, tag, value, start, end, accession, ns="ifrs-full")
        put(p, "Revenue", 150000, start, end, "newest", filed="2026-04-01", ns="ifrs-full")
        d = stored(p)
        i = d["annual"]["end"].index(end)
        d["annual"]["values"]["revenue"][i] = 150000
        d["quality"].pop("revisions", None)
        self.files({"FPI": d})
        client = base.Client({"FPI": p})
        client.archive = mock.Mock(company_facts=mock.Mock(return_value=p))
        first = job.run(self.report, self.out, NOW, client, mock.Mock(side_effect=AssertionError))
        path = self.out / "FPI.json"
        before = path.read_bytes()
        result = json.loads(before)
        self.assertEqual(result["annual"]["values"]["revenue"][i], 150000000)
        self.assertTrue(first["updated"] >= 1)
        self.assertEqual([r["old"] for r in result["quality"]["revisions"] if r["kind"] == guard.KIND], [150000])
        second = job.run(self.report, self.out, NOW, client, mock.Mock(side_effect=AssertionError))
        self.assertEqual(second["updated"], 0)
        self.assertEqual(path.read_bytes(), before)
