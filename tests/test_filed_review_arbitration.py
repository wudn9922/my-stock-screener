"""Exercise both final production gates and the pre-import snapshot, not only the classifier."""

from copy import deepcopy
import unittest
from unittest.mock import Mock

import _test_paths  # noqa: F401
import duplicate_filed_periods as duplicate
import foreign_filing_basis as foreign_basis
import review_gross_profit as gate
import sec_gross_reconcile as strict
from test_filing_gross_profit import doc, fact, payload

DAY = "2026-12-28"
SCYX_OLD, SCYX_NEW = "0001178253-15-000055", "0001178253-17-000001"
GLNG = "0001171843-25-005399"


def cycle(d, archive, cik, after_snapshot=lambda d: None):
    previous = strict.snapshot(d)
    after_snapshot(d)
    before_gross = strict.snapshot(d)
    gate.review(d, "", cik, archive, {}, DAY)
    strict.review(d, cik, archive, DAY, previous, True, incoming=before_gross)
    strict.assert_publishable(d, previous)


def records(d, *values):
    d["quality"] = {"revisions": list(values)}
    return d


class FiledReviewArbitration(unittest.TestCase):
    def test_glng_unknown_gross_cannot_roll_quarter_back_to_another_quarter(self):
        end = "2025-06-30"
        d = doc("GLNG", (137554000, 55037000, 82517000), end, "quarterly")
        records(
            d,
            {
                "kind": duplicate.KIND,
                "field": "revenue",
                "period": "quarterly",
                "end": end,
                "old": 137554000,
                "new": 75673000,
                "currency": "USD",
                "accn": GLNG,
                "source": f"https://www.sec.gov/Archives/edgar/data/1207179/{GLNG.replace('-', '')}/exh_991.htm",
                "proof": {
                    "accn": GLNG,
                    "method": "filed-table-to-audited-FY",
                    "value": 75673000,
                },
            },
        )
        cycle(d, None, 1207179, duplicate.restore)
        self.assertEqual(strict.row_values(d["quarterly"], 0), (75673000, 55037000, None))
        one = deepcopy(d)
        for _ in range(2):
            cycle(d, None, 1207179)
            self.assertEqual(d, one)

    def test_scyx_old_closed_business_gross_does_not_reverse_same_filing_full_year(
        self,
    ):
        end = "2015-03-31"
        d = doc("SCYX", (3297000, 3231000, 66000), end, "quarterly")
        d["quarterly"]["src"] = ["sec"]
        records(
            d,
            {
                "kind": "filed-revenue",
                "field": "revenue",
                "period": "quarterly",
                "end": end,
                "old": 3297000,
                "new": 65000,
                "concept": "Revenues",
                "accession": SCYX_NEW,
                "filed": "2017-03-13",
            },
        )
        a = Mock(
            company_facts=lambda _: payload(
                1178253,
                **{
                    tag: [
                        fact(
                            v,
                            SCYX_OLD,
                            "2015-01-01",
                            end,
                            form="10-Q",
                            filed="2015-05-01",
                        )
                    ]
                    for tag, v in (
                        ("Revenues", 3297000),
                        ("CostOfRevenue", 3231000),
                        ("GrossProfit", 66000),
                    )
                },
            )
        )
        cycle(d, a, 1178253)
        self.assertEqual(strict.row_values(d["quarterly"], 0), (65000, 3231000, None))
        first = deepcopy(d)
        cycle(d, a, 1178253)
        self.assertEqual(d, first)

    def test_active_foreign_and_q4_holds_only_refute_vendor_replays_of_the_exact_old_value(
        self,
    ):
        for foreign in (True, False):
            end, old = ("2026-06-30", 145342000) if foreign else ("2025-03-31", 572000)
            field = "revenue" if foreign else "interestExpense"
            d = doc("SDA" if foreign else "PLUS", (old, 700, None), end, "quarterly")
            d["foreignReporter"] = foreign
            q = d["quarterly"]
            if not foreign:
                q["values"][field] = [old]
                q["secFilingBasis"] = [
                    {
                        "accn": "0001140361-25-020204",
                        "annualAccn": "0001140361-26-023171",
                        "nineMonthAccn": "0001140361-25-003227",
                        "asReported": True,
                        "q4Evidence": {"netIncome": {}},
                    }
                ]
            q["src"] = ["yahoo"]
            evidence = (
                {
                    "why": "cross-vintage-or-perimeter-subtraction",
                    "currency": "USD",
                    "taxonomy": "us-gaap",
                    "source": "SEC EDGAR companyfacts",
                    "contexts": ["2026-01-01/2026-03-31", "2026-01-01/2026-06-30"],
                    "accessions": ["0001213900-26-061369", "0001213900-26-102191"],
                }
                if foreign
                else {
                    "originalAccn": "0001140361-25-020204",
                    "restatedAccn": "0001140361-26-023171",
                    "nineMonthAccn": "0001140361-25-003227",
                }
            )
            records(
                d,
                {
                    "kind": "foreign-filing-basis" if foreign else "q4-filing-basis",
                    "field": field,
                    "period": "quarterly",
                    "end": end,
                    "old": old,
                    "new": None,
                    **evidence,
                },
            )
            for origin, val, direct, expected in (
                ("yahoo", old, False, None),
                ("yahoo", old + 1, False, old + 1),
                (
                    "sec",
                    old,
                    False,
                    None,
                ),  # row name without a field-level filing cannot lift a hold
                ("sec", old, True, old),
            ):
                with self.subTest(foreign=foreign, origin=origin, value=val):
                    copy = deepcopy(d)
                    copy["quarterly"]["fieldSrc"] = [{field: origin}]
                    copy["quarterly"]["values"][field][0] = val
                    if direct:
                        copy["quarterly"]["filedQuarter"] = [
                            {
                                "end": end,
                                "form": "6-K" if foreign else "10-Q",
                                "method": "filed-xbrl",
                                "fields": {field: "Revenues" if foreign else "InterestAndDebtExpense"},
                                "accession": "0001213900-27-000001",
                                "source": "https://www.sec.gov/Archives/edgar/data/1/000121390027000001/test.htm",
                            }
                        ]
                    if foreign and direct:
                        foreign_basis.retain(copy)
                    from build_financials import keep_filed_loss_signs

                    keep_filed_loss_signs(copy, DAY)
                    self.assertEqual(copy["quarterly"]["values"][field][0], expected)
                    cycle(copy, None, 1)
                    self.assertEqual(copy["quarterly"]["values"][field][0], expected)

    def test_incompatible_currency_unsupported_receipts_and_observations_are_not_locks(
        self,
    ):
        d = doc("TEST", (3297000, 3231000, 66000), "2015-03-31", "quarterly")
        d["currency"] = "CAD"
        for kind in ("restated", "yahoo-differs", "filed-revenue"):
            records(
                d,
                {
                    "kind": kind,
                    "period": "quarterly",
                    "end": "2015-03-31",
                    "field": "revenue",
                    "old": 3297000,
                    "new": 65000,
                    "accession": SCYX_NEW,
                    "concept": "Revenues",
                    "filed": "2017-03-13",
                },
            )
            cycle(d, None, 1)
            self.assertEqual(d["quarterly"]["values"]["revenue"][0], 3297000)

    def test_both_reports_identify_three_vendor_normalizations_but_supply_no_replacement(self):
        from pathlib import Path
        import json

        book = json.loads((Path(duplicate.__file__).parent / "duplicate_release_tables.json").read_bytes())
        r = next(b for b in book if b["cik"] == 1207179)
        # Numbers printed in the Apr-Jun 2025, Mar 2026 and audited FY 2025 tables.
        ends = r["periodEnds"] + [r["peerEnd"]]
        vals = {f: [row[k] for row in r["quarterPairs"]] + [r["peerPair"][k]] for k, f in enumerate(duplicate.PAIR)}
        for f, v in [("costOfRevenue", 55037000), ("grossProfit", 82517000), ("operatingIncome", 69325000)]:
            vals[f] = [None, v, None, None, v]
        vals["operatingIncomeReported"] = [3297000, 152000, 0, 0, 112509000]
        d = {
            "market": "US",
            "currency": "USD",
            "symbol": "GLNG",
            "quarterly": {"end": ends, "src": ["yahoo"] * 5, "values": vals},
            "annual": {"end": [r["fyEnd"]], "values": {f: [r["fy"][k]] for k, f in enumerate(duplicate.PAIR)}},
            "quality": {
                "revisions": [
                    {
                        "kind": duplicate.KIND,
                        "field": "revenue",
                        "end": r["end"],
                        "period": "quarterly",
                        "old": r["peerPair"][0],
                        "new": r["quarterPairs"][1][0],
                        "accn": GLNG,
                        "currency": "USD",
                    }
                ]
            },
        }

        def reviews(t):
            return duplicate.review(t, 1207179, None, book, DAY)[0]

        # A similar number or a changed company/period/currency is not evidence.
        for field in ("costOfRevenue", "operatingIncomeReported", "netIncome"):
            other = deepcopy(d)
            other["quarterly"]["values"][field][-1] += 1
            self.assertEqual(reviews(other), [])
        other = deepcopy(d)
        other["currency"] = "CAD"
        self.assertEqual(reviews(other), [])
        untouched = deepcopy(d)
        self.assertEqual(set(reviews(d)[0]["fields"]), {"costOfRevenue", "grossProfit", "operatingIncome"})
        self.assertEqual([vals[f][1] for f in ("costOfRevenue", "grossProfit", "operatingIncome")], [None] * 3)
        self.assertEqual(
            (vals["revenue"][1], vals["netIncome"][1], vals["operatingIncomeReported"][1]),
            (75673000, 15639000, 152000),
        )
        for f in ("costOfRevenue", "grossProfit", "operatingIncome"):
            receipt = next(rev for rev in d["quality"]["revisions"] if rev.get("field") == f)
            self.assertEqual(receipt["old"], untouched["quarterly"]["values"][f][1])
            self.assertIn("000117184326003563", receipt["proof"]["peerUrl"])
            self.assertEqual(receipt["proof"]["ownEnd"], "2025-06-30")
        self.assertEqual(reviews(d), [])
        self.assertEqual(reviews(d), [])
        # An actual SEC field is not the vendor formula we disproved.
        d["quarterly"]["fieldSrc"] = [None, {"operatingIncome": "sec"}, None, None, None]
        vals["operatingIncome"][1] = 69325000
        self.assertEqual(reviews(d), [])
        self.assertEqual(vals["operatingIncome"][1], 69325000)

    def test_disposal_boundary_requires_same_accession_and_consistent_quarters_and_annual(self):
        import filed_review_arbitration as arb
        from scripts.revenue_comparison import observation, denominator
        from scripts.conservative_pe_quantitative import comparable_statement

        q = {
            "end": [f"{year}-{e}" for year in (2014, 2015) for e in ("03-31", "06-30", "09-30", "12-31")],
            "fq": [1, 2, 3, 4] * 2,
            "fy": [2014] * 4 + [2015] * 4,
            "secFilingBasis": [{"asReported": True, "annualAccn": SCYX_NEW}] * 4 + [None] * 4,
            "values": {"revenue": [4000000, 7800000, 3224000, 4000000, 65000, 64000, 64000, 64000]},
        }
        a = {"end": ["2014-12-31", "2015-12-31"], "fy": [2014, 2015], "values": {"revenue": [19024000, 257000]}}
        d = {"quarterly": q, "annual": a}
        r = {"kind": "filed-revenue", "accession": SCYX_NEW, "concept": "Revenues"}
        idx = {
            (kind, end): {("us-gaap", start, SCYX_NEW): {"Revenues": {value}}}
            for kind, start, end, value in [
                ("annual", "2014-01-01", "2014-12-31", 1256000),
                ("annual", "2015-01-01", "2015-12-31", 257000),
                ("quarterly", "2015-01-01", "2015-03-31", 65000),
            ]
        }
        before = deepcopy(d)
        broken = deepcopy(idx)
        broken.pop(("annual", "2015-12-31"))
        self.assertFalse(arb.mark_recast_boundary(d, q, 4, r, broken))
        self.assertEqual(d, before)
        self.assertTrue(arb.mark_recast_boundary(d, q, 4, r, idx))
        self.assertFalse(arb.mark_recast_boundary(d, q, 4, r, idx))
        self.assertEqual(q["values"], before["quarterly"]["values"])
        self.assertIsNone(denominator(observation(q, 4), observation(q, 0)))
        self.assertIsNone(denominator(observation(a, 1), observation(a, 0)))
        self.assertEqual(denominator(observation(q, 5), observation(q, 4)), 65000)
        self.assertEqual(
            comparable_statement(d)["quarterly"]["values"]["revenue"], [None] * 4 + [65000, 64000, 64000, 64000]
        )

    def test_pricing_receipts_do_not_recreate_withheld_gross_from_incompatible_cost(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts.conservative_pe_quantitative import quarter_history

        with TemporaryDirectory() as folder:
            p = Path(folder) / "EXAMPLE.json"
            q = {
                "end": ["2014-06-30", "2014-09-30", "2014-12-31", "2015-03-31"],
                "values": {
                    "grossProfit": [2, 3, 4, None],
                    "revenue": [4, 5, 6, 65],
                    "costOfRevenue": [2, 2, 2, 3231],
                },
                "grossReview": [
                    None,
                    None,
                    None,
                    {"category": "unverified", "reason": "filed-period-or-basis-conflict"},
                ],
            }

            def result(market="US"):
                p.write_text(json.dumps({"market": market, "quarterly": q}))
                return quarter_history({"symbol": "EXAMPLE"}, ["grossProfit"], folder)[1][0][-1]

            self.assertIsNone(result())
            self.assertEqual(result("TW"), 2 + 3 + 4 + (65 - 3231))
            q["grossReview"][-1] = {"category": "unverified", "reason": "other-existing-rule"}
            self.assertEqual(result(), 2 + 3 + 4 + (65 - 3231))
            q["grossReview"][-1] = None
            self.assertEqual(result(), 2 + 3 + 4 + (65 - 3231))

    def test_reversal_scan_does_not_treat_a_restated_consolidated_total_as_parent_or_eps_precision_as_change(self):
        import audit_filed_reversions as audit

        d = doc("DEMO", (100, 50, 50))
        d["annual"]["values"].update(netIncome=[80], epsBasic=[2.8])
        base = {
            "period": "annual",
            "end": "2025-12-31",
            "field": "netIncome",
            "kind": "restated",
            "old": 80,
            "new": 100,
            "accn": GLNG,
        }
        records(d, base, {**base, "field": "epsBasic", "old": 2.8, "new": 2.8000000000000003})
        rows = {
            r["field"]: r
            for r in audit.scan(
                d,
                1207179,
                Mock(
                    company_facts=lambda _: payload(
                        1207179,
                        ProfitLoss=[fact(100, GLNG)],
                        NetIncomeLossAttributableToNoncontrollingInterest=[fact(20, GLNG)],
                    )
                ),
            )
        }
        self.assertEqual(rows["netIncome"]["classification"], "parent-vs-total-verified-by-nci-bridge")
        self.assertEqual(rows["epsBasic"]["classification"], "floating-point-same-published-precision")
        records(d, base, {**base, "kind": "foreign-statement-attribution", "old": 100, "new": 80})
        self.assertEqual(next(audit.scan(d, 1207179, None))["classification"], "explicit-subsequent-correction")

    def test_sda_real_rotation_entry_does_not_rebuild_a_disproved_total_from_vendor_components(self):
        from revenue_consistency import repair_document

        d = doc("SDA", (None, 76078000, 69264000), "2026-06-30", "quarterly")
        d["foreignReporter"] = True
        d["quarterly"].update(src=["yahoo"], fy=[2026], fq=[2])
        records(
            d,
            {
                "kind": "foreign-filing-basis",
                "period": "quarterly",
                "field": "revenue",
                "end": "2026-06-30",
                "new": None,
                "old": 145342000,
                "currency": "USD",
                "why": "cross-vintage-or-perimeter-subtraction",
                "accessions": ["0001213900-26-061369", "0001213900-26-102191"],
                "contexts": ["2026-01-01/2026-03-31", "2026-01-01/2026-06-30"],
            },
        )
        self.assertIsNone(repair_document(d, DAY))
        self.assertIsNone(repair_document(d, DAY))
        d["quality"]["revisions"] = []
        self.assertEqual(repair_document(d, DAY)["quarterly"]["values"]["revenue"], [145342000])
