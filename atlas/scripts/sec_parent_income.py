"""Net income of the shareholders where a filer tags only the total (offline, no request).

SEC filers with minority interests tag two profits: NetIncomeLoss (the company's shareholders) and ProfitLoss (with the
part of the minority owners). Some tag the first only in their 10-K (FCX, SPG, QSR), so the quarters took ProfitLoss and
one file held both: FCX 2025Q3 1,247 million next to 674 million for its shareholders, which are what EPS and the P/E
count. The same filing states the minority part, so the shareholders' figure is a subtraction; it is added to the payload
as the NetIncomeLoss the filer left out, and everything after it (nine-month differences, fourth quarters) works as
usual. A period without that line, or whose earnings per share fit the total clearly better, stays as filed.
"""
from collections import defaultdict
from copy import deepcopy

import sec_parse

PARENT, TOTAL = "NetIncomeLoss", "ProfitLoss"
MINORITY = ("NetIncomeLossAttributableToNoncontrollingInterest", "MinorityInterestInNetIncomeLossOfConsolidatedEntities")
COMMON = "NetIncomeLossAvailableToCommonStockholdersBasic"
EPS, SHARES = "EarningsPerShareDiluted", "WeightedAverageNumberOfDilutedSharesOutstanding"
FORMS = sec_parse.ANNUAL_FORMS | sec_parse.QUARTERLY_FORMS
CENT, SAME = 0.0051, 0.01        # EPS is filed in cents; preferred dividends and participating shares are small
NOTED = {"annual": 4, "quarterly": 8}       # newest changes listed in quality.revisions, whose length is capped


def _points(gaap, tag, unit="USD"):
    entry = gaap.get(tag)
    units = entry.get("units") if isinstance(entry, dict) else None
    points = units.get(unit) if isinstance(units, dict) else None
    return [p for p in points if isinstance(p, dict) and type(p.get("val")) in (int, float) and p.get("start")
            ] if isinstance(points, list) else []


def with_parent_income(facts):
    """The companyfacts payload with the NetIncomeLoss its filings state only as total minus minority interest."""
    gaap = ((facts or {}).get("facts") or {}).get("us-gaap") if isinstance(facts, dict) else None
    if not isinstance(gaap, dict):
        return facts
    filed = {(p["start"], p.get("end")) for p in _points(gaap, PARENT)}

    def by_filing(tag, unit="USD"):
        return {(p["start"], p.get("end"), p.get("accn")): p["val"] for p in _points(gaap, tag, unit)}

    minority = {**by_filing(MINORITY[1]), **by_filing(MINORITY[0])}
    if not minority:
        return facts
    common, eps, shares = by_filing(COMMON), by_filing(EPS, "USD/shares"), by_filing(SHARES, "shares")
    added = []
    for point in _points(gaap, TOTAL):
        key = (point["start"], point.get("end"), point.get("accn"))
        if key[:2] in filed or key not in minority or point.get("form") not in FORMS:
            continue
        total, part = point["val"], minority[key]
        witness, count = common.get(key), shares.get(key) or 0
        if witness is None and eps.get(key) and count:
            witness = eps[key] * count
        if witness is not None and abs(total - part - witness) > (
                abs(total - witness) + max(CENT * count, SAME * abs(witness))):
            continue
        added.append({**point, "val": total - part})
    if not added:
        return facts
    entry = gaap.get(PARENT) if isinstance(gaap.get(PARENT), dict) else {}
    units = entry.get("units") if isinstance(entry.get("units"), dict) else {}
    changed = {**gaap, PARENT: {**entry, "units": {**units, "USD": [*(units.get("USD") or []), *added]}}}
    return {**facts, "facts": {**facts["facts"], "us-gaap": changed}}


def mixed(document):
    """The stored file took ProfitLoss for some of its periods."""
    return TOTAL in ((document.get("secConcepts") or {}).get("netIncome") or [])


def repair_document(document, parsed, facts, seen):
    """
    → the stored file with the shareholders' net income where it held the total, or None. parsed is the extraction of
    with_parent_income(facts); a stored figure changes only when it is exactly the total SEC has for that period.
    """
    if not mixed(document):
        return None
    index = sec_parse._Facts(facts)
    result = deepcopy(document)
    changes = defaultdict(list)
    for kind in NOTED:
        block = result.get(kind) or {}
        column, ends = (block.get("values") or {}).get("netIncome") or [], block.get("end") or []
        own = block.get("secEnd") or [None] * len(ends)
        rows = {row["end"]: row["values"].get("netIncome") for row in getattr(parsed, kind)}
        for i, end in enumerate(ends[:len(column)]):
            day = own[i] or end
            new, old = rows.get(day), column[i]
            if old is None or new is None or old == new \
                    or parsed.period_concepts[kind, day].get("netIncome") != [PARENT]:
                continue
            when = sec_parse.parse_day(day)
            total = (sec_parse._annual_flow(index, TOTAL, when) if kind == "annual" else index._quarter(TOTAL, when))
            if total is None or sec_parse.clean_value(total.value if kind == "annual" else total[0]) != old:
                continue
            column[i] = new
            changes[kind].append({"kind": "parent-income", "period": kind, "end": end, "field": "netIncome",
                                  "old": old, "new": new, "seen": seen})
    if not changes:
        return None
    result.setdefault("quality", {}).setdefault("revisions", []).extend(
        item for kind, items in changes.items() for item in items[-NOTED[kind]:])
    result["secConcepts"]["netIncome"] = parsed.concepts.get("netIncome") or [PARENT]
    return result
