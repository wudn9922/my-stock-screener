"""Fill only missing recent domestic USD revenue, from filed statements (no HTTP).

Companyfacts does not include issuer extensions. For those, an offline reviewed
face-statement receipt is useful; an unknown tag or missing filing is NOT zero.
"""

from collections import Counter, defaultdict
from datetime import timedelta

from build_financials import PROVEN_KINDS
from sec_legacy_total_sales import ACC, PROTECTED, cell, date_value, number

TOTAL = ("Revenues", "SalesRevenueNet", "RegulatedAndUnregulatedOperatingRevenue")
ASC606 = "RevenueFromContractWithCustomerExcludingAssessedTax"
INCOME = ("NetIncomeLoss", "ProfitLoss")
NET_INTEREST, NONINTEREST = "InterestIncomeExpenseNet", "NoninterestIncome"
EXPENSE, OPERATING, GROSS = "CostsAndExpenses", "OperatingIncomeLoss", "GrossProfit"
COST = "CostOfRevenue", "CostOfGoodsAndServicesSold"
OPEX = "OperatingExpenses"
BANK_EXP = "NoninterestExpense"
PRETAX = ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic")
PROVISION = ("ProvisionForLoanLeaseAndOtherLosses", "ProvisionForCreditLosses",
             "ProvisionForLoanAndLeaseLosses")
TAGS = {*TOTAL, ASC606, *INCOME, EXPENSE, OPEX, OPERATING, GROSS, *COST, NET_INTEREST,
        NONINTEREST, BANK_EXP, PRETAX[0], *PROVISION}
PROOF = "recentRevenueProof"
PENDING = "recentRevenuePending"
NO_REVENUE = "申報明示尚無營收；未列數字，保留空白"
MISSING = "沒有可核實的單季總營收；未將缺值當作零"
CURRENT = "申報版本、期間或損益表口徑無法核實"
REASON_CODES = {NO_REVENUE: "filed-no-revenue", MISSING: "recent-revenue-unverified",
                CURRENT: "recent-revenue-basis"}


def targets(doc):
    q = doc.get("quarterly") or {}
    ends = q.get("end") or []
    if not all(isinstance(end, str) and date_value(end) for end in ends) or len(set(ends)) != len(ends):
        return []
    return [i for i in sorted(range(len(ends)), key=ends.__getitem__)[-4:]
            if cell(q.get("values", {}), "revenue", i) is None]


def prior_sales(doc):
    ends = (doc.get("quarterly") or {}).get("end") or []
    if not ends or not (latest := date_value(max(ends))):
        return False
    for k in ("quarterly", "annual"):
        section = doc.get(k) or {}
        for i, end in enumerate(section.get("end") or []):
            value = cell(section.get("values", {}), "revenue", i)
            if number(value) and value != 0 and (d := date_value(end)) and 0 <= (latest-d).days <= 3 * 366:
                return True
    return False


def index(payload, lower, upper):
    """One exact duration in one original accession; strip dimensions and mixed currencies."""
    rows = defaultdict(lambda: defaultdict(set))
    currency_conflicts = set()
    for tag, concept in (payload.get("facts", {}).get("us-gaap") or {}).items():
        if tag not in TAGS:
            continue
        for unit, records in (concept.get("units") or {}).items():
            for p in records:
                start, end, accn = (p.get(k) for k in ("start", "end", "accn"))
                if (not isinstance(end, str) or not lower <= end <= upper or not date_value(start)
                        or not date_value(end) or not date_value(p.get("filed"))
                        or not start <= end <= p["filed"] or not ACC.fullmatch(accn or "")
                        or p.get("form") not in ("10-K", "10-Q", "10-K/A", "10-Q/A")
                        or any(p.get(k) for k in ("segment", "dimensions", "axis", "dimh", "coreg"))
                        or not number(p.get("val"))):
                    continue
                key = (start, end, accn)
                if unit == "USD":
                    rows[key][tag].add(p["val"])
                    rows[key]["form"].add(p["form"])
                    rows[key]["filed"].add(p["filed"])
                elif len(unit) == 3 and unit.isalpha() and unit.isupper():
                    currency_conflicts.add(key)
    for key in currency_conflicts:
        if key in rows:
            rows[key]["currencyConflict"] = {True}
    return rows


def one(row, tags):
    possibilities = {v for tag in tags for v in row.get(tag, ())}
    return next(iter(possibilities)) if len(possibilities) == 1 else None


def whole(row):
    """A bank's ASC606 amount is usually *fees*, not the whole income statement."""
    explicit = one(row, TOTAL)
    # Even if one tag looks respectable, disagreement at the same scope is not proof.
    if explicit is None and any(row.get(tag) for tag in TOTAL):
        return None
    if NET_INTEREST in row or NONINTEREST in row:
        nii, fees = one(row, [NET_INTEREST]), one(row, [NONINTEREST])
        exp, tax, provision = one(row, [BANK_EXP]), one(row, PRETAX[:1]), one(row, PROVISION)
        if None not in (nii, fees, exp, tax, provision) and nii + fees == exp + tax + provision:
            value = nii + fees
            return (value, "net-interest+noninterest", "bank-statement") if explicit in (None, value) else None
        # Net interest is also used by REITs. Without the complete bank
        # reconciliation use only an explicit whole-statement receipt.
        return None
    contract = one(row, [ASC606])
    if explicit is not None:
        if contract is not None and contract != explicit:
            return None
        # A recognised label can itself be a mis-tagged component. If the
        # same statement supplies a complete cost bridge, it must not disagree.
        comparisons = [(one(row, COST), one(row, [GROSS])), (one(row, [EXPENSE]), one(row, [OPERATING]))]
        if any(explicit != a+b for a, b in comparisons if None not in (a, b)):
            return None
        # A "Revenues" fact from a note is not a statement line: when the operating
        # loss equals the operating expenses, the statement itself shows no revenue.
        opex, op = one(row, [OPEX]), one(row, [OPERATING])
        if explicit != 0 and None not in (opex, op) and op + opex == 0 and not any(row.get(t) for t in (*COST, GROSS)):
            return None
        if explicit < 0 and not any(None not in pair for pair in comparisons):
            return None
        return explicit, next(t for t in TOTAL if explicit in row.get(t, ())), "filed-total"
    if contract is None:
        return None
    cost, gross = one(row, COST), one(row, [GROSS])
    exp, op = one(row, [EXPENSE]), one(row, [OPERATING])
    checks = [contract == a+b for a, b in ((cost, gross), (exp, op)) if None not in (a, b)]
    if checks and all(checks):
        return contract, ASC606, "filed-total-identity"
    return None


def anchored(row, income):
    # The row may disclose both parent-attributable and consolidated NI. Prefer
    # the parent-attributable tag whenever available; never take the best fit.
    tag = next((t for t in INCOME if row.get(t)), None)
    return number(income) and income != 0 and tag is not None and one(row, [tag]) == income


def own_statement(row, end, fiscal_quarter):
    """A later comparative is a conflicting-version check, not an original-quarter anchor."""
    if len(row.get("filed", ())) != 1 or len(row.get("form", ())) != 1:
        return False
    form = next(iter(row["form"]))
    if form not in ("10-Q", "10-K") or (fiscal_quarter in (1, 2, 3, 4)
            and form != ("10-K" if fiscal_quarter == 4 else "10-Q")):
        return False
    return 0 <= (date_value(next(iter(row["filed"]))) - date_value(end)).days <= 150


def get_proof(q, i, rows, cik, receipts):
    end = cell(q, "secEnd", i) or q["end"][i]
    income = cell(q["values"], "netIncome", i)
    basis = cell(q, "secFilingBasis", i)
    if any(cell(q, k, i) for k in PROTECTED) or basis and not isinstance(basis, dict):
        return None, CURRENT
    options, conflict, seen = [], False, False
    for (start, close, accn), row in rows.items():
        if close != end or not 80 <= (date_value(end)-date_value(start)).days + 1 <= 100:
            continue
        result = whole(row)
        if not result:
            # Do not select another accession/curated value around an explicit
            # contradiction among consolidated totals or a complete cost bridge.
            if any(row.get(t) for t in TOTAL) and anchored(row, income):
                totals = {v for t in TOTAL for v in row.get(t, ())}
                conflict |= (len(totals) != 1 or (NET_INTEREST not in row and NONINTEREST not in row))
            continue
        if result[0] == 0 and result[2] == "bank-statement":
            continue
        seen = True
        value, tag, method = result
        if row.get("currencyConflict") or len(row["form"]) != 1 or len(row["filed"]) != 1:
            conflict = True
            continue
        # An amendment is not silently preferred over an original, nor vice versa.
        options.append((value, {"value": value, "method": method, "tag": tag, "start": start, "end": end,
                               "accn": accn, "filed": next(iter(row["filed"])),
                               "cik": str(cik), "currency": "USD"},
                        anchored(row, income) and own_statement(row, end, cell(q, "fq", i))))
    pre_revenue = False
    for receipt in receipts:
        if receipt["end"] != end or str(receipt["cik"]).lstrip("0") != str(cik).lstrip("0"):
            continue
        if receipt["method"] == "explicit-no-revenue":
            pre_revenue |= number(income) and receipt["netIncome"] == income
            continue
        if receipt["method"] == "sec-face-extension":
            # FSDS has a rounded duration (qtrs), not the exact start. Require a
            # second witness: same original accession, actual 80–100-day USD GAAP
            # net-income context in the bulk file AND the stored quarter.
            spans = {start for (start, close, accn), r in rows.items()
                     if close == end and accn == receipt["accn"] and not r.get("currencyConflict")
                     and r["form"] in ({"10-Q"}, {"10-K"}) and anchored(r, income)
                     and r["filed"] == {receipt["filed"]}
                     and 80 <= (date_value(close)-date_value(start)).days + 1 <= 100}
            if len(spans) != 1 or receipt["netIncome"] != income:
                continue
            receipt = {**receipt, "start": spans.pop()}
        seen = True
        options.append((receipt["value"], receipt, number(income) and receipt["netIncome"] == income))
    if pre_revenue and not options and not conflict:
        return None, NO_REVENUE
    # A statement that says 'no revenue' and a separately printed GAAP zero
    # agree. The text alone is never a numeric zero; a nonzero amount conflicts.
    if (conflict or (pre_revenue and any(v != 0 for v, _, _ in options))
            or len({v for v, _, _ in options}) > 1
            or len({p["start"] for _, p, _ in options if "start" in p}) > 1):
        return None, CURRENT
    valid = [p for _, p, anchor in options if anchor and (not basis or basis.get("accn") == p["accn"])]
    if valid:
        return min(valid, key=lambda p: (p["method"] != "filing-face", p["accn"])), None
    if options or basis:
        return None, CURRENT

    # Cumulative evidence must actually coexist in one filing: same fiscal
    # origin, accession, USD, consolidated context, same total tag. Exact sum
    # of all earlier *stored* contiguous quarters must reproduce its prior YTD.
    ends = [cell(q, "secEnd", j) or e for j, e in enumerate(q["end"])]
    fy, fq = cell(q, "fy", i), cell(q, "fq", i)
    if not isinstance(fy, int) or fq not in (2, 3, 4):
        return None, MISSING
    js = []
    for n in range(1, fq):
        matches = [j for j in range(len(ends)) if cell(q, "fy", j) == fy and cell(q, "fq", j) == n]
        if len(matches) != 1 or not number(cell(q["values"], "revenue", matches[0])):
            return None, CURRENT if seen else MISSING
        js.append(matches[0])
    prev = ends[js[-1]]
    expected = sum(q["values"]["revenue"][j] for j in js)
    for (start, close, accn), row in rows.items():
        if close != end or not (prior := rows.get((start, prev, accn))):
            continue
        if row.get("currencyConflict") or prior.get("currencyConflict") or row["form"] != prior["form"]:
            continue
        if any(other_end in (prev, end) and other_start == start
               and any(tag in other and (other[tag] != (row if other_end == end else prior).get(tag))
                       for tag in TOTAL) for (other_start, other_end, _), other in rows.items()):
            continue  # A later vintage reports a different total: no blind subtraction.
        if row["filed"] != prior["filed"] or not own_statement(row, end, fq):
            continue
        if any(not 80 <= (date_value(e)-date_value(s)).days+1 <= 100
               for s, e in zip([start]+[(date_value(ends[j])+timedelta(days=1)).isoformat() for j in js],
                               [ends[j] for j in js]+[end], strict=True)):
            continue
        here, before = whole(row), whole(prior)
        if not here or not before or here[1] != before[1] or here[1] not in TOTAL or before[0] != expected:
            continue
        # Revenue reconciliation alone cannot prove continuing vs consolidated
        # scope. The filing's own NI difference must tie to this stored quarter.
        tag = next((t for t in INCOME if t in row and t in prior), None)
        a, b = (one(row, [tag]), one(prior, [tag])) if tag else (None, None)
        if not number(income) or income == 0 or None in (a, b) or a - b != income:
            continue
        value = here[0] - before[0]
        if value == 0:  # Explicit printed zero only, not an inferred zero.
            continue
        options.append((value, {"value": value, "method": "same-filing-ytd", "tag": here[1],
                               "start": start, "end": end, "accn": accn, "cik": str(cik), "currency": "USD",
                               "ytd": here[0], "priorEnd": prev, "priorYtd": before[0]}, True))
    # Two different vintages/denominators are not interchangeable even if the
    # differences accidentally agree.
    if options and len({(v, p["start"], p["ytd"], p["priorYtd"]) for v, p, _ in options}) == 1:
        return min((p for _, p, _ in options), key=lambda p: p["accn"]), None
    return None, CURRENT if seen or options else MISSING


def apply(doc, cik, payload, receipts=()):
    q = doc.get("quarterly") or {}
    indices = targets(doc)
    if (not indices or doc.get("market") != "US" or doc.get("currency") != "USD" or doc.get("foreignReporter")
            or doc.get("adrRatio") or doc.get("currencyHistory")):
        return False, []
    n = len(q["end"])
    if (not isinstance(q.get("values"), dict)
            or any(k in q and (not isinstance(q[k], list) or len(q[k]) != n)
                   for k in (PROOF, PENDING, "fieldSrc", "secEnd", "fy", "fq", *PROTECTED))
            or any(k in q["values"] and (not isinstance(q["values"][k], list) or len(q["values"][k]) != n)
                   for k in ("netIncome", "revenue"))):
        return False, []
    if not cik or not isinstance(payload, dict) or str(payload.get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
        return False, []
    starts = [date_value(cell(q, "secEnd", i) or q["end"][i]) for i in indices]
    if not all(starts):
        return False, []
    rows = index(payload, (min(starts)-timedelta(days=395)).isoformat(), max(starts).isoformat())
    revisions = (doc.get("quality") or {}).get("revisions") or []
    changed, result = False, []
    for i in indices:
        p, why = get_proof(q, i, rows, cik, receipts)
        if p and any(r.get("kind") in PROVEN_KINDS and r.get("period") == "quarterly"
                     and r.get("end") in (q["end"][i], p["end"]) and r.get("field") == "revenue"
                     and r.get("old") == p["value"] for r in revisions):
            p, why = None, CURRENT
        if p:
            q["values"].setdefault("revenue", [None]*n)[i] = p["value"]
            q.setdefault(PROOF, [None]*n)[i] = p
            q.setdefault("fieldSrc", [None]*n)[i] = {**(cell(q, "fieldSrc", i) or {}), "revenue": "sec"}
            changed = True
        if not p and why != NO_REVENUE and cell(q, PROOF, i) is not None:
            q[PROOF][i] = None
            changed = True
        if not p and why == NO_REVENUE:
            source = next((r for r in receipts if r["method"] == "explicit-no-revenue"
                           and r["end"] == (cell(q, "secEnd", i) or q["end"][i])
                           and str(r["cik"]).lstrip("0") == str(cik).lstrip("0")
                           and r["netIncome"] == cell(q["values"], "netIncome", i)), None)
            if source and cell(q, PROOF, i) != source:
                q.setdefault(PROOF, [None]*n)[i] = source
                changed = True
        if cell(q, PENDING, i) != why:
            q.setdefault(PENDING, [None]*n)[i] = why
            changed = True
        result.append((q["end"][i], p, why))
    if PENDING in q and not any(q[PENDING]):
        del q[PENDING]
    return changed, result


def counts(results):
    return dict(Counter(p["method"] if p else reason for _, p, reason in results))
