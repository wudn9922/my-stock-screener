"""One filing's consolidated balance, never a short or long debt fragment."""
from copy import deepcopy
from datetime import date
import unittest

import _test_paths  # noqa: F401
import build_financials as fin
import sec_history_heal
import sec_parse
import sec_total_debt as debt
from test_sec_quarter_append import CIK, NOW, Q1, Q2, Q3, YEARS, company, stored

END, ACCN, FILED = "2026-09-30", f"{CIK}-26-000003", "2026-11-09"
DAY = date.fromisoformat(END)
M = 1_000_000


def add(facts, tag, val, *, unit="USD", **changes):
    row = {"end": END, "filed": FILED, "accn": ACCN, "form": "10-Q", "val": val} | changes
    facts["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"].setdefault(unit, []).append(row)


def case(tagged):
    facts = {"cik": int(CIK), "facts": {"us-gaap": {}}}
    for tag, value in tagged.items():
        add(facts, tag, value)
    return facts


class DebtProofTests(unittest.TestCase):
    def select(self, facts):
        return debt.Debts(facts).select(DAY, ("quarterly",))

    def test_total_is_used_instead_of_adding_its_subtotals_and_leases(self):
        facts = case({debt.TOTAL: 16_843*M, debt.CAPITAL_NONCURRENT: 16_434*M,
                      debt.CAPITAL_CURRENT: 409*M, debt.LONG: 23*M,
                      "FinanceLeaseLiability": 108*M, "OperatingLeaseLiability": 835*M})
        selected, why = self.select(facts)
        self.assertIsNone(why)
        self.assertEqual((selected.value, selected.tags), (16_843*M, (debt.TOTAL,)))

    def test_known_long_term_subtotal_plus_separate_short_borrowings(self):
        facts = case({debt.TOTAL: 64_997*M, debt.CAPITAL_NONCURRENT: 58_941*M,
                      debt.CAPITAL_CURRENT: 6056*M, debt.SHORT: 2499*M})
        self.assertEqual(self.select(facts), (None, "incomplete-filing-debt"))
        # Per the actual original 10-K, 64,997 is a long-term subtotal.
        f = case({})
        f["cik"] = 1551152
        for tag, value in ((debt.TOTAL, 64_997*M), (debt.CAPITAL_NONCURRENT, 58_941*M),
                           (debt.CAPITAL_CURRENT, 6056*M), (debt.SHORT, 2499*M)):
            add(f, tag, value, end="2025-12-31", form="10-K", filed="2026-02-20", accn="0001551152-26-000008")
        total, _ = debt.Debts(f).select(date(2025, 12, 31), ("annual",))
        self.assertEqual((total.value, total.tags), (67_496*M, (debt.TOTAL, debt.SHORT)))

    def test_combined_current_is_not_added_to_its_components(self):
        facts = case({debt.NONCURRENT: 900, debt.CURRENT: 103, debt.MATURITIES: 100, debt.SHORT: 3, debt.PAPER: 3})
        total, _ = self.select(facts)
        self.assertEqual((total.value, total.tags), (1003, (debt.NONCURRENT, debt.CURRENT)))
        facts["facts"]["us-gaap"].pop(debt.CURRENT)
        self.assertEqual(self.select(facts), (None, "incomplete-filing-debt"))
        add(facts, debt.TOTAL, 1003)
        total, _ = self.select(facts)
        self.assertEqual((total.value, total.tags), (1003, (debt.TOTAL,)))

    def test_rounded_short_term_alias_is_not_an_extra_balance(self):
        f = case({debt.CAPITAL_NONCURRENT: 55_219*M, debt.CAPITAL_CURRENT: 8944*M, debt.SHORT: 8945*M})
        total, _ = self.select(f)
        self.assertEqual(total.value, 64_164*M)

    def test_never_mix_accession_balance_day_currency_or_dimensions(self):
        for changes in ({"accn": f"{CIK}-26-000099"}, {"end": "2026-09-29"},
                        {"unit": "CAD"}, {"segment": "Subsidiary"}, {"start": "2026-07-01"}):
            with self.subTest(changes=changes):
                facts = case({debt.NONCURRENT: 900})
                add(facts, debt.CURRENT, 103, **changes)
                self.assertEqual(self.select(facts), (None, "incomplete-filing-debt"))

    def test_lone_borrowing_and_ambiguous_components_are_not_totals(self):
        for tags in ({debt.NONCURRENT: 900}, {debt.LONG: 900}, {debt.MATURITIES: 100},
                     {debt.CURRENT: 15, debt.NONCURRENT: 30, debt.LONG: 160},
                     {debt.NONCURRENT: 90, debt.MATURITIES: 10, "ConvertibleDebtNoncurrent": 15},
                     {debt.TOTAL: 50, debt.NONCURRENT: 900, debt.CURRENT: 100}):
            with self.subTest(tags=tags):
                self.assertEqual(self.select(case(tags)), (None, "incomplete-filing-debt"))

    def test_conflicting_filings_dont_bypass_the_unit_guard(self):
        facts = case({debt.TOTAL: 200})
        add(facts, debt.TOTAL, 200000, accn=f"{CIK}-26-000099", filed="2026-11-10")
        self.assertEqual(self.select(facts), (None, "conflicting-filing-balances"))

    def test_broker_insurer_and_bank_are_not_treated_as_commercial_debt(self):
        for sector in ({"SecuritiesLoanedGross": 1000}, {"LiabilityForFuturePolicyBenefits": 1000},
                       {"Deposits": 1000, "InterestExpenseDeposits": 15}):
            with self.subTest(sector=sector):
                facts = case({debt.NONCURRENT: 26, debt.CURRENT: 10} | sector)
                self.assertEqual(self.select(facts), (None, "financial-funding-basis"))
                add(facts, debt.TOTAL, 40)
                total, _ = self.select(facts)
                self.assertEqual((total.value, total.tags), (40, (debt.TOTAL,)))

    def test_repair_reviewed_same_filing_partial_then_never_revert(self):
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 23*M}], YEARS)
        f = company([Q1, Q2, {**Q3, debt.FIELD: 23*M}], YEARS)
        point = f["facts"]["us-gaap"][debt.NONCURRENT]["units"]["USD"][0]
        add(f, debt.TOTAL, 6_843*M, filed=point["filed"])
        d, today = debt.Debts(f), NOW.date().isoformat()
        original = deepcopy(doc)
        result = debt.repair_document(doc, d, CIK, today)
        self.assertEqual(doc, original)
        self.assertEqual(result["quarterly"]["values"][debt.FIELD][-1], 6_843*M)
        proof = result["quality"]["revisions"][0]
        self.assertEqual((proof["kind"], proof["old"], proof["new"], proof["accn"], proof["currency"]),
                         (debt.KIND, 23*M, 6_843*M, point["accn"], "USD"))
        self.assertEqual(proof["components"], {debt.TOTAL: 6_843*M})
        self.assertIn(debt.KIND, fin.PROVEN_KINDS)
        self.assertIsNone(debt.repair_document(result, d, CIK, today))
        self.assertEqual(debt.restore(doc, result)["quarterly"]["values"][debt.FIELD][-1], 6_843*M)
        self.assertIsNone(debt.restore(result))
        vendor = deepcopy(doc)
        vendor["quarterly"]["fieldSrc"] = [None, None, {debt.FIELD: "yahoo"}]
        self.assertIsNone(debt.repair_document(vendor, d, CIK, today))
        self.assertIsNone(debt.restore(vendor, result))
        self.assertIsNone(debt.repair_document(doc, d, "0000000001", today))

    def test_alternate_lease_scope_alone_does_not_allow_an_overwrite(self):
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 900*M}], YEARS)
        f = company([Q1, Q2, {**Q3, debt.FIELD: 900*M}], YEARS)
        point = f["facts"]["us-gaap"][debt.NONCURRENT]["units"]["USD"][0]
        add(f, debt.TOTAL, 1000*M, filed=point["filed"])
        add(f, "FinanceLeaseLiability", 100*M, filed=point["filed"])
        changes, reasons = debt.audit(doc, debt.Debts(f), CIK, NOW.date().isoformat())
        self.assertEqual(changes, [])
        self.assertIn(("quarterly", END, "lease-scope-difference"), reasons)

    def test_incomplete_proven_partial_is_null_with_its_receipt(self):
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 1_716_000}], YEARS)
        f = company([Q1, Q2, {**Q3, debt.FIELD: 1_716_000}], YEARS)
        original = f["facts"]["us-gaap"][debt.NONCURRENT]["units"]["USD"][0]
        add(f, debt.LONG, 36_869_000, filed=original["filed"])
        d = debt.Debts(f)
        fixed = debt.repair_document(doc, d, CIK, NOW.date().isoformat())
        self.assertIsNone(fixed["quarterly"]["values"][debt.FIELD][-1])
        self.assertEqual(fixed["quarterly"][debt.NOTE][-1], "partial-without-complete-total")
        self.assertTrue(fin.refuted(fixed, "quarterly", END, debt.FIELD, 1_716_000))
        self.assertIsNone(debt.repair_document(fixed, d, CIK, NOW.date().isoformat()))
        self.assertIsNone(debt.restore(doc, fixed)["quarterly"]["values"][debt.FIELD][-1])

    def test_rotation_heal_carries_proof_and_no_new_partial_occurs(self):
        q3 = {**Q3, debt.FIELD: 23*M}
        doc = stored([Q1, Q2, q3], YEARS)
        f = company([Q1, Q2, q3], YEARS)
        original = f["facts"]["us-gaap"][debt.NONCURRENT]["units"]["USD"][0]
        add(f, debt.TOTAL, 800*M, filed=original["filed"])
        parsed = sec_parse.extract_periods(f)
        row = next(r for r in parsed.quarterly if r["end"] == END)
        self.assertEqual(row["values"][debt.FIELD], 800*M)
        fixed, why, _ = sec_history_heal.heal(doc, "TEST", CIK, f, NOW)
        self.assertEqual(why, "no-newer-quarter")
        self.assertEqual(fixed["quarterly"]["values"][debt.FIELD][-1], 800*M)
        self.assertEqual(fixed["quality"]["revisions"][-1]["accn"], ACCN)
        self.assertIsNone(sec_history_heal.heal(fixed, "TEST", CIK, f, NOW)[0])
