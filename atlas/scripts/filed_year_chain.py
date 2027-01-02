"""Reconcile one complete domestic reporting year. The CSV is not an input to any decision."""
from copy import deepcopy
from datetime import timedelta
from statistics import median

import build_financials as fin
import fiscal_editions as editions
import fiscal_reconcile as fiscal
from financial_basis_evidence import day
from fiscal_reconcile import at
from fiscal_rows import possible_successor

PARENT = "NetIncomeLoss"
COMMON = "NetIncomeLossAvailableToCommonStockholdersBasic"
ALL = "ProfitLoss"
MINORITY = "NetIncomeLossAttributableToNoncontrollingInterest"
SALES = ("Revenues", "SalesRevenueNet", fiscal.EX, fiscal.INC)
TOTALS = (*SALES, "RegulatedAndUnregulatedOperatingRevenue")
COSTS, OPERATING = "CostsAndExpenses", "OperatingIncomeLoss"
ANNUALS = ("10-K", "10-K/A")
INTERIMS = ("10-Q", "10-Q/A")


def next_day(text):
    return (day(text) + timedelta(days=1)).isoformat()


def line(rows, tag, start=None):
    return [r for r in rows if r["ns"] == "us-gaap" and r["unit"] == "USD" and r["tag"] == tag
            and (start is None or r["start"] == start)]


def unique(rows):
    """Duplicate identical contexts are harmless; never choose between differing amounts or accessions."""
    if rows and len({(r["start"], r["accn"], r["filed"], r["val"]) for r in rows}) == 1:
        return rows[0]


def in_filing(rows, fact, tag, start):
    return unique([r for r in line(rows, tag, start) if (r["accn"], r["filed"]) == (fact["accn"], fact["filed"])])


def recent(rows):
    return unique([r for r in rows if r["filed"] == max(x["filed"] for x in rows)]) if rows else None


def age(r):
    return (day(r["filed"]) - day(r["end"])).days


def cohort(r):
    return 0 if age(r) <= 200 else 1 if 330 <= age(r) <= 550 else 2 if 695 <= age(r) <= 915 else None


def cycle(index, g, year, latest, original_year):
    """Exact intervals, tag, filing cohort and co-filed 9M. Prefer a direct fourth quarter."""
    tag = year["tag"]
    ends = g.ends[1:]
    starts = [year["start"], *(next_day(e) for e in ends[:-1])]
    generation = cohort(year)
    groups = [line(index["Q", e], tag, s) for e, s in zip(ends, starts, strict=True)]
    # An early annual with the same amount is NOT a witness to a later revised interim.
    pre = [in_filing(rows, year, tag, s) for rows, s in zip(groups, starts, strict=True)]
    support, parts = [year], []
    for k, rows in enumerate(groups[:3]):
        own = [p for p in rows if p["form"] in INTERIMS and p["fp"] == f"Q{k + 1}"
               and generation is not None and cohort(p) == generation and p["filed"] <= year["filed"]]
        direct = pre[k]
        if direct is None:
            if not (direct := unique(own)):
                return None
        elif own and not all(p["val"] == direct["val"] for p in own):
            # An annual table may explicitly recast interim filings. Require its own 9M as well.
            if not in_filing(index["9M", ends[2]], year, tag, starts[0]):
                return None
        if any(p["filed"] > year["filed"] and p["form"] in INTERIMS and p["val"] != direct["val"] for p in rows):
            return None
        # The latest annual can print an incorrectly dated table (e.g. ENS).
        # If it disagrees, require the ORIGINAL annual's four printed periods, 9M,
        # and repeated contemporary/next-year quarter. Never accept a later wrong sum.
        if year["accn"] != latest["accn"] and (late := in_filing(rows, latest, tag, starts[k])) and late["val"] != direct["val"]:
            if (year["accn"] != original_year["accn"] or not all(pre)
                    or not any(x["form"] in INTERIMS and x["val"] == direct["val"] for x in rows)):
                return None
        parts.append(direct)
    nine_group = index["9M", ends[2]]
    nine = in_filing(nine_group, year, tag, starts[0]) or in_filing(nine_group, parts[2], tag, starts[0])
    if nine is None and pre[2]:
        matches = [p for p in line(nine_group, tag, starts[0]) if p["form"] in INTERIMS
                   and p["fp"] == "Q3" and cohort(p) == generation and p["filed"] <= year["filed"]
                   and (q3 := in_filing(groups[2], p, tag, starts[2])) and q3["val"] == parts[2]["val"]]
        nine = unique(matches)
    if not nine or sum(r["val"] for r in parts) != nine["val"]:
        return None
    if any(p["filed"] > year["filed"] and p["form"] in INTERIMS and p["val"] != nine["val"]
           for p in line(nine_group, tag, starts[0])):
        return None
    fourth = year["val"] - nine["val"]
    printed = pre[3]
    if not printed:
        compatible = [r for r in groups[3] if r["form"] in ANNUALS]
        if compatible:
            if any(p["val"] != fourth for p in compatible):
                return None
            printed = recent(compatible)
    if printed and printed["val"] != fourth:
        return None
    if g.field == "revenue" and min(fourth, *(p["val"] for p in parts)) < 0:
        return None
    if not printed and fourth != g.values[4]:
        # A residual alone cannot prove a reversal of sign or an extreme fourth quarter.
        scale = median(abs(p["val"]) for p in parts)
        if not scale or abs(fourth) > 4 * scale or (all(r["val"] > 0 for r in parts) and fourth < 0) or (
                all(r["val"] < 0 for r in parts) and fourth > 0):
            return None
    q4 = printed or {**year, "start": starts[3], "val": fourth, "derived": "FY-9M", "nineMonthAccession": nine["accn"]}
    support.extend([*parts, nine])
    if printed:
        support.append(printed)
    return [latest, *parts, q4], support


def series(rows, tag):
    records = [r for r in line(rows, tag) if r["form"] in ANNUALS]
    if not records or len({r["start"] for r in records}) != 1:
        return None
    last = recent(records)
    if not last:
        return None
    firsts = [r for r in records if r["form"] == "10-K" and age(r) <= 200]
    first = unique([r for r in firsts if r["filed"] == min(x["filed"] for x in firsts)]) if firsts else None
    return first, last, records


def filed_amount(payload, tag, like):
    """One undimensioned USD amount of the same filing and dates, from a line the period index does not carry."""
    block = ((payload.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}
    values = {p["val"] for p in (block.get("units") or {}).get("USD") or [] if fiscal.finite(p.get("val"))
              and all(p.get(k) == like[k] for k in ("accn", "filed", "start", "end"))}
    return next(iter(values)) if len(values) == 1 else None


def explained_difference(payload, stored, gap):
    """A hedging loss or an excise tax inside the same filing can be why the broader line is NOT the total."""
    for tag in (payload.get("facts") or {}).get("us-gaap") or {}:
        if "Excise" in tag or ("Derivative" in tag and "GainLoss" in tag):
            value = filed_amount(payload, tag, stored)
            if value and abs(value) > .2 * abs(gap):
                return True
    return False


def other_statement_total(g, rows, payload):
    """The stored quarters add up to another total revenue line of the filing behind the stored annual.

    A contract-only line (NJR), one revenue category (OWL) or a segment note that includes affiliates (CNNE) can be
    stored as the annual while the quarters already are the income statement. The quarters must then stay. The other
    line is the statement's revenue when it less total costs is the filed operating income, or when that identity is
    not filed, it is the broader line and no hedging or excise line explains the gap. → (annual fact or None to keep everything, evidence), or None when no such line exists.
    """
    total = sum(g.values[1:])
    if total == g.values[0]:
        return None
    for stored in reversed([r for t in TOTALS for r in line(rows, t) if r["form"] in ANNUALS and r["val"] == g.values[0]]):
        other = [x for t in TOTALS if t != stored["tag"]
                 if (x := in_filing(rows, stored, t, stored["start"])) and x["val"] == total]
        if not other:
            continue
        costs, operating = (filed_amount(payload, t, stored) for t in (COSTS, OPERATING))
        if costs is not None and operating is not None:
            if stored["val"] - costs == operating:
                return None
            if total - costs == operating:
                return other[0], [other[0], stored, *({**stored, "tag": t, "val": v}
                                                     for t, v in ((COSTS, costs), (OPERATING, operating)))]
        if total > stored["val"]:
            unclear = explained_difference(payload, stored, total - stored["val"])
            return None if unclear else other[0], [other[0], stored]
    return None


def protected(doc, g, proposed):
    for k, (j, p) in enumerate(zip((g.i, *g.js), proposed, strict=True)):
        if p is None or p["val"] == g.values[k]:
            continue
        kind = "quarterly" if k else "annual"
        b = doc[kind]
        if any(r.get("kind") in fin.PROVEN_KINDS and r.get("period") == kind and r.get("field") == g.field
               and r.get("end") in (b["end"][j], g.ends[k])
               and (r.get("new") == g.values[k] or r.get("old") == p["val"])
               for r in doc.get("quality", {}).get("revisions", [])):
            return True
        if (at(b, "fieldSrc", j) or {}).get(g.field, at(b, "src", j)) != "sec":
            return True
        if g.field == "revenue":
            if (at(b, "yearBasis", j) or {}).get("revenueScope") or at(b, "revenueComparison", j):
                return True
            gross, cost = (at(b["values"], name, j) for name in ("grossProfit", "costOfRevenue"))
            if fiscal.finite(gross) and gross > p["val"] and not (fiscal.finite(cost) and cost < 0):
                return True
            if fiscal.finite(gross) and fiscal.finite(cost) and gross + cost == g.values[k]:
                return True
    return False


def plan(doc, g, index, payload):
    rows = index["FY", g.ends[0]]
    if editions.ambiguous(doc, g) or possible_successor(rows):
        return "unconfirmed-period-or-issuer", [], [], None
    if g.field == "revenue" and (found := other_statement_total(g, rows, payload)):
        proposed = [found[0], None, None, None, None]
        if not found[0] or protected(doc, g, proposed):
            return "quarters-match-another-filed-total", [], found[1], None
        return "filed-statement-revenue-annual", proposed, found[1], None
    tags = SALES if g.field == "revenue" else (PARENT, COMMON)
    if g.field == "netIncome" and not any(line(rows, t) for t in tags):
        # A consolidated net income is only a usable proxy if it is the sole earnings line.
        if any(line(index[k, e], t) for k, e in [("FY", g.ends[0]), *(("Q", x) for x in g.ends[1:])]
               for t in (*tags, MINORITY)):
            return "parent-income-not-proven", [], [], None
        tags = (ALL,)
    defs = {tag: data for tag in tags if (data := series(rows, tag))}
    if not defs:
        return "no-filed-annual-line", [], [], None
    # Do not select an older concept after a later filing establishes a new figure.
    if g.field == "netIncome":
        latest_parent = max(v[1]["filed"] for v in defs.values())
        defs = {k: v for k, v in defs.items() if v[1]["filed"] == latest_parent}
        for tag in (PARENT, COMMON):
            if tag not in defs or defs[tag][1]["val"] == g.values[0]:
                continue
            year = defs[tag][1]
            total = in_filing(rows, year, ALL, year["start"])
            nci = in_filing(rows, year, MINORITY, year["start"])
            if total and nci and nci["val"] and total["val"] - nci["val"] == year["val"]:
                # A rounded supplemental consolidated figure is not a restatement of parent income.
                totals = line(rows, ALL, year["start"])
                if any(p["val"] == g.values[0] for p in totals) and not any(
                        p["val"] == g.values[0] for v in defs.values() for p in v[2]):
                    proposed = [year, None, None, None, None]
                    # Verify each unchanged interim independently; a different quarterly common/preferred
                    # allocation must not be overwritten to make a parent annual add up.
                    first = defs[tag][0]
                    proof = cycle(index, g, year, year, first) if first else None
                    if proof and all(p["val"] == old for p, old in zip(proof[0][1:], g.values[1:], strict=True)):
                        if not protected(doc, g, proposed):
                            return "filed-parent-annual", proposed, [year, total, nci, *proof[1]], None
                    return "consolidated-vs-parent-unmatched-interims", [], [year, total, nci], None
    # Parent income and the common-share numerator can both be right (e.g. preferred
    # dividends). A separate annual total of the other valid scope is not a bad
    # annual just because four single-quarter common-share figures sum to it.
    stored_scope_has_interims = any(
        last["val"] == g.values[0] and first and all(
            line(index["Q", e], t, start) for e, start in zip(
                g.ends[1:4], (first["start"], *(next_day(x) for x in g.ends[1:3])), strict=True))
        for t, (first, last, _years) in defs.items()
    ) if g.field == "netIncome" else False
    # A year-only correction needs four independently verified existing quarters. Identify
    # the stored annual in a *different line of the same filing*, not just by its magnitude.
    if g.field == "netIncome" and sum(g.values[1:]) != g.values[0]:
        matched_years = []
        for tag, (first, latest, years) in defs.items():
            if not first or latest["val"] != sum(g.values[1:]):
                continue
            competing = [x for alt in (SALES if g.field == "revenue" else (ALL, PARENT, COMMON)) if alt != tag
                         if (x := in_filing(rows, latest, alt, latest["start"])) and x["val"] == g.values[0]]
            if not competing:
                continue
            # An issuer can have both a parent and a common EPS numerator. Switch only if
            # all quarters (including a co-filed 9M) independently prove the incoming scope.
            for annual in reversed(years):
                if annual["val"] != latest["val"]:
                    continue
                match = cycle(index, g, annual, latest, first)
                if match and all(p["val"] == old for p, old in zip(match[0][1:], g.values[1:], strict=True)):
                    proposed = [latest, None, None, None, None]
                    if not protected(doc, g, proposed):
                        matched_years.append(("filed-matching-annual", proposed, [*match[1], latest, *competing], None))
                    break
        if len(matched_years) == 1:
            if stored_scope_has_interims:
                return "both-income-scopes-appear-in-interims-and-annual", [], matched_years[0][2], None
            return matched_years[0]
    anchored = {t: v for t, v in defs.items() if v[1]["val"] == g.values[0]}
    if not anchored:
        # Never select a competing definition solely because the numbers add up.
        return "annual-scope-unproven", [], [], None
    plans, firsts = [], []
    for tag, (first, latest, years) in anchored.items():
        if not first:
            continue
        restated = first["val"] != latest["val"]
        if restated:
            firsts.append((first, latest))
        for year in reversed(years):
            if year["val"] != latest["val"] or not unique([p for p in years if p["accn"] == year["accn"]]):
                continue
            match = cycle(index, g, year, latest, first)
            if not match:
                continue
            proposals, proof = match
            if restated:
                # Restating the annual alone doesn't establish a revised quarter. Look for an
                # explicitly republished, differently valued single quarter in the new edition.
                restated_interims = [
                    p for p in proposals[1:4] if p["filed"] > first["filed"]
                    and any(x["val"] != p["val"] and cohort(x) == 0
                            for x in line(index["Q", p["end"]], tag, p["start"]))
                ]
                if not restated_interims or any(
                        p["filed"] <= first["filed"] for p in proposals[1:4]):
                    continue
                if any(v[1]["val"] != latest["val"] for v in defs.values()):
                    continue
            if (proposals[-1].get("derived") and any(r.get("kind") == "parent-income"
                    and r.get("period") == "annual" and r.get("end") in (g.ends[0], doc["annual"]["end"][g.i])
                    and r.get("new") == latest["val"] for r in doc.get("quality", {}).get("revisions", []))
                    and any(p["val"] != old for p, old in zip(proposals[1:4], g.values[1:4], strict=True))):
                continue
            if g.field == "netIncome" and any(v[1]["val"] != latest["val"] for v in defs.values()):
                # Pick neither parent vs common solely on the basis of a matching annual.
                # The old quarter row must be identifiable as the other income line.
                if not all(p["val"] == old or any(
                        x["val"] == old for t in (*defs, ALL) if t != tag
                        for x in line(index["Q", p["end"]], t, p["start"]))
                        for p, old in zip(proposals[1:], g.values[1:], strict=True)):
                    continue
            # When two revenue definitions compete, accept the broader annual total
            # only if the other complete annual line independently explains the stored quarters.
            if g.field == "revenue" and any(v[1]["val"] != g.values[0] for v in defs.values()):
                old_total = sum(g.values[1:])
                if not (tag in ("Revenues", "SalesRevenueNet") and any(
                        v[1]["val"] == old_total for v in defs.values()) or all(
                        (in_filing(index["Q", e], first, tag, s) is not None)
                        for e, s in zip(g.ends[1:], (first["start"], *(next_day(v) for v in g.ends[1:4])), strict=True))):
                    continue
            previous = (at(doc["annual"], "fiscalEdition", g.i) or {}).get(g.field, {})
            if (restated and proposals[-1].get("derived") and previous.get("edition") == "held"
                    and previous.get("reason") == "A-recast-partial" and previous.get("latest") == latest["accn"]
                    and (at(doc["quarterly"], "secFilingBasis", g.js[-1]) or {}).get("asReported")):
                continue
            if not protected(doc, g, proposals):
                plans.append(("filed-restated-chain" if restated else "filed-same-scope-chain", proposals, proof))
            break
    if len({tuple(r["val"] for r in p) for _, p, _ in plans}) == 1:
        return *plans[0], None
    if len(plans) > 1:
        return "ambiguous-filing-chains", [], [], None
    if firsts and len({(f["val"], f["accn"], l["accn"]) for f, l in firsts}) == 1:
        return "restated-year-only", [], list(firsts[0]), firsts[0]
    return "no-comparable-five-period-chain", [], [], None


def review(document, payload, today):
    gaps = list(fiscal.gaps(document, screen=True))
    if not gaps or not editions.domestic(document) or not payload:
        return document, [], set()
    index = fiscal.index_facts(payload, "USD", today, editions=True)
    doc, rows, owned = document, [], set()
    for g in gaps:
        why, proposed, support, pair = plan(document, g, index, payload)
        changed = []
        if proposed or pair:
            owned.add((g.i, g.field))
            if doc is document:
                doc = deepcopy(document)
        if pair:
            first, latest = pair
            receipt = {"accession": first["accn"], "filed": first["filed"], "restatedBy": latest["accn"]}
            held = at(doc["annual"], "firstReported", g.i) or {}
            if not held or all(held.get(k) == v for k, v in receipt.items()):
                editions.put(doc["annual"], "firstReported", g.i, {**held, **receipt, g.field: first["val"]})
                for j in g.js:
                    block = doc["quarterly"]
                    mark = at(block, fiscal.MARK, j) or {}
                    if not mark.get(g.field):
                        editions.put(block, fiscal.MARK, j, {**mark, g.field: "restated-year-only"})
            else:
                why = "first-receipt-conflicts-with-other-field"
        for pos, p in enumerate(proposed):
            if not p or g.values[pos] == p["val"]:
                continue
            kind = "quarterly" if pos else "annual"
            b = doc[kind]
            j = g.js[pos-1] if pos else g.i
            r = fin.revision(fiscal.KIND, kind, b["end"][j], g.field, g.values[pos], p["val"], today)
            r.update(secEnd=g.ends[pos], accn=p["accn"], filed=p["filed"], reason=why, concept=p["tag"],
                     evidence=[*support], **{k: p[k] for k in ("derived", "nineMonthAccession") if k in p})
            doc.setdefault("quality", {}).setdefault("revisions", []).append(r)
            changed.append((kind, g.ends[pos], g.values[pos], p["val"], p["accn"]))
            b["values"][g.field][j] = p["val"]
            if pos:
                editions.put(b, fiscal.MARK, j, {**(at(b, fiscal.MARK, j) or {}), g.field: "filed-scope-change"})
            elif (at(b, fiscal.MARK, j) or {}).get(g.field) == "D-incomplete-total":
                # The held note said this annual was only part of the total; it no longer is.
                mark = {k: v for k, v in at(b, fiscal.MARK, j).items() if k != g.field}
                editions.put(b, fiscal.MARK, j, mark or None)
        rows.append(dict(symbol=doc["symbol"], fy=g.fy, field=g.field, reason=why, old=g.values,
                         new=[p["val"] if p else o for p, o in zip(proposed, g.values, strict=True)] if proposed else g.values,
                         firstReported=at(doc["annual"], "firstReported", g.i), changed=changed, evidence=support))
    return doc, rows, owned
