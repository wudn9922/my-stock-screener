"""Pure companyfacts parsing, period selection and SEC per-share normalization."""

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import NamedTuple

from build_financials import (
    FIELDS, PER_SHARE_FIELDS, SAME_PERIOD_DAYS, adr_eps_factor, clean_value, eps_inconsistent,
    finite_number, parse_day, period, q4_eps, read_sections, share_basis,
)
import eps_sign
import revenue_consistency
import sec_bank_correction
import sec_bank_revenue as bank
import sec_total_debt

# Yahoo labels 52/53-week year ends with month-end dates (AAPL: SEC 2022-09-24, Yahoo 2022-09-30), up to
# ~7 days away from the SEC period end. Stored periods within this window of a SEC period are the same
# period (Yahoo's label, or a stored SEC period an earlier seed aligned to it, see _aligned_end).
YAHOO_MATCH_DAYS = 10
# Quarters of 52/53-week calendars: Yahoo's month-end label is 11-24 days from the SEC quarter end
# (COST, AZO, DPZ, KR, PEP, FERG). Safe because quarters are ≥ 80 days apart (and see _match_section).
YAHOO_QUARTER_MATCH_DAYS = 25

SRC = "sec"
CURRENCY = "USD"
ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "10-KT", "10-KT/A"})
QUARTERLY_FORMS = frozenset({"10-Q", "10-Q/A"})
# Annual / current reports of foreign private issuers (no 10-K / 10-Q)
FOREIGN_FORMS = frozenset({"20-F", "20-F/A", "40-F", "40-F/A", "6-K", "6-K/A"})
# Durations in days (end - start): 52/53-week years are 364/371, 13/14-week quarters 91/98
ANNUAL_DAYS = (350, 380)
# 12/13/14-week quarters (84/91/98 days) and the 16/17-week quarters of 4-4-4-4(5) calendars (112/119
# days: AZO, COST, DPZ, KR, PEP, HST). The upper bound stays far below YTD_DAYS[0], so a quarter can
# never be read as a 6-month YTD value (or the reverse).
QUARTER_DAYS = (80, 120)
YTD_DAYS = (160, 295)          # 6- and 9-month year-to-date values (24-28 and 36-40 weeks)
MIN_ANNUAL_PERIODS = 2         # fewer annual 10-K periods → no document
GATE_YEARS = 4                 # quality gate: annual points needed of each GATE_FIELDS field
GATE_FIELDS = ("revenue", "netIncome", "operatingCashFlow", "equity")
CONTINUING_TOLERANCE = 0.03    # the same, for a continuing-operations EPS standing in for the EPS
# SEC-only quality codes, appended (sorted) after build_financials' ISSUES codes
SEC_ISSUES = ("debt-approx", "eps-inconsistent", "foreign-filer", "q4-derived")
DERIVED = "derived"            # per-period quarterly column: 1 when a value was subtracted
CROSS_CHECK_TOLERANCE = 0.02   # concept choice: |Σ four quarters − annual| / |annual| of a consistent year
# Concept choice: a later candidate covers MORE periods only when it covers more than
# max(COVERAGE_GAIN_PERIODS, COVERAGE_GAIN_RATIO × the earlier one's periods) more (a period or two
# of difference must not switch e.g. net income to ProfitLoss, which includes noncontrolling interests)
# Fields whose fallback concept has a different definition (ProfitLoss and the equity total include the
# non-controlling interest; the EPS fallbacks see CONCEPTS): they keep the CONCEPTS order, the fallback
# only fills periods the primary lacks.
PRIORITY_ONLY_FIELDS = frozenset({"netIncome", "equity", "epsDiluted", "epsBasic"})
COVERAGE_GAIN_PERIODS = 4
COVERAGE_GAIN_RATIO = 0.10
Q4_TOLERANCE = 0.01            # Q4 derivation: Q1+Q2+Q3 vs 9M YTD, annual version vs the one the YTD saw
RESTATED_MIN_CHANGE = 0.005    # a newer difference replaces a reported 3-month value only if it differs more
# Revenue concepts: a later filing whose non-negative value is below this share of the earlier filed
# positive value of the same period re-uses the tag for a narrow line item (CPT: after ASC 842 the
# "revenue" tag of the old years holds 8.2M of management fees next to a 900M total) and is not adopted
NARROW_REFILE_RATIO = 0.15
# A 10-K's 3-month Q4 value must lie within this of (that 10-K's annual value − Q1..Q3 / 9-month YTD),
# else it is another scope (GE 2012: a segment's 11.8B quarter next to the 147B consolidated year)
Q4_SCOPE_TOLERANCE = 0.25
# Yahoo arbiter of the revenue concept (_arbitrate): years of overlap needed (1 when the reference
# only overlaps one SEC year), how much worse than the best candidate the default primary may be and
# still stay, and the median error above which no candidate is trusted (Yahoo defines it otherwise)
ARBITER_MIN_YEARS = 2
ARBITER_MARGIN = 0.05
ARBITER_MAX_ERROR = 0.25
# Revenue scope check (extract_periods): when the stored file's Yahoo revenue exists and the chosen SEC
# revenue series still misses it by a median relative error above this over the overlapping years (a
# bank whose only revenue tag is the ASC 606 fee line: 15-25% of the total), no document is written
REVENUE_SCOPE_MAX_ERROR = 0.50
# XBRL scale errors (a value filed in thousands / millions as units, e.g. 59,711,000,000 shares for 59.7M):
# a filed version whose value is 10^(3k) × another version's (k ≠ 0) within this tolerance of log10
UNIT_SHIFT_TOLERANCE = 0.05
NEIGHBOURS = 8                  # nearest other periods forming a local reference level
MIN_SHARE_COUNT = 100_000       # a diluted share count below this is a unit error (reported in thousands / millions)
# A share count this many powers of ten away from the local median of the other counts is a unit error;
# real splits (≤ 50:1) and share issues stay far below it
SHARE_OUTLIER_LOG = 2.5
EPS_OUTLIER_RATIO = 20          # EPS vs net income / diluted shares: beyond this factor one of them is wrong
EPS_MATERIAL_SHARE = 0.25       # an EPS "too small" for its net income only counts for a material net income
# Split detection on implied share counts (net income / EPS) of SEC periods without a diluted share count:
# only where cent rounding cannot move the implied count by more than ~5%
IMPLIED_MIN_EPS = 0.10
# Total debt: a quarter below this share of its neighbouring quarters, with another composition, is a
# partial balance (one line of the debt) rather than the total (_suspect_debt)
DEBT_DROP_RATIO = 0.5
# Stored Yahoo periods this close to a SEC period of the new extraction overlap it (another calendar after a
# fiscal-year change, FERG): never kept next to it
OVERLAP_DAYS = {"annual": 340, "quarterly": 80}

# field → [(us-gaap concept, kind)], in FIELDS order. kind is the concept's role in the field's rule:
# "value": candidates of one field; a series-level primary is chosen (_concept_orders), the others fill
# the periods it lacks in this order; totalDebt / cash are composites (see sec_total_debt / _cash) whose
# roles name the parts.
CONCEPTS = {
    "revenue": [
        ("Revenues", "value"),
        ("RevenueFromContractWithCustomerExcludingAssessedTax", "value"),
        ("RevenueFromContractWithCustomerIncludingAssessedTax", "value"),
        ("SalesRevenueNet", "value"),
        # Total-revenue concepts of financial / utility filers (after the original four, so they only
        # change a series where those have no data, win the concept choice, or the Yahoo arbiter picks
        # them): brokers / card issuers / custody banks (MS, AXP, RJF, NTRS: total net revenues),
        # utilities (DTE: total operating revenues)
        ("RevenuesNetOfInterestExpense", "value"),
        ("RegulatedAndUnregulatedOperatingRevenue", "value"),
        # Lessors (CPT: total property revenue of a REIT). Elsewhere a narrow line item (GE, DTE: a
        # few % of revenue), so it is ARBITER_ONLY: used only as the primary the Yahoo arbiter chose
        ("OperatingLeaseLeaseIncome", "value"),
    ],
    "costOfRevenue": [("CostOfRevenue", "value"), ("CostOfGoodsAndServicesSold", "value")],
    "grossProfit": [("GrossProfit", "value")],
    "operatingIncome": [("OperatingIncomeLoss", "value")],
    "pretaxIncome": [
        ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "value"),
        ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
         "value"),
    ],
    "taxProvision": [("IncomeTaxExpenseBenefit", "value")],
    "netIncome": [("NetIncomeLoss", "value"), ("ProfitLoss", "value")],
    # EPS fallbacks (only for the periods the first concept lacks, see PRIORITY_ONLY_FIELDS): the combined
    # tag of filers whose basic and diluted EPS are equal (ASTS, ENPH, PPL), and continuing-operations EPS
    # of filers that tag the income-statement EPS line so (VRSN 2023+, MNST): "continuing" values are used
    # only when they equal net income / diluted shares (EPS_TOLERANCE), i.e. without discontinued operations
    "epsDiluted": [
        ("EarningsPerShareDiluted", "value"),
        ("EarningsPerShareBasicAndDiluted", "value"),
        ("IncomeLossFromContinuingOperationsPerDilutedShare", "continuing"),
    ],
    "epsBasic": [
        ("EarningsPerShareBasic", "value"),
        ("EarningsPerShareBasicAndDiluted", "value"),
        ("IncomeLossFromContinuingOperationsPerBasicShare", "continuing"),
    ],
    "dilutedShares": [("WeightedAverageNumberOfDilutedSharesOutstanding", "value")],
    "interestExpense": [("InterestExpense", "value")],
    "operatingCashFlow": [("NetCashProvidedByUsedInOperatingActivities", "value")],
    "capex": [
        ("PaymentsToAcquirePropertyPlantAndEquipment", "value"),
        ("PaymentsToAcquireProductiveAssets", "value"),
    ],
    "equity": [
        ("StockholdersEquity", "value"),
        ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "value"),
    ],
    "totalDebt": [
        ("LongTermDebtNoncurrent", "noncurrent"),
        ("LongTermDebt", "total-long-term"),
        ("DebtCurrent", "current"),
        ("LongTermDebtCurrent", "current-part"),
        ("ShortTermBorrowings", "current-part"),
        # the long-term debt lines of filers that tag them with finance leases (ACN, FE, CINF, TMO)
        ("LongTermDebtAndCapitalLeaseObligations", "noncurrent-with-leases"),
        ("LongTermDebtAndCapitalLeaseObligationsCurrent", "current-part-with-leases"),
        ("DebtAndCapitalLeaseObligations", "reported-total"),
        ("CommercialPaper", "current-part"),
    ],
    "cash": [
        ("CashAndCashEquivalentsAtCarryingValue", "base"),
        ("CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "base"),
        ("ShortTermInvestments", "investments"),
        ("MarketableSecuritiesCurrent", "investments"),
    ],
    "totalAssets": [("Assets", "value")],
    "dividendsPaid": [("PaymentsOfDividends", "value"), ("PaymentsOfDividendsCommonStock", "value")],
    "buybacks": [("PaymentsForRepurchaseOfCommonStock", "value")],
}
assert list(CONCEPTS) == [name for name in FIELDS if name in CONCEPTS]

FIELD_UNITS = {
    name: "USD/shares" if name in ("epsDiluted", "epsBasic") else "shares" if name == "dilutedShares" else "USD"
    for name in CONCEPTS
}
INSTANT_FIELDS = frozenset({"equity", "totalDebt", "cash", "totalAssets"})
# Duration (income / cash-flow statement) fields, per-share ones included
FLOW_FIELDS = frozenset(name for name in CONCEPTS if name not in INSTANT_FIELDS)
# Duration fields whose quarters may be obtained by subtracting year-to-date values
ADDITIVE_FIELDS = frozenset(name for name in FLOW_FIELDS if name not in PER_SHARE_FIELDS)
OUTFLOW_FIELDS = frozenset({"capex", "dividendsPaid", "buybacks"})
# Fields that are never negative: a negative DERIVED value (a subtraction) is not stored
NON_NEGATIVE_FIELDS = frozenset({"revenue", "costOfRevenue", "capex", "dividendsPaid", "buybacks", "totalAssets"})
# Fields whose concept choice checks that four quarters add up to the annual value (non-negative
# income-statement totals, where partial line items are tagged with the total's candidates)
CROSS_CHECK_FIELDS = frozenset({"revenue", "costOfRevenue"})
# Per-share fields whose Q4 may be annual − (Q1 + Q2 + Q3)
Q4_PER_SHARE_FIELDS = ("epsDiluted", "epsBasic")
EXISTENCE_FIELDS = ("revenue", "netIncome")
SHARES_CONCEPT = CONCEPTS["dilutedShares"][0][0]
# Candidates that are a total only for some filers: never chosen by the concept rules, never a
# fallback, never a period's existence evidence; only a primary the Yahoo arbiter chose (_arbitrate)
ARBITER_ONLY_CONCEPTS = frozenset({"OperatingLeaseLeaseIncome"})
_REVENUE_CONCEPTS = frozenset(concept for concept, _ in CONCEPTS["revenue"])
# Candidate kinds that make a field's value (the others are parts of the composites)
VALUE_KINDS = ("value", "continuing")
CONTINUING_CONCEPTS = frozenset(concept for name in Q4_PER_SHARE_FIELDS for concept, kind in CONCEPTS[name]
                                if kind == "continuing")
_EPS_CONCEPTS = tuple(dict.fromkeys(concept for name in Q4_PER_SHARE_FIELDS for concept, _ in CONCEPTS[name]))
# concept → the first field naming it (EarningsPerShareBasicAndDiluted counts as epsDiluted)
_FIELD_OF_CONCEPT = {concept: name for name, pairs in reversed(CONCEPTS.items()) for concept, _ in pairs}

_UNIT_OF_CONCEPT = {concept: FIELD_UNITS[name] for name, pairs in CONCEPTS.items() for concept, _ in pairs}
# A bank's net interest + noninterest income (sec_bank_revenue.py). Like the EPS line below no CONCEPTS candidate: it is
# indexed for the periods the other concepts establish and only fills a revenue none of them gives (_bank_revenue).
_UNIT_OF_CONCEPT[bank.CONCEPT] = FIELD_UNITS["revenue"]
# A partnership's income-statement EPS line (EPD 2012+, which tags no EarningsPerShareBasic from then on). Not a
# CONCEPTS candidate, so it changes no concept choice, plausibility drop or derived Q4 of the extraction:
# sec_merge.fill_lp_unit_eps puts it into epsBasic only where the finished period has none (lp_unit_eps).
LP_UNIT_EPS_CONCEPT = "NetIncomeLossPerOutstandingLimitedPartnershipUnitBasicNetOfTax"
_INSTANT_CONCEPTS = frozenset(concept for name in INSTANT_FIELDS for concept, _ in CONCEPTS[name])
# Payments concepts: reported as positive outflows (a negative fact is the filer's sign flip, see _store)
_OUTFLOW_CONCEPTS = frozenset(concept for name in OUTFLOW_FIELDS for concept, _ in CONCEPTS[name])
_NON_NEGATIVE_CONCEPTS = frozenset(
    concept for name in NON_NEGATIVE_FIELDS & FLOW_FIELDS for concept, _ in CONCEPTS[name]
)
_OFFSETS = [0] + [sign * days for days in range(1, SAME_PERIOD_DAYS + 1) for sign in (-1, 1)]


def lp_unit_eps(companyfacts):
    """
    companyfacts → {"annual": {end: value}, "quarterly": {end: value}} of LP_UNIT_EPS_CONCEPT (USD/shares, ends as
    YYYY-MM-DD): annual-length facts of 10-K-type forms and 3-month facts of 10-Q forms only (a 10-K's 3-month value
    would be a Q4 or a recast quarter). Per end the latest filed fact; an end whose latest filing tags two values
    is left out. Only what SEC reports for the period itself: nothing is derived.
    """
    facts = companyfacts.get("facts") if isinstance(companyfacts, dict) else None
    gaap = facts.get("us-gaap") if isinstance(facts, dict) else None
    entry = gaap.get(LP_UNIT_EPS_CONCEPT) if isinstance(gaap, dict) else None
    units = entry.get("units") if isinstance(entry, dict) else None
    points = units.get(FIELD_UNITS["epsBasic"]) if isinstance(units, dict) else None
    chosen = {"annual": {}, "quarterly": {}}
    for fact in map(_parse_fact, points if isinstance(points, list) else ()):
        if fact is None or fact.start is None:
            continue
        if fact.form in ANNUAL_FORMS and _within(fact.days(), ANNUAL_DAYS):
            table = "annual"
        elif fact.form in QUARTERLY_FORMS and _within(fact.days(), QUARTER_DAYS):
            table = "quarterly"
        else:
            continue
        chosen[table].setdefault(fact.end.isoformat(), []).append(fact)
    result = {}
    for table, ends in chosen.items():
        result[table] = {}
        for end, items in sorted(ends.items()):
            latest = max(fact.filed for fact in items)
            values = {fact.value for fact in items if fact.filed == latest}
            if len(values) == 1:
                result[table][end] = values.pop()
    return result


@dataclass
class SecResult:
    """
    Periods extracted from one companyfacts payload (extract_periods).

    annual / quarterly: build_financials.period(end, values, "sec", extra) dicts, ascending; values
      only hold non-null numbers; quarterly extra is {"derived": 1 or None}.
    concepts: {field: sorted us-gaap concepts used by any period}.
    issues: SEC issue codes of the whole payload ("q4-derived", "debt-approx", "eps-inconsistent",
      "capex-sign", "foreign-filer": a filer that still files foreign-filer forms, see _Facts.foreign_now).
    skip: None, or why no document should be produced: "no-us-gaap" (no us-gaap facts at all),
      "foreign-filer" (IFRS facts or 20-F / 40-F / 6-K filings — not older than its latest 10-K / 10-Q
      fact, i.e. still a foreign filer — and < 2 annual 10-K periods),
      "non-usd" (money facts only in other currencies), "short-history" (< 2 annual 10-K periods),
      "revenue-scope-mismatch" (the revenue series misses the stored Yahoo revenue by a median > 50%).
    period_issues: {("annual" | "quarterly", end): set of issue codes of that period}.
    period_concepts: {("annual" | "quarterly", end): {field: [concepts used]}}.
    dropped_quarters: quarter ends (dates) left out as another reporting calendar's quarters
      (_drop_colliding_quarters); merge_into_document removes stored SEC quarters at those ends.
    arbiter: {"revenue": [concepts in order]} when the Yahoo arbiter (or a stored decision) chose the
      revenue concept order (_arbitrate), else {}; merge_into_document stores it as
      secConcepts["arbiter"].
    dropped: {field: count} of values left out as implausible (null, never replaced by a guess):
      "dilutedShares" / "epsDiluted" / "epsBasic" unit errors (_Facts._clean_per_share) and derived Q4
      EPS of the wrong sign, partial "totalDebt" balances (_suspect_debt), and "unitRefiled": filed
      versions passed over as another version's 10^(3k) scale error (_resolve_versions).
    lp_unit_eps: lp_unit_eps(companyfacts), for sec_merge.fill_lp_unit_eps.
    bank_revenue: {"annual" | "quarterly": {end: net interest + noninterest income}} of a bank, whether or not the
      period uses it (sec_bank_revenue.fits compares stored revenue with it).
    bank_lines: {(frequency, end): (value, concepts)} of tagged bank revenue left out because it is a fee line or the
      series is that sum; see sec_bank_correction.
    """
    annual: list = field(default_factory=list)
    quarterly: list = field(default_factory=list)
    concepts: dict = field(default_factory=dict)
    issues: set = field(default_factory=set)
    skip: str | None = None
    period_issues: dict = field(default_factory=dict)
    period_concepts: dict = field(default_factory=dict)
    cik: str | None = None
    entity: str | None = None
    dropped_quarters: list = field(default_factory=list)
    arbiter: dict = field(default_factory=dict)
    dropped: dict = field(default_factory=dict)
    restatement_revisions: list = field(default_factory=list)
    prefer_latest_filing: bool = False
    lp_unit_eps: dict = field(default_factory=dict)
    bank_revenue: dict = field(default_factory=lambda: {"annual": {}, "quarterly": {}})
    bank_lines: dict = field(default_factory=dict)


class _Fact(NamedTuple):
    start: object      # datetime.date or None (instant)
    end: object        # datetime.date
    value: object      # int or float as filed
    filed: str
    accn: str
    form: str

    def rank(self):
        """Larger is preferred: the latest filing, then the accession number (then a total order, so that
        the choice never depends on the order of the facts: one filing may tag a period with two starts)."""
        return (self.filed, self.accn, self.form, float(self.value),
                self.start.isoformat() if self.start else "", self.end.isoformat())

    def days(self):
        return (self.end - self.start).days


def _within(days, bounds):
    return bounds[0] <= days <= bounds[1]


def _close(a, b, tolerance):
    """|a − b| ≤ tolerance × max(|a|, |b|) (two zeros are close)."""
    return abs(a - b) <= tolerance * max(abs(a), abs(b))


def _norm(concept, value):
    """Value of a fact for arithmetic: payments concepts as positive outflows, everything else as filed."""
    return abs(value) if concept in _OUTFLOW_CONCEPTS else value


def _narrow(fact, full):
    """`fact` is a narrow line item next to `full` (same period, same concept): ≥ 0 and < 15% of it."""
    return full.value > 0 and 0 <= fact.value < NARROW_REFILE_RATIO * full.value


def _best(table, key, fact, guard=False):
    """
    Keep the preferred fact per key: the latest filed (rank). guard (revenue concepts): a later filed
    value that is a narrow line item next to the earlier filed one (_narrow) is not adopted, whichever
    order the facts arrive in (an earlier full value replaces a narrow later one already stored).
    """
    known = table.get(key)
    if known is None:
        table[key] = fact
    elif fact.rank() > known.rank():
        if not (guard and _narrow(fact, known)):
            table[key] = fact
    elif guard and _narrow(known, fact):
        table[key] = fact


def _pick(items, guard=False):
    """The preferred fact of several versions of one period (_best, whatever order they come in)."""
    table = {}
    for fact in sorted(items, key=_Fact.rank):
        _best(table, None, fact, guard)
    return table[None]


def _unit_class(value, pivot):
    """k ≠ 0 when value ≈ 10^(3k) × pivot (same sign, within UNIT_SHIFT_TOLERANCE of log10), else 0."""
    if not value or not pivot or (value > 0) != (pivot > 0):
        return 0
    exponent = math.log10(abs(value) / abs(pivot))
    k = round(exponent / 3)
    return k if k and abs(exponent - 3 * k) <= UNIT_SHIFT_TOLERANCE else 0


def _local_median(points, day, minimum=2):
    """Median of the values of the NEIGHBOURS points [(day, value)] nearest to `day`, or None (< minimum)."""
    near = sorted(points, key=lambda point: (abs((point[0] - day).days), point[0], point[1]))[:NEIGHBOURS]
    return _median([value for _, value in near]) if len(near) >= minimum else None


def _resolve_versions(groups, guard=False):
    """
    The magnitude refile guard (every concept): groups {table: {key: [every filed version]}} (key: an end
    date, or a (start, end) pair) → ({table: {key: [the versions to choose from]}}, {facts passed over}).

    The versions of one period are split into scale classes relative to the earliest filed one: a value
    10^(3k) times another (_unit_class, k ≠ 0) is the same number filed in thousands / millions as units
    (WAT 2025 Q1 shares 59,711,000 in the 10-Q, 59,711,000,000 in the next year's comparative column; NTRS
    2008 224,053,430 and 224,053,430,000,000). Where a period has several classes, the class whose value
    lies nearest (log scale) to the median of the NEIGHBOURS nearest unambiguous periods of the same concept
    (all tables: 3-month, YTD and annual values differ by far less than 10^3) is kept, without neighbours the
    class of the earliest filed version. The latest filed version of the kept class then wins as usual.
    """
    def day_of(key):
        return key[1] if isinstance(key, tuple) else key

    points, ambiguous = [], []
    chosen = {table: dict(entries) for table, entries in groups.items()}
    for table, entries in groups.items():
        for key, items in entries.items():
            pivot = min(items, key=_Fact.rank)
            classes = {}
            for fact in items:
                classes.setdefault(_unit_class(fact.value, pivot.value), []).append(fact)
            if len(classes) == 1:
                value = abs(_pick(items, guard).value)
                if value:
                    points.append((day_of(key), value))
            else:
                ambiguous.append((table, key, classes))
    passed = set()
    for table, key, classes in ambiguous:
        reference = _local_median(points, day_of(key), minimum=1)

        def distance(k, classes=classes, reference=reference):
            value = abs(_pick(classes[k], guard).value)
            far = abs(math.log10(value / reference)) if reference and value else math.inf
            return far, k != 0, k
        best = min(classes, key=distance) if reference else 0
        chosen[table][key] = classes[best]
        passed.update(fact for k, items in classes.items() if k != best for fact in items)
    return chosen, passed


def _parse_fact(raw):
    if not isinstance(raw, dict):
        return None
    end = parse_day(raw.get("end"))
    value = raw.get("val")
    if end is None or finite_number(value) is None:
        return None
    start = None
    if raw.get("start") is not None:
        start = parse_day(raw.get("start"))
        if start is None or start >= end:
            return None
    text = [raw.get(key) if isinstance(raw.get(key), str) else "" for key in ("filed", "accn", "form")]
    return _Fact(start, end, value, text[0], text[1], text[2].strip().upper())


def _confirmed_quarter(fact, annual_facts, concept, filing_quarters=(), ytds=None):
    """
    A 3-month fact of a 10-K-type filing is used only when the same filing (annual_facts: its
    annual-length facts of the same concept) reports the fiscal year containing the quarter, and the
    quarter is not that year's own value with a 3-month context (a mis-tagged annual figure: the same
    non-zero value, whatever quarter of the year the context names, HSIC / AVAV; for share counts only
    a quarter ending with the year). A lone 3-month value in a 10-K is such a mis-tag far more often
    than a real quarter.
    ytds (money concepts; None skips the check): the concept's 10-Q year-to-date facts. A Q4 value
    (ending with the year) must also be in the year's scope (_q4_in_scope).
    """
    for year in annual_facts:
        if year.start - timedelta(days=SAME_PERIOD_DAYS) <= fact.start and fact.end <= year.end + timedelta(
                days=SAME_PERIOD_DAYS):
            # (a share count may equal the year's average for real: only the year's own end counts there)
            if fact.value != 0 and fact.value == year.value and (
                    _UNIT_OF_CONCEPT[concept] != "shares" or abs((year.end - fact.end).days) <= SAME_PERIOD_DAYS):
                return False
            if ytds is not None and abs((year.end - fact.end).days) <= SAME_PERIOD_DAYS:
                return _q4_in_scope(fact, year, concept, filing_quarters, ytds)
            return True
    return False


def _q4_in_scope(fact, year, concept, filing_quarters, ytds):
    """
    A 10-K's 3-month Q4 value lies within Q4_SCOPE_TOLERANCE of what that 10-K's annual value leaves
    after the first nine months: annual − (the same filing's three other 3-month values of the year),
    or annual − any filed 9-month YTD value of the year (10-Q; any version, so a recast in between does
    not reject a real Q4). No such evidence → accepted. GE 2012: the 10-K tagged a segment's quarters
    (11.8B) next to the consolidated year (147B, 9-month YTD 108B) → rejected.
    """
    slack = timedelta(days=SAME_PERIOD_DAYS)
    nine_months_end = fact.start - timedelta(days=1)
    expected = []
    earlier = {
        q.end: q for q in sorted(filing_quarters, key=_Fact.rank)
        if q.start >= year.start - slack and q.end <= fact.start + slack and q.end < fact.end - slack
    }
    if len(earlier) == 3:
        expected.append(_norm(concept, year.value) - sum(_norm(concept, q.value) for q in earlier.values()))
    for ytd in ytds:
        if abs((ytd.start - year.start).days) <= SAME_PERIOD_DAYS and abs(
                (ytd.end - nine_months_end).days) <= SAME_PERIOD_DAYS:
            expected.append(_norm(concept, year.value) - _norm(concept, ytd.value))
    # A Q4 near zero (tax, net income) may miss by more than 25% of itself and still be immaterial:
    # a gap within Q4_TOLERANCE of the year is accepted too
    value, slack_value = _norm(concept, fact.value), Q4_TOLERANCE * abs(_norm(concept, year.value))
    return not expected or any(_close(value, total, Q4_SCOPE_TOLERANCE) or abs(value - total) <= slack_value
                               for total in expected)


def _material(eps, profit, count, scale):
    """
    An EPS off net income / `count` shares by more than EPS_OUTLIER_RATIO in a way that matters: too large
    against both the period's and the series' typical (`scale`, median |net income|) net income — a tiny
    net income with a normal EPS (preferred dividends) is not a unit error — or too small for a net income
    of at least EPS_MATERIAL_SHARE of the typical one.
    """
    money = abs(eps) * count
    if money > abs(profit):
        return money > EPS_OUTLIER_RATIO * max(abs(profit), scale)
    return abs(profit) > EPS_OUTLIER_RATIO * money and abs(profit) >= EPS_MATERIAL_SHARE * scale


def _cluster(counts):
    """{day: count} → {day: canonical day}; days within SAME_PERIOD_DAYS of a group's first day are one."""
    mapping, group = {}, []

    def close():
        if group:
            canonical = max(group, key=lambda day: (counts[day], day))
            for day in group:
                mapping[day] = canonical

    for day in sorted(counts):
        if group and (day - group[0]).days > SAME_PERIOD_DAYS:
            close()
            group = []
        group.append(day)
    close()
    return mapping


class _Facts:
    """Indexed facts of the CONCEPTS of one companyfacts payload."""

    def __init__(self, companyfacts, unfiltered=None):
        facts = companyfacts.get("facts") if isinstance(companyfacts, dict) else None
        facts = facts if isinstance(facts, dict) else {}
        gaap = facts.get("us-gaap") if isinstance(facts.get("us-gaap"), dict) else {}
        self.debt = sec_total_debt.Debts(companyfacts)
        # A newer, rejected 10-K is still a conflict when pairing comparative filings.
        self.gaap = unfiltered if isinstance(unfiltered, dict) else gaap
        self.interim_since = {}
        self.q4_cycles = {}
        self.q4_review = {}
        self.has_gaap = bool(gaap)
        self.has_ifrs = bool(facts.get("ifrs-full"))
        self.foreign_forms = False
        # Latest `filed` of a foreign-filer fact (20-F / 40-F / 6-K form, or any IFRS fact) and of a 10-K /
        # 10-Q fact: a filer that moved to 10-K reporting (CRH since 2024) is no foreign filer any more
        self.foreign_filed, self.domestic_filed = "", ""
        self.other_currency = False     # money facts of our concepts exist in another unit
        self.usd = False                # … and in USD
        raw = {}                        # concept → [_Fact] in the concept's unit
        for concept in sorted(_UNIT_OF_CONCEPT):
            entry = gaap.get(concept)
            units = entry.get("units") if isinstance(entry, dict) else None
            if not isinstance(units, dict):
                continue
            unit = _UNIT_OF_CONCEPT[concept]
            for name, points in units.items():
                if not isinstance(points, list):
                    continue
                parsed = [fact for fact in map(_parse_fact, points) if fact is not None]
                self._note_forms((fact.form, fact.filed) for fact in parsed)
                if name == unit:
                    raw[concept] = parsed
                    if unit == "USD" and parsed:
                        self.usd = True
                elif unit == "USD" and parsed and "/" not in name and name != "shares":
                    self.other_currency = True
        for namespace in ("dei", "ifrs-full"):
            entries = facts.get(namespace) if isinstance(facts.get(namespace), dict) else {}
            for entry in entries.values():
                units = entry.get("units") if isinstance(entry, dict) else None
                for points in (units or {}).values() if isinstance(units, dict) else ():
                    for point in points if isinstance(points, list) else ():
                        if not isinstance(point, dict):
                            continue
                        form, filed = point.get("form"), point.get("filed")
                        form = form.strip().upper() if isinstance(form, str) else ""
                        filed = filed if isinstance(filed, str) else ""
                        if namespace == "ifrs-full":
                            self.foreign_filed = max(self.foreign_filed, filed)
                        else:
                            self._note_forms([(form, filed)])
        # Foreign filer now: its latest foreign-filer fact is not older than its latest 10-K / 10-Q fact
        self.foreign_now = (self.foreign_forms or self.has_ifrs) and self.foreign_filed >= self.domestic_filed

        # Canonical period ends / starts: dates of usable duration facts within ±5 days are one
        end_counts, start_counts = Counter(), Counter()
        usable = {}
        for concept, items in raw.items():
            if concept in _INSTANT_CONCEPTS:
                continue
            kept = []
            spans = {}              # accession → annual-length 10-K facts of this concept
            filing_quarters = {}    # accession → 3-month 10-K facts of this concept
            ytds = [] if _UNIT_OF_CONCEPT[concept] == "USD" else None     # 10-Q YTD facts (Q4 scope check)
            for fact in items:
                if fact.start is None:
                    continue
                if fact.form in ANNUAL_FORMS and _within(fact.days(), ANNUAL_DAYS):
                    spans.setdefault(fact.accn, []).append(fact)
                elif fact.form in ANNUAL_FORMS and _within(fact.days(), QUARTER_DAYS):
                    filing_quarters.setdefault(fact.accn, []).append(fact)
                elif ytds is not None and fact.form in QUARTERLY_FORMS and _within(fact.days(), YTD_DAYS):
                    ytds.append(fact)
            for fact in items:
                if fact.start is None:
                    continue
                days = fact.days()
                # 10-K-type forms: annual values, and 3-month values (restated quarters, Q4) for the
                # quarterly pool when the same filing confirms them (_confirmed_quarter); their
                # 6/9-month values are not used
                annual = fact.form in ANNUAL_FORMS and (
                    _within(days, ANNUAL_DAYS)
                    or (_within(days, QUARTER_DAYS) and _confirmed_quarter(
                        fact, spans.get(fact.accn, ()), concept, filing_quarters.get(fact.accn, ()), ytds))
                )
                quarterly = fact.form in QUARTERLY_FORMS and (
                    _within(days, QUARTER_DAYS) or _within(days, YTD_DAYS)
                )
                if annual or quarterly:
                    kept.append(fact)
                    if concept != bank.CONCEPT:
                        end_counts[fact.end] += 1
                        start_counts[fact.start] += 1
            usable[concept] = kept
        self.end_of = _cluster(end_counts)
        self.start_of = _cluster(start_counts)
        if bank.CONCEPT in usable:
            usable[bank.CONCEPT] = [fact for fact in usable[bank.CONCEPT]
                                    if fact.end in self.end_of and fact.start in self.start_of]

        # Duration facts: annual[c][end], quarter[c][end] (3 months, 10-Q and 10-K-type forms),
        # cumulative[c][(start, end)] (10-Q only), annual_versions[c][end] (every annual fact)
        self.annual, self.quarter, self.cumulative, self.annual_versions = {}, {}, {}, {}
        self.restated_ytd = set()       # (concept, (start, end)) of YTD values filed with different values
        self.dropped = Counter()        # field (or "unitRefiled") → values left out as implausible
        interim_ends = set()
        for concept in sorted(usable):
            groups = {"annual": {}, "quarter": {}, "cumulative": {}}
            guard = concept in _REVENUE_CONCEPTS
            ends = set() if concept == bank.CONCEPT else interim_ends
            for fact in usable[concept]:
                end = self.end_of[fact.end]
                if fact.form in ANNUAL_FORMS:
                    if _within(fact.days(), ANNUAL_DAYS):
                        groups["annual"].setdefault(end, []).append(fact)
                    else:
                        ends.add(end)
                        groups["quarter"].setdefault(end, []).append(fact)
                    continue
                ends.add(end)
                if _within(fact.days(), QUARTER_DAYS):
                    groups["quarter"].setdefault(end, []).append(fact)
                groups["cumulative"].setdefault((self.start_of[fact.start], end), []).append(fact)
            groups, passed = _resolve_versions(groups, guard)
            self.dropped["unitRefiled"] += len(passed)
            tables = {name: {key: _pick(items, guard) for key, items in entries.items()}
                      for name, entries in groups.items()}
            self.restated_ytd |= {
                (concept, key) for key, items in groups["cumulative"].items()
                if len({fact.value for fact in items if _within(fact.days(), YTD_DAYS)}) > 1
            }
            for key, items in groups["cumulative"].items():
                chosen = tables["cumulative"][key]
                # A later 10-Q repeating the original amount does not change its basis.
                since = min(f.filed for f in items if f.value == chosen.value)
                identity = (concept, key[1])
                self.interim_since[identity] = max(since, self.interim_since.get(identity, ""))
            self.annual[concept], self.quarter[concept] = tables["annual"], tables["quarter"]
            self.cumulative[concept] = tables["cumulative"]
            self.annual_versions[concept] = groups["annual"]

        # Instant facts per filing kind: instants[c]["annual" | "quarterly"][end as filed]
        self.instants = {}
        for concept in sorted(_INSTANT_CONCEPTS & set(raw)):
            groups = {"annual": {}, "quarterly": {}}
            for fact in raw[concept]:
                if fact.start is not None:
                    continue
                if fact.form in ANNUAL_FORMS:
                    groups["annual"].setdefault(fact.end, []).append(fact)
                elif fact.form in QUARTERLY_FORMS:
                    groups["quarterly"].setdefault(fact.end, []).append(fact)
            groups, passed = _resolve_versions(groups)
            self.dropped["unitRefiled"] += len(passed)
            self.instants[concept] = {pool: {end: _pick(items) for end, items in entries.items()}
                                      for pool, entries in groups.items()}

        existence = [c for name in EXISTENCE_FIELDS for c, _ in CONCEPTS[name] if c not in ARBITER_ONLY_CONCEPTS]
        self.annual_ends = sorted({end for c in existence for end in self.annual.get(c, {})})
        self.annual_set = set(self.annual_ends)
        self.quarter_ends = sorted(interim_ends | self.annual_set)
        self._previous, self._next = {}, {}
        for index, end in enumerate(self.quarter_ends):
            earlier = [p for p in self.quarter_ends[:index] if _within((end - p).days, QUARTER_DAYS)]
            self._previous[end] = earlier[-1] if earlier else None
            if earlier:
                self._next.setdefault(earlier[-1], end)
        self._memo = {}
        self._clean_per_share()

    def _note_forms(self, pairs):
        for form, filed in pairs:
            if form in FOREIGN_FORMS:
                self.foreign_forms = True
                self.foreign_filed = max(self.foreign_filed, filed)
            elif form in ANNUAL_FORMS or form in QUARTERLY_FORMS:
                self.domestic_filed = max(self.domestic_filed, filed)

    # ------------------------------------------------------------------------------- per share
    def net_income(self, table, end):
        """Net income of the annual ("annual") or 3-month ("quarter") period ending on `end`, or None."""
        for concept, _ in CONCEPTS["netIncome"]:
            if table == "annual":
                fact = self.annual.get(concept, {}).get(end)
                if fact is not None:
                    return fact.value
            else:
                found = self.quarter_value(concept, end)
                if found is not None:
                    return found[0]
        return None

    def _clean_per_share(self):
        """
        Per-series plausibility of the annual and 3-month share counts and EPS (single filed versions in
        another scale, which _resolve_versions cannot see). Dropped values become null (never rescaled),
        counted in self.dropped:
        1. diluted share counts below MIN_SHARE_COUNT (HST 2017-2020: 739.1, i.e. millions), or
           10^SHARE_OUTLIER_LOG away from the local share level: the median of the counts implied by the
           NEIGHBOURS nearest periods' net income / EPS (|EPS| ≥ IMPLIED_MIN_EPS; independent of how the
           counts are tagged: ECHO tags two years of 10-Q counts in thousands next to the 10-K's units),
           else of the NEIGHBOURS nearest other counts (BWXT 2011 Q3 118.6B among 118M; WAT 2026 82.1B
           after 59.7M). Real splits move the level by ≤ 50x and only shift a median gradually;
        2. EPS against net income / diluted shares of its own period: beyond EPS_OUTLIER_RATIO one of them
           is wrong. When the EPS agrees with the level its neighbours imply (median net income / EPS of
           the NEIGHBOURS nearest periods), the share count is the outlier (dropped if 10^SHARE_OUTLIER_LOG
           off that level, else both are kept: a constant ratio, e.g. EPS per ADS); otherwise the EPS is
           dropped (HAL 2021 Q3 260000 for 0.26), if material (_material). Without a share count of its own
           the EPS is compared with the nearest share counts (else the neighbours' implied level), at
           10^SHARE_OUTLIER_LOG (ASTS 2019-2020: 17,600,000 USD/share).
        """
        shares = {table: getattr(self, table).setdefault(SHARES_CONCEPT, {}) for table in ("annual", "quarter")}
        income = {table: {} for table in shares}
        for table in shares:
            for concept in _EPS_CONCEPTS:
                for end in getattr(self, table).get(concept, {}):
                    if end not in income[table]:
                        income[table][end] = self.net_income(table, end)
        implied_level = []
        for table in shares:
            seen = set()
            for concept in _EPS_CONCEPTS:
                for end, fact in getattr(self, table).get(concept, {}).items():
                    profit = income[table].get(end)
                    if end not in seen and profit and abs(fact.value) >= IMPLIED_MIN_EPS:
                        seen.add(end)
                        implied_level.append((end, abs(profit / fact.value)))
        entries = [(end, table, fact.value) for table, items in shares.items() for end, fact in items.items()]
        drop = {(table, end) for end, table, value in entries if value < MIN_SHARE_COUNT}
        points = [(end, table, value) for end, table, value in entries if (table, end) not in drop]
        for end, table, value in points:
            level = _local_median(implied_level, end) or _local_median(
                [(day, v) for day, kind, v in points if (day, kind) != (end, table)], end)
            if level and abs(math.log10(value / level)) >= SHARE_OUTLIER_LOG:
                drop.add((table, end))
        for table, end in drop:
            del shares[table][end]
        self.dropped["dilutedShares"] += len(drop)

        counts = [(end, fact.value) for items in shares.values() for end, fact in items.items()]
        limit = math.log10(EPS_OUTLIER_RATIO)
        drop_shares, drop_eps = set(), set()
        for table in ("annual", "quarter"):
            tables = getattr(self, table)
            sizes = [abs(value) for value in income[table].values() if value]
            scale = _median(sizes) if sizes else 0
            for concept in _EPS_CONCEPTS:
                items = tables.get(concept, {})
                implied = {end: abs(income[table][end] / fact.value) for end, fact in items.items()
                           if fact.value and income[table].get(end)}
                for end, own in implied.items():
                    eps, profit = items[end].value, income[table][end]
                    level = _local_median([(day, v) for day, v in implied.items() if day != end], end)
                    count = shares[table].get(end)
                    if count is not None:
                        if abs(math.log10(own / count.value)) < limit:
                            continue
                        if level is not None and abs(math.log10(own / level)) < limit:
                            if abs(math.log10(count.value / level)) >= SHARE_OUTLIER_LOG:
                                drop_shares.add((table, end))
                            continue
                        if _material(eps, profit, count.value, scale):
                            drop_eps.add((table, concept, end))
                        continue
                    reference = _local_median(counts, end, minimum=1) or level
                    if reference and abs(math.log10(own / reference)) >= SHARE_OUTLIER_LOG and _material(
                            eps, profit, reference, scale):
                        drop_eps.add((table, concept, end))
        for table, end in drop_shares:
            del shares[table][end]
        self.dropped["dilutedShares"] += len(drop_shares)
        for table, concept, end in drop_eps:
            del getattr(self, table)[concept][end]
            self.dropped[_FIELD_OF_CONCEPT[concept]] += 1

    def basis(self, table, end, eps):
        """Share basis of one EPS piece: its diluted share count, else net income / EPS, else None."""
        count = getattr(self, table).get(SHARES_CONCEPT, {}).get(end)
        return share_basis(count.value if count is not None else None, self.net_income(table, end), eps)

    # ------------------------------------------------------------------------------- durations
    def previous_quarter(self, end):
        return self._previous.get(end)

    def chain(self, last, start):
        """Quarter ends from Q1 to `last` of the fiscal year starting on `start` (as filed), or None."""
        ends, current = [], last
        while current is not None and len(ends) < 3:
            ends.append(current)
            if _within((current - start).days, QUARTER_DAYS):
                return ends[::-1]
            current = self.previous_quarter(current)
        return None

    def quarter_value(self, concept, end):
        """(value, derived) of one additive concept for the quarter ending on `end`, or None."""
        found = self._quarter(concept, end)
        return None if found is None else found[:2]

    def _quarter(self, concept, end):
        """
        (value, derived, filed) or None (memoized). A reported 3-month value is returned as filed;
        a derived value is computed on _norm values (payments as positive outflows) and carries the
        `filed` of its oldest piece.
        """
        key = (concept, end)
        if key not in self._memo:
            self._memo[key] = None          # guards against cycles
            self._memo[key] = self._quarter_value(concept, end)
        return self._memo[key]

    def _quarter_value(self, concept, end):
        direct = self.quarter.get(concept, {}).get(end)
        options = [self._derived_quarter(concept, end)]
        if direct is not None:
            options.append(self._first_quarter_from_ytd(concept, end, direct))
        options = [option for option in options if option is not None]
        if direct is None:
            return (options[0][0], True, options[0][1]) if options else None
        # A difference filed after the reported 3-month value (a restated version) replaces it, unless
        # it is the same number
        best = (direct.value, False, direct.filed)
        for value, filed in options:
            if filed > best[2] and not _close(value, _norm(concept, direct.value), RESTATED_MIN_CHANGE):
                best = (value, True, filed)
        return best

    def _checked(self, concept, value, filed):
        """A derived (value, filed), or None when a never-negative concept came out negative."""
        if concept in _NON_NEGATIVE_CONCEPTS and value < 0:
            return None
        return value, filed

    def _comparative_fourth(self, concept, end, total, prior, previous):
        """None means ordinary derivation. False means wait for a complete comparative cycle."""
        from sec_recast_q4 import evidence
        from sec_q4_repair import _index

        first = min((f.filed for f in self.annual_versions[concept][end]
                     if f.start == total.start and f.filed >= f.end.isoformat()), default=total.filed)
        ends = self.chain(previous, total.start)
        changed = any(self.interim_since.get((concept, d), "") > first for d in (ends or [previous]))
        if not changed:
            return None
        if self.quarter.get(concept, {}).get(end) is not None:
            return False  # keep a disclosed fourth quarter
        self.q4_review[concept, end] = None
        if not prior or not ends or len(ends) != 3 or prior.filed > total.filed:
            return False
        dates = tuple(d.isoformat() for d in [*ends, end])
        if dates not in self.q4_cycles:
            periods = _index(self.gaap, set(dates), "9999-12-31")
            self.q4_cycles[dates] = evidence(periods, dates)[0]
        line = next((v for v in self.q4_cycles[dates].values() if v["concept"] == concept), None)
        if not line or (line["start"], line["annual"], line["nineMonth"]) != (
                total.start.isoformat(), _norm(concept, total.value), _norm(concept, prior.value)):
            return False
        parts = [self._quarter(concept, d) for d in ends]
        if any(part is None for part in parts) or [_norm(concept, p[0]) for p in parts] != line["parts"]:
            return False
        self.q4_review[concept, end] = line
        return True

    def _derived_quarter(self, concept, end):
        """(value, filed) of the quarter as a difference of year-to-date / annual values, or None."""
        is_q4 = end in self.annual_set
        totals = []
        if is_q4:
            fact = self.annual.get(concept, {}).get(end)
            if fact is not None:
                totals.append(fact)
        else:
            cumulative = self.cumulative.get(concept, {})
            totals = [
                cumulative[key] for key in sorted(cumulative)
                if key[1] == end and _within(cumulative[key].days(), YTD_DAYS)
            ]
        previous = self.previous_quarter(end)
        if previous is None:
            return None
        for total in totals:
            start = self.start_of[total.start]
            # Year-to-date difference: both values must start on the same day
            prior = self.cumulative.get(concept, {}).get((start, previous))
            if is_q4 and self._comparative_fourth(concept, end, total, prior, previous) is False:
                continue
            if prior is not None and prior.start == total.start:
                if is_q4 and not self._q4_consistent(concept, total, prior, previous):
                    continue            # mixed versions: no Q4 rather than a fabricated one
                value = _norm(concept, total.value) - _norm(concept, prior.value)
                return self._checked(concept, value, min(total.filed, prior.filed))
            # Year-to-date minus the earlier quarters of the same fiscal year (Q1 as reported, starting
            # on the same day as the year-to-date value)
            ends = self.chain(previous, total.start)
            if ends is None or not self._starts_with(concept, ends[0], total.start):
                continue
            parts = [self._quarter(concept, day) for day in ends]
            if all(part is not None for part in parts):
                filed = min([total.filed] + [part[2] for part in parts])
                if is_q4 and not self._annual_consistent(concept, total, filed):
                    continue
                value = _norm(concept, total.value) - sum(_norm(concept, part[0]) for part in parts)
                return self._checked(concept, value, filed)
        return None

    def _first_quarter_from_ytd(self, concept, end, direct):
        """
        (value, filed) of a first quarter as 6-month YTD − Q2 (both reported, the YTD starting on the
        reported quarter's start day and filed with more than one value, i.e. restated), or None.
        Lets a restated YTD / Q2 pair (e.g. recast for a discontinued operation in a later 10-Q)
        replace an older reported Q1; an unrestated YTD never replaces it (rounding noise).
        """
        following = self._next.get(end)
        if following is None:
            return None
        key = (self.start_of[direct.start], following)
        ytd = self.cumulative.get(concept, {}).get(key)
        second = self.quarter.get(concept, {}).get(following)
        if ytd is None or second is None or ytd.start != direct.start or not _within(ytd.days(), YTD_DAYS):
            return None
        if (concept, key) not in self.restated_ytd:
            return None             # the 6-month value was never restated: the reported Q1 stands
        if second.start <= direct.end or (second.start - direct.end).days > SAME_PERIOD_DAYS:
            return None
        value = _norm(concept, ytd.value) - _norm(concept, second.value)
        return self._checked(concept, value, min(ytd.filed, second.filed))

    def _q4_consistent(self, concept, total, ytd, previous):
        """
        Annual − 9-month YTD is one version: the stored Q1..Q3 of the concept (where all three exist)
        add up to the YTD within Q4_TOLERANCE, and the annual value is the version the YTD saw.
        """
        ends = self.chain(previous, total.start)
        if ends is not None and len(ends) == 3:
            parts = [self._quarter(concept, day) for day in ends]
            if all(part is not None for part in parts):
                values = [_norm(concept, part[0]) for part in parts]
                scale = max(abs(_norm(concept, ytd.value)), sum(abs(value) for value in values))
                if abs(sum(values) - _norm(concept, ytd.value)) > Q4_TOLERANCE * scale:
                    return False
        return self._annual_consistent(concept, total, ytd.filed)

    def _annual_consistent(self, concept, total, filed):
        """
        The annual value `total` (latest filed) equals, within Q4_TOLERANCE, what the first 10-K filed
        on or after `filed` reported for that year: a 9-month YTD (or Q1..Q3) filed before a
        restatement / recast of the annual value is another version and must not be subtracted.
        """
        start = self.start_of[total.start]
        versions = [
            fact for fact in self.annual_versions.get(concept, {}).get(self.end_of[total.end], [])
            if self.start_of[fact.start] == start and fact.filed >= filed
        ]
        if not versions:
            return True
        first = min(fact.filed for fact in versions)
        return any(_close(_norm(concept, fact.value), _norm(concept, total.value), Q4_TOLERANCE)
                   for fact in versions if fact.filed == first)

    def q4_per_share(self, concept, end):
        """
        Annual EPS − (Q1 + Q2 + Q3 EPS) when all four are reported on one share basis, else None.

        Each piece is the latest filed value of its period, so a split between the filings mixes bases
        (e.g. annual EPS restated after a split by a later 10-K, Q1..Q3 EPS still pre-split; GOOGL 2020:
        annual 2.93 after the 20:1 split, Q1-Q3 26.29 / 1.36 / ...): every piece needs a share basis
        (_Facts.basis: its diluted share count, else the implied net income / EPS) and all four must lie
        within SPLIT_MATCH of each other, otherwise no Q4 per-share value is derived.
        """
        total = self.annual.get(concept, {}).get(end)
        previous = self.previous_quarter(end)
        if total is None or previous is None:
            return None
        ends = self.chain(previous, total.start)
        if ends is None or len(ends) != 3:
            return None
        parts = [self.quarter.get(concept, {}).get(day) for day in ends]
        if any(part is None for part in parts) or parts[0].start != total.start:
            return None
        bases = [self.basis("annual", end, total.value)] + [
            self.basis("quarter", day, part.value) for day, part in zip(ends, parts, strict=False)
        ]
        return q4_eps(total.value, [part.value for part in parts], bases)

    def _starts_with(self, concept, end, start):
        """The reported 3-month value of the quarter ending on `end` starts on `start` (as filed)."""
        fact = self.quarter.get(concept, {}).get(end)
        return fact is not None and fact.start == start

    # ------------------------------------------------------------------------------- instants
    def instant(self, concept, end, pools):
        """Best fact of an instant concept within ±5 days of `end` (pool order first, then distance)."""
        tables = self.instants.get(concept)
        if not tables:
            return None
        for pool in pools:
            table = tables[pool]
            for offset in _OFFSETS:
                fact = table.get(end + timedelta(days=offset))
                if fact is not None:
                    return fact
        return None

    def instant_at(self, concept, day, pools):
        """Fact of an instant concept dated exactly `day`."""
        tables = self.instants.get(concept)
        for pool in pools if tables else ():
            fact = tables[pool].get(day)
            if fact is not None:
                return fact
        return None


# ---------------------------------------------------------------------------------------------
# Composite balance-sheet fields
# ---------------------------------------------------------------------------------------------
def _suspect_debt(series):
    """
    [(end, totalDebt value, concepts)] of one section, ascending → ends whose value is a partial balance:
    below DEBT_DROP_RATIO of every neighbouring value (previous and next period with a value, whichever
    exist) AND built from other concepts than each of them (APD / RTX: a 10-Q tagging only one line of
    the debt next to the 10-K's full balance). A fall with the same composition is a real repayment.
    """
    suspect = []
    for index, (end, value, concepts) in enumerate(series):
        neighbours = [series[i] for i in (index - 1, index + 1) if 0 <= i < len(series)]
        if neighbours and all(value < DEBT_DROP_RATIO * other and concepts != used
                              for _, other, used in neighbours):
            suspect.append(end)
    return suspect


def _cash(facts, end, pools):
    """
    → (value, concepts) or None. Same definition as Yahoo's CashCashEquivalentsAndShortTermInvestments:
    CashAndCashEquivalentsAtCarryingValue (fallback CashCashEquivalentsRestrictedCashAnd…) plus ONE
    short-term investments concept dated identically (ShortTermInvestments, else
    MarketableSecuritiesCurrent; never both, they usually describe the same line).
    """
    for concept in ("CashAndCashEquivalentsAtCarryingValue",
                    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"):
        base = facts.instant(concept, end, pools)
        if base is None:
            continue
        for extra in ("ShortTermInvestments", "MarketableSecuritiesCurrent"):
            fact = facts.instant_at(extra, base.end, pools)
            if fact is not None:
                return base.value + fact.value, [concept, extra]
        return base.value, [concept]
    return None


def _instant_fields(facts, end, pools, values, used, issues, orders, extra):
    for name in ("equity", "totalAssets"):
        for concept in orders[name]:
            fact = facts.instant(concept, end, pools)
            if fact is not None:
                values[name] = clean_value(fact.value)
                used[name] = [concept]
                break
    debt, reason = facts.debt.select(end, pools, _OFFSETS)
    if debt is None and reason in ("incomplete-filing-debt", "financial-funding-basis"):
        debt = facts.debt.approximate(end, pools, _OFFSETS)
    if debt is not None:
        values["totalDebt"], used["totalDebt"] = debt.value, list(debt.tags)
        if debt.method in ("reported-long-term-explicit-zero-current", "filed-lines-approximate"):
            issues.add("debt-approx")
    elif reason:
        extra[sec_total_debt.NOTE] = reason
    cash = _cash(facts, end, pools)
    if cash is not None:
        values["cash"], used["cash"] = clean_value(cash[0]), cash[1]


def _store(name, value, values, issues, derived=False):
    """
    Store one field value. A directly reported payments fact is stored as a positive outflow (abs:
    the XBRL payments tags are positive, a negative one is the filer's sign flip, flagged capex-sign
    for capex). A derived value (a subtraction, already on positive-outflow values) is stored as it
    is, except that a negative one of a NON_NEGATIVE_FIELDS field is not stored at all.
    """
    if derived:
        if name in NON_NEGATIVE_FIELDS and value < 0:
            return
    elif name in OUTFLOW_FIELDS:
        if name == "capex" and value < 0:
            issues.add("capex-sign")
        value = abs(value)
    value = clean_value(value)
    if value is not None:
        values[name] = value


# ---------------------------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------------------------
def _annual_flow(facts, concept, end):
    """The annual fact of one flow concept, or None."""
    return facts.annual.get(concept, {}).get(end)


def _quarter_flow(facts, name, concept, end, is_q4):
    """(value, derived) of one flow concept for the quarter ending on `end`, or None."""
    if name in ADDITIVE_FIELDS:
        return facts.quarter_value(concept, end)
    if name in PER_SHARE_FIELDS:
        fact = facts.quarter.get(concept, {}).get(end)
        if fact is not None:
            return fact.value, False
        if is_q4 and name in Q4_PER_SHARE_FIELDS and concept not in CONTINUING_CONCEPTS:
            value = facts.q4_per_share(concept, end)
            return (value, True) if value is not None else None
    return None


def _continuing_ok(value, values):
    """A continuing-operations EPS is the period's EPS: within CONTINUING_TOLERANCE of net income / diluted
    shares (no material discontinued operation; AIG 2007: 43.17 next to 47.7 is not)."""
    income, shares = values.get("netIncome"), values.get("dilutedShares")
    return bool(value and income is not None and shares) and abs(
        value - income / shares) <= CONTINUING_TOLERANCE * abs(value)


# Flow fields in extraction order: net income and the share count before EPS (the continuing-operations
# fallback of EPS is checked against them)
_FLOW_ORDER = sorted(FLOW_FIELDS, key=lambda name: (name in Q4_PER_SHARE_FIELDS, list(CONCEPTS).index(name)))


def _first(items):
    return next((item for item in items if item is not None), None)


def _concept_orders(facts, reference=None):
    """
    → ({field: [concepts]}, decision). orders: the order in which a field's "value" candidates are
    tried for every period: the series-level primary first, the other candidates behind it in CONCEPTS
    order (ARBITER_ONLY_CONCEPTS only as a primary). The primary is, among the candidates having any
    value:
    0. (revenue only) the concept the Yahoo arbiter picks, or the stored decision (_arbitrate);
    1. (CROSS_CHECK_FIELDS only) one whose ordering has the fewest cross-check mismatches: fiscal
       years whose annual value and four quarters all exist and the quarters add up to no filed
       version of the annual value within CROSS_CHECK_TOLERANCE (a partial line item next to the
       total, or another scope);
    2. then the one covering the most periods itself (annual + quarterly ends), a later candidate
       winning over an earlier one only by a clear margin (COVERAGE_GAIN_PERIODS / _RATIO);
    3. then CONCEPTS order.
    decision: {"revenue": order} when step 0 decided (to be persisted, see merge_into_document),
    else {}. Deterministic; the cost is a few passes over the periods per multi-candidate field.
    """
    annual_ends, quarter_ends = facts.annual_ends, facts.quarter_ends
    orders, decision = {}, {}
    for name, pairs in CONCEPTS.items():
        every = [concept for concept, kind in pairs if kind in VALUE_KINDS]
        concepts = [concept for concept in every if concept not in ARBITER_ONLY_CONCEPTS]
        orders[name] = concepts
        if len(every) < 2 or name in PRIORITY_ONLY_FIELDS:
            continue
        if name in INSTANT_FIELDS:
            def annual_of(concept, end):
                return facts.instant(concept, end, ("annual", "quarterly"))

            def quarter_of(concept, end):
                pools = ("annual", "quarterly") if end in facts.annual_set else ("quarterly",)
                return facts.instant(concept, end, pools)
        else:
            def annual_of(concept, end):
                return _annual_flow(facts, concept, end)

            def quarter_of(concept, end, name=name):
                return _quarter_flow(facts, name, concept, end, end in facts.annual_set)
        coverage = {
            concept: sum(1 for end in annual_ends if annual_of(concept, end) is not None)
            + sum(1 for end in quarter_ends if quarter_of(concept, end) is not None)
            for concept in every
        }
        candidates = [concept for concept in concepts if coverage[concept]]
        primary = concepts[0]
        if len(candidates) >= 2:
            if name in CROSS_CHECK_FIELDS:
                mismatches = {
                    primary: _cross_check(facts, [primary] + [c for c in concepts if c != primary],
                                          annual_of, quarter_of)
                    for primary in candidates
                }
                fewest = min(mismatches.values())
                candidates = [concept for concept in candidates if mismatches[concept] == fewest]
            primary = candidates[0]
            for concept in candidates[1:]:
                if coverage[concept] > coverage[primary] + max(COVERAGE_GAIN_PERIODS,
                                                               COVERAGE_GAIN_RATIO * coverage[primary]):
                    primary = concept
        orders[name] = [primary] + [concept for concept in concepts if concept != primary]
        if name == "revenue":
            chosen = _arbitrate(facts, [c for c in every if coverage[c]], orders[name], reference or {})
            if chosen is not None:
                orders[name] = decision[name] = chosen
    return orders, decision


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _yahoo_pairs(facts, values):
    """
    [(SEC annual end, Yahoo revenue)]: values {"YYYY-MM-DD": Yahoo annual revenue}; a Yahoo year
    matches the nearest SEC annual end within YAHOO_MATCH_DAYS (Yahoo labels 52/53-week years with
    month ends); zero / non-numeric values are ignored.
    """
    reference = sorted(
        (day, value) for text, value in (values.items() if isinstance(values, dict) else ())
        for day in [parse_day(text)] for value in [finite_number(value)]
        if day is not None and value is not None and value != 0
    )
    pairs = []
    for end in facts.annual_ends:
        near = [(abs((day - end).days), day, value) for day, value in reference
                if abs((day - end).days) <= YAHOO_MATCH_DAYS]
        if near:
            pairs.append((end, min(near)[2]))
    return pairs


def _series_errors(facts, order, pairs):
    """|SEC / Yahoo − 1| of the annual revenue the concept order `order` yields, per Yahoo year it covers."""
    errors = []
    for end, yahoo in pairs:
        fact = _first(facts.annual.get(concept, {}).get(end) for concept in order)
        if fact is not None:
            errors.append(abs(fact.value / yahoo - 1))
    return errors


def _arbiter_choice(facts, candidates, default, values, need):
    """
    The revenue order the Yahoo values point to, or None when they cannot tell. default: the concept
    rules' order; candidates: the revenue concepts having data. need: Yahoo years a candidate's own
    annual values must cover (None: ARBITER_MIN_YEARS, or 1 when only one SEC year has a Yahoo value).

    Each candidate X gets its own median relative error against Yahoo, and the order it would give:
    X first, then the default order without the concepts Yahoo contradicts (median error more than
    ARBITER_MARGIN above X's: the narrow / other-scope ones), then those. That order's SERIES is judged
    in the Yahoo years (fallbacks included). The best series (smallest median error; ties: CONCEPTS
    order) replaces the default only when the default's series is more than ARBITER_MARGIN worse (or
    has no value in the Yahoo years) and the best is within ARBITER_MAX_ERROR (else Yahoo defines
    revenue otherwise, e.g. net of interest expense / provisions for a bank, and the "closest" concept
    could be any partial line item). Years Yahoo does not cover keep the default's preferences, except
    that contradicted concepts move behind the others (a concept that ended before the Yahoo years is
    never judged, so it is never demoted). Returns the default order when it was judged and kept.
    """
    pairs = _yahoo_pairs(facts, values)
    need = min(ARBITER_MIN_YEARS, len(pairs)) if need is None else need
    if need < 1:
        return None
    own = {}
    for concept in candidates:
        errors = _series_errors(facts, [concept], pairs)
        if errors:
            own[concept] = _median(errors)
    judged = {}
    for concept in candidates:
        if len(_series_errors(facts, [concept], pairs)) < need:
            continue
        rest = [c for c in default if c != concept]
        bad = [c for c in rest if c in own and own[c] > own[concept] + ARBITER_MARGIN]
        order = [concept] + [c for c in rest if c not in bad] + bad
        errors = _series_errors(facts, order, pairs)
        judged[concept] = (_median(errors), order)
    if not judged:
        return None
    best = min(judged, key=lambda concept: (judged[concept][0], candidates.index(concept)))
    base = _series_errors(facts, default, pairs)
    base = _median(base) if len(base) >= need else None
    if base is not None and (base <= judged[best][0] + ARBITER_MARGIN or judged[best][0] > ARBITER_MAX_ERROR):
        return list(default)
    if judged[best][0] > ARBITER_MAX_ERROR:
        return None
    return judged[best][1]


def _stored_order(stored, candidates, default):
    """A stored arbiter order still usable with this payload (its first concept has data), completed with
    the default order's other concepts; else None. ARBITER_ONLY_CONCEPTS only count in first place."""
    if not isinstance(stored, list) or not stored or stored[0] not in candidates:
        return None
    order = [stored[0]]
    for concept in list(stored[1:]) + list(default):
        if isinstance(concept, str) and concept in default and concept not in order:
            order.append(concept)
    return order


def _arbitrate(facts, candidates, default, reference):
    """
    Revenue order chosen with the Yahoo reference (extract_periods' `reference`), or None (the concept
    rules decide). candidates: the revenue concepts having data (ARBITER_ONLY_CONCEPTS included);
    default: the concept rules' order. Yahoo only arbitrates between SEC concepts: every value still
    comes from SEC. In this order:
    1. reference["annual"]: Yahoo's own annual periods (fresh values of a Yahoo-only file);
       ARBITER_MIN_YEARS years of overlap needed, 1 when only one SEC year overlaps at all — but
       always ARBITER_MIN_YEARS when a stored decision exists (one new Yahoo year does not overturn it);
    2. reference["arbiter"]["revenue"]: the order stored by an earlier seed (secConcepts.arbiter), if its
       first concept still has data. After a seed the Yahoo periods it overlapped are replaced by SEC
       periods, so a re-seed only finds the leftovers below; reusing the decision keeps re-seeding
       idempotent;
    3. reference["differs"]: Yahoo values of "yahoo-differs" revisions (files seeded before the arbiter
       existed). Only years where the stored SEC value was > 2% off are there, so this is used only
       without a stored decision.
    Grey zone, by design: when Yahoo's revenue has another definition (gross vs net: HAS / MO / RSG /
    BX file 12-20% above Yahoo; banks / brokers where Yahoo nets interest expense or provisions), the
    concept closest to Yahoo wins only within ARBITER_MAX_ERROR, and a single-concept series (BX) is
    never second-guessed.
    A decision is returned whenever the reference could judge between at least two candidates (even
    "keep the default"), so that it can be stored and a re-seed without the same reference repeats it.
    """
    if len(candidates) < 2 and not ARBITER_ONLY_CONCEPTS & set(candidates):
        return None             # one concept the rules use anyway: nothing to choose
    stored = reference.get("arbiter")
    stored = _stored_order(stored.get("revenue") if isinstance(stored, dict) else None, candidates, default)
    chosen = _arbiter_choice(facts, candidates, default, reference.get("annual"),
                             ARBITER_MIN_YEARS if stored else None)
    if chosen is None and stored:
        chosen = stored
    if chosen is None:
        chosen = _arbiter_choice(facts, candidates, default, reference.get("differs"), None)
    return chosen


def _cross_check(facts, order, annual_of, quarter_of):
    """Fiscal years where the series built with `order` has four quarters not adding up to the annual value."""
    count = 0
    for end in facts.annual_ends:
        found = _first((concept, fact) for concept in order for fact in [annual_of(concept, end)] if fact is not None)
        previous = facts.previous_quarter(end)
        if found is None or previous is None:
            continue
        annual_concept, annual = found
        ends = facts.chain(previous, annual.start)
        if ends is None or len(ends) != 3:
            continue
        quarters = []
        for day in ends + [end]:
            found = next(((concept, value) for concept in order
                          for value in [quarter_of(concept, day)] if value is not None), None)
            if found is None:
                break
            concept, (value, derived) = found
            quarters.append(value if derived else _norm(concept, value))
        else:
            # Any filed version of the annual value counts (a restatement / recast of the annual
            # value alone is a version question, not a scope one)
            start = facts.start_of[annual.start]
            versions = [fact for fact in facts.annual_versions.get(annual_concept, {}).get(end, [annual])
                        if facts.start_of[fact.start] == start] or [annual]
            if all(abs(sum(quarters) - _norm(annual_concept, fact.value))
                   > CROSS_CHECK_TOLERANCE * abs(_norm(annual_concept, fact.value)) for fact in versions):
                count += 1
    return count


def _annual_period(facts, end, orders):
    values, used, issues, extra = {}, {}, set(), {"secEnd": end.isoformat()}
    for name in _FLOW_ORDER:
        for concept in orders[name]:
            fact = _annual_flow(facts, concept, end)
            if fact is not None and (concept not in CONTINUING_CONCEPTS or _continuing_ok(fact.value, values)):
                _store(name, fact.value, values, issues)
                used[name] = [concept]
                break
    _instant_fields(facts, end, ("annual", "quarterly"), values, used, issues, orders, extra)
    if eps_inconsistent(values):
        issues.add("eps-inconsistent")
    return period(end.isoformat(), values, SRC, extra), used, issues


def _quarter_period(facts, end, orders):
    """→ (period, used concepts, issues, latest `filed` of its revenue / net income) or None."""
    values, used, issues = {}, {}, set()
    derived = set()
    filed = ""
    is_q4 = end in facts.annual_set
    for name in _FLOW_ORDER:
        for concept in orders[name]:
            result = _quarter_flow(facts, name, concept, end, is_q4)
            if result is not None and (concept not in CONTINUING_CONCEPTS or _continuing_ok(result[0], values)):
                _store(name, result[0], values, issues, result[1])
                used[name] = [concept]
                if result[1]:
                    derived.add(name)
                if name in EXISTENCE_FIELDS:
                    filed = max(filed, facts._quarter(concept, end)[2])
                break
    if not any(name in values for name in EXISTENCE_FIELDS):
        return None
    # A derived Q4 EPS of the opposite sign to the quarter's net income is another basis / version mix
    # (ADI, AMD, HPQ: −33.47 for a profitable quarter): null, never stored
    income = values.get("netIncome")
    for name in Q4_PER_SHARE_FIELDS:
        if name in derived and income and values.get(name) and (values[name] > 0) != (income > 0):
            del values[name]
            used.pop(name, None)
            derived.discard(name)
            facts.dropped[name] += 1
    pools = ("annual", "quarterly") if is_q4 else ("quarterly",)
    extra = {DERIVED: 1 if derived else None, "secEnd": end.isoformat()}
    _instant_fields(facts, end, pools, values, used, issues, orders, extra)
    if derived and is_q4:
        issues.add("q4-derived")
    item = period(end.isoformat(), values, SRC, extra)
    # Transient merge instructions, never a persisted period column.
    if is_q4:
        for name in ADDITIVE_FIELDS:
            for concept in used.get(name, orders[name]):
                if (concept, end) in facts.q4_review:
                    item.setdefault("q4Review", {})[name] = facts.q4_review[concept, end]
                    break
    return item, used, issues, filed


def _drop_colliding_quarters(built):
    """
    [(end, built quarter)] ascending → the same without the quarters of another reporting calendar:
    two quarter ends less than QUARTER_DAYS[0] apart (but more than SAME_PERIOD_DAYS, which are one
    period) cannot both be quarters of one calendar; this happens when one CIK carries two accounting
    entities (a merger's predecessor and the legal registrant, e.g. 2015-12-25 / 2015-12-31). The
    quarter whose revenue / net income was filed later (the registrant's current history) is kept,
    on a tie the later end. → (kept, dropped ends).
    """
    kept, dropped = [], []
    for end, item in built:
        while kept and (end - kept[-1][0]).days < QUARTER_DAYS[0]:
            previous = kept[-1]
            if (previous[1][3], previous[0]) > (item[3], end):
                dropped.append(end)
                break
            dropped.append(previous[0])
            kept.pop()
        else:
            kept.append((end, item))
    return kept, sorted(dropped)


def extract_periods(companyfacts, reference=None, prefer_latest_filing=False, current=None):
    """Legacy selection by default; opt in to material later-filing restatements."""
    from fiscal_reconcile import guard_comparatives
    original = companyfacts
    companyfacts = guard_comparatives(original)
    unfiltered = original["facts"]["us-gaap"] if original is not companyfacts else None
    result = _extract_periods(companyfacts, reference, unfiltered=unfiltered)
    if not prefer_latest_filing:
        return result
    from sec_restatements import filings, select_rows
    def coherent_rows(payload):
        # One filing cannot tell which definition the stored revenue has: the bank sum never counts as a restatement
        extracted = _extract_periods(payload, reference, bank_revenue=False)
        for frequency in ("annual", "quarterly"):
            for item in getattr(extracted, frequency):
                identity = (frequency, item["end"])
                item["selectedConcepts"] = extracted.period_concepts.get(identity, {})
                item["selectedIssues"] = extracted.period_issues.get(identity, set())
        return extracted.annual, extracted.quarterly
    existence = {concept for name in EXISTENCE_FIELDS for concept, _ in CONCEPTS[name]}
    candidates = filings(companyfacts, "us-gaap", existence, ANNUAL_FORMS, {"USD"})
    baseline = read_sections(current) if current is not None else None
    if baseline is not None:
        result.annual, result.quarterly = baseline["annual"], baseline["quarterly"]
        factor = adr_eps_factor(current)
        if factor not in (None, 1):
            for items in (result.annual, result.quarterly):
                for item in items:
                    scale_sec_to_adr(item["values"], 1 / factor)
    result.annual, result.quarterly, result.restatement_revisions = select_rows(
        companyfacts, result.annual, result.quarterly,
        coherent_rows, candidates,
        filings(companyfacts, "us-gaap", existence, ANNUAL_FORMS | QUARTERLY_FORMS, {"USD"}, (80, 120)),
        compare_current=current is not None, current_document=current,
    )
    result.prefer_latest_filing = True
    for frequency in ("annual", "quarterly"):
        for item in getattr(result, frequency):
            identity = (frequency, item["end"])
            if "selectedConcepts" in item:
                result.period_concepts[identity] = item.pop("selectedConcepts")
                result.period_issues[identity] = item.pop("selectedIssues")
    result.concepts = {name: sorted({concept for used in result.period_concepts.values()
                                    for concept in used.get(name, [])}) for name in CONCEPTS}
    result.concepts = {name: concepts for name, concepts in result.concepts.items() if concepts}
    if result.restatement_revisions:
        result.issues.add("restated")
    return result


def _reconcile_revenue(facts, result, order):
    """
    Revenue against the other lines of the same statements, after every field is chosen. A quarter filed in thousands
    next to a cost + gross profit in dollars (PLXS 2025-06-28: 960,751) takes their scale. A year whose revenue is
    below its gross profit, or more than YEAR_GAP under its four quarters, holds one line item (PFSI 2024: 26,868,000
    of 1,593,731,000): another revenue concept filed for that year is used when it equals the quarters or
    cost + gross profit, otherwise the year has no revenue. Kept as filed: a revenue its own cost + gross profit
    confirm, one with another filed version equal to the quarters (a recast year), and one above its quarters (the
    quarters are then the line item).
    """
    def row(item, frequency):
        used = result.period_concepts[(frequency, item["end"])]
        values = item["values"]
        return {"item": item, "used": used, "end": date.fromisoformat(item["end"]), "rev": values.get("revenue"),
                "cost": values.get("costOfRevenue"), "gross": values.get("grossProfit")}

    quarterly = {q["end"]: q for q in (row(item, "quarterly") for item in result.quarterly)}
    rescaled = set()
    for day, quarter in quarterly.items():
        if (total := revenue_consistency.scaled_revenue(quarter)) is not None:
            quarter["rev"] = quarter["item"]["values"]["revenue"] = clean_value(total)
            rescaled.add(day)
    for year in (row(item, "annual") for item in result.annual):
        end, revenue = year["end"], year["rev"]
        if revenue is None:
            continue
        fact = next((found for concept in year["used"]["revenue"] if (found := _annual_flow(facts, concept, end))), None)
        previous = facts.previous_quarter(end)
        ends = facts.chain(previous, fact.start) if fact is not None and previous is not None else None
        quarters = [quarterly.get(day) for day in [*ends, end]] if ends is not None and len(ends) == 3 else [None]
        if None not in quarters and rescaled & set(ends) and "revenue" not in quarters[3]["item"].get("q4Review", {}):
            rest = revenue - sum(q["rev"] or 0 for q in quarters[:3])
            if revenue_consistency.close(rest, revenue_consistency.statement_total(quarters[3]), revenue_consistency.EXACT):
                quarters[3]["rev"] = quarters[3]["item"]["values"]["revenue"] = clean_value(rest)
        summed = None if None in quarters or any(q["rev"] is None for q in quarters) else sum(q["rev"] for q in quarters)
        total = revenue_consistency.statement_total(year)
        if revenue_consistency.close(revenue, total, revenue_consistency.SAME_TOTAL):
            continue
        below = year["gross"] is not None and year["gross"] > revenue
        under = summed is not None and revenue < (1 - revenue_consistency.YEAR_GAP) * summed
        if under and not below and any(
                revenue_consistency.close(version.value, summed, CROSS_CHECK_TOLERANCE)
                for concept in year["used"]["revenue"]
                for version in facts.annual_versions.get(concept, {}).get(end, [])):
            continue
        if not (below or under):
            continue
        other = next(((concept, found.value) for concept in order if (found := _annual_flow(facts, concept, end))
                      and found.value > revenue and any(
                          revenue_consistency.close(found.value, witness, revenue_consistency.SAME_TOTAL)
                          for witness in (summed, total))), None)
        if other is not None:
            year["used"]["revenue"], year["item"]["values"]["revenue"] = [other[0]], clean_value(other[1])
        else:
            del year["used"]["revenue"], year["item"]["values"]["revenue"]
            facts.dropped["revenue"] += 1


def _bank_revenue(facts, result, fill):
    """Net interest + noninterest income as the revenue of a bank's periods without a tagged total, where it continues
    the revenue the bank does tag (sec_bank_revenue.settle). The fourth quarter is the difference of two such sums.
    A tagged fee line is never the revenue (sec_bank_correction), whether the sum may stand for it (fill) or not."""
    if not facts.annual.get(bank.CONCEPT) and not facts.cumulative.get(bank.CONCEPT):
        return
    sections = {"annual": result.annual, "quarterly": result.quarterly}
    derived = set()
    for kind, items in sections.items():
        for item in items:
            end = date.fromisoformat(item["end"])
            if kind == "annual":
                fact = _annual_flow(facts, bank.CONCEPT, end)
                found = None if fact is None else (fact.value, False)
            else:
                found = facts.quarter_value(bank.CONCEPT, end)
            if found is None:
                continue
            result.bank_revenue[kind][item["end"]] = clean_value(found[0])
            if found[1]:
                derived.add(item["end"])
    result.bank_lines = sec_bank_correction.strip(sections, result.period_concepts, result.bank_revenue)
    if not fill:
        return
    for kind, items in sections.items():
        for item in items:
            total = result.bank_revenue[kind].get(item["end"])
            if item["values"].get("revenue") is None and total is not None and total > 0:
                item["values"]["revenue"], item["extra"][bank.COLUMN] = total, bank.CONCEPT
    bank.settle(sections, result.bank_revenue)
    for kind, items in sections.items():
        for item in items:
            if bank.computed(item):
                result.period_concepts[kind, item["end"]]["revenue"] = [bank.CONCEPT]
                if kind == "quarterly" and item["end"] in derived:
                    item["extra"][DERIVED] = 1
                    if date.fromisoformat(item["end"]) in facts.annual_set:
                        result.period_issues[kind, item["end"]].add("q4-derived")


def _extract_periods(companyfacts, reference=None, bank_revenue=True, unfiltered=None):
    """
    SEC companyfacts payload → SecResult (pure, deterministic; see the module docstring for the
    rules). When result.skip is set the payload must not produce a document; annual / quarterly may
    still hold whatever could be read (useful for diagnostics).

    reference (optional; reference_from_document builds it from the stored file): {"annual":
    {"YYYY-MM-DD": Yahoo annual revenue}, "differs": {SEC end: Yahoo revenue of a "yahoo-differs"
    revision}, "arbiter": {"revenue": stored order}}, every key optional. It only chooses WHICH SEC
    concepts make the revenue series (_arbitrate); no Yahoo value is ever copied. None → the concept
    rules alone, exactly as without the arbiter.
    """
    result = SecResult()
    if isinstance(companyfacts, dict):
        cik = companyfacts.get("cik")
        result.cik = "%010d" % cik if isinstance(cik, int) and not isinstance(cik, bool) else (
            cik.strip().zfill(10) if isinstance(cik, str) and cik.strip().isdigit() else None
        )
        name = companyfacts.get("entityName")
        result.entity = name.strip() if isinstance(name, str) and name.strip() else None
    facts = _Facts(companyfacts, unfiltered)
    orders, result.arbiter = _concept_orders(facts, reference if isinstance(reference, dict) else None)
    result.lp_unit_eps = lp_unit_eps(companyfacts)

    for end in facts.annual_ends:
        item, used, issues = _annual_period(facts, end, orders)
        if not any(name in item["values"] for name in EXISTENCE_FIELDS):
            continue
        result.annual.append(item)
        result.period_concepts[("annual", item["end"])] = used
        result.period_issues[("annual", item["end"])] = issues
    built = [(end, _quarter_period(facts, end, orders)) for end in facts.quarter_ends]
    built, result.dropped_quarters = _drop_colliding_quarters([pair for pair in built if pair[1] is not None])
    for _end, (item, used, issues, _) in built:
        result.quarterly.append(item)
        result.period_concepts[("quarterly", item["end"])] = used
        result.period_issues[("quarterly", item["end"])] = issues
    # Keep an internal receipt before the older heuristic can make a suspect
    # revenue look plausible (e.g. scale repair / a different revenue tag).
    # The final, offline filing gate consumes it before publication.
    for item in (*result.annual, *result.quarterly):
        values = item["values"]
        revenue, gross = values.get("revenue"), values.get("grossProfit")
        if revenue is not None and gross is not None and gross > revenue:
            item["extra"]["grossInput"] = {"asOf": item["end"], "currency": "USD",
                                           "values": [revenue, values.get("costOfRevenue"), gross]}
    _reconcile_revenue(facts, result, [concept for concept, _ in CONCEPTS["revenue"]
                                       if concept not in ARBITER_ONLY_CONCEPTS])
    _bank_revenue(facts, result, bank_revenue)
    eps_sign.correct_loss_signs(result.annual, result.quarterly)
    # Partial debt balances next to full ones (_suspect_debt): null
    for frequency, items in (("annual", result.annual), ("quarterly", result.quarterly)):
        series = [(item["end"], item["values"]["totalDebt"], result.period_concepts[(frequency, item["end"])]["totalDebt"])
                  for item in items if item["values"].get("totalDebt") is not None]
        for end in _suspect_debt(series):
            identity = (frequency, end)
            item = next(p for p in items if p["end"] == end)
            del item["values"]["totalDebt"]
            del result.period_concepts[identity]["totalDebt"]
            result.period_issues[identity].discard("debt-approx")
            facts.dropped["totalDebt"] += 1

    concepts = {}
    for used in result.period_concepts.values():
        for name, names in used.items():
            concepts.setdefault(name, set()).update(names)
    result.concepts = {name: sorted(concepts[name]) for name in CONCEPTS if name in concepts}
    for issues in result.period_issues.values():
        result.issues |= issues
    foreign = facts.foreign_now
    if foreign:
        result.issues.add("foreign-filer")
    result.dropped = {name: count for name, count in sorted(facts.dropped.items()) if count}

    if not facts.has_gaap:
        result.skip = "foreign-filer" if facts.has_ifrs or facts.foreign_forms else "no-us-gaap"
    elif not facts.usd and facts.other_currency:
        result.skip = "non-usd"
    elif len(result.annual) < MIN_ANNUAL_PERIODS:
        result.skip = "foreign-filer" if foreign else "short-history"
    elif isinstance(reference, dict):
        error = _revenue_scope_error(facts, orders["revenue"], reference)
        if error is not None and error > REVENUE_SCOPE_MAX_ERROR:
            result.skip = "revenue-scope-mismatch"
    return result


def _revenue_scope_error(facts, order, reference):
    """
    Median |SEC / Yahoo − 1| of the annual revenue series `order` gives (the arbitrated one) over the
    years the stored file's Yahoo revenue overlaps (reference["annual"]; for a file seeded earlier, whose
    Yahoo years were replaced, the "yahoo-differs" values, at least ARBITER_MIN_YEARS of them), or None.
    Above REVENUE_SCOPE_MAX_ERROR the SEC series is another scope (HBAN / FITB / MTB / IBKR: the ASC 606
    fee line only, 15-25% of a bank's revenue) and the file is not written at all: the next Yahoo
    quarter would otherwise follow it as a fake 5x jump.
    """
    errors = _series_errors(facts, order, _yahoo_pairs(facts, reference.get("annual")))
    if not errors:
        errors = _series_errors(facts, order, _yahoo_pairs(facts, reference.get("differs")))
        if len(errors) < ARBITER_MIN_YEARS:
            return None
    # a concept switch late in the history (MTB: Revenues until 2023, then the ASC 606 fee line only)
    # leaves the overall median small while the latest years, the ones Yahoo will extend, are off
    return max(_median(errors), _median(errors[-3:]))


def scale_sec_to_adr(values, factor):
    """
    SEC per-ordinary-share values → the basis of a foreign reporter's file (1 ADR = factor ordinary shares):
    EPS × factor and the diluted share count ÷ factor, so EPS and count stay consistent (NI ÷ count = EPS).
    In place.
    """
    for eps_field in ("epsBasic", "epsDiluted"):
        if values.get(eps_field) is not None:
            values[eps_field] = clean_value(values[eps_field] * factor)
    if values.get("dilutedShares") is not None:
        values["dilutedShares"] = clean_value(values["dilutedShares"] / factor)
