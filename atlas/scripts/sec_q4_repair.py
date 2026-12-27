"""Repair a stored SEC Q4 made by subtracting an original nine months from a recast year.

Only the issuer's duration facts are evidence. The trigger is a revenue or income identity,
not the size of a quarter. Keep the current annual statement and never infer EPS or shares.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from typing import NamedTuple

import build_financials as fin
from financial_basis_evidence import ACC, day, finite
import sec_parse as sec
from sec_restatements import BASIS, BLOCKED, REASON

KIND = "q4-filing-basis"
CORE = ("revenue", "netIncome")
SAME_TOTAL = 0.002          # quarters rounded one by one still make up their year
TAGS = {name: tuple(tag for tag, _ in sec.CONCEPTS[name]) for name in sorted(sec.ADDITIVE_FIELDS)}


class Filing(NamedTuple):
    filed: str
    accn: str
    form: str
    fy: int
    fp: str


def _at(block, key, i):
    column = block.get(key) or []
    return column[i] if i < len(column) else None


def _end(block, i):
    return _at(block, "secEnd", i) or block["end"][i]


def _put(block, key, i, value):
    block.setdefault(key, [None] * len(block["end"]))[i] = value


def _index(gaap, ends, seen):
    """(start, end) → filing → concept → single normalized amount, or None on conflicting duplicates."""
    periods = defaultdict(lambda: defaultdict(dict))
    for tags in TAGS.values():
        for tag in tags:
            for p in ((gaap.get(tag) or {}).get("units") or {}).get("USD") or []:
                if (not isinstance(p, dict) or p.get("end") not in ends or p.get("form") not in
                        {"10-Q", "10-Q/A", "10-K", "10-K/A"} or p.get("segment") is not None
                        or any(p.get(k) is not None for k in ("dimensions", "axis", "coreg"))
                        or p.get("parentSource") or not finite(p.get("val")) or not day(p.get("start"))
                        or not day(p.get("filed")) or not p["start"] < p["end"] <= p["filed"] <= seen
                        or not ACC.fullmatch(str(p.get("accn"))) or type(p.get("fy")) is not int):
                    continue
                key = Filing(p["filed"], p["accn"], p["form"], p["fy"], p.get("fp"))
                row = periods[p["start"], p["end"]][key]
                value = sec._norm(tag, p["val"])
                row[tag] = value if row.get(tag, value) == value else None
    return periods


def _unique(keys, choose):
    keys = list(keys)
    if keys:
        date = choose(k.filed for k in keys)
        found = [k for k in keys if k.filed == date]
        if len(found) == 1:
            return found[0]
    return None


def _duration(start, end, bounds):
    return bounds[0] <= (day(end) - day(start)).days <= bounds[1]


def _original(periods, ends):
    first, _, third, end = ends
    starts = [start for start, stop in periods if stop == end and _duration(start, end, sec.ANNUAL_DAYS)
              and _duration(start, first, sec.QUARTER_DAYS)
              and any(k.form == "10-K" and k.fp == "FY" for k in periods[start, end])]
    if len(starts) != 1:
        return None
    start = starts[0]
    annual = _unique((k for k in periods[start, end] if k.form == "10-K" and k.fp == "FY"
                      and (day(k.filed) - day(end)).days < 365), min)
    if not annual:
        return None
    nine = _unique((k for k in periods.get((start, third), {}) if k.form == "10-Q" and k.fp == "Q3"
                    and k.fy == annual.fy and k.filed < end), min)
    if nine and nine.accn != annual.accn:
        return start, annual, nine
    return None


def _ties(parts, nine, tag, quarters, fy):
    if not all(finite(p) for p in parts) or nine is None:
        return False
    if sum(parts) == nine:
        return True
    # IBM reports each quarter and the cumulative total rounded separately to millions.
    # Allow one displayed unit only if all three individual 10-Qs also prove the exact stored cells.
    gap = abs(sum(parts) - nine)
    if gap not in (1_000, 10_000, 100_000, 1_000_000) or any(x % gap for x in (*parts, nine)):
        return False
    for number, (rows, amount) in enumerate(zip(quarters, parts, strict=True), 1):
        filed = {v[tag] for k, v in rows.items() if k.form == "10-Q" and k.fp == f"Q{number}"
                 and k.fy == fy and tag in v}
        if filed != {amount}:
            return False
    return True


def _line(tags, parts, annual, nine, quarters, fy):
    """All witnesses for a line must agree. Never choose between two different profit definitions by size."""
    valid = {}
    for tag in tags:
        if annual.get(tag) is not None and _ties(parts, nine.get(tag), tag, quarters, fy):
            valid[tag] = (annual[tag], nine[tag])
    return valid if len(set(valid.values())) == 1 else {}


def _latest(years, ten_k, concept, current):
    later = _unique((k for k in years if k.form in {"10-K", "10-K/A"} and k.fp == "FY"
                     and k.filed > ten_k.filed and k.accn != ten_k.accn and concept in years[k]), max)
    if later and years[later][concept] == current:
        return later
    return None


def _recast_lines(year, quarters, nine, recast, allowed):
    """Only the one restating accession can supply the entire alternate set of inputs."""
    lines = {}
    for name, tags in allowed.items():
        candidates = {}
        for tag in tags:
            full = year.get(tag)
            values = [section.get(recast, {}).get(tag) for section in quarters]
            if full is None or None in values[:3]:
                continue
            subtotal = sum(values[:3])
            result = fin.clean_value(full - subtotal)
            if (nine.get(tag, subtotal) != subtotal or values[3] not in (None, result)
                    or (name in sec.NON_NEGATIVE_FIELDS and result < 0)):
                continue
            candidates[tag] = (*values[:3], result)
        if len(set(candidates.values())) == 1:
            tag = next(iter(candidates))
            lines[name] = tag, candidates[tag]
    return lines


class Plan(NamedTuple):
    start: str
    ten_k: Filing
    ten_q: Filing
    recast: Filing
    lines: dict
    checks: dict
    kept: frozenset = frozenset()   # unproven lines that nothing restated: their stored quarters stay


def _never_restated(years, name, total, parts):
    """Every 10-K gives this line one figure and the four stored quarters add up to the year: no version was mixed."""
    if not finite(total) or not all(finite(p) for p in parts) or not sec._close(sum(parts), total, SAME_TOTAL):
        return False
    filed = [{row[tag] for key, row in years.items() if key.form.startswith("10-K") and tag in row} for tag in TAGS[name]]
    filed = [values for values in filed if values]
    return bool(filed) and all(len(values) == 1 and None not in values for values in filed)


def _plan(doc, periods, i, js, ends):
    a, q = doc["annual"], doc["quarterly"]
    original = _original(periods, ends)
    if not original:
        return None
    start, ten_k, ten_q = original
    years = periods[start, ends[3]]
    annual, nine = years[ten_k], periods[start, ends[2]][ten_q]
    starts = [start, *((day(e) + timedelta(days=1)).isoformat() for e in ends[:3])]
    quarters = [periods.get(pair, {}) for pair in zip(starts, ends, strict=True)]
    previous = _at(q, BASIS, js[-1]) or {}
    evidence = previous.get("q4Evidence") or {}
    if not isinstance(evidence, dict) or any(not isinstance(proof, dict) for proof in evidence.values()):
        return None
    protected = set(_at(a, "yearBasis", i) or {})
    for j in js:
        protected.update(_at(q, "yearBasis", j) or {})
    lines, triggers, allowed = {}, {}, {}
    for name, tags in TAGS.items():
        if name in protected or name not in q["values"]:
            continue
        parts = [q["values"][name][j] for j in js[:3]]
        known = (doc.get("secConcepts") or {}).get(name) or tags
        allowed[name] = [t for t in tags if t in known]
        matched = _line(allowed[name], parts, annual, nine, quarters[:3], ten_k.fy)
        if not matched:
            continue
        tag = next(iter(matched))
        total, ytd = matched[tag]
        value = fin.clean_value(total - ytd)
        if name in sec.NON_NEGATIVE_FIELDS and value < 0:
            continue
        lines[name] = tag, (*parts, value)
        allowed[name] = list(matched)
        if name not in CORE:
            continue
        old = q["values"][name][js[-1]]
        current = _at(a["values"], name, i)
        # Apply the parser's materiality gate. An exact sign flip can be a filing tag error.
        if not finite(old) or not finite(current) or sec._close(total, current, sec.Q4_TOLERANCE) or total == -current:
            continue
        if evidence:
            prior = evidence.get(name) or {}
            if (old != value or previous.get("accn") != ten_k.accn or previous.get("nineMonthAccn") != ten_q.accn
                    or not explained(previous, name, prior.get("annual"), [*parts, old], ends, ends[-1])):
                continue
        elif old not in (current - ytd, current - sum(parts)) or old == value:
            continue
        for concept in matched:
            latest = _latest(years, ten_k, concept, current)
            # A printed three-month amount is not a faulty subtraction.
            if not latest or (not evidence and any(r.get(concept) == old for r in quarters[3].values())):
                continue
            triggers[name] = latest
            lines[name] = concept, (*parts, value)
            allowed[name] = [concept]
            break
    if not triggers or len(set(triggers.values())) != 1:
        return None
    recast = next(iter(triggers.values()))
    basis = _at(a, BASIS, i) or {}
    if basis.get("accn") and basis["accn"] != recast.accn:
        return None
    allowed = {name: [t for t in tags if years[recast].get(t) is not None
                      and years[recast][t] == _at(a["values"], name, i)]
               for name, tags in allowed.items()}
    newer = _recast_lines(years[recast], quarters, periods[start, ends[2]].get(recast, {}), recast, allowed)
    kept = frozenset(protected) | frozenset(
        name for name in TAGS if name in q["values"] and name not in triggers
        and _never_restated(years, name, _at(a["values"], name, i), [q["values"][name][j] for j in js]))
    if triggers.keys() <= newer.keys():
        return Plan(start, ten_k, ten_q, recast, newer, {}, kept)
    if evidence:  # already repaired, still waiting for a complete comparative
        return None
    checks = {}
    for name, (tag, values) in lines.items():
        if name in CORE and tag in allowed[name] and annual[tag] != years[recast][tag]:
            checks[name] = dict(tag=tag, original=annual[tag], nine=nine[tag], annual=years[recast][tag],
                                quarters=list(values))
    return Plan(start, ten_k, ten_q, recast, lines, checks, kept)


def _changes(q, js, plan):
    for name in TAGS:
        column = q["values"].get(name)
        if not column:
            continue
        if name not in plan.lines:
            if column[js[-1]] is not None and name not in plan.kept:
                yield js[-1], name, None, None
            continue
        tag, values = plan.lines[name]
        for j, value in zip(js, values, strict=True):
            if column[j] != value:
                yield j, name, value, tag


def _groups(document):
    a, q = document.get("annual") or {}, document.get("quarterly") or {}
    for i, fy in enumerate(a.get("fy") or []):
        if not fy or a["fy"].count(fy) != 1 or _at(a, "src", i) != "sec":
            continue
        js = [j for j, year in enumerate(q.get("fy") or []) if year == fy]
        if len(js) != 4 or [_at(q, "fq", j) for j in js] != [1, 2, 3, 4]:
            continue
        if any(_at(q, "src", j) != "sec" or any(src != "sec" for name, src in
               (_at(q, "fieldSrc", j) or {}).items() if name in TAGS) for j in js):
            continue
        if any(src != "sec" for name, src in (_at(a, "fieldSrc", i) or {}).items() if name in CORE):
            continue
        ends = [_end(q, j) for j in js]
        if (ends[-1] != _end(a, i) or not all(day(e) for e in ends)
                or not all(_duration(x, y, sec.QUARTER_DAYS) for x, y in zip(ends[:-1], ends[1:], strict=True))):
            continue
        yield i, js, ends


def candidate(document):
    """Include complete SEC years in the rotation's one-time recheck even without open gaps."""
    return next(_groups(document), None) is not None


def repair_document(document, facts, seen):
    """Return a copy with audited corrections or None. No network or changes to the annual series."""
    if document.get("currency") != "USD" or document.get("market") != "US" or fin.foreign_filer(document):
        return None
    gaap = ((facts or {}).get("facts") or {}).get("us-gaap")
    groups = list(_groups(document))
    if not gaap or not groups:
        return None
    periods = _index(gaap, {end for _, _, ends in groups for end in ends}, seen)
    result = None
    for i, js, ends in groups:
        plan = _plan(document, periods, i, js, ends)
        if not plan:
            continue
        start, ten_k, ten_q, recast, lines, checks, _ = plan
        changes = list(_changes(document["quarterly"], js, plan))
        # Unlike a legacy residual, a value recovered from an original instance (possibly absent
        # from companyfacts) or same-accession cumulative pair already has its own filing basis.
        # The plan is atomic: do not replace any part of it if it contradicts a filed receipt.
        if not changes or any(name in ((_at(document["quarterly"], "filedQuarter", j) or {}).get("fields") or {})
                              for j, name, _, _ in changes):
            continue
        if result is None:
            result = deepcopy(document)
        q = result["quarterly"]
        revisions = result.setdefault("quality", {}).setdefault("revisions", [])
        for j, name, value, tag in changes:
            old = q["values"][name][j]
            revisions.append(dict(kind=KIND, period="quarterly", end=q["end"][j], field=name,
                                  old=old, new=value, seen=seen, accn=ten_k.accn if checks else recast.accn,
                                  originalAccn=ten_k.accn, nineMonthAccn=ten_q.accn, restatedAccn=recast.accn,
                                  concept=tag))
            q["values"][name][j] = value
            sources = _at(q, "lineTotals", j)
            if sources:
                sources.pop(name, None)
        _put(q, fin.DERIVED_COLUMN, js[-1], 1)
        for j in ([js[-1]] if checks else js):
            row = ten_k if checks else recast
            marker = dict(accn=row.accn, filed=row.filed, start=start, end=_end(q, j),
                          asReported=bool(checks), annualAccn=recast.accn, nineMonthAccn=ten_q.accn)
            issues = set(_at(q, "secRestatementIssues", j) or [])
            if checks:
                marker.update(q4Evidence=checks, quarterEnds=ends)
                issues.update(("quarterly-as-reported", "mixed-basis"))
                _put(q, BLOCKED, j, REASON)
            else:
                retained = sorted(name for name, values in q["values"].items()
                                  if name not in lines and values[j] is not None)
                marker.update(restated=True, reportedFields=sorted(lines), retainedFields=retained)
                if j != js[0]:
                    previous_end = _end(q, js[js.index(j) - 1])
                    marker["start"] = (day(previous_end) + timedelta(days=1)).isoformat()
                issues.difference_update(("quarterly-as-reported", "mixed-basis"))
                issues.add("restated")
                if j == js[-1]:
                    _put(q, BLOCKED, j, "restated-quarterly-eps-inputs-unavailable")
            _put(q, BASIS, j, marker)
            _put(q, "secRestatementIssues", j, sorted(issues))
        if not checks and (_at(document["quarterly"], BASIS, js[-1]) or {}).get("q4Evidence"):
            # Regrading retains old SEC flags. Retire ours only if no other row still carries them.
            active = {issue for block in (result["annual"], q)
                      for row in block.get("secRestatementIssues", []) for issue in row or []}
            obsolete = {"mixed-basis", "quarterly-as-reported"} - active
            grade = result["quality"]
            grade["issues"] = [issue for issue in grade.get("issues", []) if issue not in obsolete]
    return result


def explained(marker, name, total, parts, ends, year_end):
    """An exception belongs to one field and the exact values witnessed at repair time."""
    evidence = marker.get("q4Evidence")
    if not isinstance(evidence, dict) or name not in CORE or not finite(total):
        return False
    proof = evidence.get(name)
    receipts = [marker.get(key) for key in ("accn", "nineMonthAccn", "annualAccn")]
    return bool(isinstance(proof, dict) and marker.get("asReported") is True
                and all(ACC.fullmatch(str(a)) for a in receipts) and len(set(receipts)) == 3
                and marker.get("quarterEnds") == ends and ends[-1] == year_end == marker.get("end")
                and proof.get("tag") in TAGS[name] and proof.get("quarters") == parts
                and proof.get("annual") == total and finite(proof.get("nine")) and finite(proof.get("original"))
                and proof["original"] != total and proof["original"] - proof["nine"] == parts[-1])
