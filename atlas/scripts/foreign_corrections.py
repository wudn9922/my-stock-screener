"""Stored figures of a foreign file (20-F / 40-F / 6-K issuers) that its own SEC filings prove wrong; pure, no network.

- eps-basis: an EPS SEC received before a split (or before the shares were consolidated) next to EPS from after it.
  The split must show in two filings: the same periods and net income, with every EPS in one split ratio and the share
  counts in the inverse one. The value becomes the one a filing since then shows for the period, else the filed one
  over the ratio. All or nothing: a file with one EPS whose basis stays unclear is left as it is.
- income-sign: a net income of the owners next to the whole profit of the same size and the opposite sign in the same
  filing. EPS and pretax profit tell which of the two is wrong, or a later filing that turned the owners' sign.
- no-period: an annual row next to a fiscal year for which SEC has no profit at all (a stray 12-month context), or
  that repeats the year a few days away. The row goes.
Nothing is computed from net income and shares. Old values stay in quality.revisions.
"""
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction

import build_financials as fin
import foreign_statements as foreign
from sec_class_eps import CENT, CLEAR, SPLITS, same
import sec_ifrs

EPS_KIND, SIGN_KIND = "eps-basis", "income-sign"
SHARE_COUNTS = {
    "ifrs-full": ("WeightedAverageShares", "AdjustedWeightedAverageShares"),
    "us-gaap": ("WeightedAverageNumberOfSharesOutstandingBasic", "WeightedAverageNumberOfDilutedSharesOutstanding"),
}
PRETAX = {
    "ifrs-full": ("ProfitLossBeforeTax",),
    "us-gaap": ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
}
WHOLE = "ProfitLoss"
SAME_SIZE = 0.1          # the two profits apart from their sign
LENGTHS = {"annual": sec_ifrs.ANNUAL_DAYS, "quarterly": sec_ifrs.QUARTER_DAYS, "half": foreign.HALF_STEP}
COUNT_LIMIT = 0.01
RATIOS = (*SPLITS, *(ratio for n in (4 / 3, 5 / 4, 60, 75, 80, 100, 120, 125, 150, 200, 250) for ratio in (n, 1 / n)))
ROUNDING = 0.05         # the filed cents of an EPS may move the value over the ratio by this much


class Reports:
    """{accession: {"filed", concept: {(kind, end): value}}} of one taxonomy and currency."""

    def __init__(self, facts, basis, currency):
        block, taxonomy = facts["facts"].get(basis.taxonomy) or {}, basis.taxonomy
        self.eps = {name: basis.concepts[name][0][0] for name in foreign.EPS_FIELDS}
        self.incomes = tuple(concept for concept, _ in basis.concepts["netIncome"])
        self.counts, self.pretax = SHARE_COUNTS[taxonomy], PRETAX[taxonomy]
        forms, self.found = basis.annual_forms | basis.interim_forms, {}
        units = {**dict.fromkeys(self.eps.values(), f"{currency}/shares"), **dict.fromkeys(self.counts, "shares"),
                 **dict.fromkeys((*self.incomes, WHOLE, *self.pretax), currency)}
        for concept, unit in units.items():
            for fact in filter(None, map(sec_ifrs._fact, ((block.get(concept) or {}).get("units") or {}).get(unit) or ())):
                kind = fact.start and next((kind for kind, days in LENGTHS.items() if sec_ifrs._in_days(fact, days)), None)
                if kind and fact.form in forms:
                    self.found.setdefault(fact.accn, {"filed": fact.filed}).setdefault(concept, {})[
                        kind, fact.end.isoformat()] = fact.value

    def common(self, old, new, concepts):
        """[(period, value in the old report, value in the new one)] both hold."""
        return [(key, value, self.found[new][concept][key]) for concept in concepts
                for key, value in self.found[old].get(concept, {}).items() if key in self.found[new].get(concept, {})]

    def same_income(self, old, new, key):
        return any(key == other and fin.relative_change(a, b) <= fin.RESTATE_TOLERANCE
                   for other, a, b in self.common(old, new, self.incomes))

    def ratio(self, old, new):
        """The split between two reports (1: none), or None when their common periods do not tell."""
        eps = [(a, b) for key, a, b in self.common(old, new, self.eps.values()) if self.same_income(old, new, key)]
        counts = [(a, b) for _, a, b in self.common(old, new, self.counts) if a > 0 and b > 0]
        if any(max(abs(a), abs(b)) >= CLEAR for a, b in eps) and all(same(a, b) for a, b in eps):
            return 1.0
        if counts and all(fin.relative_change(a, b) <= COUNT_LIMIT for a, b in counts):
            return 1.0
        if not counts or not any(min(abs(a), abs(b)) >= CLEAR for a, b in eps):
            return None
        return next((ratio for ratio in RATIOS if all(abs(b / a / ratio - 1) <= COUNT_LIMIT for a, b in counts)
                     and all(abs(a / ratio - b) <= CENT * (1 + 1 / ratio) for a, b in eps)), None)

    def level(self, old, new):
        """The newest share counts of a report next to the nearest ones of the following report: no split between them."""
        for concept in self.counts:
            if self.found[old].get(concept) and self.found[new].get(concept):
                (_, end), count = max(self.found[old][concept].items(), key=lambda item: item[0][1])
                (_, other), after = min(self.found[new][concept].items(), key=lambda item: abs(fin.days_between(end, item[0][1])))
                if count > 0 and abs(fin.days_between(end, other)) <= 370:
                    return abs(after / count - 1) <= ROUNDING
        return False

    def reversed(self, held, key, turned):
        """The issuer took the sign of another owners' profit in this report back later (or it is proven wrong itself)."""
        owners = self.incomes[0]
        return any(other != key and other[0] == key[0] and opposite(value, held.get(WHOLE, {}).get(other)) and (
            other in turned or any(later["filed"] > held["filed"] and opposite(value, later.get(owners, {}).get(other))
                                   for later in self.found.values())) for other, value in held[owners].items())

    def scales(self):
        """{accession: EPS in it / EPS on the basis of the newest report, None when unclear}."""
        order = sorted((accn for accn, held in self.found.items() if any(name in held for name in self.eps.values())),
                       key=lambda accn: (self.found[accn]["filed"], accn), reverse=True)
        scales = dict.fromkeys(order)
        if order:
            scales[order[0]] = Fraction(1)
        settled = 0
        while settled < (settled := sum(map(bool, scales.values()))):
            for accn in order:
                if not scales[accn]:
                    told = {scales[other] * Fraction(ratio).limit_denominator(250) for other in order[:order.index(accn)]
                            if scales[other] and (ratio := self.ratio(accn, other))}
                    scales[accn] = told.pop() if len(told) == 1 else None
            for i, accn in enumerate(order):        # no split between two reports on one basis
                newer = next((scales[one] for one in reversed(order[:i]) if scales[one]), None)
                if not scales[accn] and newer and newer == next((scales[one] for one in order[i + 1:] if scales[one]), None):
                    scales[accn] = newer
                if not scales[accn] and i and scales[order[i - 1]] and self.level(accn, order[i - 1]):
                    scales[accn] = scales[order[i - 1]]
        return scales


def coarse(value, scale):
    decimals = max(2, -Decimal(str(value)).as_tuple().exponent)
    return scale < 1 and 0.5 * 10 ** -decimals > ROUNDING * abs(value) + 1e-9


def eps_basis(document, sections, reports):
    """→ {(kind, end, field): (new value, accession)} of the EPS left on another share basis, {} when one is unclear."""
    ratio = document.get("adrRatio")
    if isinstance(ratio, dict) and ratio.get("basis") != "ADR":
        return {}
    factor, scales = fin.adr_eps_factor(document) or 1, reports.scales()
    if not any(scale not in (None, 1) for scale in scales.values()):
        return {}
    since = max(reports.found[accn]["filed"] for accn, scale in scales.items() if scale not in (None, 1))
    moved, right, unclear = {}, 0, 0
    for kind in fin.PERIOD_TYPES:
        for item in sections[kind]:
            income = item["values"].get("netIncome")
            for name, concept in reports.eps.items():
                ours = item["values"].get(name)
                if not ours:
                    continue
                shown = []
                for accn, scale in scales.items():
                    held = reports.found[accn]
                    for (length, end), value in held.get(concept, {}).items():
                        if length == kind and foreign.distance(item, end) <= fin.SAME_PERIOD_DAYS and income is not None and any(
                                fin.relative_change(income, held[one][length, end]) <= fin.RESTATE_TOLERANCE
                                for one in reports.incomes if (length, end) in held.get(one, {})):
                            shown.append((held["filed"], accn, scale, value * factor))
                if any(scale and same(ours, float(value / scale)) for _, _, scale, value in shown):
                    right += 1
                    continue
                old = [(filed, accn, scale) for filed, accn, scale, value in shown if scale and same(ours, value)]
                if not old:
                    if item["end"] < since:
                        unclear += 1
                    continue
                _, accn, scale = max(old)
                now = max(((filed, one, value) for filed, one, by, value in shown if by == 1), default=None)
                if coarse(ours, scale) or now and abs(now[2] - ours / scale) > max(
                        CENT * (1 + 1 / scale), COUNT_LIMIT * abs(now[2])):
                    unclear += 1
                    continue
                moved[kind, item["end"], name] = (
                    (fin.clean_value(now[2]), now[1]) if now else (round(float(ours / scale), 4) + 0.0, accn))
    return moved if right and not unclear else {}


def income_signs(sections, reports):
    """→ {(kind, end, "netIncome"): (new value, accession)}, {} when one contradiction stays open."""
    owners, turned, open_cells = reports.incomes[0], {}, {}
    for kind in fin.PERIOD_TYPES:
        for item in sections[kind]:
            values, key = item["values"], (kind, item["end"])
            ours = values.get("netIncome")
            if not ours:
                continue
            seen = [held for held in reports.found.values() if key in held.get(owners, {})
                    and fin.relative_change(ours, held[owners][key]) <= fin.RESTATE_TOLERANCE]
            against = [held for held in seen if opposite(ours, held.get(WHOLE, {}).get(key))]
            if not against or len(against) < sum(key in held.get(WHOLE, {}) for held in seen):
                continue
            eps = [value for value in (*(values.get(name) for name in foreign.EPS_FIELDS), *(
                held.get(concept, {}).get(key) for held in seen for concept in reports.eps.values())) if value]
            pretax = [value for value in (values.get("pretaxIncome"), *(
                held.get(concept, {}).get(key) for held in seen for concept in reports.pretax)) if value]
            if eps and all(value * ours > 0 for value in eps):
                continue                                    # the whole profit is the one with the wrong sign
            newest = max(against, key=lambda held: held["filed"])
            cell = ours, against, next(accn for accn, held in reports.found.items() if held is newest)
            # A loss is not turned this way: some issuers file every loss as a positive figure
            if ours > 0 and (eps or pretax) and not any(value > 0 for value in eps) and not any(
                    value > 0 and (not eps or value > ours / 2) for value in pretax):
                turned[key] = cell
            else:
                open_cells[key] = cell
    while found := {key: cell for key, cell in open_cells.items()
                    if any(reports.reversed(held, key, turned) for held in cell[1])}:
        turned |= found
        open_cells = {key: cell for key, cell in open_cells.items() if key not in found}
    return {} if open_cells else {(*key, "netIncome"): (-ours, accn) for key, (ours, _, accn) in turned.items()}


def opposite(ours, whole):
    return whole is not None and ours * whole < 0 and abs(ours + whole) <= SAME_SIZE * abs(whole)


def stray_rows(sections, reports):
    """→ {end: "no-profit" | "twice"} of annual rows that are no fiscal year of the company."""
    rows, stray = sections["annual"], {}
    if not rows:
        return stray
    for item in rows:
        others = [other for other in rows if other is not item and other["end"] not in stray
                  and foreign.distance(other, item["end"]) < foreign.YEAR_STEP[0] - 10]
        values = {name: value for name, value in item["values"].items() if value is not None}
        if not others or item["src"] != "sec":
            continue
        repeats = [other for other in others if all(other["values"].get(name) == value for name, value in values.items())]
        profits = (*reports.incomes, WHOLE, *reports.pretax, *reports.eps.values())
        if any(foreign.distance(other, item["end"]) <= fin.SAME_PERIOD_DAYS for other in repeats):
            stray[item["end"]] = "twice"
        elif (foreign.off_calendar(item["end"], [rows[-1]["end"]], 12) and "netIncome" not in values
              and not any(("annual", item["end"]) in held.get(name, {}) for held in reports.found.values() for name in profits)
              and all(not value or any(other["values"].get(name) == value for other in others)
                      for name, value in values.items())):
            stray[item["end"]] = "no-profit"
    return stray


def correct(document, key, cik, facts, now):
    """→ (corrected document or None, [(kind, end, field, old, new, why)])."""
    basis = foreign.basis_of(document)
    if basis is None or not foreign.same_payload(facts, cik):
        return None, []
    reports, seen = Reports(facts, basis, document["currency"]), now.date().isoformat()
    sections, updated, done = fin.read_sections(document), deepcopy(document), []
    revisions = updated.setdefault("quality", {}).setdefault("revisions", [])
    for kind_of, why, cells in ((EPS_KIND, "split-missed", eps_basis(document, sections, reports)),
                                (SIGN_KIND, "contradicted", income_signs(sections, reports))):
        for (kind, end, name), (new, accn) in cells.items():
            series = updated[kind]
            i = series["end"].index(end)
            old, series["values"][name][i] = series["values"][name][i], new
            revisions.append({**fin.revision(kind_of, kind, end, name, old, new, seen), "why": why, "accn": accn,
                              "filed": reports.found[accn]["filed"]})
            if (series.get("src") or ["yahoo"] * len(series["end"]))[i] != "sec":
                sources = series.setdefault("fieldSrc", [None] * len(series["end"]))
                sources[i] = {**(sources[i] or {}), name: "sec"}
            done.append((kind, end, name, old, new, why))
    stray = stray_rows(sections, reports)
    if stray:
        sections = fin.read_sections(updated)
        for item in sections["annual"]:
            for name, old in item["values"].items() if item["end"] in stray else ():
                if old is not None:
                    revisions.append({**fin.revision(fin.ROW_KIND, "annual", item["end"], name, old, None, seen),
                                      "why": stray[item["end"]]})
                    done.append(("annual", item["end"], name, old, None, stray[item["end"]]))
        annual = [item for item in sections["annual"] if item["end"] not in stray]
        updated = foreign.assemble(updated, sections, annual, deepcopy(sections["quarterly"]), key, now)
    if not done:
        return None, []
    updated["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    fin.read_sections(updated)
    return updated, done
