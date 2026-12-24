"""Bank revenue that no filing states: net interest income + noninterest income of one filing, never mixed with another definition."""
from copy import deepcopy
from datetime import date, timedelta
import unittest
from unittest.mock import patch

import _test_paths  # noqa: F401
import sec_bank_revenue as bank
import sec_history_heal as history
import sec_merge
import sec_parse
from test_sec_history_heal import FILED, ROWS, WITH_Q4, YEARS
from test_sec_quarter_append import CIK, NOW, TAGS, company, stored

TAG = TAGS["revenue"]


def lender(quarters=FILED, years=YEARS, deposits=True, keep=lambda point: False):
    """company() whose revenue is filed as two lines; keep: the revenue facts it also tags as a total."""
    facts = company(quarters, years)
    gaap = facts["facts"]["us-gaap"]
    points = gaap.pop(TAG)["units"]["USD"]
    for tag, share in ((bank.NET_INTEREST, .75), (bank.NONINTEREST, .25)):
        gaap[tag] = {"units": {"USD": [{**p, "val": p["val"] * share} for p in points]}}
    if deposits:
        gaap[bank.DEPOSITS] = {"units": {"USD": []}}
    if any(map(keep, points)):
        gaap[TAG] = {"units": {"USD": [p for p in points if keep(p)]}}
    return facts


def without_revenue(document, *kept):
    """The stored file with only these revenue cells ((kind, end))."""
    result = deepcopy(document)
    for kind in ("annual", "quarterly"):
        column = result[kind]["values"]["revenue"]
        for i, end in enumerate(result[kind]["end"]):
            if (kind, end) not in kept:
                column[i] = None
    return result


def line(facts, tag, end, days=100):
    return [p for p in facts["facts"]["us-gaap"][tag]["units"]["USD"] if p["end"] == end
            and (date.fromisoformat(end) - date.fromisoformat(p["start"])).days < days]


class ExtractionTests(unittest.TestCase):
    def extract(self, facts):
        return sec_parse.extract_periods(bank.with_bank_revenue(facts))

    def test_the_sum_of_one_filing_is_the_revenue_and_q4_is_derived_from_it(self):
        full, parsed = stored(WITH_Q4, YEARS), self.extract(lender())
        for kind in ("annual", "quarterly"):
            rows = getattr(parsed, kind)
            self.assertEqual([r["values"]["revenue"] for r in rows], full[kind]["values"]["revenue"])
            self.assertEqual({r["extra"][bank.COLUMN] for r in rows}, {bank.CONCEPT})
        self.assertEqual([r["extra"][sec_parse.DERIVED] for r in parsed.quarterly[3:5]], [1, None])
        self.assertIn("q4-derived", parsed.period_issues["quarterly", "2024-12-31"])
        self.assertEqual(parsed.concepts["revenue"], [bank.CONCEPT])

    def test_only_lenders_with_both_lines_in_one_filing(self):
        for facts in (None, {}, {"facts": None}, company(FILED, YEARS), lender(deposits=False)):
            self.assertIs(bank.with_bank_revenue(facts), facts)
        once = bank.with_bank_revenue(lender())
        self.assertIs(bank.with_bank_revenue(once), once)
        facts = lender()
        line(facts, bank.NONINTEREST, "2025-06-30")[0]["accn"] = "another"      # a line of another filing
        line(facts, bank.NONINTEREST, "2025-09-30")[0]["start"] = "2025-06-20"  # ... or of another period
        found = {r["end"]: r["values"].get("revenue") for r in self.extract(facts).quarterly}
        self.assertEqual([found[end] for end in ("2025-06-30", "2025-09-30", "2025-12-31")], [None] * 3)
        self.assertIsNotNone(found["2025-03-31"])

    def test_the_line_after_the_provision_is_never_used(self):
        facts = lender()
        gaap = facts["facts"]["us-gaap"]
        gaap["InterestIncomeExpenseAfterProvisionForLoanLoss"] = gaap.pop(bank.NET_INTEREST)
        self.assertIs(bank.with_bank_revenue(facts), facts)

    def test_a_tagged_total_stays_and_the_sum_only_continues_the_same_definition(self):
        def early(point):
            return point["end"] <= "2025-03-31" and point["form"] == "10-Q"

        full, parsed = stored(WITH_Q4, YEARS), self.extract(lender(keep=early))
        self.assertEqual([r["values"]["revenue"] for r in parsed.quarterly], full["quarterly"]["values"]["revenue"])
        self.assertEqual(parsed.period_concepts["quarterly", "2025-03-31"]["revenue"], [TAG])
        self.assertEqual(parsed.period_concepts["quarterly", "2025-06-30"]["revenue"], [bank.CONCEPT])
        for factor in (1.1, .2):        # gross of interest expense; the fee line alone
            facts = lender(keep=early)
            for point in facts["facts"]["us-gaap"][TAG]["units"]["USD"]:
                point["val"] *= factor
            found = {r["end"]: r["values"].get("revenue") for r in self.extract(facts).quarterly}
            self.assertIsNotNone(found["2025-03-31"])
            self.assertEqual({found[end] for end in found if end > "2025-03-31"}, {None})

    def test_a_loss_is_no_revenue(self):
        facts = lender()
        line(facts, bank.NONINTEREST, "2025-06-30")[0]["val"] = -5e12
        found = {r["end"]: r for r in self.extract(facts).quarterly}["2025-06-30"]
        self.assertNotIn("revenue", found["values"])
        self.assertFalse(bank.computed(found))

    def test_one_later_filing_is_never_a_restatement_of_a_stored_total(self):
        facts = bank.with_bank_revenue(lender())
        document = stored(WITH_Q4, YEARS)
        document["annual"]["values"]["revenue"][0] *= 1.5
        parsed = sec_parse.extract_periods(facts, None, prefer_latest_filing=True, current=document)
        self.assertEqual(parsed.annual[0]["values"]["revenue"], document["annual"]["values"]["revenue"][0])

    def test_a_seed_keeps_a_stored_revenue_and_does_not_stand_beside_another_definition(self):
        parsed = self.extract(lender())
        document = without_revenue(stored(WITH_Q4, YEARS), ("annual", "2025-12-31"))
        same, _ = sec_merge.merge_into_document(document, parsed, "TEST", NOW)
        self.assertEqual(same["annual"]["values"]["revenue"], stored(WITH_Q4, YEARS)["annual"]["values"]["revenue"])
        self.assertEqual(same["annual"][bank.COLUMN], [bank.CONCEPT, None])
        document["annual"]["src"][1] = "yahoo"
        document["annual"]["values"]["revenue"][1] *= .8
        other, _ = sec_merge.merge_into_document(document, parsed, "TEST", NOW)
        self.assertEqual(other["annual"]["values"]["revenue"], [None, document["annual"]["values"]["revenue"][1]])
        self.assertEqual(other["annual"]["fieldSrc"][1], {"revenue": "yahoo"})


class HealTests(unittest.TestCase):
    def setUp(self):        # the synthetic company files no cash flow statement
        watched = patch.object(history, "WATCHED", tuple(n for n in history.WATCHED if n != "operatingCashFlow"))
        watched.start()
        self.addCleanup(watched.stop)
        self.full = stored(WITH_Q4, YEARS)

    def heal(self, document, facts):
        updated, reason, codes = history.heal(document, "TEST", CIK, bank.with_bank_revenue(facts), NOW)
        return updated or document, reason, codes

    def test_every_empty_revenue_is_filled_marked_and_no_gap(self):
        empty = without_revenue(self.full)
        self.assertTrue(any(target.endswith(":revenue") for target in history.gaps(empty)))
        healed, _, codes = self.heal(empty, lender())
        self.assertEqual(codes, {})
        for kind in ("annual", "quarterly"):
            self.assertEqual(healed[kind]["values"], self.full[kind]["values"])
            self.assertEqual(set(healed[kind][bank.COLUMN]), {bank.CONCEPT})
        self.assertEqual(healed["secConcepts"]["revenue"], [bank.CONCEPT])
        self.assertIsNone(history.heal(healed, "TEST", CIK, bank.with_bank_revenue(lender()), NOW)[0])

    def test_a_bank_with_one_line_stays_components_only(self):
        facts = lender()
        del facts["facts"]["us-gaap"][bank.NONINTEREST]
        document = without_revenue(self.full)
        healed, _, codes = self.heal(document, facts)
        self.assertEqual(healed, document)
        self.assertEqual(codes, {"q:*:revenue": "components-only", "a:*:revenue": "components-only"})

    def test_a_stored_revenue_of_another_definition_keeps_the_gap(self):
        document = without_revenue(self.full, ("annual", "2024-12-31"))
        document["annual"]["values"]["revenue"][0] *= 1.1       # gross of interest expense
        healed, _, codes = self.heal(document, lender())
        self.assertEqual(healed["annual"]["values"]["revenue"], document["annual"]["values"]["revenue"])
        self.assertEqual(codes["a:2025-12-31:revenue"], "components-only")
        # its own quarters would not add up to it; those of the year without a stored figure stand alone
        self.assertEqual(healed["quarterly"]["values"]["revenue"][:4], [None] * 4)
        self.assertEqual(healed["quarterly"]["values"]["revenue"][4:], self.full["quarterly"]["values"]["revenue"][4:])

    def test_a_fee_line_never_fills_a_gap_as_the_revenue(self):
        """GBCI: only 29M of the 330M is tagged as revenue, and the stored history follows that tag."""
        facts, document = lender(keep=lambda point: True), deepcopy(self.full)
        for point in facts["facts"]["us-gaap"][TAG]["units"]["USD"]:
            point["val"] /= 10
        for kind in ("annual", "quarterly"):
            document[kind]["values"]["revenue"] = [value / 10 for value in document[kind]["values"]["revenue"]]
        document["quarterly"]["values"]["revenue"][-1] = None
        healed, _, codes = self.heal(document, facts)
        self.assertEqual(healed["quarterly"]["values"]["revenue"], document["quarterly"]["values"]["revenue"])
        self.assertEqual(codes, {f"q:{ROWS[-1]['end']}:revenue": "components-only"})

    def test_new_quarters_and_missing_ones_follow_with_the_same_mark(self):
        end = "2025-06-30"
        cut = stored([row for row in WITH_Q4[:-2] if row["end"] != end], YEARS)
        healed, _, codes = self.heal(self.heal(without_revenue(cut), lender(FILED[:-2]))[0], lender())
        self.assertEqual((healed["quarterly"]["end"], codes), (self.full["quarterly"]["end"], {}))
        self.assertEqual(healed["quarterly"]["values"]["revenue"], self.full["quarterly"]["values"]["revenue"])
        self.assertEqual(set(healed["quarterly"][bank.COLUMN]), {bank.CONCEPT})

    def test_lines_that_cannot_be_proven_do_not_cost_the_quarter(self):
        facts = lender()
        for tag in (bank.NET_INTEREST, bank.NONINTEREST):       # both lines of the last quarter only from a later filing
            line(facts, tag, ROWS[-1]["end"])[0]["accn"] = f"{CIK}-26-000999"
        healed, _, _ = self.heal(without_revenue(stored(WITH_Q4[:-1], YEARS)), facts)
        self.assertEqual(healed["quarterly"]["end"][-1], ROWS[-1]["end"])
        self.assertEqual(healed["quarterly"]["values"]["netIncome"][-1], ROWS[-1]["netIncome"])

    def test_a_revenue_gap_checked_before_the_rule_is_asked_again(self):
        document, today = without_revenue(self.full), NOW.date()
        old = {"on": today.isoformat(), "gaps": {"components-only": history.gaps(document)}}
        self.assertTrue(history.due(document, old, today))
        new = history.gap_entry(document, dict.fromkeys(history.gaps(document), "components-only"), today)
        self.assertFalse(history.due(document, new, today + timedelta(days=30)))
        self.assertNotIn("revenueRules", history.gap_entry(self.full, {}, today))


if __name__ == "__main__":
    unittest.main()
