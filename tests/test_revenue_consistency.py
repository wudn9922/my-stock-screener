"""US revenue that contradicts its own statements: revenue_consistency.py and its use in build_growth.py,
sec_parse.py and sec_restatements.py. Offline; the figures are the published ones of the named companies."""
import copy
import unittest
from datetime import date

import _test_paths  # noqa: F401
import build_growth as growth
import revenue_consistency as consistency
import seed_financials_sec as sec
from sec_restatements import without_line_item
from sec_seed_fixtures import by_end, k, mini, q4, quarters, year

TODAY = date(2026, 12, 22)
K = 1_000
RESTATED = {"kind": "restated", "period": "annual", "field": "revenue", "seen": "2026-10-23"}


def section(rows, quarterly=False):
    """rows: (end, fy, fq | None, revenue, cost, gross)."""
    result = {"end": [r[0] for r in rows], "fy": [r[1] for r in rows], "src": ["sec"] * len(rows),
              "values": {name: [r[i] for r in rows] for name, i in (("revenue", 3), ("costOfRevenue", 4), ("grossProfit", 5))}}
    if quarterly:
        result["fq"] = [r[2] for r in rows]
    return result


def document(annual, quarterly=(), revisions=(), symbol="X"):
    return {"version": 1, "symbol": symbol, "market": "US", "currency": "USD", "annual": section(annual),
            "quarterly": section(quarterly, True), "split": {"adjusted": False, "events": []},
            "quality": {"level": "good", "issues": [], "revisions": list(revisions)}}


def calendar(fy, revenues, costs=(None,) * 4, grosses=(None,) * 4):
    return [(f"{fy}-{end}", fy, i + 1, revenues[i], costs[i], grosses[i])
            for i, end in enumerate(("03-31", "06-30", "09-30", "12-31"))]


def growth_of(doc, slot, frames=None):
    blocks = growth.financials_blocks(doc, TODAY, frames=frames)
    block = blocks and blocks[1 if slot == "revQ" else 2]
    return block and block["rev"]


def pfsi():
    """2022-2024 were replaced by one line item of the 10-K filed a year (or two) later."""
    return document(
        [("2022-12-31", 2022, None, 12_392 * K, None, None), ("2023-12-31", 2023, None, 13_403 * K, None, None),
         ("2024-12-31", 2024, None, 26_868 * K, None, None), ("2025-12-31", 2025, None, 2_046_536 * K, None, None)],
        [*calendar(2023, [302_862 * K, 336_547 * K, 400_308 * K, 361_939 * K]),
         *calendar(2024, [305_660 * K, 406_127 * K, 411_834 * K, 470_110 * K]),
         *calendar(2025, [430_903 * K, 444_730 * K, 632_898 * K, 538_005 * K])],
        [{**RESTATED, "end": "2022-12-31", "old": 1_985_755 * K, "new": 12_392 * K, "accn": "a25", "filed": "2025-02-19"},
         {**RESTATED, "end": "2023-12-31", "old": 1_401_656 * K, "new": 13_403 * K, "accn": "a26", "filed": "2026-02-20"},
         {**RESTATED, "end": "2024-12-31", "old": 1_593_731 * K, "new": 26_868 * K, "accn": "a26", "filed": "2026-02-20"}])


def jks():
    return document(
        [("2023-12-31", 2023, None, 368_941 * K, 99_630_956 * K, 19_047_635 * K),
         ("2024-12-31", 2024, None, 405_220 * K, 82_199_191 * K, 10_057_111 * K),
         ("2025-12-31", 2025, None, 65_497_646 * K, 64_087_042 * K, 1_410_604 * K)],
        revisions=[{"kind": "yahoo-differs", "period": "annual", "field": "revenue", "end": end, "old": old, "new": new}
                   for end, old, new in (("2023-12-31", 368_941 * K, 118_678_591 * K),
                                         ("2024-12-31", 405_220 * K, 92_256_302 * K))])


def plxs():
    """Fiscal 2025 and 2026 quarters were filed in thousands, and Q4 is the year less those."""
    rows = [("2024-12-28", 2025, 1, 976_122, 875_430 * K, 100_692 * K), ("2025-03-29", 2025, 2, 980_170, 882_419 * K, 97_751 * K),
            ("2025-06-28", 2025, 3, 1_018_308, 915_020 * K, 103_288 * K),
            ("2025-09-27", 2025, 4, 4_029_991_400, 953_583 * K, 104_783 * K),
            ("2026-01-03", 2026, 1, 1_069_852, 963_714 * K, 106_138 * K), ("2026-04-04", 2026, 2, 1_163_757, 1_044_581 * K, 119_176 * K),
            ("2026-07-04", 2026, 3, 1_304_778, 1_173_399 * K, 131_379 * K),
            ("2026-10-03", 2026, 4, 4_961_418_613, 1_280_594 * K, 145_976 * K)]
    return document([("2025-09-27", 2025, None, 4_032_966 * K, 3_626_452 * K, 406_514 * K),
                     ("2026-10-03", 2026, None, 4_964_957 * K, 4_462_288 * K, 502_669 * K)], rows)


class PublishedGrowthTests(unittest.TestCase):
    def test_line_item_year_uses_the_revenue_its_quarters_prove(self):
        # Was 7517.0, 100.5, 8.2; the quarters of 2022 are not in this document, so nothing proves that year.
        self.assertEqual(growth_of(pfsi(), "revY"), [28.4, 13.7])

    def test_year_below_its_gross_profit_uses_the_figure_cost_and_gross_profit_prove(self):
        self.assertEqual(growth_of(jks(), "revY"), [-29.0, -22.3])  # was 16063.5, 9.8

    def test_without_proof_the_growth_is_blank(self):
        for build in (pfsi, jks):
            doc = build()
            doc["quality"]["revisions"] = []
            self.assertIsNone((growth_of(doc, "revY") or [None])[0])
        # Below its gross profit, and nothing filed equals cost + gross profit.
        doc = document([("2024-12-31", 2024, None, 100, 700, 300), ("2025-12-31", 2025, None, 1100, 750, 350)])
        self.assertIsNone((growth_of(doc, "revY") or [None])[0])

    def test_quarters_filed_in_thousands_take_the_scale_of_their_statement(self):
        self.assertEqual(growth_of(plxs(), "revQ")[:4], [34.8, 28.1, 18.7, 9.6])

    def test_legitimate_statements_keep_their_growth(self):
        cases = {
            # A credited (negative) cost puts gross profit above revenue.
            "negative cost": document([("2024-12-31", 2024, None, 100, -10, 110), ("2025-12-31", 2025, None, 120, -12, 132)]),
            # A bank reports neither cost nor gross profit; its quarters add up.
            "bank": document([("2024-12-31", 2024, None, 100, None, None), ("2025-12-31", 2025, None, 120, None, None)],
                             [*calendar(2024, [25] * 4), *calendar(2025, [30] * 4)]),
            # A difference within 20% is a reclassification, not another concept.
            "reclassified": document([("2024-12-31", 2024, None, 100, None, None), ("2025-12-31", 2025, None, 120, None, None)],
                                     [*calendar(2024, [28] * 4), *calendar(2025, [30] * 4)]),
        }
        for name, doc in cases.items():
            with self.subTest(name):
                self.assertEqual(growth_of(doc, "revY"), [20.0])

    def test_frames_never_replace_coherent_growth(self):
        # FIX and JAKK: the statements add up, whatever SEC frames say.
        doc = document([("2024-12-31", 2024, None, 100, 80, 20), ("2025-12-31", 2025, None, 135, 100, 35)])
        frames = {"end": "2025-12-31", "rev": [29.5]}
        self.assertEqual(growth_of(doc, "revY", frames), [35.0])

    def test_recast_year_of_one_filing_keeps_its_like_for_like_growth(self):
        # After a spin-off the 10-K restates the prior year; its quarters stay as first reported.
        doc = document([("2024-12-31", 2024, None, 600, 360, 240), ("2025-12-31", 2025, None, 660, 390, 270)],
                       [*calendar(2024, [250] * 4), *calendar(2025, [165] * 4)],
                       [{**RESTATED, "end": "2024-12-31", "old": 1000, "new": 600, "accn": "a26", "filed": "2026-02-20"}])
        self.assertEqual(growth_of(doc, "revY"), [10.0])


class StoredFileTests(unittest.TestCase):
    def test_provable_revenue_is_corrected_once_with_its_old_value(self):
        for doc, ends in ((pfsi(), ["2023-12-31", "2024-12-31"]), (jks(), ["2023-12-31", "2024-12-31"])):
            original = copy.deepcopy(doc)
            fixed = consistency.repair_document(doc, "2026-12-22")
            self.assertEqual(doc, original)
            corrected = [r for r in fixed["quality"]["revisions"] if r["kind"] == "scope-corrected"]
            self.assertEqual([r["end"] for r in corrected][-2:], ends)
            self.assertIsNone(consistency.repair_document(fixed, "2026-12-23"))
            self.assertEqual(growth_of(fixed, "revY"), growth_of(doc, "revY"))
        self.assertEqual(corrected[-1]["old"], 405_220 * K)

    def test_plxs_quarters_and_derived_q4(self):
        fixed = consistency.repair_document(plxs(), "2026-12-22")
        self.assertEqual(fixed["quarterly"]["values"]["revenue"],
                         [976_122 * K, 980_170 * K, 1_018_308 * K, 1_058_366 * K,
                          1_069_852 * K, 1_163_757 * K, 1_304_778 * K, 1_426_570 * K])

    def test_yahoo_periods_without_a_total_take_the_sum_of_their_lines(self):
        rows = [("2025-12-31", 2025, 4, None, 50, 110), ("2026-03-31", 2026, 1, None, 47, None), ("2026-06-30", 2026, 2, 156, 45, 111)]
        doc = {**document([], rows), "source": "Yahoo Finance fundamentals-timeseries"}
        del doc["quarterly"]["src"], doc["annual"]["values"]["revenue"]
        fixed = consistency.repair_document(doc, "2026-12-23")
        self.assertEqual(fixed["quarterly"]["values"]["revenue"], [160, None, 156])
        self.assertEqual(fixed["quality"]["revisions"], [])
        self.assertIsNone(consistency.repair_document(fixed, "2026-12-24"))
        # A stored file whose every period lacked it has no revenue column at all.
        del doc["quarterly"]["values"]["revenue"]
        self.assertEqual(consistency.repair_document(doc, "2026-12-23")["quarterly"]["values"]["revenue"], [160, None, 156])
        # SEC's gross profit can leave revenue out: only the period Yahoo gave is filled.
        mixed = {**document([], rows[:1] + [("2026-06-30", 2026, 2, None, 45, 111)]), "source": "SEC EDGAR companyfacts + Yahoo Finance"}
        mixed["quarterly"]["src"] = ["sec", "yahoo"]
        self.assertEqual(consistency.repair_document(mixed, "2026-12-23")["quarterly"]["values"]["revenue"], [None, 156])

    def test_nothing_is_written_without_proof_or_outside_the_us(self):
        unproven = document([("2024-12-31", 2024, None, 100, 700, 300), ("2025-12-31", 2025, None, 1100, 750, 350)])
        self.assertIsNone(consistency.repair_document(unproven, "2026-12-22"))
        self.assertIsNone(consistency.repair_document({**pfsi(), "market": "TW"}, "2026-12-22"))


class ParserTests(unittest.TestCase):
    FULL, ITEM = "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"

    def annual(self, points):
        return by_end(sec.extract_periods(mini(points)).annual, "revenue")

    def test_year_of_one_line_item_is_dropped_and_a_consistent_concept_is_taken(self):
        rows = [*quarters(2024, [305_660 * K, 406_127 * K, 411_834 * K]), q4(2024, 470_110 * K)]
        self.assertIsNone(self.annual({self.FULL: [*rows, year(2024, 26_868 * K)]}).get("2024-12-31"))
        self.assertEqual(self.annual({self.FULL: [*rows, year(2024, 26_868 * K)], self.ITEM: [year(2024, 1_593_731 * K)]}),
                         {"2024-12-31": 1_593_731 * K})
        self.assertEqual(self.annual({self.FULL: [*rows, year(2024, 1_593_731 * K)]}), {"2024-12-31": 1_593_731 * K})

    def test_year_below_its_gross_profit_is_dropped_but_a_negative_cost_is_not(self):
        def points(revenue, cost, gross):
            return {self.FULL: [year(2024, revenue)], "CostOfRevenue": [year(2024, cost)], "GrossProfit": [year(2024, gross)]}
        self.assertIsNone(self.annual(points(405_220 * K, 82_199_191 * K, 10_057_111 * K)).get("2024-12-31"))
        self.assertEqual(self.annual(points(100 * K, -10 * K, 110 * K)), {"2024-12-31": 100 * K})

    def test_quarter_in_thousands(self):
        result = sec.extract_periods(mini({
            self.FULL: [k("2025-03-30", "2025-06-28", 1_018_308, form="10-Q", filed="2025-08-01")],
            "CostOfRevenue": [k("2025-03-30", "2025-06-28", 915_020 * K, form="10-Q", filed="2025-08-01")],
            "GrossProfit": [k("2025-03-30", "2025-06-28", 103_288 * K, form="10-Q", filed="2025-08-01")]}))
        self.assertEqual(by_end(result.quarterly, "revenue"), {"2025-06-28": 1_018_308 * K})

    def test_restating_filing_does_not_replace_a_year_with_one_line_item(self):
        current = {"revenue": 1_593_731 * K}
        filed = {"end": "2024-12-31", "values": {"revenue": 26_868 * K, "netIncome": 311_423 * K}}
        self.assertEqual(without_line_item(filed, current, 2_046_536 * K)["values"], {"netIncome": 311_423 * K})
        # AD: the restating filing's own year is the remaining tower business too.
        towers = {"end": "2023-12-31", "values": {"revenue": 100_469 * K}}
        self.assertIs(without_line_item(towers, {"revenue": 3_906_000 * K}, 102_931 * K), towers)


if __name__ == "__main__":
    unittest.main()
