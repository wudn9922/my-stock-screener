"""A bank's stored fee line gives way to the revenue its own filings prove, once and for the whole series."""
from copy import deepcopy
import unittest

import _test_paths  # noqa: F401
import build_financials as fin
import sec_bank_correction as correction
import sec_bank_revenue as bank
import sec_history_heal as history
import sec_parse
from test_sec_bank_revenue import TAG, lender, line
from test_sec_history_heal import WITH_Q4, YEARS, blank
from test_sec_quarter_append import CIK, NOW, stored

FEE = "RevenueFromContractWithCustomerExcludingAssessedTax"
KINDS = ("annual", "quarterly")


def fees(share=.1, tag=TAG, **options):
    """lender() that also tags `share` of its revenue as revenue."""
    facts = lender(keep=lambda point: True, **options)
    gaap = facts["facts"]["us-gaap"]
    points = gaap.pop(TAG)["units"]["USD"]
    gaap[tag] = {"units": {"USD": [{**p, "val": p["val"] * share} for p in points]}}
    return facts


def scaled(document, *shares):
    """The stored file whose revenue is only these shares of itself, cell by cell (the last one for the rest)."""
    result = deepcopy(document)
    for kind in KINDS:
        column = result[kind]["values"]["revenue"]
        column[:] = [int(value * shares[min(i, len(shares) - 1)]) for i, value in enumerate(column)]
    return result


class CorrectionTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.full = stored(WITH_Q4, YEARS)

    def heal(self, document, facts):
        before = deepcopy(document)
        updated, _, codes = history.heal(document, document["symbol"], CIK, bank.with_bank_revenue(facts), NOW)
        self.assertEqual(document, before)
        return updated or document, {target for target in codes if target.endswith("revenue")}

    def revenue(self, document):
        return [document[kind]["values"]["revenue"] for kind in KINDS]

    def test_every_fee_line_becomes_the_whole_revenue_with_its_mark_and_old_value(self):
        document = scaled(self.full, .1)
        for tag in (TAG, FEE):
            healed, codes = self.heal(document, fees(tag=tag))
            self.assertEqual((self.revenue(healed), codes), (self.revenue(self.full), set()))
            self.assertEqual({mark for kind in KINDS for mark in healed[kind][bank.COLUMN]}, {bank.CONCEPT})
            self.assertEqual(healed["secConcepts"]["revenue"], [bank.CONCEPT])
            noted = [r for r in healed["quality"]["revisions"] if r["kind"] == correction.KIND]
            self.assertEqual({(r["old"], r["new"], r["why"]) for r in noted if r["period"] == "quarterly"},
                             {(100_000_000, 1_000_000_000, "fee-line")})
            self.assertEqual(len(noted), len(healed["annual"]["end"]) + len(healed["quarterly"]["end"]))
            for kind in KINDS:          # nothing but the revenue moves
                for name, column in document[kind]["values"].items():
                    if name != "revenue":
                        self.assertEqual(healed[kind]["values"][name], column)
            self.assertEqual(self.heal(healed, fees(tag=tag)), (healed, set()))

    def test_the_old_values_outlive_later_refreshes(self):
        healed, _ = self.heal(scaled(self.full, .1), fees())
        noted = healed["quality"]["revisions"]
        fresh = [fin.revision("yahoo-differs", "quarterly", "2026-09-30", "revenue", i, i + 1, "2027-01-01") for i in range(80)]
        sections = fin.read_sections(healed)
        merged = fin.merge_revisions(noted, fresh, sections["annual"], sections["quarterly"], {})
        self.assertEqual([r for r in merged if r["kind"] == correction.KIND],
                         sorted(noted, key=lambda r: (r["period"], r["end"])))
        self.assertEqual(len(merged), len(noted) + fin.KEEP_REVISIONS)

    def test_a_new_quarter_never_brings_the_fee_line(self):
        healed, _ = self.heal(scaled(stored(WITH_Q4[:-1], YEARS), .1), fees())
        self.assertEqual((healed["quarterly"]["end"][-1], self.revenue(healed)), ("2026-09-30", self.revenue(self.full)))
        self.assertNotIn(FEE, str(sec_parse.extract_periods(bank.with_bank_revenue(fees(tag=FEE))).concepts))

    def test_contract_revenue_leaves_interest_out_even_when_it_is_most_of_it(self):
        """NTRS: 0.7 of the total under the contract tag is a fee line, under a total's tag it is another definition."""
        for tag, expected in ((FEE, self.revenue(self.full)), (TAG, self.revenue(scaled(self.full, .7)))):
            self.assertEqual(self.revenue(self.heal(scaled(self.full, .7), fees(.7, tag))[0]), expected)

    def test_a_gross_revenue_does_not_stay_between_the_sums(self):
        """NRIM: fee lines first, revenue gross of interest expense later."""
        document = scaled(self.full, .1, .1, .1, .1, .1, .1, 1.2)
        healed, _ = self.heal(document, lender())
        self.assertEqual(self.revenue(healed), self.revenue(self.full))
        self.assertEqual({r["why"] for r in healed["quality"]["revisions"]}, {"fee-line", "definition"})

    def test_a_period_without_both_lines_leaves_no_false_growth(self):
        facts, end = fees(), "2025-06-30"
        for tag in (bank.NET_INTEREST, bank.NONINTEREST):
            points = facts["facts"]["us-gaap"][tag]["units"]["USD"]
            points[:] = [p for p in points if p not in line(facts, tag, end)]
        healed, codes = self.heal(scaled(self.full, .1), facts)
        wanted = blank(blank(self.full, "quarterly", end, "revenue"), "quarterly", "2025-12-31", "revenue")   # the year less a gap
        self.assertEqual(self.revenue(healed), self.revenue(wanted))
        self.assertIn(f"q:{end}:revenue", codes)
        self.assertIn(("unproven", None), {(r["why"], r["new"]) for r in healed["quality"]["revisions"]})

    def test_one_stray_line_does_not_redefine_a_tagged_series(self):
        for rest, expected in ((1, 1_000_000_000), (1.2, None)):        # the total itself, or gross of interest expense
            document = scaled(self.full, rest)
            document["quarterly"]["values"]["revenue"][4] = 5_000_000
            healed, _ = self.heal(document, lender())
            wanted = deepcopy(document)
            wanted["quarterly"]["values"]["revenue"][4] = expected
            self.assertEqual(self.revenue(healed), self.revenue(wanted))

    def test_other_companies_and_other_totals_stay(self):
        document = scaled(self.full, .1)
        self.assertEqual(self.revenue(self.heal(self.full, fees(1))[0]), self.revenue(self.full))
        self.assertEqual(self.revenue(self.heal(document, fees(deposits=False))[0]), self.revenue(document))
        gross = scaled(self.full, 1.2)
        self.assertEqual(self.revenue(self.heal(gross, fees(1.2))[0]), self.revenue(gross))

    def test_the_sum_does_not_stand_a_year_from_another_definition(self):
        """ISTR: the neighbours agree, the quarter a year before is gross of interest expense."""
        document = blank(self.full, "quarterly", "2026-09-30", "revenue")
        document["quarterly"]["values"]["revenue"][-5] *= 1.2
        healed, _ = self.heal(document, lender())
        self.assertEqual(self.revenue(healed), self.revenue(document))


if __name__ == "__main__":
    unittest.main()
