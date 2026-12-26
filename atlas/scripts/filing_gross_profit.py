"""Review *suspect* statement lines; never infer the cost or sales from gross profit.

One SEC observation here means one issuer, taxonomy, unit, start, end and accession;
the three columns in a published Atlas row need not have any of those in common.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import math
import re


TOTALS = ("Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerExcludingAssessedTax",
          "RevenueFromContractWithCustomerIncludingAssessedTax", "Revenue")
COSTS = ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfSales")
PARTS = ("SalesRevenueGoodsNet", "SalesRevenueServicesNet", "InterestAndOtherIncome",
         "InvestmentIncomeNonoperating", "NonoperatingIncomeExpense", "OtherOperatingIncomeExpenseNet",
         "RevenueFromRelatedParties", "RevenuesFromTransactionsWithOtherOperatingSegmentsOfSameEntity",
         "CashFlowHedgeGainLossReclassifiedToRevenueNet", "DisposalGroupIncludingDiscontinuedOperationRevenue",
         "RevenueFromGovernmentGrants")
GROSS = "GrossProfit"
FIELDS = ("revenue", "costOfRevenue", "grossProfit")
KIND = "filed-gross-review"
# The filing's consolidated income-statement *labels*, not financial overrides.
# Footnote facts in Companyfacts have no statement role; do not teach the wrong
# label to every issuer or assume that a product-sales line always totals sales.
# https://www.sec.gov/Archives/edgar/data/102109/000114420412036899/v314940_10k.htm
# https://www.sec.gov/Archives/edgar/data/102109/000114420413036855/v345934_10k.htm
# https://www.sec.gov/Archives/edgar/data/1820190/000119312526151455/sclx-20251231.htm
FACE_ROLES = {
    ("102109", "0001144204-12-036899"): ("SalesRevenueGoodsNet", None),
    ("102109", "0001144204-13-036855"): ("SalesRevenueGoodsNet", None),
    ("1820190", "0001193125-26-151455"): ("Revenues", "CostOfRevenue"),
}
# The current SEC ticker directory calls this issuer DCM. Only for pre-rename statements.
HISTORICAL_CIK = {"UUU": (102109, "2024-03-31")}


def number(v):
    return isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v)


def equal(a, b):
    return number(a) and number(b) and math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-6)


def suspect(sales, gross):
    return number(sales) and number(gross) and sales > 0 and gross > sales and not equal(gross, sales)


def cell(section, key, i):
    col = section.get(key, [])
    return col[i] if isinstance(col, list) and i < len(col) else None


def fiscal_kind(start, end):
    try:
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    except (TypeError, ValueError):
        return None
    return "annual" if 335 <= days <= 395 else "quarterly" if 70 <= days <= 110 else None


def indexed(payload, currency, cik):
    """Reject segmented/dimensional, different units, transition fragments and duplicate conflicting tags."""
    out = defaultdict(dict)
    if not payload or str(payload.get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
        return out
    for tax in ("us-gaap", "ifrs-full"):
        raw = payload.get("facts", {}).get(tax, {})
        for tag in (*TOTALS, *COSTS, *PARTS, GROSS):
            for fact in raw.get(tag, {}).get("units", {}).get(currency, []):
                if (fact.get("form", "").removesuffix("/A") not in {"10-K", "10-Q", "20-F", "40-F", "6-K"}
                        or not number(fact.get("val")) or any(fact.get(k) for k in ("segment", "dimensions", "axis"))):
                    continue
                end, start, accn = (fact.get(k) for k in ("end", "start", "accn"))
                kind = fiscal_kind(start, end)
                if kind is None or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accn or ""):
                    continue
                row = out[(kind, end)].setdefault((tax, start, accn), {})
                row.setdefault(tag, set()).add(fact["val"])
    return out


@dataclass(frozen=True)
class Decision:
    category: str
    reason: str
    field: str = "grossProfit"
    value: int | float | None = None
    source: str = ""
    tags: tuple = ()
    inputs: tuple = ()
    also_cost: int | float | None = None


def unique(row, tags):
    populated = [(tag, val) for tag in tags for val in row.get(tag, ())]
    if not populated or len({val for _, val in populated}) != 1:
        return None, None
    return populated[0]


def partial_witness(facts, sales):
    for tag in PARTS:
        if sales not in facts.get(tag, ()):
            continue
        if tag not in ("SalesRevenueGoodsNet", "SalesRevenueServicesNet"):
            return True
        other = "SalesRevenueServicesNet" if tag == "SalesRevenueGoodsNet" else "SalesRevenueGoodsNet"
        if any(v != 0 for v in facts.get(other, ())) or any(v > sales for key in TOTALS for v in facts.get(key, ())):
            return True
    return False


def decision_for_filing(cik, accn, facts, values):
    sales, cost, gross = values
    face = FACE_ROLES.get((str(cik).lstrip("0"), accn))
    rev_tag, r = unique(facts, (face[0],) if face else TOTALS)
    cost_tag, c = unique(facts, (face[1],) if face and face[1] else COSTS)
    _, g = unique(facts, (GROSS,))
    partial = partial_witness(facts, sales)
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{accn}-index.htm"

    # Companyfacts sometimes also calls a *segment* Revenues. Independently
    # matching filed gross + cost to a separately tagged total can distinguish
    # sales without inventing it. A second eligible total must agree.
    revs = (face[0],) if face else (*TOTALS, "SalesRevenueGoodsNet", "SalesRevenueServicesNet")
    costs = (face[1],) if face and face[1] else COSTS
    matches = {(rt, rv, ct, cv) for rt in revs if len(facts.get(rt, ())) == 1 for rv in facts[rt]
               for ct in costs if len(facts.get(ct, ())) == 1 for cv in facts[ct]
               if equal(rv - cv, g) and equal(g, gross)}
    # A product subtotal is not total sales when the filing also reports
    # nonzero service sales (or vice versa) without an independent total tag.
    goods, services = ("SalesRevenueGoodsNet", "SalesRevenueServicesNet")
    matches = {m for m in matches if m[0] not in (goods, services) or face or
               not any(n != 0 for n in facts.get(services if m[0] == goods else goods, ())) or
               any(m[1] in facts.get(t, ()) for t in TOTALS)}
    if len({(rv, cv) for _, rv, _, cv in matches}) == 1:
        rt, rv, ct, cv = sorted(matches)[0]
        if equal(rv, sales) and cv < 0:
            if not equal(cost, cv):
                return Decision("cost", "filed-negative-cost", "costOfRevenue", cv, url, (rt, ct, GROSS), (rv, cv, g))
            return Decision("keep", "filed-negative-cost", value=g, source=url, tags=(rt, ct, GROSS), inputs=(rv, cv, g))
        if rv != sales and rv > 0 and cv >= 0:
            return Decision("revenue", "filed-total-cost-gross-agree", "revenue", rv, url,
                            (rt, ct, GROSS), (rv, cv, g), cv if number(cost) and cost != cv else None)
    # An unmistakable partial sales/non-operating line: keep the *filed* gross.
    # A keyed face-role citation or an independent cost + gross identity is
    # necessary to establish the alternative really is total sales.
    if partial and equal(g, gross) and number(r) and r != sales and (bool(face) or (number(c) and equal(r, g + c))):
        return Decision("revenue", "filed-total-not-component", "revenue", r, url, (rev_tag, GROSS), (r, g))
    if (partial and equal(g, gross)) or not equal(r, sales):
        return None
    if number(c) and c < 0 and equal(r - c, gross) and (g is None or equal(g, gross)):
        if not equal(cost, c):
            return Decision("cost", "filed-negative-cost", "costOfRevenue", c, url, (rev_tag, cost_tag, GROSS), (r, c, g))
        return Decision("keep", "filed-negative-cost", value=gross, source=url, tags=(rev_tag, cost_tag), inputs=(r, c))
    if not number(c):
        return None
    # Do not write an arithmetic estimate from independently mixed periods or
    # replace a real negative expense because a vendor row looks unusual.
    if c >= 0 and ((equal(cost, c) and (g is None or equal(g, gross) or equal(g, r-c)))
                   or (cost is None and (equal(g, gross) or equal(g, r-c)))):
        return Decision("gross", "filed-revenue-less-cost", value=r-c, source=url, tags=(rev_tag, cost_tag), inputs=(r, c))
    return None


def decide(cik, rows, values):
    found = []
    seen_partial = False
    for (_, _, accn), facts in sorted(rows.items()):
        d = decision_for_filing(cik, accn, facts, values)
        if d:
            found.append(d)
        seen_partial |= (equal(unique(facts, (GROSS,))[1], values[2])
                         and partial_witness(facts, values[0]))
    if seen_partial:
        # A filing directly identifies this as a partial revenue. A different
        # filing simply tagging the same number Revenues must not overturn it.
        found = [d for d in found if d.category in ("revenue", "keep", "cost")]
    if found and len({(d.field, d.value, d.category, d.also_cost) for d in found}) == 1:
        return found[-1]
    if seen_partial:
        return Decision("revenue-unverified", "partial-sales-no-proved-total", "revenue", values[0])
    return Decision("unverified", "conflicting-filings" if found else "no-matching-filing-scope")
