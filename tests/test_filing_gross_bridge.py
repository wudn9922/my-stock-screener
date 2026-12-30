"""Filed gross is a presentation, not a row to balance. Exercise both scheduled market gates."""
from copy import deepcopy
from datetime import date
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import _test_paths  # noqa: F401
import filing_gross_bridge as bridge
import replay_filed_gross_bridge as replay
import review_gross_profit as gate
import sec_client
from test_filing_gross_profit import A, B, DAY, END, doc, fact, payload


def run(d, evidence=None, *, pages=None):
    archive = Mock()
    archive.company_facts.return_value = evidence
    return bridge.apply(d, 42, archive, pages or {}, DAY, gate.official_mops)


def document(vals=(100, 20, 40), **options):
    d = doc("EXAMPLE", vals, **options)
    sec = d.get("annual") or d["quarterly"]
    sec["values"].update(netIncome=[17], operatingIncome=[21], epsDiluted=[0.42])
    return d


def costs(**extra):
    kw = dict(Revenues=[fact(100)], CostOfRevenue=[fact(60)], CostOfGoodsSold=[fact(20)],
              CostOfServices=[fact(40)], GrossProfit=[fact(40)], OperatingIncomeLoss=[fact(21)],
              NetIncomeLoss=[fact(17)])
    return payload(42, **{**kw, **extra})


class FiledBridgeTest(unittest.TestCase):
    def test_absent_local_bulk_is_not_evidence_that_a_company_filed_nothing(self):
        d = document()
        events, touched = bridge.apply(d, 42, None, {}, DAY, gate.official_mops)
        self.assertFalse(touched)
        self.assertEqual(events[0]["reason"], "sec-bulk-unavailable")
        events, touched = run(d, None)
        self.assertFalse(touched)
        self.assertEqual(events[0]["reason"], "issuer-not-in-bulk")

    def test_threshold_exactly_two_percent_missing_and_zero_are_not_candidates(self):
        for vals in ((100, 50, 48), (100, 50, None), (True, 0, 5), (0, 5, 7)):
            self.assertFalse(bridge.mismatch(vals))
        self.assertTrue(bridge.mismatch((100, 50, 47.99)))

    def test_cost_only_one_line_and_both_offsets_are_printed_and_same_accession(self):
        d = document()
        self.assertTrue(run(d, costs())[1])
        r = d["quality"]["revisions"][0]
        self.assertEqual((r["field"], r["old"], r["new"], r["accession"]), ("costOfRevenue", 20, 60, A))
        self.assertEqual(r["inputs"], {"Revenues": 100, "CostOfRevenue": 60, "GrossProfit": 40})
        first = deepcopy(d)
        self.assertFalse(run(d, costs())[1])
        self.assertEqual(first, d)
        d["annual"]["values"]["costOfRevenue"][0] = 20
        self.assertTrue(run(d, None)[1])
        self.assertEqual(first, d)
        d["annual"]["values"]["costOfRevenue"][0] = 24
        self.assertFalse(run(d, None)[1])
        self.assertEqual(d["annual"]["values"]["costOfRevenue"], [24])

    def test_new_filed_presentation_overrules_prior_receipt_without_fresh_column_metadata(self):
        d = document()
        self.assertTrue(run(d, costs())[1])
        d["annual"]["values"]["costOfRevenue"][0] = 20
        # A new accession now prints the old amount as a total in this same
        # company/currency/period. It must not be overwritten just to balance.
        p = payload(42, Revenues=[fact(100, acc=B)], CostOfRevenue=[fact(20, acc=B)],
                    GrossProfit=[fact(40, acc=B)], OperatingIncomeLoss=[fact(21, acc=B)])
        audit, changed = run(d, p)
        self.assertFalse(changed)
        self.assertEqual(audit[0]["reason"], "filed-presentation")
        self.assertEqual(d["annual"]["values"]["costOfRevenue"], [20])

        d = doc("5523.TWO", (3214000, 5167000, 2496000), "2015-12-31", market="TW")
        d["annual"]["values"]["pretaxIncome"] = [-81802000]
        self.assertTrue(run(d)[1])
        d["annual"]["values"].update(costOfRevenue=[5167000], grossProfit=[2496000])
        pages = {"2015Q4:otc": {"5523": {"revenue": [3214, "營業收入"], "grossProfit": [2496, "營業毛利"],
                                        "costOfRevenue": [5167, "營業成本"]}}}
        audit, changed = run(d, pages=pages)
        self.assertFalse(changed)
        self.assertEqual(audit[0]["reason"], "filed-presentation")
        self.assertEqual(bridge.observed(d["annual"], 0), (3214000, 5167000, 2496000))

    def test_wrong_quarter_gross_requires_both_values_printed_in_one_filing(self):
        d = document((100, 60, 15), kind="quarterly", end="2025-06-30")
        def q(v, start="2025-04-01", end="2025-06-30", **kw):
            return fact(v, start=start, end=end, **kw)
        p = payload(42, Revenues=[q(100)], CostOfRevenue=[q(60)], OperatingIncomeLoss=[q(21)],
                    GrossProfit=[q(40), q(15, "2024-04-01", "2024-06-30")])
        copy = deepcopy(d)
        only_target = deepcopy(p)
        only_target["facts"]["us-gaap"]["GrossProfit"]["units"]["USD"].pop()
        self.assertFalse(run(copy, only_target)[1])
        self.assertEqual(copy, d)
        self.assertTrue(run(d, p)[1])
        self.assertEqual(d["quarterly"]["values"]["grossProfit"], [40])
        self.assertEqual(d["quality"]["revisions"][0]["context"][-2:], ["2024-04-01", "2024-06-30"])
        self.assertEqual(d["quarterly"]["values"]["epsDiluted"], [0.42])

    def test_excise_and_ex_depreciation_are_not_discrepancies_to_fix(self):
        # Altria 2025 10-K, consolidated income statement: USD millions.
        # https://www.sec.gov/Archives/edgar/data/764180/000076418026000017/mo-20251231.htm
        d = document((23279, 5597, 14542))
        p = payload(42, Revenues=[fact(23279)], CostOfGoodsAndServicesSold=[fact(5597)],
                    ExciseAndSalesTaxes=[fact(3140)], GrossProfit=[fact(14542)])
        first = deepcopy(d)
        audit, changed = run(d, p)
        self.assertEqual((changed, audit[0]["reason"]), (False, "separate-excise-tax"))
        self.assertEqual(first, d)
        d = document((100, 55, 40))
        p = costs(CostOfRevenueExcludingDepreciationDepletionAndAmortization=[fact(55)])
        audit, changed = run(d, p)
        self.assertEqual((changed, audit[0]["reason"]), (False, "cost-excludes-depreciation"))

    def test_no_equation_fill_conflicting_bases_units_dimensions_starts_and_holds(self):
        for p in (costs(CostOfRevenue=[]), costs(GrossProfit=[]), costs(CostOfServices=[fact(39)]),
                  costs(CostOfGoodsSold=[fact(20, acc=B)]), costs(OperatingIncomeLoss=[fact(22)]),
                  costs(CostOfRevenue=[fact(60, segment={"axis": "goods"})]),
                  costs(CostOfRevenue=[fact(60, start="2025-02-01")]),
                  costs(CostOfRevenue=[fact(60, filed="2027-01-01")]),
                  costs(CostOfRevenue=[fact(60), fact(80)])):
            d = document()
            before = deepcopy(d)
            self.assertFalse(run(d, p)[1])
            self.assertEqual(d, before)
        for typ in ("rejected", "archived-basis", "currency"):
            d, p = document(), costs()
            if typ == "rejected":
                d["quality"] = {"revisions": [{"kind": "filed-gross-review", "period": "annual", "end": END,
                                                "field": "costOfRevenue", "old": 60, "new": 20}]}
            elif typ == "archived-basis":
                d["annual"]["secFilingBasis"] = [{"asReported": True}]
            else:
                d["currency"] = "EUR"
            before = deepcopy(d)
            self.assertFalse(run(d, p)[1])
            self.assertEqual(before, d)

    def test_foreign_standard_and_currency_must_match(self):
        d = document()
        d.update(foreignReporter=True, standard="ifrs", currency="CAD")
        p = costs()
        self.assertFalse(run(d, p)[1])
        facts = p["facts"]["us-gaap"]
        # Use actual IFRS face concepts, not US GAAP names under an IFRS namespace.
        for old, new in (("Revenues", "Revenue"), ("CostOfRevenue", "CostOfSales"),
                         ("OperatingIncomeLoss", "ProfitLossFromOperatingActivities"),
                         ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent")):
            facts[new] = facts.pop(old)
        for v in facts.values():
            v["units"] = {"CAD": v["units"]["USD"]}
        p["facts"] = {"ifrs-full": facts}
        self.assertTrue(run(d, p)[1])
        self.assertEqual(d["quality"]["revisions"][0]["currency"], "CAD")


    def test_printed_quarterly_face_receipt_needs_cik_and_corroborating_columns(self):
        original = doc("PH", (3496238000, 2584749000, 841556000), "2017-06-30", "quarterly")
        original["quarterly"]["values"].update(netIncome=[293305000], pretaxIncome=[400611000], epsDiluted=[2.15])
        # Q4 rendered GAAP table repeated in next year's comparative. No network or solved figures.
        d = deepcopy(original)
        self.assertFalse(bridge.apply(d, 1, None, {}, DAY, gate.official_mops)[1])
        self.assertTrue(bridge.apply(d, "0000076334", None, {}, DAY, gate.official_mops)[1])
        self.assertEqual(d["quarterly"]["values"]["costOfRevenue"], [2654682000])
        self.assertEqual(d["quality"]["revisions"][0]["accession"], "0000076334-17-000073")
        self.assertFalse(bridge.apply(d, 76334, None, {}, DAY, gate.official_mops)[1])
        d = deepcopy(original)
        d["quarterly"]["values"]["pretaxIncome"] = [1]
        self.assertFalse(bridge.apply(d, 76334, None, {}, DAY, gate.official_mops)[1])
        d = deepcopy(original)
        d["quarterly"]["secFilingBasis"] = [{"accn": B}]
        self.assertFalse(bridge.apply(d, 76334, None, {}, DAY, gate.official_mops)[1])

    def test_mops_no_ytd_subtraction_and_legitimate_biological_gains_retained(self):
        # 6952 Q1 2026: verified MOPS t163sb04, TWD thousands; the three columns
        # printed together are correct and are deliberately NOT made to balance.
        rows = {"6952": {"revenue": [561789, "營業收入"], "costOfRevenue": [493864, "營業成本"],
                         "grossProfit": [116089, "營業毛利(毛損)"], "operatingIncome": [26679, "營業利益(損失)"]}}
        for end, q, reason in (("2026-03-31", 1, "filed-presentation"),
                               ("2026-06-30", 2, "no-direct-mops-quarter-or-year")):
            d = doc("6952.TW", (561789000, 493864000, 116089000), end, "quarterly", "TW")
            d["quarterly"]["values"]["operatingIncome"] = [26679000]
            before = deepcopy(d)
            events, touched = run(d, pages={f"2026Q{q}:sii": rows})
            self.assertEqual((touched, events[0]["reason"]), (False, reason))
            self.assertEqual(before, d)

    def test_mops_unique_face_change_needs_additional_same_statement_anchor(self):
        s = doc("1234.TW", (100000, 30000, 40000), "2026-03-31", "quarterly", "TW")
        table = {"2026Q1:sii": {"1234": {"costOfRevenue": [60, "營業成本"], "revenue": [100, "營業收入"],
                                        "grossProfit": [40, "營業毛利"], "operatingIncome": [30, "營業利益(損失)"]}}}
        self.assertFalse(run(s, pages=table)[1])
        s["quarterly"]["values"]["operatingIncome"] = [30000]
        self.assertTrue(run(s, pages=table)[1])
        self.assertEqual(s["quarterly"]["values"]["costOfRevenue"], [60000])

    def test_annual_face_counted_as_q4_requires_all_four_raw_observations(self):
        old = (1458463000, 358604000, 666769000)
        face = (742271000, 75502000, 666769000)
        d = doc("2514.TW", old, "2016-12-31", market="TW")
        d["annual"]["values"].update(operatingIncome=[467998000], netIncome=[392609000], pretaxIncome=[835707000])
        d["quarterly"] = {"end": ["2016-" + suffix for suffix in ("03-31", "06-30", "09-30", "12-31")],
                          "values": {"revenue": [28696000, 64945000, 622551000, 742271000],
                                     "costOfRevenue": [94711000, 74527000, 113864000, 75502000],
                                     "grossProfit": [None, None, None, 666769000]}}
        quarters = deepcopy(d["quarterly"])
        incomplete = deepcopy(d)
        incomplete["quarterly"]["values"]["costOfRevenue"][0] = None
        self.assertFalse(run(incomplete)[1])
        conflicting = deepcopy(d)
        conflicting["annual"]["values"]["netIncome"] = [392234000]  # consolidated, not attributable to the parent
        self.assertFalse(run(conflicting)[1])
        audit, changed = run(d)
        self.assertTrue(changed)
        self.assertEqual(audit[0]["reason"], "annual-filed-total-counted-as-q4")
        self.assertEqual(bridge.observed(d["annual"], 0), face)
        self.assertEqual(d["quarterly"], quarters)
        self.assertEqual(d["annual"]["values"]["pretaxIncome"], [835707000])  # outside this review
        self.assertFalse(run(d)[1])
        # An upstream writer must not restore the bad annual roll-up. Do not pin
        # it mechanically if the quarterly facts have since changed.
        d["annual"]["values"]["revenue"] = [old[0]]
        d["quarterly"]["values"]["revenue"][0] += 1000
        self.assertFalse(run(d)[1])
        d["quarterly"] = quarters
        self.assertTrue(run(d)[1])
        self.assertEqual(bridge.observed(d["annual"], 0), face)
        self.assertEqual(len(d["quality"]["revisions"]), 2)

    def test_both_scheduled_markets_after_import_and_no_double_write(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "financials"
            folder.mkdir()
            us = folder / "EXAMPLE.json"
            us.write_text(json.dumps(document()))
            raw = doc("5523.TWO", (3214000, 5167000, 2496000), "2015-12-31", market="TW")
            raw["annual"]["values"].update(pretaxIncome=[-81802000], epsDiluted=[-0.67])
            tw = folder / "5523.TWO.json"
            tw.write_text(json.dumps(raw))
            tickers = root / "tickers.json"
            tickers.write_text(json.dumps({"0": {"ticker": "EXAMPLE", "cik_str": 42}}))
            archive = Mock()
            archive.company_facts.side_effect = lambda n: costs() if int(n) == 42 else None
            with patch.object(sec_client, "facts_archive", return_value=archive):
                args = ["--report", directory, "--tickers", str(tickers), "--apply"]
                gate.main(args)
                a, b = json.loads(us.read_bytes()), json.loads(tw.read_bytes())
                self.assertEqual(a["annual"]["values"]["costOfRevenue"], [60])
                self.assertEqual(bridge.observed(b["annual"], 0), (3214000, 533000, 2681000))
                self.assertEqual(b["annual"]["values"]["epsDiluted"], [-0.67])
                self.assertEqual(len(b["quality"]["revisions"]), 2)
                once = [p.read_bytes() for p in (us, tw)]
                gate.main(args)
                self.assertEqual(once, [p.read_bytes() for p in (us, tw)])

    def test_real_record_replay_without_writes_and_second_pass_identical(self):
        # CI's records-only and pinned-generated checkouts contain different official
        # inputs. Report exactly the baseline and input coverage each could reproduce.
        root = Path(__file__).resolve().parents[1] / "docs/report"
        archive = sec_client.facts_archive(os.environ)
        try:
            stats = replay.replay(root, archive=archive, day=date.today().isoformat())
        finally:
            if archive:
                archive.members.close()
        for m in ("TW", "US", "foreign"):
            self.assertGreater(stats["byMarket"][m]["files"], 0)
            self.assertLessEqual(stats["byMarket"][m].get("after", 0), stats["byMarket"][m].get("before", 0))
            self.assertEqual(stats["byMarket"][m]["secondPassChanges"], 0)
        print("Gross-bridge real replay:", json.dumps(stats, ensure_ascii=False))
