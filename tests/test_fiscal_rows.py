"""Adversarial pairs for the SEC row guard. Amounts are USD millions.

Use a common four-quarter calendar for the row cases, isolating the
disputed cells from unrelated changes in the live data.
"""

from copy import deepcopy
from datetime import timedelta
import unittest

import _test_paths  # noqa: F401
from test_fiscal_editions import FY, LATER, TODAY, M, editions, fact, fiscal, setup, table, witnesses


def review(d, f):
    result, rows = editions.review(d, f, TODAY)
    assert editions.review(result, f, TODAY)[0] == result
    return result, rows[0]


class RowGuard(unittest.TestCase):
    def test_later_annual_with_original_quarters(self):
        for symbol, fy, old, new, op, before in [
            ("HPQ", 2014, 56651, 111454, 4256, 7185),
            ("HWM", 2018, 6778, 14014, 775, 217),
            ("LBTYA", 2023, 4115.8, 7491.4, -313.8, -244.5),
        ]:
            with self.subTest(symbol=symbol, fy=fy):
                parts = [1000, 1200, 1300, new - 3500]
                d, f = setup("revenue", [old, *parts])
                table(f, [new, *parts])
                table(f, [old], accn=LATER)
                d["annual"]["values"]["operatingIncome"] = [round(op * M)]
                fact(f, "OperatingIncomeLoss", before)
                fact(f, "OperatingIncomeLoss", op, accn=LATER)
                result, row = review(d, f)
                self.assertEqual(result["annual"]["values"], d["annual"]["values"])
                self.assertEqual(result["quarterly"], d["quarterly"])
                info = result["annual"]["fiscalEdition"][0]["revenue"]
                self.assertEqual(info["original"]["value"], round(new * M))
                self.assertEqual(info["comparative"]["value"], round(old * M))
                self.assertEqual(info["comparative"]["filed"], "2024-02-10")
                self.assertEqual(info["comparative"]["accn"], LATER)
                self.assertEqual([q["edition"] for q in info["quarters"]], ["original"] * 4)
                self.assertTrue(info["proven"])
                self.assertEqual(row["old"], row["new"])
                self.assertNotIn("yearBasis", result["annual"])
                self.assertEqual(fiscal.reconcile(d, f, TODAY, edition_review=True)[0], d)

    def test_same_cik_does_not_prove_same_reporting_entity(self):
        for symbol, field, old, new in [
            ("AHR 2020", "revenue", 1069.073, 67.793),
            ("ECHO 2021", "revenue", 19818.678, 1985.720),
            ("AISP 2022", "netIncome", -0.487493, 10.630964),
        ]:
            with self.subTest(symbol=symbol):
                parts = [1, 2, 3, new - 6]
                d, f = setup(field, [old, *parts])
                tag = "Revenues" if field == "revenue" else "NetIncomeLoss"
                table(f, [new, *parts], tag)
                table(f, [old], tag, LATER)
                witnesses(d, f, [0], rival=LATER)
                if field == "netIncome":
                    fact(f, "Revenues", 14.549141, accn=LATER)
                    fact(f, "CostOfRevenue", 6.128128, accn=LATER)
                    d["annual"]["values"]["epsDiluted"] = [-0.04]
                result, row = review(d, f)
                self.assertEqual(result["annual"]["values"], d["annual"]["values"])
                self.assertEqual(row["reason"], "possible-successor")
                self.assertFalse(result["annual"]["fiscalEdition"][0][field]["proven"])

    def test_quarter_profit_must_preserve_diluted_eps(self):
        for symbol, old, target, eps, shares in [
            ("HSIC 2018", 111.534, 140.218, 0.72, 154.13),
            ("ALV 2017", 147.9, 143.9, 1.67, 88.5),
            ("TRMB 2016", 49.8, 19.8, 0.19, 254),
            ("PLUS 2026", 42.583, 37.697, 1.61, 26.381),
        ]:
            with self.subTest(symbol=symbol):
                d, f = setup("netIncome", [target + 30, old, 8, 10, 12])
                table(f, [target + 30, target, 8, 10, 12], "NetIncomeLoss")
                witnesses(d, f, [1])
                v = d["quarterly"]["values"]
                v["epsDiluted"][0], v["dilutedShares"][0] = eps, round(shares * M)
                result, row = review(d, f)
                self.assertEqual(result["quarterly"]["values"], v)
                self.assertEqual(row["reason"], "eps-conflict")

    def test_isolated_quarter_errors_and_conflicting_companions(self):
        for symbol, field, old, new, eps, shares in [
            ("LGIH 2014", "netIncome", 0, 4.594, 0.22, 20862701),
            ("TTI 2014", "netIncome", 0, -6.934, -0.09, 78306000),
            ("CPS 2016", "revenue", 0, 862.497, 1.67, 18746600),
            ("ENS 2019", "revenue", 45.559, 670.930, 1.08, 42573981),
            ("ENS 2020", "revenue", 58.833, 763.698, 0.64, 42838969),
            ("DMC 2012", "netIncome", -62.5, 62.5, 1.08, 57900781),
            ("MTD 2020", "netIncome", 149.663, 216.295, 9.03, 23965853),
        ]:
            with self.subTest(symbol=symbol):
                tag = "Revenues" if field == "revenue" else "NetIncomeLoss"
                d, f = setup(field, [new + 60, 10, 20, 30, old])
                table(f, [new + 60, 10, 20, 30, new], tag)
                witnesses(d, f, [4])
                v = d["quarterly"]["values"]
                v["epsDiluted"][-1], v["dilutedShares"][-1] = eps, shares
                result, _ = review(d, f)
                self.assertEqual(result["quarterly"]["values"][field][-1], round(new * M))
                self.assertEqual(result["quality"]["revisions"][-1]["old"], round(old * M))
                # Same perfect total, one conflicting cash-flow fact.
                v["operatingCashFlow"][-1] += M
                self.assertEqual(review(d, f)[0]["quarterly"]["values"], v)

    def test_each_cofiled_companion_can_veto(self):
        for name, tag, stored in [
            ("costOfRevenue", "CostOfRevenue", 18),
            ("grossProfit", "GrossProfit", 7),
            (
                "pretaxIncome",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                6,
            ),
            ("netIncome", "NetIncomeLoss", 100),
            ("epsDiluted", fiscal.EPS, 1.24),
            ("dilutedShares", fiscal.SH, 101),
        ]:
            with self.subTest(name=name):
                d, f = setup("revenue", [100, 25, 25, 25, 5])
                table(f, [100, 25, 25, 25, 25])
                witnesses(d, f, [4])
                fact(f, tag, stored + 1, 4)
                if tag == fiscal.SH:
                    units = f["facts"]["us-gaap"][tag]["units"]
                    units["shares"] = units.pop("USD")
                v = d["quarterly"]["values"]
                v.setdefault(name, [None] * 4)[3] = stored if tag == fiscal.EPS else stored * M
                self.assertEqual(review(d, f)[0]["quarterly"]["values"], v)

    def test_calendar_repair_does_not_authorize_annual_rollback(self):
        for symbol, fy, start, ends in [
            ("UA", 2023, "2022-04-01", ["2022-06-30", "2022-09-30", "2022-12-31", "2023-03-31"]),
            ("AIOT", 2025, "2024-04-01", ["2024-06-30", "2024-09-30", "2024-12-31", "2025-03-31"]),
            ("VFC", 2019, "2018-04-01", ["2018-06-30", "2018-09-29", "2018-12-29", "2019-03-30"]),
            ("GPN", 2016, "2016-01-01", ["2016-03-31", "2016-06-30", "2016-09-30", "2016-12-31"]),
        ]:
            with self.subTest(symbol=symbol):
                d, f = setup("revenue", [90, 10, 20, 30, 40])
                d["symbol"] = symbol
                d["annual"].update(end=[ends[-1]], fy=[fy])
                d["quarterly"].update(end=ends, fy=[fy - 1, fy, fy, fy], fq=[4, 1, 2, 3])
                # Add a spurious fourth quarter after the year's actual end.
                q = d["quarterly"]
                q["end"] = [*ends, (fiscal.day(ends[-1]) + timedelta(days=91)).isoformat()]
                for key in ("src", "fy", "fq"):
                    q[key].append({"src": "sec", "fy": fy, "fq": 4}[key])
                for col in q["values"].values():
                    col.append(col[-1])
                for n, value in enumerate((100, 10, 20, 30, 40)):
                    fact(
                        f,
                        "Revenues",
                        value,
                        n,
                        FY,
                        start=start if n < 2 else editions.following(ends[n - 2]),
                        end=ends[n - 1],
                        filed=editions.following(ends[-1]),
                        fp="FY",
                        form="10-K",
                        fy=fy,
                    )
                fact(
                    f,
                    "Revenues",
                    90,
                    0,
                    LATER,
                    start=start,
                    end=ends[-1],
                    filed=(fiscal.day(ends[-1]) + timedelta(days=401)).isoformat(),
                    fy=fy + 1,
                    fp="FY",
                )
                result, _ = review(d, f)
                self.assertIn("fiscalEdition", result["annual"])
                info = result["annual"]["fiscalEdition"][0]["revenue"]
                self.assertIn("original", info)
                self.assertEqual((info["original"]["value"], info["comparative"]["value"]), (100 * M, 90 * M))
                self.assertEqual(result["quarterly"]["fiscalYearEnd"][:4], [ends[-1]] * 4)
                self.assertEqual(result["quarterly"]["fq"][:4], [1, 2, 3, 4])
                self.assertEqual(result["quarterly"]["values"], q["values"])
                self.assertEqual(result["annual"]["values"], d["annual"]["values"])

    def test_split_requires_one_factor_for_shares_and_eps(self):
        d, f = setup("revenue", [100, 25, 25, 25, 15])
        table(f, [100, 25, 25, 25, 25])
        witnesses(d, f, [4])
        fact(f, fiscal.EPS, 2.01, 4)
        fact(f, fiscal.SH, 50, 4)
        units = f["facts"]["us-gaap"][fiscal.SH]["units"]
        units["shares"] = units.pop("USD")
        v = d["quarterly"]["values"]
        self.assertEqual(review(d, f)[0]["quarterly"]["values"], v)
        d["split"] = dict(adjusted=True, events=[["2024-01-01", 2]])
        self.assertEqual(review(d, f)[0]["quarterly"]["values"]["revenue"][-1], 25 * M)
        v["dilutedShares"][-1] = 50 * M
        self.assertEqual(review(d, f)[0]["quarterly"]["values"], v)

    def test_receipt_does_not_cross_versions_on_refresh(self):
        d, f = setup("revenue", [100, 25, 25, 25, 15])
        table(f, [100, 25, 25, 25, 25])
        witnesses(d, f, [4])
        corrected, _ = review(d, f)
        same = deepcopy(d)
        fiscal.protect(same, corrected)
        self.assertEqual(same["quarterly"]["values"]["revenue"][-1], 25 * M)
        d["quarterly"]["values"]["operatingIncome"][-1] += M
        fiscal.protect(d, corrected)
        self.assertEqual(d["quarterly"]["values"]["revenue"][-1], 15 * M)

    def test_share_unit_alone_cannot_select_sales_edition(self):
        d, f = setup("revenue", [90, 25, 25, 25, 25])
        table(f, [100, 25, 25, 25, 25])
        table(f, [90], accn=LATER)
        for accn, shares in ((FY, 100), (LATER, 0.1)):
            witnesses(d, f, [0], target=accn)
            fact(f, fiscal.SH, shares, 0, accn)
        units = f["facts"]["us-gaap"][fiscal.SH]["units"]
        units["shares"] = units.pop("USD")
        self.assertEqual(review(d, f)[0]["annual"]["values"], d["annual"]["values"])

    def test_sparse_or_indistinguishable_versions_are_not_proof(self):
        d, f = setup("revenue", [90, 25, 25, 25, 25])
        table(f, [100, 25, 25, 25, 25])
        table(f, [90], accn=LATER)
        self.assertEqual(review(d, f)[1]["reason"], "sparse-row")
        witnesses(d, f, [0])
        witnesses(d, f, [0], LATER)
        result, row = review(d, f)
        self.assertEqual(row["reason"], "indistinguishable-row")
        self.assertEqual(result["annual"]["values"], d["annual"]["values"])
        partial = deepcopy(f)
        partial["facts"]["us-gaap"]["Revenues"]["units"]["USD"].pop(3)
        self.assertFalse(review(d, partial)[0]["annual"]["fiscalEdition"][0]["revenue"]["proven"])

    def test_comparative_without_original_has_no_invented_filing(self):
        d, f = setup("revenue", [90, 25, 25, 25, 25])
        table(f, [90], accn=LATER)
        result, _ = review(d, f)
        self.assertIn("fiscalEdition", result["annual"])
        info = result["annual"]["fiscalEdition"][0]["revenue"]
        self.assertIsNone(info["original"])
        self.assertEqual(info["comparative"]["accn"], LATER)
        self.assertEqual([q["edition"] for q in info["quarters"]], ["unknown"] * 4)
        self.assertFalse(info["proven"])

    def test_two_proposed_changes_in_the_same_row_cannot_certify_each_other(self):
        d, f = setup("revenue", [100, 25, 25, 25, 15])
        d["quarterly"]["values"]["netIncome"] = [100 * M, 110 * M, 90 * M, 0]
        table(f, [100, 25, 25, 25, 25])
        table(f, [400], "NetIncomeLoss")
        table(f, [400, 100, 110, 90, 100], "NetIncomeLoss", LATER)
        witnesses(d, f, [4])
        witnesses(d, f, [4], target=LATER)
        result, _ = review(d, f)
        self.assertEqual(result["quarterly"]["values"], d["quarterly"]["values"])
