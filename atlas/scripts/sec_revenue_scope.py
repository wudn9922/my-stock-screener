"""Same-statement evidence for a contract line mistaken for company revenue.

The ranking of concepts by coverage cannot distinguish a fee from a total.
Index by accession AND duration. Check a whole fiscal year before changing any
of it. A bank stays with sec_bank_revenue, a broker with its net revenue.
"""
from collections import defaultdict

from filing_gross_profit import cell, equal, suspect
from financial_basis_evidence import ACC, day, finite
from fiscal_reconcile import EX, INC, TOTAL
import sec_bank_revenue as bank

KIND = "filed-revenue-scope"
NET = "RevenuesNetOfInterestExpense"
PRETAX = "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"
FINANCE = ("InterestAndDividendIncomeOperating", "NoninterestIncome")
FINANCE_OTHER = ("InterestAndDividendIncomeOperating", "OtherNonoperatingIncomeExpense")
COMPARISON = "revenueComparison"
PAIRS = (
    ("CostsAndExpenses", "OperatingIncomeLoss"),
    ("OperatingExpenses", "OperatingIncomeLoss"),
    ("CostOfRevenue", "GrossProfit"),
    ("CostOfGoodsAndServicesSold", "GrossProfit"),
    ("BenefitsLossesAndExpenses", "OperatingIncomeLoss"),
    ("BenefitsLossesAndExpenses", PRETAX),
    FINANCE, FINANCE_OTHER,
    *((tag, other) for tag in (EX, INC) for other in (
        "RevenueNotFromContractWithCustomer", "OperatingLeaseLeaseIncome", "PremiumsEarnedNet")),
)
INTEREST = ("InterestExpenseOperating", "InterestExpense")
TAGS = {tag for pair in PAIRS for tag in pair} | {TOTAL, NET, *INTEREST, "ExciseAndSalesTaxes"}


def statements(gaap, today):
    """Keep conflicting tags unusable, including when another duplicate agrees."""
    grouped = defaultdict(dict)
    for tag in TAGS:
        entry = gaap.get(tag)
        units = entry.get("units") if isinstance(entry, dict) else None
        points = units.get("USD") if isinstance(units, dict) else None
        for p in points if isinstance(points, list) else ():
            if (not isinstance(p, dict) or p.get("form") not in ("10-Q", "10-K", "10-Q/A", "10-K/A")
                    or not isinstance(p.get("accn"), str) or not ACC.fullmatch(p["accn"])
                    or not finite(p.get("val")) or any(p.get(k) for k in (
                        "segment", "dimensions", "axis", "coreg", "parentSource", "filedForm"))):
                continue
            start, end, filed = (day(p.get(k)) for k in ("start", "end", "filed"))
            if not (start and end and filed and start < end <= filed and p["filed"] <= today):
                continue
            days = (end - start).days
            kind = ("annual" if 350 <= days <= 380 and p["form"].startswith("10-K") else
                    "nine" if 255 <= days <= 285 and p["form"].startswith("10-Q") else
                    "quarterly" if 75 <= days <= 105 else None)
            if not kind:
                continue
            row = grouped[kind, p["end"], p["filed"], p["accn"], p["start"], p["form"]]
            if row.setdefault(tag, p["val"]) != p["val"]:
                row[tag] = None
    index = defaultdict(list)
    for (kind, end, filed, accn, start, form), row in sorted(grouped.items()):
        if any(t in row for t in (TOTAL, NET, EX, INC)):
            index[kind, end].append(dict(row, filed=filed, accn=accn, start=start, end=end, form=form))
    return index


def equation(row):
    total = row.get(TOTAL)
    if not total or total < 0 or suspect(total, row.get("GrossProfit")):
        return None
    net = row.get(NET)
    if NET in row:
        for interest in INTEREST:
            if (net and net > 0 and row.get(interest) and row[interest] > 0
                    and equal(net + row[interest], total)):
                return NET, (TOTAL, interest)
    for a, b in PAIRS:
        if NET in row and (a, b) not in (FINANCE, FINANCE_OTHER):
            continue
        if row.get(a) is not None and row.get(b) is not None and equal(row[a] + row[b], total):
            return TOTAL, (a, b)
    return None


def proof(rows, old):
    """Only replace a line the filing identifies. Never unwind a later scope."""
    totals = [r for r in rows if TOTAL in r]
    if not totals or not finite(old) or old <= 0:
        return None
    row = totals[-1]
    if (len({r["start"] for r in totals}) != 1 or any(
            r["filed"] >= row["filed"] and r is not row and
            (TOTAL in r or old in (r.get(EX), r.get(INC))) for r in rows)):
        return None
    result = equation(row)
    if not result:
        return None
    tag, parts = result
    if old == row[tag]:
        return None
    if not (tag == NET and old == row[TOTAL]):
        if (old not in (row.get(EX), row.get(INC)) or row[TOTAL] <= old
                or row.get("ExciseAndSalesTaxes") or any(old in (r.get(NET), r.get(TOTAL)) for r in rows)):
            return None
        if any(row.get(t) is not None and row.get("GrossProfit") is not None
               and equal(old, row[t] + row["GrossProfit"]) for t in ("CostOfRevenue", "CostOfGoodsAndServicesSold")):
            return None
    return {**{k: row[k] for k in ("start", "end", "accn", "filed")}, "tag": tag,
            "value": row[tag], "inputs": {k: row[k] for k in parts}}


def material(rows, old):
    """Scan original reports only. A comparative printed years later is not an original."""
    first = next((r for r in rows if TOTAL in r), None)
    return bool(finite(old) and old > 0 and first and first[TOTAL] and first["form"] in ("10-Q", "10-K")
                and (day(first["filed"]) - day(first["end"])).days <= 180
                and first[TOTAL] > 1.25 * old and first[TOTAL] - old > 5_000_000
                and any(old in (r.get(EX), r.get(INC)) for r in rows))


def check_year(group, proposals, index, tag):
    """Accept or reject the whole fiscal group. Never solve for a missing Q4."""
    years = [c for c in group if c["kind"] == "annual"]
    quarters = sorted((c for c in group if c["kind"] == "quarterly"), key=lambda c: c["end"])
    values = []
    for c in [*years, *quarters]:
        p = proposals.get(c["key"])
        value = p["value"] if p else c["old"]
        if p and (not c["allowed"] or value <= 0):
            return "protected-source"
        if suspect(value, c["gross"]):
            return "gross-above-sales"
        if not p and value is not None:
            for r in index[c["kind"], c["end"]]:
                if r.get(tag) not in (None, value) and value in (r.get(EX), r.get(INC), r.get(TOTAL), r.get(NET)):
                    return "different-scope"
        values.append(value)
    if (len({c["end"] for c in quarters}) != len(quarters)
            or len({c["fq"] for c in quarters}) != len(quarters)
            or any(c["fq"] not in (1, 2, 3, 4) for c in quarters)):
        return "duplicate-quarter"
    if years:
        if (len(years) != 1 or [q["fq"] for q in quarters] != [1, 2, 3, 4]
                or quarters[-1]["end"] != years[0]["end"] or None in values):
            return "incomplete-year"
        if not equal(values[0], sum(values[1:])):
            return "four-quarter-gap"
    elif any(c["fq"] == 4 for c in quarters):
        return "missing-annual"
    return None


def comparisons(cells, index, changes, tag, *, established=False):
    """A held prior year cannot supply a fee as the denominator of a total.
    Store the comparative only for this pair, never as a change to the prior row.
    """
    years = {c["fy"] for c in cells if c["key"] in changes}
    # An incoming quarter may already have been fixed at extraction. Do not
    # require the old amount to be reintroduced to prove its comparison.
    for c in cells:
        if c["kind"] != "quarterly" or not isinstance(c["fy"], int) or not c["allowed"] or not c["old"]:
            continue
        rows = index["quarterly", c["end"]]
        if any(r.get(tag) == c["old"] and equation(r) and material(rows, r.get(t))
               for r in rows for t in (EX, INC)):
            years.add(c["fy"])
    for current in cells:
        if current["kind"] != "quarterly" or current["fy"] not in years or not current["allowed"]:
            continue
        previous = [b for b in cells if b["kind"] == "quarterly" and b["fy"] == current["fy"] - 1
                    and b["fq"] == current["fq"]]
        if len(previous) != 1 or not previous[0]["allowed"]:
            continue
        base = previous[0]
        rows = index["quarterly", base["end"]]
        if (base["key"] in changes or (not established and not material(rows, base["old"]))
                or not any(r.get(TOTAL) and base["old"] in (r.get(EX), r.get(INC)) for r in rows)
                or any(base["old"] in (r.get(TOTAL), r.get(NET)) for r in rows)):
            continue
        new = changes.get(current["key"], {})
        value = new.get("value", current["old"])
        reports = [r for r in index["quarterly", current["end"]] if TOTAL in r]
        if not reports:
            continue
        report = reports[-1]
        matches = [r for r in rows if r["accn"] == report["accn"]]
        if len(matches) != 1:
            continue
        prior = matches[0]
        now, then = equation(report), equation(prior)
        if (any(r["filed"] > prior["filed"] and base["old"] in (r.get(EX), r.get(INC)) for r in rows)
                or not now or not then or now[0] != then[0] or report[now[0]] != value
                or now[0] != NET and now[1] != then[1]):
            continue
        if (now[0] != tag or prior[tag] <= 0 or prior[tag] == base["old"] or suspect(prior[tag], base["gross"])
                or not 350 <= (day(current["end"]) - day(base["end"])).days <= 380):
            continue
        yield current["key"], dict(accn=report["accn"], tag=tag, value=value, end=current["end"],
                                   baseEnd=base["end"], stored=base["old"], comparable=prior[tag],
                                   inputs={t: report[t] for t in now[1]}, baseInputs={t: prior[t] for t in then[1]})


def select(cells, payload, today, held=None, pairs=None):
    gaap = ((payload or {}).get("facts") or {}).get("us-gaap") or {}
    if not isinstance(gaap, dict) or TOTAL not in gaap or not (EX in gaap or INC in gaap):
        return {}
    if bank.DEPOSITS in gaap and bank.NET_INTEREST in gaap and bank.NONINTEREST in gaap:
        return {}
    index = statements(gaap, today)
    proofs = {}
    groups = defaultdict(list)
    for c in cells:
        if not isinstance(c["fy"], int):
            continue
        groups[c["fy"]].append(c)
        if p := proof(index[c["kind"], c["end"]], c["old"]):
            proofs[c["key"]] = p
    # A gross-to-net switch needs evidence of the existing series definition.
    net = any(c["allowed"] and c["old"] and c["old"] > 0
              and any(c["old"] == r.get(NET) for r in index[c["kind"], c["end"]]) for c in cells)
    changes = {}
    for group in groups.values():
        proposals = {c["key"]: proofs[c["key"]] for c in group if c["key"] in proofs}
        if not any(material(index[c["kind"], c["end"]], c["old"])
                   for c in group if c["key"] in proposals):
            continue
        tag = NET if net else TOTAL
        reason = ("net-gross-conflict" if any(p["tag"] != tag for p in proposals.values())
                  else check_year(group, proposals, index, tag))
        if reason:
            if held is not None:
                held.update(dict.fromkeys(proposals, reason))
        else:
            changes.update(proposals)
    if pairs is not None:
        pairs.update(comparisons(cells, index, changes, NET if net else TOTAL))
    return changes


def candidate(doc):
    # Reuse the archive reader only for series which selected contract sales.
    tags = (doc.get("secConcepts") or {}).get("revenue") or []
    return EX in tags or INC in tags


def stored_cells(doc):
    for kind in ("annual", "quarterly"):
        block = doc.get(kind) or {}
        for i, label in enumerate(block.get("end") or ()):
            end = cell(block, "secEnd", i) or label
            src = (cell(block, "fieldSrc", i) or {}).get("revenue", cell(block, "src", i))
            yield dict(key=(kind, i), kind=kind, end=end, fy=cell(block, "fy", i), fq=cell(block, "fq", i),
                       old=cell(block["values"], "revenue", i), gross=cell(block["values"], "grossProfit", i),
                       allowed=src == "sec" and not cell(block, bank.COLUMN, i))


def repair(doc, payload, today):
    """Called by the bulk-only revenue pass after verifying CIK and eligibility."""
    from sec_revenue_years import apply_marks, extend

    held, pairs = {}, {}

    cells = list(stored_cells(doc))
    changes = select(cells, payload, today, held, pairs)
    # Only extend a series with an independently established scope.
    anchors = [*changes.values(), *pairs.values(),
               *(r["evidence"] for r in (doc.get("quality") or {}).get("revisions", [])
                 if r.get("kind") == KIND and r.get("evidence")),
               *(p for p in (doc.get("quarterly") or {}).get(COMPARISON, []) if isinstance(p, dict))]
    tags = {p.get("tag") for p in anchors}
    gaap = ((payload or {}).get("facts") or {}).get("us-gaap") or {}
    if (tags in ({NET}, {TOTAL}) and (doc.get("annual") or {}).get("end") and isinstance(gaap, dict) and TOTAL in gaap
            and not {bank.DEPOSITS, bank.NET_INTEREST, bank.NONINTEREST} <= gaap.keys()):
        tag = tags.pop()
        index = statements(gaap, today)
        pairs.update(comparisons(cells, index, changes, tag, established=True))
        extend(doc, cells, index, tag, changes)
        updated = [dict(c, old=changes[c["key"]]["value"]) if c["key"] in changes else c for c in cells]
        yield from apply_marks(doc, updated, index, tag)
        revised = {c["end"]: c["old"] for c in updated if c["kind"] == "quarterly" and c["key"] in changes}
        for pair in pairs.values():
            if pair["baseEnd"] in revised:
                pair["stored"] = revised[pair["baseEnd"]]
    for (kind, i), pair in pairs.items():
        section = doc[kind]
        if cell(section, COMPARISON, i) != pair:
            section.setdefault(COMPARISON, [None] * len(section["end"]))[i] = pair
            yield kind, section["end"][i], dict(pair, method="cofiled-comparison"), None
    for (kind, i), reason in held.items():
        if (kind, i) in changes:
            continue
        yield kind, doc[kind]["end"][i], None, reason
    for (kind, i), p in changes.items():
        block = doc[kind]
        values = block["values"]["revenue"]
        entry = dict(kind=KIND, period=kind, end=block["end"][i], secEnd=p["end"], field="revenue",
                     old=values[i], new=p["value"], seen=today, accn=p["accn"], filed=p["filed"], evidence=p)
        doc["quality"].setdefault("revisions", []).append(entry)
        values[i] = p["value"]
        yield kind, entry["end"], dict(p, method="scope-" + p["tag"]), None


def protect(doc, previous):
    if doc.get("market") != "US" or doc.get("currency") != "USD":
        return
    for kind in ("annual", "quarterly"):
        block = doc.get(kind) or {}
        old = (previous or {}).get(kind) or {}
        marks = {cell(old, "secEnd", i) or end: cell(old, "yearBasis", i) or {}
                 for i, end in enumerate(old.get("end") or ())}
        for i, end in enumerate(block.get("end") or ()):
            mark = marks.get(cell(block, "secEnd", i) or end, {})
            if mark.get("revenueScope") or mark.get("revenue") == "scope-unverified":
                target = block.setdefault("yearBasis", [None] * len(block["end"]))
                target[i] = {**{k: v for k, v in mark.items() if k in ("revenueScope", "revenue")}, **(target[i] or {})}
    # Restore the same comparison on a refresh that dropped per-period
    # metadata. The consumer also checks the two exact amounts and ends.
    q = doc.get("quarterly") or {}
    prior = (previous or {}).get("quarterly") or {}
    pairs = {p["end"]: p for p in prior.get(COMPARISON) or () if isinstance(p, dict) and p.get("end")}
    for i, label in enumerate(q.get("end") or ()):
        end = cell(q, "secEnd", i) or label
        if end in pairs and not cell(q, COMPARISON, i):
            q.setdefault(COMPARISON, [None] * len(q["end"]))[i] = pairs[end]
    for source in (previous or {}, doc):
        for r in (source.get("quality") or {}).get("revisions") or ():
            if r.get("kind") != KIND or not r.get("evidence"):
                continue
            block = doc.get(r["period"]) or {}
            for i, end in enumerate(block.get("end") or ()):
                if (cell(block, "secEnd", i) or end) != r["secEnd"]:
                    continue
                values = block.get("values", {})
                if cell(values, "revenue", i) == r["old"]:
                    values["revenue"][i] = r["new"]
                revisions = doc.setdefault("quality", {}).setdefault("revisions", [])
                if r not in revisions:
                    revisions.append(r)


def on_extraction(result, payload):
    """Apply the same proof after coverage ranking, before publishing concepts."""
    from build_financials import fiscal_quarter, fiscal_year, fy_end_month
    if not isinstance(payload, dict) or not any(
            t in (tags.get("revenue") or ()) for tags in result.period_concepts.values() for t in (EX, INC)):
        return
    month = fy_end_month([p["end"] for p in result.annual])
    if not month:
        return
    cells = []
    for kind in ("annual", "quarterly"):
        for i, item in enumerate(getattr(result, kind)):
            end, values = item["end"], item["values"]
            fy, fq = (fiscal_year(end), None) if kind == "annual" else fiscal_quarter(end, month)
            cells.append(dict(key=(kind, i), kind=kind, end=end, fy=fy, fq=fq,
                              old=values.get("revenue"), gross=values.get("grossProfit"),
                              allowed=True))
    pairs = {}
    for (kind, i), p in select(cells, payload, "9999-12-31", pairs=pairs).items():
        item = getattr(result, kind)[i]
        item["values"]["revenue"] = p["value"]
        result.period_concepts[kind, item["end"]]["revenue"] = [p["tag"]]
    for (kind, i), pair in pairs.items():
        getattr(result, kind)[i]["extra"][COMPARISON] = pair
