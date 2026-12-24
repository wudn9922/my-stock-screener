"""Annual years a stored foreign file lacks although SEC's companyfacts has them; pure, no network.

sec_ifrs reads annual periods from 20-F / 40-F facts only: a year that was tagged in a 6-K alone is lost, and a file
without an SEC basis is not read at all. extend adds such years, before the newest stored one, to the series they
continue:
- one taxonomy (IFRS or US GAAP) and one currency, those of the file. Years filed under another standard or in another
  currency stay out: the file format has no mark for a break, so growth would be computed across it.
- an amount is taken when the filing that reports it also reports a neighbouring stored year with the stored value
  (no restatement, no other scope, the same company), or else when its concept reproduces the nearest stored years.
- EPS only as filed, on the file's proven ADR ratio, and only through a chain of filings that report a common year with
  the same share count or EPS, up to a filing that matches the stored EPS: a split anywhere in between breaks it.
Stored periods and values never change.
"""
from copy import deepcopy
from dataclasses import replace

import build_financials as fin
import foreign_statements as foreign
import sec_ifrs

FULL_YEAR_FORMS = frozenset({"6-K", "6-K/A"})
SHARE_COUNTS = {
    "ifrs-full": ("WeightedAverageShares", "AdjustedWeightedAverageShares"),
    "us-gaap": ("WeightedAverageNumberOfSharesOutstandingBasic", "WeightedAverageNumberOfDilutedSharesOutstanding"),
}
EXISTENCE = ("revenue", "netIncome")
MAX_HOLE_DAYS = 3 * 366 + 10         # farther from the known years there is no series to continue
MIN_YEAR_GAP = 340
SAME_BASIS = 0.02
CLEAR_EPS = 0.05                     # cent rounding hides a split in a smaller EPS
MIN_EPS_PAIRS = 2


class Filings:
    """The full-year facts of one basis and currency, by concept: the latest per year, and by filing."""

    def __init__(self, facts, basis, currency):
        self.basis = replace(basis, annual_forms=basis.annual_forms | FULL_YEAR_FORMS)
        self.currency, self.block = currency, facts["facts"][basis.taxonomy]
        self.index, self.cache, self.filed = sec_ifrs._index(facts, basis), {}, {}

    def latest(self, name, concept):
        table = sec_ifrs._table(self.index, self.cache, concept, sec_ifrs._unit(name, self.currency), self.basis)
        return {end.isoformat(): fact for end, fact in
                table["annual_instant" if name in sec_ifrs.INSTANT_FIELDS else "annual"].items()}

    def by_filing(self, concept, unit, instant=False):
        """{accession: {year end: Fact}}"""
        key = (concept, unit)
        if key not in self.filed:
            found = self.filed[key] = {}
            points = ((self.block.get(concept) or {}).get("units") or {}).get(unit) or []
            for fact in filter(None, map(sec_ifrs._fact, points)):
                if fact.form in self.basis.annual_forms and (
                        fact.start is None if instant else
                        fact.start is not None and sec_ifrs._in_days(fact, sec_ifrs.ANNUAL_DAYS)):
                    found.setdefault(fact.accn, {})[fact.end.isoformat()] = fact
        return self.filed[key]

    def neighbours(self, name, concept, accn):
        return self.by_filing(concept, sec_ifrs._unit(name, self.currency),
                              name in sec_ifrs.INSTANT_FIELDS).get(accn, {})


def amount(name, fact):
    return abs(fact.value) if name in sec_ifrs.OUTFLOW_FIELDS else fact.value


def close(a, b, tolerance=fin.RESTATE_TOLERANCE):
    return fin.relative_change(a, b) <= tolerance


def continues(filings, known, name, concept, role, fact):
    """"proven" / "assumed" (a field the file never had) / None. known: {end: values} of stored and accepted years."""
    end = fact.end.isoformat()
    near = sorted((day for day, values in known.items() if values.get(name) is not None),
                  key=lambda day: abs(fin.days_between(day, end)))
    beside = filings.neighbours(name, concept, fact.accn)
    for day in near:
        if day in beside:
            return "proven" if close(known[day][name], amount(name, beside[day])) else None
    latest = filings.latest(name, concept)
    overlap = [close(known[day][name], amount(name, latest[day])) for day in near if day in latest]
    if overlap:
        return "proven" if all(overlap[:foreign.SCOPE_PERIODS]) else None
    return "assumed" if not near and role == "primary" else None


def wrong_sign(filings, name, concept, fact):
    """The owners' share of a profit carries the opposite sign of the whole profit in the same filing (CANF)."""
    if name != "netIncome" or concept == "ProfitLoss":
        return False
    whole = filings.neighbours(name, "ProfitLoss", fact.accn).get(fact.end.isoformat())
    return bool(whole and whole.value and fact.value and (whole.value > 0) != (fact.value > 0)
                and abs(whole.value + fact.value) < 0.5 * abs(whole.value))


def share_bases(filings, stored, factor):
    """Accessions whose per-share figures are on the basis of the stored EPS (see the module docstring)."""
    unit = f"{filings.currency}/shares"
    eps = {name: filings.by_filing(filings.basis.concepts[name][0][0], unit) for name in foreign.EPS_FIELDS}
    counts = [filings.by_filing(concept, "shares") for concept in SHARE_COUNTS[filings.basis.taxonomy]]
    dates = {}
    for table in (*eps.values(), *counts):
        for accn, years in table.items():
            dates[accn] = max(fact.filed for fact in years.values())
    order = sorted(dates, key=lambda accn: (dates[accn], accn), reverse=True)

    def against_stored(accn):
        """[stored EPS reproduced?] of the years this filing reports."""
        found = []
        for name, table in eps.items():
            for end, fact in table.get(accn, {}).items():
                ours, theirs = (stored.get(end) or {}).get(name), fact.value * factor
                if ours is not None:
                    found.append(abs(ours - theirs) <= max(foreign.EPS_TOLERANCE * abs(theirs), foreign.EPS_ROUNDING))
        return found

    def linked(accn, later):
        """True / False: the two filings agree / disagree on a common year; None without a telling one."""
        shares = [close(table[accn][end].value, fact.value, SAME_BASIS) for table in counts if accn in table
                  for end, fact in table.get(later, {}).items() if end in table[accn]]
        if shares:
            return all(shares)
        pairs = [(table[accn][end].value, fact.value) for table in eps.values() if accn in table
                 for end, fact in table.get(later, {}).items() if end in table[accn]]
        if any(abs(a - b) > max(SAME_BASIS * abs(b), foreign.EPS_ROUNDING) for a, b in pairs):
            return False
        return True if any(min(abs(a), abs(b)) >= CLEAR_EPS for a, b in pairs) else None

    current, checked = [], []
    for accn in order:
        own = against_stored(accn)
        if own and not all(own):
            continue
        links = [linked(accn, later) for later in current]
        # The newest filing that reproduces a stored EPS starts the chain; everything older has to be linked to it
        if (own and not current) or (True in links and False not in links):
            current.append(accn)
            checked += own
    return set(current) if len(checked) >= MIN_EPS_PAIRS else set()


def per_share(filings, bases, factor, end, income):
    """{EPS field: (value, concept)} of one year, from filings on the stored basis."""
    found = {}
    for name in foreign.EPS_FIELDS:
        concept = filings.basis.concepts[name][0][0]
        fact = filings.latest(name, concept).get(end)
        if (fact is None or fact.accn not in bases or foreign.too_coarse(fact.value, factor)
                or (income and fact.value and (income > 0) != (fact.value > 0))):
            continue
        value = fin.clean_value(fact.value * factor)
        if value is not None:
            found[name] = (value, concept)
    return found


def stored_basis(document, facts, sections):
    """The basis of the file, or for one that Yahoo alone filled the only one that reproduces its net income."""
    basis = foreign.basis_of(document)
    if basis is not None:
        return basis if basis.taxonomy in facts["facts"] else None
    if any(item["src"] != "yahoo" for item in sections["annual"]):
        return None
    matching = []
    for basis in foreign.BASES.values():
        if basis.taxonomy not in facts["facts"]:
            continue
        filings, best = Filings(facts, basis, document["currency"]), []
        for concept, _ in basis.concepts["netIncome"]:
            latest = filings.latest("netIncome", concept)
            best.append([close(item["values"]["netIncome"], latest[item["end"]].value) for item in sections["annual"]
                         if item["values"].get("netIncome") is not None and item["end"] in latest])
        if any(len(same) >= sec_ifrs.MIN_ANNUAL_PERIODS and all(same) for same in best):
            matching.append(basis)
    return matching[0] if len(matching) == 1 else None


def missing_years(filings, stored):
    """Ends of the full years before the newest stored one that the file lacks, on its fiscal calendar, newest first."""
    income = [end for end, values in stored.items() if values.get("netIncome") is not None]
    if not income:
        return [], {}
    newest = max(income)
    known = {end: values for end, values in stored.items() if not foreign.off_calendar(end, [newest], 12)}
    ends = {end for name in EXISTENCE for concept, _ in filings.basis.concepts[name]
            for end in filings.latest(name, concept)}
    return [end for end in sorted(ends, reverse=True) if end < newest and not foreign.off_calendar(end, [newest], 12)
            and all(abs(fin.days_between(end, day)) >= MIN_YEAR_GAP for day in known)], known


def extend(document, key, cik, facts, now):
    """→ (document or None, [("annual", end, fields, True)])."""
    if not foreign.same_payload(facts, cik) or not isinstance(facts.get("facts"), dict):
        return None, []
    sections = fin.read_sections(document)
    basis = stored_basis(document, facts, sections)
    if basis is None:
        return None, []
    filings = Filings(facts, basis, document["currency"])
    stored = {item["end"]: item["values"] for item in sections["annual"]}
    room = fin.KEEP_ANNUAL - len(stored)
    ends, known = missing_years(filings, stored)
    if not ends:
        return None, []
    ratio = document.get("adrRatio")
    settled = not isinstance(ratio, dict) or ratio.get("basis") == "ADR"
    factor = (fin.adr_eps_factor(document) or 1) if settled else None
    bases = share_bases(filings, stored, factor) if factor else set()
    last_split = max((day for day, _ in sections["events"]), default="")
    added, used, fallback = [], {}, False
    for end in ends:
        near = min(abs(fin.days_between(end, day)) for day in known)
        if len(added) >= room or not MIN_YEAR_GAP <= near <= MAX_HOLE_DAYS:
            continue
        values, concepts, proof, roles = {}, {}, {}, set()
        for name, candidates in filings.basis.concepts.items():
            if name in foreign.EPS_FIELDS:
                continue
            for concept, role in candidates:
                fact = filings.latest(name, concept).get(end)
                if fact is None or wrong_sign(filings, name, concept, fact):
                    continue
                proof[name] = continues(filings, known, name, concept, role, fact)
                value = fin.clean_value(amount(name, fact))
                if proof[name] and value is not None:
                    values[name], concepts[name] = value, concept
                    roles.add(role)
                    break
        if "proven" not in {proof.get(name) for name in EXISTENCE if name in values}:
            continue
        if last_split <= end:
            for name, (value, concept) in per_share(filings, bases, factor, end, values.get("netIncome")).items():
                values[name], concepts[name] = value, concept
        known[end] = values
        fallback = fallback or "fallback" in roles
        added.append(fin.period(end, values, "sec", {"secEnd": end}))
        for name, concept in concepts.items():
            used.setdefault(name, set()).add(concept)
    if not added:
        return None, []
    codes = {basis.code, *([f"{basis.code}-fallback"] if fallback else [])}
    issues = list((document.get("quality") or {}).get("issues") or [])
    marked = {**document, "quality": {**(document.get("quality") or {}),
                                      "issues": issues + sorted(codes.difference(issues))}}
    annual = sorted(deepcopy(sections["annual"]) + added, key=lambda item: item["end"])
    updated = foreign.assemble(marked, sections, annual, deepcopy(sections["quarterly"]), key, now)
    before = document.get("secConcepts") or {}
    updated["secConcepts"] = {**before, **{name: sorted({*before.get(name, ()), *new}) for name, new in used.items()}}
    if not foreign.keeps_stored_values(sections, fin.read_sections(updated)):
        raise ValueError(f"{key}: the older years would change a stored value")
    return updated, [("annual", item["end"], sorted(item["values"]), True) for item in reversed(added)]
