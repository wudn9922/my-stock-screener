"""Net income of the shareholders where a filer tags only the total (offline, no request).

Stored values change only to a *filed* amount: minority interest and EPS are checks there, never sources. For reading a
new filing, a period whose own filing states total and minority interest but no NetIncomeLoss still gets the difference
(MA, CAT, F, PNC, SPG tag their quarters that way); without it those quarters contradict the stored ones and are refused.
"""
from collections import defaultdict
from copy import deepcopy

from financial_basis_evidence import ACC, BASIC, BOTH, day, finite
import sec_parse

PARENT, TOTAL = "NetIncomeLoss", "ProfitLoss"
MINORITY = ("NetIncomeLossAttributableToNoncontrollingInterest", "MinorityInterestInNetIncomeLossOfConsolidatedEntities")
COMMON = "NetIncomeLossAvailableToCommonStockholdersBasic"
EPS, SHARES = "EarningsPerShareDiluted", "WeightedAverageNumberOfDilutedSharesOutstanding"
BASIC_SHARES = "WeightedAverageNumberOfSharesOutstandingBasic"
CONTINUING = "IncomeLossFromContinuingOperationsIncludingPortionAttributableToNoncontrollingInterest"
CONT_BASIC = "IncomeLossFromContinuingOperationsPerBasicShare"
CONT_DILUTED = "IncomeLossFromContinuingOperationsPerDilutedShare"
DIFFERENCE = "total-minus-minority"
FORMS = sec_parse.ANNUAL_FORMS | sec_parse.QUARTERLY_FORMS
CENT, SAME = 0.0051, 0.01
UNITS = {**dict.fromkeys((PARENT, TOTAL, COMMON, *MINORITY, CONTINUING), "USD"),
         **dict.fromkeys((EPS, BASIC, BOTH, CONT_BASIC, CONT_DILUTED), "USD/shares"),
         SHARES: "shares", BASIC_SHARES: "shares"}


def filings(gaap):
    """Never allow a proxy statement, a segment or an unrelated comparative to supply or veto a fact."""
    groups = defaultdict(dict)
    for tag, unit in UNITS.items():
        entry = gaap.get(tag)
        units = entry.get("units") if isinstance(entry, dict) else None
        points = units.get(unit) if isinstance(units, dict) else None
        for p in points if isinstance(points, list) else ():
            if (not isinstance(p, dict) or not finite(p.get("val")) or p.get("segment") is not None
                    or p.get("form") not in FORMS or not ACC.fullmatch(str(p.get("accn")))
                    or p.get("parentSource") == DIFFERENCE  # our subtraction is not the filer's statement
                    or not all(day(p.get(k)) for k in ("start", "end", "filed"))
                    or not p["start"] < p["end"] <= p["filed"]):
                continue
            group = groups[p["start"], p["end"], p["filed"], p["accn"], p["form"]]
            if tag in group and group[tag] != p["val"]:
                group[tag] = None  # conflicting duplicates are not evidence
            else:
                group[tag] = p["val"]
            if tag == PARENT and p.get("parentSource") == COMMON:
                group["source"] = COMMON
            if tag == COMMON:
                group["commonPoint"] = p
    return groups


def matches(amount, eps, shares):
    return (all(finite(n) for n in (amount, eps, shares)) and shares > 0 and amount * eps > 0
            and abs(amount / shares - eps) <= max(CENT, SAME * abs(eps)))


def verified(v):
    """Return the filed number and the co-filed EPS/share pair that supports it."""
    value = v.get(PARENT, v.get(COMMON))
    total = v.get(TOTAL)
    if value is None or total is None or value == total:
        return None
    parts = {v[tag] for tag in MINORITY if tag in v}
    # Common is not parent when preferred dividends or other allocations intervene.
    if (PARENT not in v or parts) and parts != {total - value}:
        return None
    for eps, shares, cont in ((BASIC, BASIC_SHARES, CONT_BASIC), (EPS, SHARES, CONT_DILUTED)):
        tag = eps if eps in v else BOTH if BOTH in v else cont
        if tag == cont and v.get(CONTINUING) != total:
            continue
        if matches(value, v.get(tag), v.get(shares)) and not matches(total, v[tag], v[shares]):
            return value, tag, shares
    return None


def _points(gaap, tag, unit="USD"):
    entry = gaap.get(tag)
    units = entry.get("units") if isinstance(entry, dict) else None
    points = units.get(unit) if isinstance(units, dict) else None
    return [p for p in points if isinstance(p, dict) and type(p.get("val")) in (int, float) and p.get("start")
            ] if isinstance(points, list) else []


def _with_parent(facts, added):
    if not added:
        return facts
    gaap = facts["facts"]["us-gaap"]
    entry = gaap.get(PARENT) if isinstance(gaap.get(PARENT), dict) else {}
    units = entry.get("units") if isinstance(entry.get("units"), dict) else {}
    points = [*(units.get("USD") if isinstance(units.get("USD"), list) else []), *added]
    return {**facts, "facts": {**facts["facts"], "us-gaap": {**gaap, PARENT: {**entry, "units": {**units, "USD": points}}}}}


def with_parent_income(facts):
    """
    The companyfacts payload with the shareholders' income its filings do not tag as NetIncomeLoss: an explicitly reported
    common amount where the same statement proves equality, else total minus the minority interest of the same filing.
    """
    gaap = ((facts or {}).get("facts") or {}).get("us-gaap") if isinstance(facts, dict) else None
    if not isinstance(gaap, dict) or TOTAL not in gaap:
        return facts
    if COMMON in gaap:
        groups = filings(gaap)
        reported = {key[:2] for key, v in groups.items() if PARENT in v}
        facts = _with_parent(facts, [{**v["commonPoint"], "parentSource": COMMON} for key, v in groups.items()
                                     if key[:2] not in reported and COMMON in v and verified(v)])
        gaap = facts["facts"]["us-gaap"]
    return _with_parent(facts, _differences(gaap))


def _differences(gaap):
    filed = {(p["start"], p.get("end")) for p in _points(gaap, PARENT)}

    def by_filing(tag, unit="USD"):
        return {(p["start"], p.get("end"), p.get("accn")): p["val"] for p in _points(gaap, tag, unit)}

    minority = {**by_filing(MINORITY[1]), **by_filing(MINORITY[0])}
    if not minority:
        return []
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
        added.append({**point, "val": total - part, "parentSource": DIFFERENCE})
    return added


def mixed(document):
    return TOTAL in ((document.get("secConcepts") or {}).get("netIncome") or [])


def _direct(facts, seen):
    """Most recent filing for a duration, including unverified rows so an older version cannot leak in."""
    rows = defaultdict(list)
    for (start, end, filed, accn, form), v in filings(facts["facts"]["us-gaap"]).items():
        if filed > seen or not (TOTAL in v or PARENT in v or COMMON in v):
            continue
        days = (day(end) - day(start)).days + 1
        if form in sec_parse.ANNUAL_FORMS and 350 <= days <= 380:
            kind = "annual"
        elif 80 <= days <= 102:
            kind = "quarterly"
        elif 245 <= days <= 295:
            kind = "nine"
        else:
            continue
        rows[kind, end].append((filed, accn, start, v))
    result = {}
    for key, options in rows.items():
        latest = max(r[0] for r in options)
        recent = [r for r in options if r[0] == latest]
        if len(recent) == 1:
            _, accn, start, values = recent[0]
            row = result[key] = dict(values, accn=accn, start=start, filed=latest)
            # A newer comparative can be rounded to millions. Keep the original statement only if
            # BOTH figures round to that comparative, and only as an exact anchor for a filed Q4.
            if key[0] == "annual" and (proof := verified(row)):
                current = row[TOTAL], proof[0]
                if all(n % 1_000_000 == 0 for n in current):
                    originals = {(v[TOTAL], p[0]): source for _, source, begin, v in options
                                 if begin == start and (p := verified(v))
                                 and abs(v[TOTAL] - current[0]) < 500_000 and abs(p[0] - current[1]) < 500_000}
                    originals.pop(current, None)
                    if len(originals) == 1:
                        row["precise"], row["preciseAccn"] = originals.popitem()
    return result


def _at(block, name, i):
    values = block.get(name) or []
    return values[i] if i < len(values) else None


def _change(v, old):
    proof = verified(v)
    if not proof or old != v[TOTAL]:
        return None
    value, eps, shares = proof
    return dict(new=value, accession=v["accn"], filed=v["filed"], epsTag=eps, shareTag=shares,
                eps=v[eps], shares=v[shares], concept=v.get("source", PARENT if PARENT in v else COMMON))


def repair_document(document, parsed, facts, seen, exhibit=None):
    """Validate the old total, new filed parent and complete fiscal-year tie before committing a group."""
    if not mixed(document) or document.get("currency") != "USD" or parsed.skip:
        return None
    if not isinstance((facts.get("facts") or {}).get("us-gaap"), dict):
        return None
    rows = _direct(facts, seen)
    cells, plans = {}, {}
    for kind in ("annual", "quarterly"):
        block = document.get(kind) or {}
        column = (block.get("values") or {}).get("netIncome") or []
        for i, end in enumerate(block.get("end", [])[:len(column)]):
            date = _at(block, "secEnd", i) or end
            key = kind, i
            v = rows.get((kind, date), {})
            old = column[i]
            origin = (_at(block, "fieldSrc", i) or {}).get("netIncome", _at(block, "src", i))
            cells[key] = date, old, v, origin
            if origin == "sec" and old is not None and (change := _change(v, old)):
                plans[key] = change

    for key, (end, old, v, _) in cells.items():
        if key[0] != "annual" or old is None:
            continue
        fy = _at(document["annual"], "fy", key[1])
        qs = [q for q in cells if q[0] == "quarterly" and fy and _at(document["quarterly"], "fy", q[1]) == fy]
        if len(qs) != 4 or any(cells[q][1] is None for q in qs):
            plans.pop(key, None)  # never switch an annual total on its own
            if v.get(TOTAL) == old and v.get(PARENT) != old:
                for q in qs:
                    plans.pop(q, None)
            continue
        last = qs[-1]
        amount = plans.get(key, {}).get("new", old)
        parts = [plans.get(q, {}).get("new", cells[q][1]) for q in qs]
        valid = cells[last][0] == end and [_at(document["quarterly"], "fq", q[1]) for q in qs] == [1, 2, 3, 4]
        if valid:
            dates = [day(cells[q][0]) for q in qs]
            valid = all(dates) and all(80 <= (b - a).days <= 102 for a, b in zip(dates[:-1], dates[1:], strict=True))
        # The difference is evidence about the *old* derived total only. Read the replacement from EX-99.1.
        nine = rows.get(("nine", cells[qs[2]][0]), {})
        if (valid and exhibit and sum(parts) != amount and last not in plans and cells[last][3] == "sec"
                and nine.get("start") == v.get("start") and finite(nine.get(TOTAL)) and finite(v.get(TOTAL))
                and v[TOTAL] - nine[TOTAL] == parts[-1] and (proof := verified(v)) and proof[0] == amount):
            full, parent = v.get("precise", (v[TOTAL], amount))
            change = exhibit(end, full, parent, full - nine[TOTAL])
            if change:
                plans[last] = dict(change, annualAccession=v.get("preciseAccn", v["accn"]),
                                   annualParent=parent, nineMonthAccession=nine["accn"])
                parts[-1] = change["new"]
                amount = parent  # the unrounded figure must tie exactly, keep the latest reported year
        # Equal sums cannot excuse an offsetting pair of known consolidated quarters.
        unresolved = any(cells[q][2].get(TOTAL) == value and cells[q][2].get(PARENT) != value
                         and q not in plans for q, value in zip(qs, parts, strict=True))
        if not valid or unresolved or sum(parts) != amount:
            for k in [key, *qs]:
                plans.pop(k, None)

    if not plans:
        return None
    result = deepcopy(document)
    revisions = result.setdefault("quality", {}).setdefault("revisions", [])
    for (kind, i), change in plans.items():
        block = result[kind]
        column = block["values"]["netIncome"]
        revisions.append(dict(kind="parent-income", period=kind, end=block["end"][i], field="netIncome",
                              old=column[i], seen=seen, **change))
        column[i] = change["new"]
    tags = set(result["secConcepts"]["netIncome"]) | {PARENT}
    if all(key in plans or (v.get(PARENT) is not None and old == v[PARENT])
           for key, (_, old, v, _) in cells.items() if old is not None):
        tags.discard(TOTAL)
    result["secConcepts"]["netIncome"] = sorted(tags)
    return result
