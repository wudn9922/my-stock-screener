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

    def approximate(self, tags, **changes):
        facts = case(tags)
        for tag, value in changes.items():
            add(facts, tag, value, accn=f"{CIK}-26-000099", filed="2026-11-12")
        total = debt.Debts(facts).approximate(DAY, ("annual", "quarterly"))
        return total and (total.value, total.tags)

    def test_a_new_period_keeps_the_filed_lines_when_no_larger_borrowing_contradicts_them(self):
        # AMZN, 10-Q of 2026-09-30: the gross amount of the notes is not another debt.
        self.assertEqual(self.approximate({debt.NONCURRENT: 173_125*M, debt.MATURITIES: 6827*M, debt.SHORT: 380*M,
                                           debt.LONG: 180_887*M}),
                         (180_332*M, (debt.NONCURRENT, debt.MATURITIES, debt.SHORT)))
        # JNJ and GAP: no line for what is due within a year. A filed zero is a filed zero (AEO).
        self.assertEqual(self.approximate({debt.NONCURRENT: 35_799*M, debt.SHORT: 8852*M}),
                         (44_651*M, (debt.NONCURRENT, debt.SHORT)))
        self.assertEqual(self.approximate({debt.NONCURRENT: 1493*M}), (1493*M, (debt.NONCURRENT,)))
        self.assertEqual(self.approximate({debt.LONG: 0}), (0, (debt.LONG,)))
        # DVN: the same current line under two names is counted once.
        self.assertEqual(self.approximate({debt.NONCURRENT: 9814*M, debt.MATURITIES: 822*M, debt.SHORT: 822*M,
                                           debt.LONG: 10_636*M}), (10_636*M, (debt.NONCURRENT, debt.MATURITIES)))

    def test_filed_lines_refuted_by_a_larger_borrowing_stay_empty(self):
        for tags in ({debt.NONCURRENT: 1.716*M, debt.LONG: 152.395*M},                          # RKLB
                     {debt.LONG: 23*M, debt.TOTAL: 16_843*M},                                   # MAR
                     {debt.NONCURRENT: 231.889*M, "ConvertibleDebtNoncurrent": 1467.377*M},     # KNX
                     {debt.MATURITIES: 100*M}, {debt.CURRENT: 15*M},                            # a current part alone
                     {debt.LONG: 85*M, "OperatingLeaseLiability": 85*M},
                     {debt.LONG: 2660*M, debt.SHORT: 19_480*M, "SecuritiesLoanedGross": 1*M}):  # HOOD: collateral
            with self.subTest(tags=tags):
                self.assertIsNone(self.approximate(tags))
        # ... also when only another filing of the same day names it
        self.assertIsNone(self.approximate({debt.LONG: 23*M, debt.SHORT: 1*M}, **{debt.TOTAL: 6843*M}))

    def test_parser_marks_the_approximate_balance(self):
        facts = company([Q1, Q2, {**Q3, debt.FIELD: 900*M}], YEARS)
        parsed = sec_parse.extract_periods(facts)
        self.assertEqual(parsed.quarterly[-1]["values"][debt.FIELD], 900*M)
        self.assertIn("debt-approx", parsed.period_issues["quarterly", parsed.quarterly[-1]["end"]])
        self.assertIsNone(parsed.quarterly[-1]["extra"].get(debt.NOTE))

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
        self.assertEqual(proof["previousComponents"], {debt.NONCURRENT: 23*M})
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

    def test_operating_lease_tag_alias_cannot_refute_true_zero_utmd(self):
        # UTMD, 2025 10-K: no borrowings; the face of the statement says
        # operating lease 225,000, its lease table rounds to 226,000.
        # https://www.sec.gov/Archives/edgar/data/706698/000109690626000395/utmd-20251231_10k.htm
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 0}], YEARS)
        f = case({debt.LONG: 0, debt.CURRENT: 0, debt.CAPITAL_NONCURRENT: 225_000,
                  "OperatingLeaseLiability": 286_000, "OperatingLeaseLiabilityCurrent": 60_000,
                  "OperatingLeaseLiabilityNoncurrent": 226_000})
        self.assertEqual(self.select(f), (None, "incomplete-filing-debt"))
        changed, held = debt.audit(doc, debt.Debts(f), CIK, NOW.date().isoformat())
        self.assertEqual(changed, [])
        self.assertIn(("quarterly", END, "lease-scope-difference"), held)
        self.assertEqual(doc["quarterly"]["values"][debt.FIELD][-1], 0)

    def test_coincident_lease_and_actual_borrowing_tags_are_not_net_or_added(self):
        # The source can have distinct obligations of equal dollar value.
        # Without proof of scope, do not infer that they are the same item.
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 540*M}], YEARS)
        f = case({debt.NONCURRENT: 500*M, debt.CURRENT: 40*M, "OperatingLeaseLiability": 540*M})
        self.assertEqual(self.select(f), (None, "incomplete-filing-debt"))
        self.assertIsNone(debt.repair_document(doc, debt.Debts(f), CIK, NOW.date().isoformat()))
        self.assertEqual(doc["quarterly"]["values"][debt.FIELD][-1], 540*M)
        clean = case({debt.NONCURRENT: 500*M, debt.CURRENT: 40*M, "OperatingLeaseLiability": 200*M})
        self.assertEqual(self.select(clean)[0].value, 540*M)

    def test_finance_only_balance_cannot_replace_zero_or_prove_a_positive_subtotal_wrong(self):
        today = NOW.date().isoformat()
        cases = (
            (0, {debt.LONG: 0, debt.TOTAL: 250*M, "FinanceLeaseLiability": 250*M}),
            (30*M, {debt.NONCURRENT: 30*M, debt.TOTAL: 280*M, "FinanceLeaseLiability": 250*M}),
            (3_856_000, {debt.LONG: 3_856_000, debt.CAPITAL_NONCURRENT: 9_841_000,
                         debt.CAPITAL_CURRENT: 3_575_000, "FinanceLeaseLiability": 9_560_000}),
        )
        for old, facts in cases:
            with self.subTest(old=old):
                doc = stored([Q1, Q2, {**Q3, debt.FIELD: old}], YEARS)
                self.assertIsNone(debt.repair_document(doc, debt.Debts(case(facts)), CIK, today))
                self.assertEqual(doc["quarterly"]["values"][debt.FIELD][-1], old)

    def test_a_filed_gross_total_does_not_refute_a_complete_net_balance_acm(self):
        # AECOM 2025: gross total 2,743.7M before issuance costs; the
        # balance sheet's net split is current 66.3M plus noncurrent 2,647.22M.
        # https://www.sec.gov/Archives/edgar/data/868857/000086885726000008/aecom2025_arx10k.pdf
        old = 2_713_520_000
        f = case({debt.TOTAL: 2_743_700_000, debt.CAPITAL_NONCURRENT: 2_647_220_000, debt.CURRENT: 66_300_000,
                  debt.CAPITAL_CURRENT: 62_217_000, debt.SHORT: 4_069_000, "FinanceLeaseLiabilityCurrent": 31_900_000})
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: old}], YEARS)
        self.assertEqual(self.select(f), (None, "incomplete-filing-debt"))
        self.assertIsNone(debt.repair_document(doc, debt.Debts(f), CIK, NOW.date().isoformat()))
        self.assertEqual(doc["quarterly"]["values"][debt.FIELD][-1], old)

    def test_even_a_large_ambiguous_face_value_cannot_clear_complete_carrying_balance(self):
        # The larger number could report principal on different measurement;
        # the existing balance can already include all current/noncurrent debt.
        old = 500*M
        facts = case({debt.NONCURRENT: 450*M, debt.CURRENT: 50*M, debt.LONG: 1_400*M})
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: old}], YEARS)
        self.assertIsNone(debt.repair_document(doc, debt.Debts(facts), CIK, NOW.date().isoformat()))
        self.assertEqual(doc["quarterly"]["values"][debt.FIELD][-1], old)

    def test_debtor_in_possession_debt_and_prepetition_subtotal_are_not_the_total_pcg(self):
        # PG&E 2019, Note 5: 22,176M subject to compromise is not all
        # debt; the face of the balance sheet separately reports 1,500M DIP.
        # https://www.sec.gov/Archives/edgar/data/75488/000100498020000009/pcg-20191231.htm
        facts = case({debt.NONCURRENT: 22_176*M, debt.MATURITIES: 0,
                      "LiabilitiesSubjectToCompromise": 50_546*M,
                      "DebtorInPossessionFinancingBorrowingsOutstanding": 1_500*M})
        self.assertEqual(self.select(facts), (None, "reorganization-debt-basis"))
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 0}], YEARS)
        delta, held = debt.audit(doc, debt.Debts(facts), CIK, NOW.date().isoformat())
        self.assertEqual(delta, [])
        self.assertIn(("quarterly", END, "reorganization-debt-basis"), held)

    def test_regular_financial_statement_cannot_reinterpret_stored_zero(self):
        f = case({debt.NONCURRENT: 100*M, debt.MATURITIES: 0})
        self.assertEqual(self.select(f)[0].value, 100*M)
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 0}], YEARS)
        delta, held = debt.audit(doc, debt.Debts(f), CIK, NOW.date().isoformat())
        self.assertEqual(delta, [])
        self.assertIn(("quarterly", END, "zero-scope-unverified"), held)

    def test_history_review_does_not_fill_previously_empty_cells_or_rewrite_a_financial_issuer(self):
        today = NOW.date().isoformat()
        facts = {debt.TOTAL: 400*M, debt.NONCURRENT: 30*M}
        empty = stored([Q1, Q2, {**Q3, debt.FIELD: None}], YEARS)
        self.assertIsNotNone(self.select(case(facts))[0])
        self.assertIsNone(debt.repair_document(empty, debt.Debts(case(facts)), CIK, today))
        banks = case(facts | {"Deposits": 600*M, "InterestExpenseDeposits": 20*M})
        original = stored([Q1, Q2, {**Q3, debt.FIELD: 30*M}], YEARS)
        changes, reasons = debt.audit(original, debt.Debts(banks), CIK, today)
        self.assertEqual(changes, [])
        self.assertIn(("quarterly", END, "financial-funding-basis"), reasons)

    def test_incomplete_proven_partial_is_null_with_its_receipt(self):
        doc = stored([Q1, Q2, {**Q3, debt.FIELD: 1_716_000}], YEARS)
        f = company([Q1, Q2, {**Q3, debt.FIELD: 1_716_000}], YEARS)
        original = f["facts"]["us-gaap"][debt.NONCURRENT]["units"]["USD"][0]
        add(f, debt.LONG, 36_869_000, filed=original["filed"])
        d = debt.Debts(f)
        fixed = debt.repair_document(doc, d, CIK, NOW.date().isoformat())
        self.assertIsNone(fixed["quarterly"]["values"][debt.FIELD][-1])
        self.assertEqual(fixed["quarterly"][debt.NOTE][-1], "partial-without-complete-total")
        proof = fixed["quality"]["revisions"][-1]
        self.assertEqual(proof["previousComponents"], {debt.NONCURRENT: 1_716_000})
        self.assertEqual(proof["components"], {debt.LONG: 36_869_000})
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
