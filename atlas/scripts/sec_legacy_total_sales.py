"""Verify historical US-GAAP revenue by issuer, accession, unit and exact duration.

No requests, inferred quarterly totals or overrides. A legacy tag describes a possible
component: it is not an alias for total sales. Amounts are as filed, not estimates.
"""

from collections import defaultdict
from datetime import date
from math import isfinite
import re

FIRST, LAST = "2011-12-01", "2017-12-31"
LEGACY = (
    "SalesRevenueGoodsNet",
    "SalesRevenueServicesNet",
    "OilAndGasRevenue",
    "HealthCareOrganizationRevenue",
    "RealEstateRevenueNet",
)
TOTAL = (
    "Revenues",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "RegulatedAndUnregulatedOperatingRevenue",
)
COST = ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices")
EXPENSE = "CostsAndExpenses"
OPERATING, GROSS = "OperatingIncomeLoss", "GrossProfit"
INCOME = ("NetIncomeLoss", "ProfitLoss")
ANCHOR = {"grossProfit": (GROSS,), "operatingIncome": (OPERATING,), "netIncome": INCOME}
SOURCE = "legacyRevenueProof"
PROTECTED = ("secQuarterVerified", "secKeepAsReported", "secRestatementIssues", "yahooAnnualBackfill")
DIRECT = ("other-filing", "gross-identity", "operating-identity")
ACC = re.compile(r"\d{10}-\d{2}-\d{6}")
# Look for actual sales lines, not costs, balance-sheet amounts, taxes or
# disclosures about future sales. Unknown/industry-specific components fail closed.
SALES = re.compile(r"Revenue|Sales|RoyaltyIncome|RentalIncome")
NOT_SALES = re.compile(
    r"Tax|Cost|Expense|Deferred|Unearned|Receivable|Payable|Allowance|Liabilit|"
    r"RemainingPerformance|Recognition|Percent|Concentration|CashFlowHedge|"
    r"IncreaseDecrease|Commitment|Obligation|Restricted|ProForma|Provision[Ff]or"
)
# A related-party disclosure is a slice *by counterparty*, not a sibling revenue line.
# These standard healthcare tags are explicit subdivisions of organization revenue.
# A wider tag may pass only a DIRECT proof in their presence, never an extension.
SUBSETS = {"RevenueFromRelatedParties", "RevenuesFromRelatedParties"}
HEALTH_SUBSETS = {
    "HealthCareOrganizationCapitationRevenue",
    "HealthCareOrganizationOtherRevenue",
    "HealthCareOrganizationPatientServiceRevenue",
    "HealthCareOrganizationPatientServiceRevenueLessProvisionForBadDebts",
}
BANK = {"NoninterestIncome", "InterestIncomeExpenseNet"}
ALL = {*LEGACY, *TOTAL, *COST, EXPENSE, OPERATING, GROSS, *INCOME}
# Standard US-GAAP investing cash-flow lines for disposals, not items on
# the revenue side of the income statement. Do not exempt an unknown concept
# merely because its name begins with ProceedsFrom or PaymentsFor.
DISPOSAL_CASH = {
    "ProceedsFromSalesOfBusinessAffiliateAndProductiveAssets",
    "ProceedsFromSalesOfAssetsInvestingActivities",
    "ProceedsFromSalesOfPropertyPlantAndEquipment",
}
EXTENSION_DAYS = 2 * 366


def other_sales(tag):
    return tag not in ALL and tag not in DISPOSAL_CASH and SALES.search(tag) and not NOT_SALES.search(tag)


def date_value(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def frequency(start, end):
    a, b = date_value(start), date_value(end)
    if not a or not b:
        return None
    days = (b - a).days + 1
    return "quarterly" if 80 <= days <= 100 else "annual" if 350 <= days <= 380 else None


def cell(section, key, i):
    c = section.get(key)
    return c[i] if isinstance(c, list) and i < len(c) else None


def values(row, tags):
    return {v for t in tags for v in row.get(t, ())}


def facts_index(payload, cik):
    if str((payload or {}).get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
        return {}, {}, False
    gaap = payload.get("facts", {}).get("us-gaap", {})
    idx, ends = defaultdict(lambda: defaultdict(dict)), defaultdict(set)
    if not any(tag in gaap for tag in LEGACY):
        return idx, ends, False

    # The first pass establishes the exact candidate periods. Include corroborating
    # total tags in OTHER accessions without indexing decades of unrelated statements.
    def enumerated(tag, unit="USD"):
        for p in gaap.get(tag, {}).get("units", {}).get(unit, ()):
            a, b, acc, v, filed = (p.get(k) for k in ("start", "end", "accn", "val", "filed"))
            if (
                not a
                or not b
                or not filed
                or not a <= b <= filed
                or not number(v)
                or not ACC.fullmatch(acc or "")
                or p.get("form") not in ("10-K", "10-K/A", "10-Q", "10-Q/A")
                or any(p.get(k) for k in ("segment", "dimensions", "axis", "dimh", "coreg"))
                or not date_value(filed)
            ):
                continue
            yield (a, b), acc, v

    kinds = {}
    for tag in LEGACY:
        for ab, acc, v in enumerated(tag):
            if ab not in kinds:
                kinds[ab] = frequency(*ab)
            if kind := kinds[ab]:
                ends[kind, ab[1]].add(ab)
                idx[ab][acc].setdefault(tag, set()).add(v)
    for tag in LEGACY:
        for unit in gaap.get(tag, {}).get("units", {}):
            if unit != "USD" and re.fullmatch("[A-Z]{3}", unit):
                for ab, acc, _ in enumerated(tag, unit):
                    if ab in idx and acc in idx[ab]:
                        idx[ab][acc]["ambiguousCurrency"] = {1}
    for tag in gaap:
        if tag in LEGACY or not (tag in ALL or other_sales(tag)):
            continue
        for ab, acc, v in enumerated(tag):
            if ab in idx and (acc in idx[ab] or tag in TOTAL):
                idx[ab][acc].setdefault(tag, set()).add(v)
    return idx, ends, all(gaap.get(t, {}).get("units", {}).get("USD") for t in BANK)


def components(row, tag):
    # Includes even a SMALLER other sales line (not merely the largest line wins).
    return {t for t, vv in row.items() if t != tag and (t in LEGACY or other_sales(t)) and any(v != 0 for v in vv)}


def proves(row, refs, value):
    """Return the best exact filed witness; conflicting totals/bridges are not votes."""
    if any(amount != value for _, _, amount in refs):
        return None, "contradictory-total"
    g, o = values(row, (GROSS,)), values(row, (OPERATING,))
    gross, operating = None, None
    # A bridge must tie exactly to an unambiguous face total. Prefer broad reported
    # costs; goods-only/services-only are never both added to manufacture a cost.
    priority = next((group for group in (COST[:2], COST[2:]) if values(row, group)), ())
    c = values(row, priority)
    if c and g:
        if len(c) != 1 or len(g) != 1 or value - next(iter(c)) != next(iter(g)):
            return None, "contradictory-identity"
        t = next(t for t in priority if t in row)
        gross = {"method": DIRECT[1], "costTag": t, "cost": next(iter(c)), "grossProfit": next(iter(g))}
    x = values(row, (EXPENSE,))
    if x and o:
        if len(x) != 1 or len(o) != 1 or value - next(iter(x)) != next(iter(o)):
            return None, "contradictory-identity"
        operating = {
            "method": DIRECT[2],
            "costTag": EXPENSE,
            "cost": next(iter(x)),
            "operatingIncome": next(iter(o)),
        }
    if refs:
        accn, tag, _ = sorted(refs)[0]
        return {"method": DIRECT[0], "witnessAccn": accn, "totalTag": tag}, None
    return gross or operating, None


def inspect(issuers):
    """Period-level verdict across *all* versions, never the largest or most convenient version."""
    results, anchors, contrary = {}, defaultdict(dict), set()
    for ab, filings in issuers.items():
        points = [(acc, tag, val) for acc, row in filings.items() for tag in LEGACY for val in row.get(tag, ())]
        tags, amounts = {p[1] for p in points}, {p[2] for p in points}
        candidate = None
        status = None
        extras = {x for acc, t, _ in points for x in components(filings[acc], t)}
        allowed = SUBSETS | (HEALTH_SUBSETS if tags == {"HealthCareOrganizationRevenue"} else set())
        if any("ambiguousCurrency" in filings[acc] for acc, _, _ in points):
            status = "ambiguous-currency"
        elif len(tags) != 1 or extras - allowed:
            status = "other-revenue-components"
        elif len(amounts) != 1 or any(v <= 0 for v in amounts):
            status = "conflicting-versions"
        else:
            tag, value = points[0][1:]
            known = [(a, k, v) for a, row in filings.items() for k in TOTAL for v in row.get(k, ())]
            if any(v != value for _, _, v in known):
                status = "contradictory-total"
            else:
                proofs = []
                for acc, _, _ in points:
                    proof, contradiction = proves(
                        filings[acc], [(a, t, v) for a, t, v in known if a != acc], value
                    )
                    if contradiction:
                        status = contradiction
                        break
                    proofs.append((acc, proof))
                if not status and extras:
                    # Without a consolidated tie, even an apparent subdisclosure blocks inference.
                    proofs = [
                        (a, p)
                        for a, p in proofs
                        if p and (p["method"] != "gross-identity" or p["costTag"] in COST[:2])
                    ]
                    if not proofs:
                        status = "other-revenue-components"
                if not status:
                    candidate = (tag, value, proofs)
                    direct = [(acc, proof) for acc, proof in proofs if proof]
                    if direct:
                        anchors[tag][ab] = sorted(direct, key=lambda z: (DIRECT.index(z[1]["method"]), z[0]))[0]
        if status or extras:
            for tag in tags:
                contrary.add((tag, ab[1]))
        results[ab] = (status, candidate)
    return results, anchors, contrary


def receipt(ab, tag, value, acc, proof, cik):
    return {
        "tag": tag,
        "value": value,
        "cik": str(int(cik)),
        "currency": "USD",
        "taxonomy": "us-gaap",
        "start": ab[0],
        "end": ab[1],
        "accn": acc,
        **proof,
    }


def can_anchor(section, i, row):
    # Resolve possible ticker reuse or a different filing basis using independent,
    # same-period and same-accession *stored* amounts. Never take an issuer on its name alone.
    return any(
        number(x := cell(section.get("values", {}), field, i)) and x != 0 and x in values(row, tags)
        for field, tags in ANCHOR.items()
    )


def classify(section, kind, i, cik, idx, ends, outcomes, anchors, contrary, bank):
    end = cell(section, "secEnd", i) or section["end"][i]
    ab = ends.get((kind, end), set())
    if not ab:
        return None, "no-direct-period"
    if len(ab) != 1:
        return None, "ambiguous-start"
    (ab,) = ab
    if bank:
        return None, "bank-income-scope"
    if any(cell(section, k, i) for k in PROTECTED):
        return None, "protected-row"
    status, item = outcomes[ab]
    if status:
        return None, status
    tag, value, proofs = item
    basis = cell(section, "secFilingBasis", i)
    proved = [
        (a, p)
        for a, p in proofs
        if (not basis or isinstance(basis, dict) and a == basis.get("accn")) and can_anchor(section, i, idx[ab][a])
    ]
    if not proved:
        return None, "stored-basis-not-confirmed"
    matches = [(a, p) for a, p in proved if p]
    if matches:
        a, p = min(matches, key=lambda z: (DIRECT.index(z[1]["method"]), z[0]))
        return receipt(ab, tag, value, a, p, cik), None

    # No chained extensions. Two independent, directly proven periods of the same
    # frequency and issuer/tag nearby; no contradictory disclosure near the target.
    day = date_value(end)

    def distance(e):
        return abs((day - date_value(e)).days)

    same = [
        (distance(e), e, a, p["method"])
        for (s, e), (a, p) in anchors[tag].items()
        if e != end and frequency(s, e) == kind and distance(e) <= EXTENSION_DAYS
    ]
    if len({e for _, e, _, _ in same}) < 2 or any(t == tag and distance(e) <= EXTENSION_DAYS for t, e in contrary):
        return None, "no-corroborated-extension"
    a = min(a for a, _ in proved)
    witnesses = []
    for _, e, witness, method in sorted(same):
        if not any(w["end"] == e for w in witnesses):
            witnesses.append({"end": e, "accn": witness, "method": method})
        if len(witnesses) == 2:
            break
    return receipt(ab, tag, value, a, {"method": "other-proven-periods", "witnesses": witnesses}, cik), None


def positions(doc):
    for kind in ("quarterly", "annual"):
        section = doc.get(kind) or {}
        for i, end in enumerate(section.get("end", [])):
            actual = cell(section, "secEnd", i) or end
            if FIRST <= actual <= LAST and cell(section.get("values", {}), "revenue", i) is None:
                yield kind, section, i, end


def fill(doc, cik, payload, targets, proven_kinds):
    """Fill only null cells; return one trace or refusal per input position. No other numerical field changes."""
    idx, ends, bank = facts_index(payload, cik)
    outcomes, anchors, contrary = inspect(idx)
    revisions = (doc.get("quality") or {}).get("revisions") or []
    decisions = []
    for kind, section, i, end in targets:
        proof, why = classify(section, kind, i, cik, idx, ends, outcomes, anchors, contrary, bank)
        if proof and any(
            r.get("kind") in proven_kinds
            and r.get("period") == kind
            and r.get("field") == "revenue"
            and r.get("end") in (end, proof["end"])
            and r.get("old") == proof["value"]
            for r in revisions
        ):
            proof, why = None, "previously-refuted"
        if proof:
            n = len(section["end"])
            section["values"].setdefault("revenue", [None] * n)[i] = proof["value"]
            section.setdefault(SOURCE, [None] * n)[i] = proof
            section.setdefault("fieldSrc", [None] * n)[i] = {
                **(cell(section, "fieldSrc", i) or {}),
                "revenue": "sec",
            }
        decisions.append((kind, end, proof, why))
    return decisions
