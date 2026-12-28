"""Reconcile the history of an established SEC revenue series, one fiscal year at a time."""
from collections import defaultdict
from datetime import timedelta

from filing_gross_profit import cell, suspect
from financial_basis_evidence import day, finite
from fiscal_reconcile import EX, INC, TOTAL
import sec_revenue_scope as scope


def basis(row):
    """Interest expense has two equivalent tag names. Other equations are distinct."""
    result = scope.equation(row)
    return (scope.NET, (TOTAL,)) if result and result[0] == scope.NET else result


def receipt(row, tag):
    return {**{k: row[k] for k in ("start", "end", "accn", "filed")}, "tag": tag,
            "value": row[tag], "inputs": {k: row[k] for k in scope.equation(row)[1]}}


def edition(row):
    age = (day(row["filed"]) - day(row["end"])).days
    if age <= 180:
        return 0
    if 350 <= age <= 530:
        return 1
    return None


def complete_year(index, year, quarters, tag):
    """Use a single vintage of Q1..3, validated against Q3's nine months.
    A new annual presentation can first appear in the following year's
    comparative quarters. Never roll a recast annual back to its old version.
    """
    if ([c["fq"] for c in quarters] != [1, 2, 3, 4] or quarters[-1]["end"] != year["end"]
            or not all(c["allowed"] and finite(c["old"]) for c in [year, *quarters])):
        return
    annuals = [r for r in index["annual", year["end"]] if tag in r]
    if not annuals:
        return
    annual = annuals[-1]
    definition = basis(annual)
    if (not definition or definition[0] != tag
            or any(basis(r) == definition and r[tag] != annual[tag] for r in annuals)
            or any(r["filed"] == annual["filed"] and r != annual for r in annuals)):
        return
    filings = [index["quarterly", c["end"]] for c in quarters]
    versions = [[r for r in reports if tag in r] for reports in filings[:3]]
    if not all(versions):
        return
    # Prefer the latest presentation of the FY. If an interim report
    # changed basis again (before a new FY was filed), use the complete
    # original interim set only when it proves that same original FY.
    rows = []
    start = annual["start"]
    for reports in versions:
        latest = reports[-1]
        if (not basis(latest) or any(r["filed"] == latest["filed"] and r != latest for r in reports)
                or basis(latest) != definition and edition(annual) != 0):
            return
        # Unexplained corrections within the same presentation cannot
        # be assigned to this annual statement by filing date alone.
        if len({r[tag] for r in reports if basis(r) == definition}) > 1:
            return
        rows.append([r for r in reports if r["start"] == start and basis(r) == definition
                     and r["form"].startswith("10-Q")])
        start = (day(latest["end"]) + timedelta(days=1)).isoformat()
    if not 75 <= (day(annual["end"]) - day(start)).days <= 105:
        return
    if any(not reports for reports in rows):
        return
    for vintage in (0, 1):
        options = [[r for r in reports if edition(r) == vintage] for reports in rows]
        if all(len(opts) == 1 for opts in options):
            rows = [opts[0] for opts in options]
            break
    else:
        return
    if len({r["accn"] for r in rows}) != 3 or not rows[0]["filed"] < rows[1]["filed"] < rows[2]["filed"]:
        return
    nine = [r for r in index["nine", rows[-1]["end"]] if r["accn"] == rows[-1]["accn"]]
    if (len(nine) != 1 or nine[0]["start"] != annual["start"] or nine[0]["filed"] != rows[-1]["filed"]
            or basis(nine[0]) != definition or nine[0][tag] != sum(r[tag] for r in rows)):
        return
    fourth = annual[tag] - nine[0][tag]
    if fourth <= 0 or any(tag in r and r[tag] != fourth for r in filings[-1]):
        return
    proofs = [receipt(r, tag) for r in [annual, *rows]]
    proofs.append(dict(proofs[0], start=start, value=fourth, annual=annual[tag], nine=receipt(nine[0], tag)))
    proposals = {}
    for c, proof in zip([year, *quarters], proofs, strict=True):
        if suspect(proof["value"], c["gross"]):
            return
        if c["old"] == proof["value"]:
            continue
        if c["fq"] != 4:
            reports = index[c["kind"], c["end"]]
            if (any(r.get(tag) == c["old"] or r.get("ExciseAndSalesTaxes") for r in reports)
                    or not any(c["old"] in (r.get(EX), r.get(INC), r.get(TOTAL) if tag == scope.NET else None)
                               for r in reports)):
                return
        proposals[c["key"]] = proof
    return proposals


def groups(cells):
    by_year = defaultdict(list)
    for c in cells:
        if isinstance(c["fy"], int):
            by_year[c["fy"]].append(c)
    for fy in sorted(by_year):
        group = by_year[fy]
        years = [c for c in group if c["kind"] == "annual"]
        quarters = sorted((c for c in group if c["kind"] == "quarterly"), key=lambda c: c["end"])
        yield years, quarters


def extend(doc, cells, index, tag, changes):
    for years, quarters in groups(cells):
        if len(years) != 1 or any(c["key"] in changes for c in years + quarters):
            continue
        if not quarters or cell(doc["quarterly"], "derived", quarters[-1]["key"][1]) != 1:
            continue
        proposals = complete_year(index, years[0], quarters, tag)
        if proposals:
            changes.update(proposals)


def changed_interim_basis(quarters, index, tag, previous):
    """A new Q3 can reclassify Q1 and Q2 without reprinting either."""
    if [c["fq"] for c in quarters] != [1, 2, 3] or not all(finite(c["old"]) for c in quarters):
        return False
    last = quarters[-1]
    for r in index["nine", last["end"]]:
        if (edition(r) == 0 and basis(r) and r.get(tag) and basis(r) != previous
                and r[tag] != sum(c["old"] for c in quarters)
                and any(q["accn"] == r["accn"] and q.get(tag) == last["old"] and basis(q) == basis(r)
                        for q in index["quarterly", last["end"]])):
            return True
    return False


def boundaries(cells, index, tag):
    """Keep a verified year usable when its quarters cannot be reconciled.
    Distinguish a known change of presentation from an unverified amount.
    """
    marks = {}
    breaks = defaultdict(list)
    reprinted = set()
    previous = None
    for years, quarters in groups(cells):
        if len(years) != 1:
            if not years and tag == scope.NET:
                for c in quarters:
                    if any(r.get(TOTAL) and c["old"] in (r.get(EX), r.get(INC)) and r.get(tag) != c["old"]
                           for r in index["quarterly", c["end"]]):
                        marks[c["key"]] = {"revenue": "scope-unverified"}
            if not years and changed_interim_basis(quarters, index, tag, previous):
                breaks["quarterly"].append(quarters[-1]["end"])
            continue
        year = years[0]
        reports = index["annual", year["end"]]
        totals = [r for r in reports if r.get(tag) == year["old"] and basis(r)]
        complete = len(quarters) == 4 and all(finite(c["old"]) for c in quarters)
        # Four individually rounded thousands can differ by two thousand.
        # The write gate above always requires exact equality.
        gap = complete and finite(year["old"]) and abs(year["old"] - sum(c["old"] for c in quarters)) > 2000
        if totals:
            definition = basis(totals[-1])
            changed = (previous and previous != definition and previous[0] == definition[0] == TOTAL
                       and previous[1][0] == definition[1][0])
            first_total = not previous and gap and any(year["old"] not in (r.get(EX), r.get(INC)) for r in totals)
            if changed or first_total:
                breaks["annual"].append(year["end"])
            previous = definition
        elif any(r.get(tag) and year["old"] in (r.get(EX), r.get(INC)) and r[tag] != year["old"]
                 and basis(r) for r in reports) or (tag == scope.NET and gap):
            marks[year["key"]] = {"revenue": "scope-unverified"}
        if gap and (totals or tag == scope.NET):
            for c in quarters:
                # A proven fee is incomparable with a total but may have
                # a separate co-filed comparison. Unknowns stay blocked.
                rows = index["quarterly", c["end"]]
                if any(r.get(tag) == c["old"] and basis(r) for r in rows):
                    continue
                if any(basis(r) and r.get(tag) and c["old"] in (r.get(EX), r.get(INC)) for r in rows):
                    marks[c["key"]] = {"revenueScope": "contract-" + str(c["fy"])}
                else:
                    marks[c["key"]] = {"revenue": "scope-unverified"}
        # A previously reported contract quarter can be reprinted as a
        # different total. Without an aligned full year, isolate the changed
        # quarter from its old neighbours, keeping exact co-filed pairs.
        if not complete and totals:
            for c in quarters:
                rows = index["quarterly", c["end"]]
                if (any(r.get(tag) == c["old"] and basis(r) for r in rows)
                        and any(tag not in r and any(r.get(t) not in (None, c["old"]) for t in (EX, INC))
                                for r in rows)):
                    reprinted.add(c["key"])
    for c in cells:
        if c["kind"] == "quarterly" and reprinted and c["old"] is not None and c["key"] not in marks:
            if c["key"] not in reprinted and not any(r.get(tag) == c["old"] and basis(r)
                                                       for r in index["quarterly", c["end"]]):
                marks[c["key"]] = {"revenueScope": "prior-presentation"}
        boundary = next((d for d in breaks[c["kind"]] if c["end"] < d), None)
        if boundary and c["key"] not in marks and c["old"] is not None:
            marks[c["key"]] = {"revenueScope": "before-" + boundary}
    return marks


def apply_marks(doc, cells, index, tag):
    desired = boundaries(cells, index, tag)
    for c in cells:
        kind, i = c["key"]
        block = doc[kind]
        old = cell(block, "yearBasis", i) or {}
        if old.get("revenue") not in (None, "scope-unverified"):
            continue  # Independent reconciliation takes precedence.
        mark = {k: v for k, v in old.items() if k not in ("revenueScope", "revenue")}
        mark.update(desired.get(c["key"], {}))
        if mark != old:
            block.setdefault("yearBasis", [None] * len(block["end"]))[i] = mark or None
            yield kind, block["end"][i], dict(mark, method="scope-marker"), None
