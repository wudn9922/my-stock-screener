"""Consolidated US GAAP debt carrying amounts from one balance-sheet instant and filing.

Do not add operating leases (or a separately tagged finance lease a second time).
Finance/capital leases are included when already classified with borrowings in a
filed total or in the filed current/noncurrent debt lines. A bank/insurer/broker's
funding is a different definition, not a commercial company's two-line total.
"""
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
import math
import re

import build_financials as fin

FIELD = "totalDebt"
KIND = "filed-debt-total"
NOTE = "totalDebtReview"
TOTAL = "DebtAndCapitalLeaseObligations"
LONG = "LongTermDebt"
NONCURRENT = "LongTermDebtNoncurrent"
CURRENT = "DebtCurrent"
MATURITIES = "LongTermDebtCurrent"
SHORT = "ShortTermBorrowings"
PAPER = "CommercialPaper"
CAPITAL_NONCURRENT = "LongTermDebtAndCapitalLeaseObligations"
CAPITAL_CURRENT = "LongTermDebtAndCapitalLeaseObligationsCurrent"
# These can be separate lines or subsets, so their presence alone does not
# authorize adding them to an amount selected from standard borrowing tags.
OTHER_CURRENT = ("NotesPayableCurrent", "ConvertibleDebtCurrent", "LoansPayableCurrent")
OTHER_NONCURRENT = ("NotesPayableNoncurrent", "ConvertibleDebtNoncurrent", "LoansPayableNoncurrent")
DEBT_TAGS = (TOTAL, NONCURRENT, LONG, CURRENT, MATURITIES, SHORT, CAPITAL_NONCURRENT, CAPITAL_CURRENT,
             PAPER, *OTHER_CURRENT, *OTHER_NONCURRENT)
BOUNDS = ("Assets", "Liabilities", "LiabilitiesCurrent")
FINANCE_LEASES = (("FinanceLeaseLiability", "FinanceLeaseLiabilityCurrent", "FinanceLeaseLiabilityNoncurrent"),
                  ("CapitalLeaseObligations", "CapitalLeaseObligationsCurrent", "CapitalLeaseObligationsNoncurrent"))
OPERATING_LEASES = (("OperatingLeaseLiability", "OperatingLeaseLiabilityCurrent", "OperatingLeaseLiabilityNoncurrent"),)
REORGANIZATION_TAGS = ("DebtorInPossessionFinancingBorrowingsOutstanding", "LiabilitiesSubjectToCompromise",
                       "LiabilitiesSubjectToCompromiseDebtAndAccruedInterest")
# Only an independently tagged borrowing can refute an existing value when
# a complete total cannot be proved. A debt-and-lease subtotal cannot do it.
BORROWING_TAGS = (LONG, NONCURRENT, CURRENT, MATURITIES, SHORT, PAPER, *OTHER_CURRENT, *OTHER_NONCURRENT)
NONCURRENT_BORROWING_TAGS = (LONG, NONCURRENT, *OTHER_NONCURRENT)
ANNUAL = frozenset(("10-K", "10-K/A", "10-KT", "10-KT/A"))
QUARTERLY = frozenset(("10-Q", "10-Q/A"))
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")

# A gross amount in the notes may exceed the carrying amount by the issuance costs or a
# convertible's discount. Beyond this ratio another borrowing is missing from the sum.
GROSS_ALLOWANCE = 1.1

# In these three original balance sheets, LongTermDebt is the *separate*
# "Convertible senior notes, net" line, not a parent of LongTermDebtNoncurrent
# ("Long-term borrowings, net"). No short-term borrowings are shown; the 10-K
# explicitly shows zero current maturities. Keep the separately reported
# lease lines outside these borrowings, as with other disaggregated issuers.
# These are reviewed combinations of disjoint consolidated balance-sheet
# lines, never carried to another issuer, instant or filing.
# https://www.sec.gov/Archives/edgar/data/1819994/000181999426000013/rklb-20251231.htm
# https://www.sec.gov/Archives/edgar/data/1819994/000181999426000028/rklb-20260331.htm
# https://www.sec.gov/Archives/edgar/data/1819994/000181999426000062/rklb-20260630.htm
REVIEWED_DISJOINT = {
    ("0001819994", "2025-12-31", "0001819994-26-000013"): (LONG, NONCURRENT, MATURITIES),
    ("0001819994", "2026-03-31", "0001819994-26-000028"): (LONG, NONCURRENT),
    ("0001819994", "2026-06-30", "0001819994-26-000062"): (LONG, NONCURRENT),
    # The balance sheet separates commercial paper from the term debt maturities.
    # https://www.sec.gov/Archives/edgar/data/320193/000032019325000073/aapl-20250628.htm
    # https://www.sec.gov/Archives/edgar/data/320193/000032019326000020/aapl-20260627.htm
    ("0000320193", "2025-06-28", "0000320193-25-000073"): (NONCURRENT, MATURITIES, PAPER),
    ("0000320193", "2026-06-27", "0000320193-26-000020"): (NONCURRENT, MATURITIES, PAPER),
    # The omnibus tag is scoped to LT debt plus finance leases in these instances.
    # https://www.sec.gov/Archives/edgar/data/354950/000162828026019436/hd-20260201.htm
    # https://www.sec.gov/Archives/edgar/data/1551152/000155115226000008/abbv-20251231.htm
    ("0000354950", "2026-02-01", "0001628280-26-019436"): (TOTAL, PAPER),
    ("0001551152", "2025-12-31", "0001551152-26-000008"): (TOTAL, SHORT),
}

INSURANCE_TAGS = ("LiabilityForFuturePolicyBenefits", "PolicyholderBenefitsAndClaimsIncurredNet",
                  "LiabilityForFuturePolicyBenefitsLife", "LiabilityForUnpaidClaimsAndClaimsAdjustmentExpense")
BROKER_TAGS = ("PayablesToBrokerDealersAndClearingOrganizations", "SecuritiesLoanedGross",
               "SecuritiesLoanedCollateralRightToReclaimCash", "SecuritiesBorrowedLiability")


FUNDING_INDUSTRIES = frozenset({
    "major banks", "commercial banks", "banks", "savings institutions",
    "investment bankers/brokers/service", "life insurance", "property-casualty insurers",
    "accident &health insurance", "specialty insurers", "insurance",
})
FINANCIAL = "atlasSeparateFundingBasis"


def market_funding_basis(universe):
    """Use the existing inventory alongside recognizable companyfacts templates."""
    fields = universe.get("fields") or []
    if "symbol" not in fields or "industry" not in fields:
        return set()
    sym, industry = fields.index("symbol"), fields.index("industry")
    rows = (universe.get("markets", {}).get("US") or {}).get("rows") or ()
    return {fin.financials_key(row[sym]) for row in rows if isinstance(row, list)
            and len(row) > max(sym, industry) and isinstance(row[sym], str)
            and isinstance(row[industry], str) and row[industry].strip().lower() in FUNDING_INDUSTRIES}


def financial_scope(gaap, sic=None):
    """Recognize funding statements; a missing operating-income line is not proof of sector."""
    if isinstance(sic, str) and (sic.startswith(("60", "63")) or sic in {"6211", "6712"}):
        return True
    return bool(("Deposits" in gaap and ("InterestExpenseDeposits" in gaap or "InterestIncomeExpenseNet" in gaap))
                or any(tag in gaap for tag in (*INSURANCE_TAGS, *BROKER_TAGS)))


def close(left, right):
    # Alias/superset arithmetic may be rounded in the same filing. This
    # allowance is never used to decide that a stored number equals a subline.
    return abs(left - right) <= max(1, abs(left) * .001, abs(right) * .001)


def lease_amounts(parts, groups):
    amounts = set()
    for total, current, noncurrent in groups:
        c, nc = parts.get(current, 0), parts.get(noncurrent, 0)
        amounts.update((parts.get(total, 0), c, nc, c + nc))
    return amounts - {0}


def lease_match(amount, amounts):
    # One rounding tick in statements stated in thousands (UTMD's face
    # and its operating-lease footnote differ by 1,000 USD). Numerically
    # coincident tags are *ambiguous*, not proof of the underlying obligation.
    return amount > 0 and any(abs(amount - lease) <= 1_000 or close(amount, lease) for lease in amounts)


def operating_alias(amount, parts):
    return lease_match(amount, lease_amounts(parts, OPERATING_LEASES))


def has_operating_alias(filings):
    return any(f.parts.get(tag, 0) > 0 and operating_alias(f.parts[tag], f.parts)
               for f in filings for tag in DEBT_TAGS)


def lease_difference(old, new, parts):
    # Compare both the adjustment and the resulting filed balance at its
    # reported precision. A rounded gross/net difference is not evidence
    # that the stored balance omitted a borrowing.
    amounts = lease_amounts(parts, (*FINANCE_LEASES, *OPERATING_LEASES))
    return new > old and (lease_match(new - old, amounts) or any(close(old + lease, new) for lease in amounts))


def known_carrying_balance(value, parts):
    """Could the stored figure already be a complete carrying balance?"""
    current = parts.get(CURRENT)
    if current is None or any(parts.get(tag, 0) > current and not close(parts[tag], current)
                              for tag in (MATURITIES, CAPITAL_CURRENT, SHORT, PAPER, *OTHER_CURRENT)):
        return False
    return any(tag in parts and value == parts[tag] + current for tag in (NONCURRENT, CAPITAL_NONCURRENT))


@dataclass(frozen=True)
class Filing:
    end: str
    filed: str
    accession: str
    form: str
    parts: dict
    reorganization: bool = False

    def receipt(self, tags):
        return dict(accn=self.accession, filed=self.filed, form=self.form, secEnd=self.end,
                    currency="USD", components={tag: self.parts[tag] for tag in tags})


@dataclass(frozen=True)
class Total:
    filing: Filing
    tags: tuple
    method: str

    @property
    def value(self):
        return fin.clean_value(sum(self.filing.parts[tag] for tag in self.tags))

    def legacy_components(self, amount):
        """Exact tag/value proof of the stored subtotal, not an arbitrary combination."""
        parts = self.filing.parts
        for tag in DEBT_TAGS:
            if tag != TOTAL and parts.get(tag) == amount:
                return {tag: parts[tag]}
        for noncurrent in (NONCURRENT, CAPITAL_NONCURRENT, LONG):
            if noncurrent not in parts:
                continue
            if noncurrent == LONG:
                candidates = (noncurrent, SHORT)
            elif CURRENT in parts:
                candidates = (noncurrent, CURRENT)
            else:
                maturity = CAPITAL_CURRENT if noncurrent == CAPITAL_NONCURRENT and MATURITIES not in parts else MATURITIES
                candidates = (noncurrent, maturity, SHORT)
            recognized = {tag: parts[tag] for tag in candidates if tag in parts}
            if sum(recognized.values()) == amount:
                return recognized
        return None


def full_total(filing, cik):
    p = filing.parts
    short_tag = SHORT if SHORT in p else PAPER if PAPER in p else None
    short = p.get(short_tag, 0)
    if short_tag == SHORT and PAPER in p and p[PAPER] > short and not close(p[PAPER], short):
        return None

    def known(tag, *greater):
        return tag not in p or any(p[tag] <= value or close(p[tag], value) for value in greater)

    def finish(tags, method):
        value = sum(p[tag] for tag in tags)
        if not math.isfinite(value) or not known_limit(value, p):
            return None
        # A tag that also describes an operating lease cannot authorize
        # adding it as borrowing. Do not infer the true classification from
        # the amount, or subtract a lease to try to recover missing debt.
        if operating_alias(value, p) or any(operating_alias(p[tag], p) for tag in tags):
            return None
        if not any(p.get(tag, 0) > 0 and not operating_alias(p[tag], p) for tag in BORROWING_TAGS):
            if lease_match(value, lease_amounts(p, FINANCE_LEASES)):
                return None
        if any(not known(tag, value) for tag in DEBT_TAGS if tag not in tags):
            return None
        return Total(filing, tuple(tags), method)

    reviewed = REVIEWED_DISJOINT.get((cik, filing.end, filing.accession))
    if reviewed and all(tag in p for tag in reviewed):
        return finish(reviewed, "reviewed-disjoint-balance-lines")

    explicit = p.get(TOTAL)
    plan, current_scope_unknown = None, False
    for base, maturing in ((CAPITAL_NONCURRENT, CAPITAL_CURRENT), (NONCURRENT, MATURITIES)):
        if base not in p:
            continue
        nc, curr, due = p[base], p.get(CURRENT), p.get(maturing)
        if curr is not None and all(known(tag, curr) for tag in (maturing, SHORT, PAPER, *OTHER_CURRENT)):
            # DebtCurrent covers maturities, short-term debt and lease portions.
            # Near-equal maturity and short-term facts can be aliases (IBM).
            if short > 0 and due and curr < due + short and not close(curr, due + short) and not close(due, short):
                current_scope_unknown = True
                continue
            current_tag = CURRENT
        elif due is not None and curr is None and (not short or close(due, short)):
            # Never add two differently tagged short-term amounts just because
            # they are both present. They can be a total and one of its parts.
            # A stated omnibus total can still prove the whole in that case.
            current_tag = maturing
            if short and all(known(tag, due) for tag in (*OTHER_CURRENT, SHORT, PAPER)):
                current_tag = short_tag if short > due else maturing
        elif due is not None and explicit is not None and curr is None and short > 0:
            if close(explicit, nc + due + short):
                # The filing states the independent total; don't recompute it.
                return finish((TOTAL,), "reported-debt-total")
            current_scope_unknown = True
            continue
        else:
            continue
        c = p[current_tag]
        if not all(known(tag, c) for tag in (*OTHER_CURRENT, SHORT, PAPER)):
            continue
        if not all(known(tag, nc) for tag in OTHER_NONCURRENT):
            continue
        # Without a filed umbrella, differently sized notes can be separate
        # from the plain debt line. Don't treat size alone as proof of overlap.
        if explicit is None and (any(p.get(tag) and not close(p[tag], nc) for tag in OTHER_NONCURRENT)
                                 or current_tag != CURRENT and any(
                                     p.get(tag) and not close(p[tag], c) for tag in OTHER_CURRENT)):
            continue
        if explicit is None and LONG in p and not any(close(p[LONG], amount) for amount in (nc, nc + c - short, nc + c)):
            continue
        if "LiabilitiesCurrent" in p and not known_limit(c, {"Liabilities": p["LiabilitiesCurrent"]}):
            continue
        if base == NONCURRENT and CAPITAL_NONCURRENT in p and not close(nc, p[CAPITAL_NONCURRENT]):
            continue
        plan = (base, current_tag)
        break

    if explicit is not None:
        if plan and not close(explicit, sum(p[tag] for tag in plan)):
            # A total and a complete balance-sheet split on different bases
            # do not authorize replacing one with the other. For example, ACM
            # separately reports gross debt before issuance costs and net debt
            # on the balance sheet under otherwise plausible debt tags.
            return None
        if not plan and (short > 0 or current_scope_unknown):
            return None                     # short-term amount might be outside the filed total
        return finish((TOTAL,), "reported-debt-total")
    if plan:
        return finish(plan, "same-filing-current-and-noncurrent")

    # LongTermDebt is the total of its current maturities and noncurrent balances,
    # not an aggregate of all borrowings. An explicitly zero DebtCurrent and no
    # other current borrowing is required when the split lines are absent.
    if (LONG in p and p.get(CURRENT) == 0 and not short
            and not any(p.get(tag, 0) for tag in (*OTHER_CURRENT, *OTHER_NONCURRENT, MATURITIES,
                                               CAPITAL_CURRENT, CAPITAL_NONCURRENT))):
        return finish((LONG, CURRENT), "reported-long-term-explicit-zero-current")
    return None


def filed_lines(filing):
    """The borrowing lines of one balance sheet, added up without counting a part twice.

    Not proof of the whole: used only for a period that has no value yet, and marked
    "debt-approx". Most 10-Qs list just a noncurrent line because nothing is due
    within a year, or repeat the debt before issuance costs in a note (AMZN, JNJ, GAP).
    """
    p = filing.parts
    if operating_alias_of_borrowings(p):
        return None
    if NONCURRENT in p:
        base, maturities = NONCURRENT, (MATURITIES,)
    elif LONG in p:
        base, maturities = LONG, ()         # includes the current maturities
    elif CAPITAL_NONCURRENT in p:
        base, maturities = CAPITAL_NONCURRENT, (MATURITIES, CAPITAL_CURRENT)
    else:
        return None                         # a current part alone is never the debt
    if base != LONG and CURRENT in p:
        tags = (base, CURRENT)
    else:
        due = next((tag for tag in maturities if tag in p), None)
        short = next((tag for tag in (SHORT, PAPER) if tag in p), None)
        if due and short and close(p[due], p[short]):
            short = None                    # one line under two names (IBM)
        tags = tuple(tag for tag in (base, due, short) if tag)
    result = Total(filing, tags, "filed-lines-approximate")
    return result if known_limit(result.value, p) else None


def operating_alias_of_borrowings(parts):
    return any(parts.get(tag, 0) > 0 and operating_alias(parts[tag], parts)
               for tag in (NONCURRENT, LONG, CAPITAL_NONCURRENT))


def known_limit(value, parts):
    for tag in ("Liabilities", "Assets"):
        # Some issuers report negative equity, so assets alone is not a cap
        # when actual consolidated liabilities are available.
        if tag in parts:
            return value <= parts[tag] or close(value, parts[tag])
    return True


class Debts:
    def __init__(self, companyfacts):
        payload = companyfacts if isinstance(companyfacts, dict) else {}
        independent_funding = payload.get(FINANCIAL) is True
        payload = payload.get("ownFacts") or payload
        cik = payload.get("cik")
        self.cik = str(cik).zfill(10) if type(cik) is int or isinstance(cik, str) and cik.isdigit() else None
        gaap = (payload.get("facts") or {}).get("us-gaap") or {}
        gaap = gaap if isinstance(gaap, dict) else {}
        self.finance = independent_funding or financial_scope(gaap, payload.get("sic"))
        self.broker = any(tag in gaap for tag in BROKER_TAGS)      # collateral is tagged as short-term borrowing (HOOD)
        self.by_date = defaultdict(list)
        filings = defaultdict(lambda: defaultdict(set))
        reorganizing = set()
        lease_tags = tuple(tag for group in (*FINANCE_LEASES, *OPERATING_LEASES) for tag in group)
        for tag in (*DEBT_TAGS, *BOUNDS, *lease_tags, *REORGANIZATION_TAGS):
            entry = gaap.get(tag)
            units = entry.get("units") if isinstance(entry, dict) else None
            points = units.get("USD") if isinstance(units, dict) else None
            for row in points if isinstance(points, list) else ():
                if (not isinstance(row, dict) or row.get("start") is not None
                        or any(row.get(field) for field in ("segment", "dimensions", "scenario"))):
                    continue
                day, filed = (fin.parse_day(row.get(field)) for field in ("end", "filed"))
                accession, form, value = row.get("accn"), row.get("form"), fin.finite_number(row.get("val"))
                if (not day or not filed or not isinstance(accession, str) or not accession or filed < day
                        or form not in ANNUAL | QUARTERLY or value is None):
                    continue
                key = (day, filed.isoformat(), accession, form)
                if tag in REORGANIZATION_TAGS:
                    if value > 0:
                        reorganizing.add(key)
                else:
                    filings[key][tag].add(value)
        for (day, filed, accession, form), records in filings.items():
            if not set(DEBT_TAGS).intersection(records) or any(len(values) != 1 for values in records.values()):
                continue
            parts = {tag: values.pop() for tag, values in records.items()}
            if any(value < 0 for value in parts.values()):
                continue
            reorganization = (day, filed, accession, form) in reorganizing
            self.by_date[day].append(Filing(day.isoformat(), filed, accession, form, parts, reorganization))

    def filings(self, day, pool, *, today=None, accession=None):
        forms = ANNUAL if pool == "annual" else QUARTERLY
        result = [f for f in self.by_date.get(day, ()) if f.form in forms
                  and (today is None or f.filed <= today)
                  and (accession is None or f.accession == accession)]
        return sorted(result, key=lambda f: (f.filed, f.accession))

    def select(self, day, pools, offsets=(0,), *, today=None, accession=None):
        """One complete group per instant. No combination across accn, form, date or unit."""
        seen = False
        for pool in pools:
            for delta in offsets:
                findings = self.filings(day + timedelta(days=delta), pool, today=today, accession=accession)
                if not findings:
                    continue
                seen = True
                if any(f.reorganization for f in findings):
                    # A pre-petition debt subtotal, debtor-in-possession
                    # borrowing and court-approved carrying amount are not
                    # interchangeable. Never publish a combined guess.
                    return None, "reorganization-debt-basis"
                if self.finance:
                    # A genuine full borrowing subtotal is allowed; never
                    # apply commercial fallback sums to deposits or securities finance.
                    tagged = [Total(f, (TOTAL,), "reported-financial-borrowing-total") for f in findings
                              if TOTAL in f.parts and known_limit(f.parts[TOTAL], f.parts)
                              and not operating_alias(f.parts[TOTAL], f.parts)
                              and all(f.parts.get(tag, 0) <= f.parts[TOTAL] for tag in DEBT_TAGS)]
                    return (tagged[-1], None) if tagged else (None, "financial-funding-basis")
                totals = [total for f in findings if (total := full_total(f, self.cik))]
                if totals:
                    # Do not silently choose a different balance if same-day
                    # amendments carry distinct amounts on one date.
                    latest = totals[-1]
                    magnitudes = {math.log10(total.value) for total in totals if total.value > 0}
                    if any(abs(abs(a - b) - 3 * round(abs(a - b) / 3)) <= .05 and abs(a - b) > 2.5
                           for a in magnitudes for b in magnitudes):
                        return None, "conflicting-filing-balances"
                    if len({total.value for total in totals if total.filing.filed == latest.filing.filed}) == 1:
                        return latest, None
                    return None, "conflicting-filing-balances"
        return None, "incomplete-filing-debt" if seen else None


    def approximate(self, day, pools, offsets=(0,)):
        """filed_lines of the fullest balance sheet of the day, unless any filing of that day names a larger borrowing."""
        for pool in pools:
            for delta in offsets:
                findings = self.filings(day + timedelta(days=delta), pool)
                if not findings:
                    continue
                if any(f.reorganization for f in findings):
                    return None
                fullest = max(findings, key=lambda f: (sum(tag in f.parts for tag in DEBT_TAGS), f.filed, f.accession))
                total = filed_lines(fullest)
                if total is None or self.broker and any(fullest.parts[tag] for tag in total.tags if tag == SHORT):
                    return None
                largest = max(f.parts.get(tag, 0) for f in findings for tag in DEBT_TAGS)
                return total if largest <= total.value * GROSS_ALLOWANCE else None
        return None


def active(document):
    return (document.get("market") == "US" and document.get("currency") == "USD"
            and not fin.foreign_filer(document) and not document.get("adrRatio") and not document.get("currencyHistory"))


def audit(document, debts, cik, today):
    """Return exact proven repairs and retention reasons; the stored source matters."""
    changes, held = [], []
    if not active(document):
        return changes, [("document", "", "independent-basis")]
    if debts.cik != cik:
        return changes, [("document", "", "issuer-unverified")]
    for kind in ("annual", "quarterly"):
        section = document.get(kind) or {}
        column = (section.get("values") or {}).get(FIELD) or ()
        n = len(section.get("end") or ())
        for i, (end, old) in enumerate(zip(section.get("end") or (), column, strict=False)):
            if old is None:
                continue
            origin = ((section.get("fieldSrc") or [None] * n)[i] or {}).get(
                FIELD, (section.get("src") or ["yahoo"] * n)[i])
            label = (section.get("secEnd") or [None] * n)[i] or end
            day = fin.parse_day(label)
            if not day:
                continue
            fq = (section.get("fq") or [None] * n)[i]
            pool = "annual" if kind == "annual" or fq == 4 else "quarterly"
            files = [f for f in debts.filings(day, pool, today=today) if ACCESSION.fullmatch(f.accession)]
            if not files:
                held.append((kind, end, "no-exact-filing"))
                continue
            if debts.finance:
                held.append((kind, end, "financial-funding-basis"))
                continue
            if origin != "sec":
                held.append((kind, end, "vendor-basis"))
                continue
            if any(f.reorganization for f in files):
                held.append((kind, end, "reorganization-debt-basis"))
                continue
            # Zero can be a valid debt-free balance or a current portion.
            # Without the original stored scope, never reinterpret it.
            if old == 0:
                reason = "lease-scope-difference" if has_operating_alias(files) else "zero-scope-unverified"
                held.append((kind, end, reason))
                continue
            # A statement may be recast later. Prefer the original-period
            # filing(s); when none is available, do not replace by a comparative.
            primary = [f for f in files if fin.days_between(label, f.filed) <= 120]
            complete = [total for f in primary if (total := full_total(f, cik))]
            values = {total.value for total in complete}
            if len(values) > 1 or any(close(old, v) for v in values):
                held.append((kind, end, "conflicting-filing-balances" if len(values) > 1 else "unchanged"))
                continue
            # Do not change lease policy for an alias-only vendor mismatch.
            # The exact stored amount must be a supported partial calculation
            # from this very filing; a standalone lease change does not suffice.
            matched = [(total, components) for total in complete if total.value > old
                       and (components := total.legacy_components(old))]
            provable = [(total, components) for total, components in matched
                        if not lease_difference(old, total.value, total.filing.parts)]
            if provable:
                chosen, components = provable[-1]
                proof = chosen.filing.receipt(chosen.tags) | {"previousComponents": components}
                changes.append((kind, i, end, old, chosen.value, proof, chosen.method))
                continue
            # Do not null a genuine zero or infer missing borrowings from a
            # lease-inclusive label. The previous amount must be a documented,
            # positive SEC subtotal, independently refuted by a non-lease
            # borrowing in the same filing. Coincident lease amounts cannot
            # prove that the old obligation had a different economic scope.
            incomplete = [Total(f, (), "partial-without-complete-total") for f in primary]
            contradicts = [(total.filing, tag, components) for total in incomplete
                           if old > 0 and not values and not known_carrying_balance(old, total.filing.parts)
                           and (components := total.legacy_components(old))
                           for tag in NONCURRENT_BORROWING_TAGS
                           if (larger := total.filing.parts.get(tag, 0)) > 2 * old
                           and known_limit(larger, total.filing.parts)
                           and not operating_alias(larger, total.filing.parts)
                           and not lease_match(larger, lease_amounts(total.filing.parts, FINANCE_LEASES))
                           and not lease_difference(old, larger, total.filing.parts)
                           and not any(close(larger, old * 10**scale) for scale in (3, 6, 9))]
            if contradicts:
                filing, tag, components = contradicts[-1]
                proof = filing.receipt((tag,)) | {"previousComponents": components}
                changes.append((kind, i, end, old, None, proof, "partial-without-complete-total"))
            else:
                reason = ("lease-scope-difference" if matched or has_operating_alias(primary) else
                          "incomplete-filing-debt" if not complete
                          else "stored-basis-unverified")
                held.append((kind, end, reason))
    return changes, held


def repair_document(document, debts, cik, today):
    changes, _ = audit(document, debts, cik, today)
    if not changes:
        return None
    result = deepcopy(document)
    records = result["quality"].setdefault("revisions", [])
    for kind, i, end, old, new, proof, reason in changes:
        result[kind]["values"][FIELD][i] = new
        if new is None or NOTE in result[kind]:
            notes = result[kind].setdefault(NOTE, [None] * len(result[kind]["end"]))
            notes[i] = reason if new is None else None
        records.append({**fin.revision(KIND, kind, end, FIELD, old, new, today), **proof, "reason": reason})
    return result


def restore(document, previous=None):
    """Reinstate a receipt only if a later seed writes back the exact refuted old amount."""
    if not active(document):
        return None
    records = [r for source in (document, previous or {}) for r in (source.get("quality") or {}).get("revisions") or ()
               if r.get("kind") == KIND and r.get("field") == FIELD and r.get("accn")]
    result = None
    for r in records:
        section = (result or document).get(r["period"]) or {}
        end = r["end"]
        if end not in (section.get("end") or ()):
            continue
        i, count = section["end"].index(end), len(section["end"])
        origin = ((section.get("fieldSrc") or [None] * count)[i] or {}).get(
            FIELD, (section.get("src") or ["yahoo"] * count)[i])
        if (origin != "sec" or (section.get("values", {}).get(FIELD) or [None] * count)[i] != r["old"]
                or ((section.get("secEnd") or [None] * count)[i] or end) != r.get("secEnd")):
            continue
        if result is None:
            result = deepcopy(document)
        result[r["period"]]["values"][FIELD][i] = r["new"]
        if r["new"] is None:
            result[r["period"]].setdefault(NOTE, [None] * count)[i] = r["reason"]
        kept = result["quality"].setdefault("revisions", [])
        if r not in kept:
            kept.append(r)
    return result
