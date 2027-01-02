"""Comparative 10-Qs can arrive months before the corresponding recast 10-K.

Keep the first and comparative filing cycles separate. A residual is not evidence:
require both interim filings and independent support from the comparative cycle.
"""
from copy import deepcopy
from datetime import timedelta

import build_financials as fin
from financial_basis_evidence import day, finite
from sec_parse import NON_NEGATIVE_FIELDS
from sec_q4_repair import CORE, TAGS, _at, _end, _groups, _index, _original
from sec_restatements import BASIS

KIND = "q4-recast-cycle"
CASH_FLOW = {"operatingCashFlow", "capex", "buybacks", "dividendsPaid"}


def _next(end):
    return (day(end) + timedelta(days=1)).isoformat()


def _cycle(rows, original, fp):
    form = "10-K" if fp == "FY" else "10-Q"
    filings = [k for k in rows if k.fy == original.fy + 1 and k.fp == fp and k.form.startswith(form)]
    # Competing amendments need a separate review, never combine their contexts.
    if len(filings) == 1 and filings[0].form == form:
        return filings[0]
    return None


def _rounded(parts, nine):
    gap = abs(sum(parts) - nine)
    return not gap or (gap in (1000, 10000, 100000, 1000000) and
                       all(v % gap == 0 for v in (*parts, nine)))


def _consolidated(gaap):
    # Keep the extra scope checks local to this review, outside SEC selection.
    for tags in TAGS.values():
        for tag in tags:
            rows = ((gaap.get(tag) or {}).get("units") or {}).get("USD") or []
            yield tag, {"units": {"USD": [r for r in rows if isinstance(r, dict) and
                                         not any(r.get(k) for k in ("dimensions", "axis", "coreg"))]}}


def evidence(periods, ends):
    """Return only unambiguous same-tag lines, indexed by field, and reasons for exclusions."""
    original = _original(periods, ends)
    if not original:
        return {}, "missing-original-cycle"
    start, old, old9 = original
    first, second, third, end = ends
    years, months = periods[start, end], periods[start, third]
    halves = periods.get((start, second), {})
    half, nine, year = _cycle(halves, old, "Q2"), _cycle(months, old, "Q3"), _cycle(years, old, "FY")
    if not nine:
        return {}, "no-unique-comparative-nine"
    if not year or not half:
        return {}, "no-unique-comparative-half-or-year"
    if not (old.filed < half.filed < nine.filed < year.filed and
            len({k.accn for k in (old9, old, half, nine, year)}) == 5):
        return {}, "filing-order"
    quarters = [periods.get(pair, {}) for pair in zip((start, _next(first), _next(second), _next(third)),
                                                      ends, strict=True)]
    lines, changed = {}, set()
    for name, tags in TAGS.items():
        found = []
        for tag in tags:
            before, prior, h, n, full = (row.get(tag) for row in
                                         (years[old], months[old9], halves[half], months[nine], years[year]))
            if None in (before, prior, h, n, full) or prior == n or before == full:
                continue
            changed.add(name)
            # Later annual changes (e.g. two different disposals) invalidate this pairing.
            if any(k.filed >= old.filed and k not in (old, year) and tag in row
                   and (k.filed <= year.filed or row[tag] != full) for k, row in years.items()):
                continue
            if any(k.filed >= nine.filed and tag in row and row[tag] != n for k, row in months.items()):
                continue
            q2 = quarters[1].get(half, {}).get(tag)
            q3 = quarters[2].get(nine, {}).get(tag)
            # Cash flows normally have cumulative durations only. Prove each boundary.
            first_filing = None
            if name in CASH_FLOW and q2 is None and q3 is None:
                first_filing = _cycle(quarters[0], old, "Q1")
                if not first_filing or not old.filed < first_filing.filed < half.filed:
                    continue
                q1 = quarters[0][first_filing].get(tag)
                if q1 is None:
                    continue
                q2, q3 = h - q1, n - h
            if q2 is None or q3 is None:
                continue
            parts = [h - q2, q2, q3]
            if not _rounded(parts, n) or any(
                    k.filed >= half.filed and tag in row and row[tag] != parts[j]
                    for j, filings in enumerate(quarters[:3]) for k, row in filings.items()):
                continue
            result = full - n
            if name in NON_NEGATIVE_FIELDS and result < 0:
                continue
            direct = [k for k, row in quarters[3].items() if tag in row]
            # The original 10-K may also have printed the *original* Q4. It
            # corroborates the old basis, not a conflict with the new table.
            witness = next((k for k in direct if k == year and quarters[3][k][tag] == result), None)
            if any(quarters[3][k][tag] != result and not (
                    witness and k == old and quarters[3][k][tag] == before - prior) for k in direct):
                continue
            repeats = [k.accn for k, row in years.items() if k.filed > year.filed and k.form == "10-K"
                       and k.fp == "FY" and row.get(tag) == full]
            found.append(dict(concept=tag, start=start, originalAccn=old.accn, originalAnnual=before,
                              originalNineMonthAccn=old9.accn, originalNineMonth=prior, parts=parts,
                              firstAccn=first_filing.accn if first_filing else None,
                              halfYearAccn=half.accn, halfYear=h, nineMonthAccn=nine.accn,
                              nineMonth=n, annual=full, accn=year.accn, filed=year.filed,
                              directAccn=witness.accn if witness else None, repeatedAnnualAccns=sorted(repeats)))
        if len(found) == 1:
            lines[name] = found[0]
    # A second line changed in both filings but failed the quarter checks.
    # Do not publish e.g. new sales alongside a demonstrably mixed cost residual.
    if lines and changed - lines.keys():
        return {}, "incomplete-recast-set:" + ",".join(sorted(changed - lines.keys()))
    supported = {}
    for name, line in lines.items():
        peer = next((v for field, v in lines.items() if field != name and field not in CASH_FLOW), None)
        if peer or line["directAccn"]:
            if peer:
                line["peer"] = {k: peer[k] for k in
                                ("concept", "originalAnnual", "annual", "originalNineMonth", "nineMonth")}
            supported[name] = line
    return supported, "no-independent-support" if lines and not supported else "unproved-comparative-line"


def residuals(proof):
    return (proof["originalAnnual"] - proof["nineMonth"], proof["originalAnnual"] - sum(proof["parts"]))


def _decision(doc, i, js, line, name, reason, direct):
    a, q = doc["annual"], doc["quarterly"]
    old = _at(q["values"], name, js[-1])
    if old is None or _at(q, "derived", js[-1]) != 1:
        return "not-derived"
    if (name in ((_at(q, "filedQuarter", js[-1]) or {}).get("fields") or {})
            or any(row.get(tag) == old for row in direct.values() for tag in TAGS[name])):
        return "reported-fourth"
    if not line:
        return reason
    if (_at(a, "fieldSrc", i) or {}).get(name, "sec") != "sec":
        return "non-SEC"
    basis = _at(a, BASIS, i) or {}
    if basis.get("accn") and basis["accn"] not in (line["accn"], *line["repeatedAnnualAccns"]):
        return "different-annual-filing"
    # The interim refresh may have locked the original 10-K and its original
    # derived Q4 together. Only this exact pair can advance under that lock.
    staged = ((_at(a, "yearBasis", i) or {}).get(name) == "quarter-versions"
              and _at(a["values"], name, i) == line["originalAnnual"]
              and old == line["originalAnnual"] - line["originalNineMonth"])
    if not staged and _at(a["values"], name, i) != line["annual"]:
        return "different-annual"
    if [_at(q["values"], name, j) for j in js[:3]] != line["parts"]:
        return "different-interims"
    if old == line["annual"] - line["nineMonth"]:
        return "already-current"
    if old not in residuals(line) and old != line["originalAnnual"] - line["originalNineMonth"]:
        return "not-mixed-residual"
    return "confirmed"


def _gross_bridge(doc, i, js, ends, lines, decisions, periods):
    """A retained gross profit can survive a disposal when GrossProfit stops being tagged.

    Verify the exact old identity on both dates. Rebuild from matched income
    statement lines only, never from a margin, a subtotal or a different period.
    """
    if any(decisions[name] not in ("confirmed", "already-current") for name in ("revenue", "costOfRevenue")):
        return None
    sales, cost = lines["revenue"], lines["costOfRevenue"]
    if sales["concept"] not in ("Revenues", "SalesRevenueNet", "RevenueFromContractWithCustomerExcludingAssessedTax"):
        return None
    old = sales["originalAnnual"] - cost["originalAnnual"]
    old9 = sales["originalNineMonth"] - cost["originalNineMonth"]
    a, q = doc["annual"], doc["quarterly"]
    if (_at(a["values"], "grossProfit", i) != old or _at(q["values"], "grossProfit", js[-1]) != old - old9
            or (_at(a, "fieldSrc", i) or {}).get("grossProfit", "sec") != "sec"
            or decisions["grossProfit"] in ("confirmed", "already-current", "reported-fourth")):
        return None
    full = sales["annual"] - cost["annual"]
    nine = sales["nineMonth"] - cost["nineMonth"]
    if full == old and full - nine == old - old9:
        return None
    # Never publish an old-basis margin or force a bridge through a
    # contradictory co-filed total.
    conflict = False
    for span, accn, expected in (((sales["start"], ends[-1]), sales["accn"], full),
                                 ((sales["start"], ends[-2]), sales["nineMonthAccn"], nine),
                                 ((_next(ends[-2]), ends[-1]), sales["accn"], full - nine)):
        for filing, row in periods.get(span, {}).items():
            if filing.accn == accn and row.get("GrossProfit", expected) != expected:
                conflict = True
    keys = ("start", "originalAccn", "originalNineMonthAccn", "halfYearAccn", "nineMonthAccn", "accn", "filed")
    inputs = ("concept", "originalAnnual", "originalNineMonth", "annual", "nineMonth")
    return dict({k: sales[k] for k in keys}, concept="grossProfit", formula="revenue-costOfRevenue",
                reason="conflicting-gross-profit" if conflict else "matched-sales-and-cost",
                originalAnnual=old, originalNineMonth=old9, annual=full, nineMonth=nine,
                components={name: {k: lines[name][k] for k in inputs} for name in ("revenue", "costOfRevenue")})


def candidates(doc):
    if (doc.get("currency") != "USD" or doc.get("market") != "US" or doc.get("adrRatio")
            or doc.get("foreignReporter") or doc.get("currencyHistory")):
        return
    a, q = doc.get("annual") or {}, doc.get("quarterly") or {}
    history = [r for r in (doc.get("quality") or {}).get("revisions") or [] if r.get("kind") == KIND]
    reviewed = {r.get("secEnd") for r in history if r.get("field") == "revenue" and r.get("period") == "quarterly"}
    reviewed -= {r.get("secEnd") for r in history if r.get("field") == "grossProfit"}
    for i, js, ends in _groups(doc):
        differences = []
        for name in CORE:
            full = _at(a["values"], name, i)
            parts = [_at(q["values"], name, j) for j in js]
            if finite(full) and all(map(finite, parts)) and full != sum(parts):
                differences.append(name)
        # A previous run may already have repaired sales but left an old untagged gross profit.
        if (ends[-1] in reviewed and "revenue" not in differences and
                finite(_at(a["values"], "grossProfit", i)) and finite(_at(q["values"], "grossProfit", js[-1]))):
            differences.append("grossProfit")
        if differences and _at(q, "derived", js[-1]) == 1:
            yield i, js, ends, differences


def review(doc, payload, today):
    """Inspect every additive line of a suspect year before publishing the Q4 changes together."""
    pending = list(candidates(doc))
    if not pending or not payload:
        return doc, []
    a, q = doc["annual"], doc["quarterly"]
    gaap = (payload.get("facts") or {}).get("us-gaap") or {}
    periods = _index(dict(_consolidated(gaap)), {e for _, _, ends, _ in pending for e in ends}, today)
    result, audit = doc, []
    for i, js, ends, differences in pending:
        lines, reason = evidence(periods, ends)
        direct = periods.get((_next(ends[2]), ends[3]), {})
        decisions = {name: _decision(doc, i, js, lines.get(name), name, reason, direct) for name in TAGS}
        # The previous full review explicitly retained the old quarterly scope. Do not
        # silently change that decision with the same annual and another derived Q4.
        # A newer filing or directly printed fourth quarter can reopen the case.
        prior = _at(a, "fiscalEdition", i) or {}
        kept = any(decisions[name] == "confirmed" and (item := prior.get(name, {})).get("edition") == "held"
                   and item.get("reason") == "A-recast-partial"
                   and item.get("latest") == lines[name].get("accn") and not lines[name].get("directAccn")
                   and (_at(q, "secFilingBasis", js[-1]) or {}).get("asReported")
                   for name in differences)
        if kept:
            audit.extend(dict(symbol=doc["symbol"], fy=a["fy"][i], field=name, end=ends[-1],
                              old=_at(q["values"], name, js[-1]), new=_at(q["values"], name, js[-1]),
                              oldAnnual=_at(a["values"], name, i), newAnnual=_at(a["values"], name, i),
                              reason="quarterly-as-reported", evidence=lines.get(name)) for name in differences)
            continue
        approved = any(decisions[name] == "confirmed" for name in differences)
        if approved and any(decisions[name] != "confirmed" and _at(q["values"], name, js[-1]) in residuals(line)
                            for name, line in lines.items()):
            approved = False
            decisions = {name: "companion-conflict" if why == "confirmed" else why for name, why in decisions.items()}
        if approved or ("grossProfit" in differences and decisions["revenue"] == "already-current"):
            gross = _gross_bridge(doc, i, js, ends, lines, decisions, periods)
            if gross:
                decisions["grossProfit"] = "confirmed"
                lines["grossProfit"] = gross
                approved = True
        for name, decision in decisions.items():
            if not approved and name not in differences:
                continue
            old = _at(q["values"], name, js[-1])
            new = old
            proof = lines.get(name)
            if approved and decision == "confirmed":
                full = proof["annual"]
                new = full - proof["nineMonth"]
                if proof.get("reason") == "conflicting-gross-profit":
                    full = new = None
                if result is doc:
                    result = deepcopy(doc)
                block = result["quarterly"]
                for period, index, value in (("annual", i, full), ("quarterly", js[-1], new)):
                    target = result[period]
                    before = target["values"][name][index]
                    if before == value:
                        continue
                    rev = fin.revision(KIND, period, target["end"][index], name, before, value, today)
                    rev.update(secEnd=ends[-1], **proof)
                    history = result.setdefault("quality", {}).setdefault("revisions", [])
                    if not any(_same_revision(r, rev) for r in history):
                        history.append(rev)
                    target["values"][name][index] = value
                for section, j in [(result["annual"], i), *((block, j) for j in js)]:
                    marks = _at(section, "yearBasis", j)
                    if marks:
                        marks.pop(name, None)
                        if name == "netIncome":
                            marks.pop("epsDiluted", None)
            audit.append(dict(symbol=doc["symbol"], fy=a["fy"][i], field=name, end=ends[-1],
                              old=old, new=new, oldAnnual=_at(a["values"], name, i),
                              newAnnual=_at(result["annual"]["values"], name, i),
                              reason=(proof or {}).get("reason", decision), evidence=proof))
    return result, audit


def _same_revision(r, other):
    return all(r.get(k) == other.get(k) for k in
               ("kind", "period", "secEnd", "field", "old", "new", "accn", "nineMonthAccn"))


def protect(doc, previous=None):
    """Only receipts issued by this review can affect a subsequent source refresh."""
    if doc.get("market") != "US" or doc.get("currency") != "USD":
        return
    history = doc.setdefault("quality", {}).setdefault("revisions", [])
    prior = ((previous or {}).get("quality") or {}).get("revisions") or []
    records = [r for r in [*history, *prior] if r.get("kind") == KIND and r.get("accn") and r.get("nineMonthAccn")]
    # Restore gross profit last, after verifying the sales and cost amounts.
    for r in sorted(records, key=lambda r: r["field"] == "grossProfit"):
        b = doc.get(r["period"]) or {}
        name = r["field"]
        for j in range(len(b.get("end") or [])):
            if _end(b, j) != r["secEnd"]:
                continue
            current = _at(b["values"], name, j)
            if name == "grossProfit" and r.get("formula") == "revenue-costOfRevenue":
                # Main has no gross tag to carry forward. Fill a dropped value
                # only while BOTH verified input cells still have the same scope.
                if current not in (None, r["old"]) or any(
                        _at(b["values"], field, j) != amounts["annual"] - (
                            amounts["nineMonth"] if r["period"] == "quarterly" else 0)
                        for field, amounts in r["components"].items()):
                    continue
            elif current not in (r["old"], r["new"]):
                # A retained original Q4 and the old-year/new-nine residual
                # are distinct stale inputs for the same approved transition.
                if r["period"] != "quarterly" or current not in residuals(r):
                    continue
            b["values"].setdefault(name, [None] * len(b["end"]))[j] = r["new"]
            if not any(_same_revision(saved, r) for saved in history):
                history.append(r)
            # The annual selector can return to the original tag (FMC).
            # Only reject the exact original total paired with the proven Q4.
            if (r["period"] == "quarterly" and name in CORE and j >= 3 and
                    b["values"][name][j-3:j] == r["parts"]):
                a = doc.get("annual") or {}
                for i in range(len(a.get("end") or [])):
                    if _end(a, i) == r["secEnd"] and _at(a["values"], name, i) == r["originalAnnual"]:
                        a["values"][name][i] = r["annual"]
