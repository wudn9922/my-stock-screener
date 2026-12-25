"""Older annual years of a foreign file (20-F / 40-F issuers) under another accounting standard or currency; pure.

These years cannot be compared with the file's own series, so they never join "annual": every reader of growth, averages,
P/E and ratios stays as it is. They go to their own top-level block, newest section first:
  "earlier": [{"changed": ["standard"?, "currency"?], "standard": "ifrs" | "us-gaap", "currency": "CAD",
               "annual": {"end", "fy", "src", "values", "secEnd"}}]
"changed" is against the section after it (the first one: against the file). Values are as filed, never converted.
A currency counts only where annual reports show comparative years in it: a convenience translation covers one year.
EPS needs today's share basis: weighted share counts of one period in an older report and in a report of the file's own
series give the ratio between the two (a count has no currency and no standard); without that proof EPS stays empty.
"""
from fractions import Fraction

import build_financials as fin
import foreign_corrections as corrections
import foreign_older_years as older_years
import foreign_statements as foreign
import sec_ifrs

KEY = "earlier"
BASES = {"ifrs": sec_ifrs.IFRS_BASIS, "us-gaap": sec_ifrs.US_GAAP_FOREIGN_BASIS}
MAIN_FIELDS = ("revenue", "netIncome")


def comparative_years(facts, basis, currency):
    """Year ends of the annual reports that show at least two years of a main figure in this currency."""
    index, shown = sec_ifrs._index(facts, basis), {}
    for name in MAIN_FIELDS:
        for concept, _ in basis.concepts[name]:
            for fact in index.get(concept, {}).get(currency, ()):
                if fact.form in basis.annual_forms and fact.start and sec_ifrs._in_days(fact, sec_ifrs.ANNUAL_DAYS):
                    shown.setdefault((fact.accn, name), set()).add(fact.end.isoformat())
    return {end for ends in shown.values() if len(ends) > 1 for end in ends}


def candidates(facts, own):
    """{(standard, currency): [annual rows]} of every other standard or currency SEC has."""
    found = {}
    for standard, basis in BASES.items():
        for currency in sec_ifrs.extract(facts, basis).currencies or ():
            if (standard, currency) != own:
                ends = comparative_years(facts, basis, currency)
                rows = [row for row in sec_ifrs.extract(facts, basis, currency=currency).annual if row["end"] in ends]
                if rows:
                    found[standard, currency] = rows
    return found


def eps_factors(reports, scales, other):
    """{accession of `other`: today's EPS / filed EPS} by the share counts the two series have in common."""
    theirs, links = other.scales(), set()
    counts = {accn: {(concept, *key): value for concept in side.counts for key, value in held.get(concept, {}).items() if value > 0}
              for side in (reports, other) for accn, held in side.found.items()}
    names = dict(zip(other.counts, reports.counts, strict=True))
    for old, scale in theirs.items():
        for new, today in scales.items():
            pairs = [(value, counts[new][names[concept], *key]) for (concept, *key), value in counts.get(old, {}).items()
                     if (names[concept], *key) in counts.get(new, {})] if scale and today else []
            split = next((ratio for ratio in (1, *corrections.RATIOS) if pairs and all(
                abs(b / a / ratio - 1) <= corrections.COUNT_LIMIT for a, b in pairs)), None)
            if split:
                links.add(today * Fraction(split).limit_denominator(250) / scale)
    if len(links) != 1:
        return {}
    link = links.pop()
    return {accn: 1 / (scale * link) for accn, scale in theirs.items() if scale}


def per_share(other, factors, adr, end, income):
    """{EPS field: value on today's basis} from the newest report of the year with a proven basis."""
    found = {}
    for name, concept in other.eps.items():
        for accn in sorted(factors, key=lambda accn: other.found[accn]["filed"], reverse=True):
            held, key = other.found[accn], ("annual", end)
            value = held.get(concept, {}).get(key)
            if value is None or income is None or not any(
                    fin.relative_change(income, held[one][key]) <= fin.RESTATE_TOLERANCE
                    for one in other.incomes if key in held.get(one, {})):
                continue
            count = next((held[one][key] for one in other.counts if held.get(one, {}).get(key)), None)
            if count and not .5 <= income / (value * count or 1) <= 2:
                break                                       # filed in cents (TLX), or of another share class
            if not corrections.coarse(value, float(1 / (factors[accn] * Fraction(adr)))):
                found[name] = fin.clean_value(round(float(value * factors[accn]) * adr, 4))
            break
    return found


def section(rows, facts, basis, currency, reports, scales, adr):
    other = corrections.Reports(facts, basis, currency)
    filings = older_years.Filings(facts, basis, currency)
    factors = eps_factors(reports, scales, other) if adr else {}
    periods = []
    for row in rows:
        values = {name: value for name, value in row["values"].items() if name not in foreign.EPS_FIELDS}
        concept = row["concepts"].get("netIncome")
        fact = filings.latest("netIncome", concept).get(row["end"]) if concept else None
        if fact and older_years.wrong_sign(filings, "netIncome", concept, fact):
            del values["netIncome"]
        values |= per_share(other, factors, adr, row["end"], values.get("netIncome")) if factors else {}
        if any(values.get(name) for name in MAIN_FIELDS):
            periods.append(fin.period(row["end"], values, "sec", {"secEnd": row["end"]}))
    foreign.labelled(periods, [], "", periods[-1]["end"]) if periods else None
    return periods


def earlier(document, facts):
    """→ the block of a stored foreign file, newest section first."""
    own = foreign.basis_of(document)
    first = min(document["annual"]["end"], default=None)
    if own is None or first is None:
        return []
    ratio = document.get("adrRatio")
    adr = (fin.adr_eps_factor(document) or 1) if not isinstance(ratio, dict) or ratio.get("basis") == "ADR" else None
    reports = corrections.Reports(facts, own, document["currency"])
    scales, room = reports.scales(), fin.KEEP_ANNUAL - len(document["annual"]["end"])
    last = next(name for name, basis in BASES.items() if basis is own), document["currency"]
    known, blocks = candidates(facts, last), []
    while room > 0:
        left = {key: [row for row in rows if fin.days_between(row["end"], first) >= older_years.MIN_YEAR_GAP][-room:]
                for key, rows in known.items()}
        left = {key: rows for key, rows in left.items() if rows}
        if not left:
            break
        key = max(left, key=lambda key: (left[key][-1]["end"], len(left[key]), key))
        del known[key]
        periods = section(left[key], facts, BASES[key[0]], key[1], reports, scales, adr)
        if not periods:
            continue
        blocks.append({
            "changed": [name for name, was, now in zip(("standard", "currency"), last, key, strict=True) if was != now],
            "standard": key[0], "currency": key[1], "annual": fin.write_section(periods, {}, False)})
        first, last, room = periods[0]["end"], key, room - len(periods)
    return blocks


def extend(document, cik, facts, now):
    """→ the document with its block brought up to date, or None."""
    if not foreign.same_payload(facts, cik):
        return None
    found = earlier(document, facts)
    if not found or found == document.get(KEY):
        return None
    return {**document, KEY: found, "generatedAt": now.isoformat().replace("+00:00", "Z")}
