"""Reconcile complete fiscal years against duration facts. Never solve for a missing quarter."""
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from typing import NamedTuple

from financial_basis_evidence import ACC, EPS, NET, SH, day, finite

KIND = "filed-fiscal-comparison"
MARK = "yearBasis"
EX = "RevenueFromContractWithCustomerExcludingAssessedTax"
INC = "RevenueFromContractWithCustomerIncludingAssessedTax"
TAX = "ExciseAndSalesTaxes"
TOTAL = "Revenues"
NCI = "NetIncomeLossAttributableToNoncontrollingInterest"
SALES = (TOTAL, EX, INC, "SalesRevenueNet", "RevenuesNetOfInterestExpense",
         "RegulatedAndUnregulatedOperatingRevenue", "SalesRevenueGoodsNet", "SalesRevenueServicesNet")
TAGS = {"revenue": SALES, "netIncome": NET}
CONTEXT = {"revenue": (TAX, "InterestIncomeExpenseNet", "NoninterestIncome", "RevenueNotFromContractWithCustomer",
                       "OperatingExpenses", "OperatingIncomeLoss", "GrossProfit", "CostOfRevenue", "CostOfGoodsAndServicesSold"),
           "netIncome": (EPS, SH, NCI, "NetIncomeLossAvailableToCommonStockholdersBasic",
                         "IncomeLossFromDiscontinuedOperationsNetOfTax")}
FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A", "20-F", "20-F/A", "6-K"}


def at(section, name, i):
    col = section.get(name) or []
    return col[i] if i < len(col) else None


def end(section, i):
    return at(section, "secEnd", i) or section["end"][i]


class Gap(NamedTuple):
    fy: int
    field: str
    i: int
    js: tuple
    ends: tuple
    values: tuple


def comparisons(doc, *, screen=False, raw=False):
    """Legacy comparative tests use the original materiality guard. The USD
    screen also reports duplicate labels, but never uses them as write proof.
    """
    if screen and (doc.get("market") != "US" or doc.get("currency") != "USD"):
        return
    a, q = doc.get("annual") or {}, doc.get("quarterly") or {}
    groups = defaultdict(list)
    for j, fy in enumerate(q.get("fy") or []):
        groups[fy].append(j)
    for i, fy in enumerate(a.get("fy") or []):
        js = tuple(groups[fy])
        if screen:
            if type(fy) is not int or fy < 2012:
                continue
            # Reproduce the label-based comparison, including the last printed
            # Q4 when the company has two fiscal ends in one calendar year.
            owners = [j for j in js if at(q, "fiscalYearEnd", j) == end(a, i)]
            if not raw:
                js = owners or [j for j in js if not at(q, "fiscalYearEnd", j)]
            by_number = {at(q, "fq", j): j for j in js}
            js = tuple(by_number[n] for n in range(1, 5) if n in by_number)
        elif any(at(q, "fiscalYearEnd", j) not in (None, end(a, i)) for j in js):
            continue
        if not fy or [at(q, "fq", j) for j in js] != [1, 2, 3, 4]:
            continue
        for field in TAGS:
            values = (at(a["values"], field, i), *(at(q["values"], field, j) for j in js))
            if not all(map(finite, values)):
                continue
            yield Gap(fy, field, i, js, (end(a, i), *(end(q, j) for j in js)), values)


def material(values, screen):
    diff = abs(values[0] - sum(values[1:]))
    if screen:
        return diff > max(100_000, .02 * abs(values[0]))
    denominator = max(map(abs, values))
    return denominator > 1_000_000 and diff > .03 * denominator


def gaps(doc, *, screen=False, raw=False):
    for gap in comparisons(doc, screen=screen, raw=raw):
        if material(gap.values, screen):
            yield gap


def index_facts(payload, currency, today, *, editions=False):
    """Keep the period, unit and whole filing identity, including competing definitions."""
    units_by_tag = {EPS: f"{currency}/shares", SH: "shares"}
    if editions:
        from fiscal_rows import UNITS
        units_by_tag.update(UNITS)
    index = defaultdict(list)
    for ns, fields in (payload.get("facts") or {}).items():
        if ns not in ("us-gaap", "ifrs-full"):
            continue
        names = (*SALES, *NET, *CONTEXT["revenue"], *CONTEXT["netIncome"], "Revenue", "ProfitLossAttributableToOwnersOfParent")
        if editions:
            names += ("RevenueFromContractsWithCustomers", *units_by_tag)
        for tag in dict.fromkeys(names):
            unit = units_by_tag.get(tag, currency)
            item = fields.get(tag)
            units = item.get("units") if isinstance(item, dict) else None
            if not isinstance(units, dict):
                continue
            for p in units.get(unit) or []:
                if (not isinstance(p, dict) or not isinstance(p.get("form"), str) or p["form"] not in FORMS
                        or not finite(p.get("val")) or not isinstance(p.get("accn"), str) or not ACC.fullmatch(p["accn"])
                        or any(p.get(k) for k in ("segment", "dimensions", "axis", "coreg", "parentSource", "filedForm"))
                        or not all(day(p.get(k)) for k in ("start", "end", "filed"))
                        or not p["start"] < p["end"] <= p["filed"] <= today):
                    continue
                length = (day(p["end"]) - day(p["start"])).days
                kind = "FY" if 350 <= length <= 380 else "Q" if 75 <= length <= 105 else "9M" if 255 <= length <= 285 else None
                if editions and 165 <= length <= 200:
                    kind = "H1"
                if not kind or kind == "FY" and p["form"].startswith("10-Q"):
                    continue
                row = {k: p[k] for k in ("accn", "form", "filed", "start", "end", "val")}
                if editions:
                    row.update(fy=p.get("fy"), fp=p.get("fp"))
                index[kind, p["end"]].append(dict(row, tag=tag, unit=unit, ns=ns))
    for rows in index.values():
        rows.sort(key=lambda p: (p["filed"], p["accn"], p["tag"], p["start"]))
    return index


def unique(rows, tag, accn, start):
    hits = [p for p in rows if p["tag"] == tag and p["accn"] == accn and p["start"] == start]
    if len({p["val"] for p in hits}) == 1:
        return hits[0]["val"]
    return None


def original(rows, tag):
    for p in rows:
        if (p["tag"] == tag and p["form"] in ("10-K", "10-Q")
                and (day(p["filed"]) - day(p["end"])).days <= 200):
            peers = [r for r in rows if r["filed"] == p["filed"] and r["tag"] == tag]
            return p if len({(r["start"], r["accn"], r["val"]) for r in peers}) == 1 else None
    return None


def extreme(old, new):
    return old * new < 0 or abs(new - old) > max(1_000_000, .5 * abs(old))


def supports(rows, p, value):
    """An independent equation in the *later* accession, never another copy of the same tag."""
    def get(tag):
        return unique(rows, tag, p["accn"], p["start"])

    if p["tag"] in NET:
        total, parent, minority = get("ProfitLoss"), get("NetIncomeLoss"), get(NCI)
        if minority is not None:
            if p["tag"] == NET[0] and total is not None and total - minority == value:
                return True
            if p["tag"] == NET[1] and parent is not None and parent + minority == value:
                return True
        eps, shares = get(EPS), get(SH)
        return (p["tag"] == NET[0] and eps and shares and shares > 0 and eps * value > 0
                and abs(eps * shares - value) <= shares * .0051)
    if p["tag"] in SALES:
        for a, b in (("OperatingExpenses", "OperatingIncomeLoss"), ("GrossProfit", "CostOfRevenue"),
                     ("GrossProfit", "CostOfGoodsAndServicesSold")):
            if get(a) is not None and get(b) is not None and get(a) + get(b) == value:
                return True
    if p["tag"] == TOTAL:
        for a, b in (("InterestIncomeExpenseNet", "NoninterestIncome"), (EX, "RevenueNotFromContractWithCustomer")):
            if get(a) is not None and get(b) is not None and get(a) + get(b) == value:
                return True
    return False


def direct_set(quarters, year, *, recast):
    """A single comparative table or four first filings, with exact contiguous durations."""
    values, start = [], year["start"]
    for rows, finish in quarters:
        if recast:
            val = unique(rows, year["tag"], year["accn"], start)
        else:
            p = original(rows, year["tag"])
            val = p["val"] if p and p["start"] == start else None
        if val is None or not finish:
            return None
        values.append(val)
        start = (day(finish) + timedelta(days=1)).isoformat()
    return values if sum(values) == year["val"] else None


def later_quarters(quarters, nine, year):
    """Prior-year comparatives from a single subsequent reporting cycle. Require a
    disclosed Q4, a matching restated 9M and an exact annual tie, never a residual.
    """
    start = year["start"]
    values = []
    for k, (rows, finish) in enumerate(quarters):
        candidates = [p for p in rows if p["tag"] == year["tag"] and p["start"] == start
                      and p["filed"] <= year["filed"] and p["filed"] > year["end"]
                      and ((k == 3 and p["accn"] == year["accn"]) or
                           (k < 3 and p["form"] == "10-Q" and 350 <= (day(p["filed"]) - day(finish)).days <= 480))]
        if len(candidates) != 1:
            return None
        values.append(candidates[0]["val"])
        if k == 2 and unique(nine, year["tag"], candidates[0]["accn"], year["start"]) != sum(values):
            return None
        start = (day(finish) + timedelta(days=1)).isoformat()
    return values if sum(values) == year["val"] else None


def repeated(doc, gap):
    """Reserve duplicate revenue/income pairs for the separate duplicate-period review."""
    for kind, indices in (("annual", [gap.i]), ("quarterly", gap.js)):
        b = doc[kind]
        pairs = [tuple(at(b["values"], n, j) for n in TAGS) for j in range(len(b["end"]))]
        if any(None not in pairs[j] and pairs.count(pairs[j]) > 1 for j in indices):
            return True
    return False


def neighbour(index, kind, rows, field, value):
    for tag in TAGS[field]:
        first = original(rows, tag)
        if not first or value == first["val"] or not value:
            continue
        if any(p["tag"] == tag and p["accn"] == first["accn"] and p["val"] == value for p in rows):
            continue
        if not any(p["tag"] == tag and p["filed"] > first["filed"] and p["val"] == value for p in rows):
            continue
        for (freq, finish), group in index.items():
            if freq == kind and 350 <= abs((day(finish) - day(first["end"])).days) <= 380:
                peer = original(group, tag)
                if peer and peer["val"] == value and peer["accn"] != first["accn"]:
                    return peer
    return None


def decide(doc, gap, index):
    """Return classification, proposed [FY,Q1..Q4], supporting records. Empty proposal means hold."""
    fy, name, i, js, ends, values = gap
    annual, *parts = values
    years = index.get(("FY", ends[0]), [])
    quarters = [(index.get(("Q", e), []), e) for e in ends[1:]]
    nine = index.get(("9M", ends[3]), [])
    tags = (*TAGS[name], *CONTEXT[name], "Revenue" if name == "revenue" else "ProfitLossAttributableToOwnersOfParent")
    evidence = [p for group in (years, *(rows for rows, _ in quarters), nine) for p in group if p["tag"] in tags]

    def outcome(reason, proposal=None, tag=None):
        return reason, proposal, evidence, tag

    if doc.get("market") != "US":
        return outcome("outside-US")
    if not index:
        return outcome("no-matching-issuer-or-unit")
    if doc.get("currency") != "USD" or doc.get("adrRatio") or doc.get("foreignReporter") or doc.get("currencyHistory"):
        return outcome("foreign-or-currency")
    if repeated(doc, gap):
        return outcome("duplicate-period-review")
    if (doc["annual"]["fy"].count(fy) != 1 or ends[0] != ends[4] or not all(map(day, ends))
            or any(not 75 <= (day(ends[j]) - day(ends[j-1])).days <= 105 for j in (2, 3, 4))):
        return outcome("fiscal-calendar")
    for k, (rows, _) in enumerate([(years, ends[0]), *quarters]):
        peer = neighbour(index, "Q" if k else "FY", rows, name, values[k])
        if peer:
            evidence.append(peer)
            return outcome("adjacent-year-review")
    a, q = doc["annual"], doc["quarterly"]
    if any((at(b, "fieldSrc", j) or {}).get(name, at(b, "src", j)) != "sec"
           for b, j in [(a, i), *((q, j) for j in js)]):
        if name == "netIncome" and any(len({r["val"] for r in rows if r["tag"] == NET[0]}) > 1
                                       for rows, _ in quarters):
            return outcome("quarter-versions-non-SEC")
        if name == "revenue" and any(p["tag"] == "NoninterestIncome" for p in years):
            return outcome("bank-non-SEC")
        return outcome("non-SEC-source")
    if not years:
        return outcome("no-annual-duration")
    if name == "revenue":
        # The tag names themselves can be inverted. Require the tax bridge in the original 10-K.
        total = original(years, TOTAL)
        for gross in (original(years, EX), total):
            for tag in (INC, "SalesRevenueGoodsNet"):
                net = original(years, tag)
                if (gross and net and gross["accn"] == net["accn"] and gross["start"] == net["start"]
                        and gross["val"] == annual > net["val"] == sum(parts) > 0
                        and unique(years, TAX, gross["accn"], gross["start"]) == annual - net["val"]
                        and all(p["val"] == net["val"] for p in years if p["tag"] == tag)):
                    return outcome("C-excise-inversion", [net["val"], *parts], tag)
        if total and total["val"] == annual and all(p["val"] == annual for p in years if p["tag"] == TOTAL):
            direct = direct_set(quarters, total, recast=False)
            if direct and all(new >= old >= 0 for old, new in zip(parts, direct, strict=True)):
                # Some 10-Ks actually disclose all four totals *and* the smaller line
                # that the stored quarters follow. Cross-check the table against each
                # original, and never promote gross sales through a tax bridge.
                subtotal = any(unique(years, sub, total["accn"], total["start"]) == sum(parts)
                               for sub in (EX, INC, "SalesRevenueServicesNet"))
                if (subtotal and not any(p["tag"] == TAX for p in years)
                        and direct == direct_set(quarters, total, recast=True)
                        and all(p["val"] == value for (rows, _), value in zip(quarters, direct, strict=True)
                                for p in rows if p["tag"] == TOTAL)):
                    return outcome("D-disclosed-table", [annual, *direct], TOTAL)
                for (rows, _), old, new in zip(quarters, parts, direct, strict=True):
                    fact = original(rows, TOTAL)
                    if old != new and (unique(rows, EX, fact["accn"], fact["start"]) != old
                                       or unique(rows, "InterestIncomeExpenseNet", fact["accn"], fact["start"]) != new - old):
                        break
                else:
                    return outcome("D-subtotal", [annual, *direct], TOTAL)
    for tag in TAGS[name]:
        first = original(years, tag)
        if not first:
            continue
        last = [p for p in years if p["tag"] == tag and p["start"] == first["start"]][-1]
        if (last["val"] != annual or last["filed"] <= first["filed"] or annual == first["val"]
                or unique(years, tag, last["accn"], first["start"]) != annual):
            continue
        direct = direct_set(quarters, last, recast=True) or later_quarters(quarters, nine, last)
        if direct and (name != "revenue" or min(direct) >= 0):
            return outcome("A-complete-recast", [annual, *direct], tag)
        if (tag == NET[0] and annual * first["val"] < 0 and sum(parts) == first["val"]
                and supports(years, last, first["val"]) and not supports(years, last, annual)):
            return outcome("B-contradicted-sign", [first["val"], *parts], tag)
        if extreme(first["val"], annual) and not supports(years, last, annual):
            return outcome("B-unsupported-change")
        if first["val"] == sum(parts):
            return outcome("A-recast-annual")
        if name == "revenue" and any(p["tag"] == EX and p["val"] == sum(parts) for p in years):
            return outcome("D-recast-and-subtotal")
        return outcome("A-recast-partial")
    if name == "netIncome" and any(p["tag"] == NET[0] and p["val"] == annual for p in years):
        if (any(p["tag"] == NET[0] and p["val"] == parts[2] != sum(parts[:3]) for p in nine)
                and not any(p["tag"] == NET[0] for rows, _ in quarters[:2] for p in rows)):
            return outcome("partial-issuer-period")
    if name == "netIncome" and any(p["tag"] == "ProfitLoss" and p["val"] == sum(parts) for p in years) and any(
            p["tag"] == "NetIncomeLoss" and p["val"] == annual for p in years):
        return outcome("parent-vs-consolidated")
    if name == "revenue" and any(p["tag"] == TOTAL and p["val"] == annual for p in years):
        if any(p["tag"] == EX and p["val"] == sum(parts) for p in years):
            return outcome("D-incomplete-total")
        if any(p["tag"] == "NoninterestIncome" for p in years):
            return outcome("bank-definition")
    if any(len({r["val"] for r in rows if r["tag"] == tag}) > 1 for rows, _ in quarters for tag in TAGS[name]):
        return outcome("quarter-versions")
    if not any(p["tag"] in TAGS[name] and p["val"] == annual for p in years):
        return outcome("annual-value-unverified")
    return outcome("quarter-definition-unverified")


def mark_eps_basis(doc, i, js):
    """Publish one decision for EPS consumers. Never fall back to basic EPS for this test."""
    a, q = doc["annual"], doc["quarterly"]
    annual = at(a["values"], "epsDiluted", i)
    parts = [at(q["values"], "epsDiluted", j) for j in js]
    # Include both boundaries despite floating-point noise from summing reported decimals.
    complete = finite(annual) and all(map(finite, parts))
    consistent = complete and abs(sum(parts) - annual) <= max(.05, .05 * abs(annual)) + 1e-10
    for block, index in [(a, i), *((q, j) for j in js)]:
        mark = at(block, MARK, index)
        if not mark:
            continue
        if mark.get("netIncome") and not consistent:
            mark["epsDiluted"] = "inconsistent" if complete else "incomplete"
        else:
            mark.pop("epsDiluted", None)


def reconcile(document, payload, today, *, edition_review=False, reserved=()):
    """All decisions use the immutable input. Only publish a whole reconciled set."""
    import build_financials as fin

    pending = [g for g in gaps(document) if (g.i, g.field) not in reserved]
    if not pending:
        return document, []
    index = index_facts(payload, document.get("currency"), today)
    doc = deepcopy(document)
    audit = []
    for gap in pending:
        reason, proposal, evidence, tag = decide(document, gap, index)
        fy, name, i, js, ends, values = gap
        # The nightly USD review below owns version differences, including
        # the row proof. Do not preempt it with a write or a growth gate.
        if (edition_review and doc.get("currency") == "USD" and fy >= 2012 and material(values, True)
                and (reason.startswith(("A-", "B-")) or reason in ("quarter-versions", "quarter-versions-non-SEC"))):
            continue
        if proposal and (not evidence or proposal[0] != sum(proposal[1:])):
            raise ValueError("unproved correction")
        audit.append(dict(symbol=doc["symbol"], fy=fy, field=name, ends=ends, old=values,
                          new=proposal or values, reason=reason, evidence=evidence))
        if not index or reason in ("outside-US", "foreign-or-currency", "duplicate-period-review",
                                    "adjacent-year-review", "non-SEC-source", "fiscal-calendar"):
            continue
        # Preserve the more specific reason from the edition review. An
        # incomplete comparison is not grounds to reassess reported EPS.
        prior = (at(doc["annual"], "fiscalEdition", i) or {}).get(name) or {}
        if not proposal and prior.get("edition") == "held":
            continue
        for pos, j in enumerate((i, *js)):
            kind = "quarterly" if pos else "annual"
            b = doc[kind]
            if proposal:
                if values[pos] != proposal[pos]:
                    r = fin.revision(KIND, kind, b["end"][j], name, values[pos], proposal[pos], today)
                    # Keep both a compact primary citation and the complete cross-check.
                    rows = index["Q" if pos else "FY", ends[pos]]
                    if reason == "A-complete-recast":
                        proof = next(p for p in reversed(rows) if p["tag"] == tag and p["val"] == proposal[pos])
                    else:
                        proof = original(rows, tag)
                    if not proof or proof["val"] != proposal[pos]:
                        raise ValueError("missing primary filing")
                    r.update(secEnd=ends[pos], reason=reason, evidence=evidence, accn=proof["accn"],
                             filed=proof["filed"], concept=proof["tag"])
                    doc["quality"].setdefault("revisions", []).append(r)
                    b["values"][name][j] = proposal[pos]
                marker = at(b, MARK, j)
                if marker:
                    marker.pop(name, None)
            elif evidence and reason not in ("no-annual-duration", "annual-value-unverified",
                                             "quarter-definition-unverified", "bank-non-SEC"):
                marks = b.setdefault(MARK, [None] * len(b["end"]))
                marks[j] = {**(marks[j] or {}), name: reason}
        if name == "netIncome":
            mark_eps_basis(doc, i, js)
    return doc, audit


def protect(doc, previous):
    """Reject a replay of the exact old amount only, preserving unrelated subsequent filings."""
    for source in (previous or {}, doc):
        if source.get("symbol") != doc.get("symbol") or source.get("currency") != doc.get("currency"):
            continue
        for r in (source.get("quality") or {}).get("revisions") or ():
            if r.get("kind") != KIND or not r.get("evidence") or doc.get("currency") != "USD":
                continue
            block = doc.get(r["period"]) or {}
            for j in range(len(block.get("end") or [])):
                labels = r["field"] in ("fy", "fq") and r.get("reason") == "fiscal-calendar"
                target = block if labels else block.get("values", {})
                if end(block, j) != r["secEnd"] or at(target, r["field"], j) != r["old"]:
                    continue
                if r.get("edition"):
                    from fiscal_rows import snapshot
                    if r.get("row") != snapshot(block, j, r["field"]):
                        continue
                if labels and r.get("owner"):
                    if r["owner"] not in [end(doc["annual"], i) for i in range(len(doc["annual"]["end"]))]:
                        continue
                    block.setdefault("fiscalYearEnd", [None] * len(block["end"]))[j] = r["owner"]
                target[r["field"]][j] = r["new"]
                if r.get("reason", "").startswith("filed-") and r["period"] == "quarterly":
                    marks = block.setdefault(MARK, [None] * len(block["end"]))
                    marks[j] = {**(marks[j] or {}), r["field"]: "filed-scope-change"}
                if r.get("edition"):
                    versions = block.setdefault("fiscalEdition", [None] * len(block["end"]))
                    versions[j] = {**(versions[j] or {}), r["field"]: r["edition"]}
                kept = doc.setdefault("quality", {}).setdefault("revisions", [])
                if r not in kept:
                    kept.append(r)


def guard_comparatives(payload):
    """Before either SEC ranking path, require independent support for extreme comparative 10-Ks.

    A fresh direct comparative table or a co-filed identity can establish the new number.
    Do not mutate the downloaded facts used for attribution and audit.
    """
    facts = payload.get("facts") if isinstance(payload, dict) else None
    gaap = facts.get("us-gaap") if isinstance(facts, dict) else None
    if not isinstance(gaap, dict):
        return payload
    suspect = []
    for tag in (*NET, *SALES):
        raw = gaap.get(tag)
        units = raw.get("units") if isinstance(raw, dict) else None
        rows = units.get("USD") if isinstance(units, dict) else None
        if not isinstance(rows, list):
            continue
        groups = defaultdict(list)
        for p in rows:
            if (isinstance(p, dict) and p.get("form") in ("10-K", "10-K/A")
                    and finite(p.get("val")) and isinstance(p.get("accn"), str) and ACC.fullmatch(p["accn"])
                    and day(p.get("start")) and day(p.get("end")) and day(p.get("filed"))
                    and not any(p.get(k) for k in ("segment", "dimensions", "axis", "coreg"))
                    and 350 <= (day(p["end"]) - day(p["start"])).days <= 380
                    and p["filed"] >= p["end"]):
                groups[p["start"], p["end"]].append(p)
        for group in groups.values():
            first = min(group, key=lambda p: p["filed"])
            if first["form"] != "10-K" or (day(first["filed"]) - day(first["end"])).days > 200:
                continue
            suspect.extend((tag, p) for p in group if p["filed"] > first["filed"] and extreme(first["val"], p["val"]))
    if not suspect:
        return payload
    index = index_facts(payload, "USD", "9999-12-31")
    remove = defaultdict(set)
    for tag, p in suspect:
        year = dict(p, tag=tag)
        if supports(index["FY", p["end"]], year, p["val"]):
            continue
        ends = sorted(finish for kind, finish in index if kind == "Q" and p["start"] < finish <= p["end"]
                      and any(r["tag"] == tag for r in index[kind, finish]))
        if len(ends) == 4 and ends[-1] == p["end"]:
            quarters = [(index["Q", e], e) for e in ends]
            if (direct_set(quarters, year, recast=True) or direct_set(quarters, year, recast=False)
                    or later_quarters(quarters, index.get(("9M", ends[2]), []), year)):
                continue
        remove[tag].add(id(p))
    if not remove:
        return payload
    clean = gaap.copy()
    for tag, rejected in remove.items():
        units = gaap[tag]["units"]
        clean[tag] = {**gaap[tag], "units": {**units, "USD": [p for p in units["USD"] if id(p) not in rejected]}}
    return {**payload, "facts": {**facts, "us-gaap": clean}}
