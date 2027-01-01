"""Diluted EPS of the quarters that foreign_release_quarters proved, from the same announcements (6-K); pure, no network.

A per-share figure is read only from the column whose revenue and net income are the ones of the proven quarter. It may be
per ordinary share or per ADS, and from before a later split, while the file holds one basis. So the factor between a
printed figure and the stored basis is read off the full-year columns: printed EPS of the year x factor = the stored
annual EPS. Net income / EPS of the quarter must then give about the share count of the year. When the column of the year
was not read, the factors of the company's other years serve, and the share count must fit closely.
A year whose own stored EPS is from before a split (its share count is far from the newest years') gets none.
Two different answers for a quarter are no answer; a fourth quarter that was not printed has no EPS (EPS does not subtract).
"""
from collections import defaultdict
import re
from statistics import median

import foreign_release_quarters as announced

DILUTED = re.compile(r"dilut", re.I)
PER_SHARE = re.compile(r"per (?:\w+ ){0,3}(?:share|ads|ada|adr|unit|stock)|\beps\b|"
                       r"(?:earnings|loss|income|profit)\W+\(?(?:loss|losses|earnings)?\)?\W*per\b", re.I)
PER_ADS = re.compile(r"per (\w+ )?(american|ad[sra]\b|deposit)", re.I)
ANOTHER = re.compile(r"number of|weighted|shares? (?:used|outstanding)|average|adjust|non.?gaap|non.?ifrs|core|normali|impact|"
                     r"pro ?forma|underlying|excluding|before|continu|dividend|comprehensive|%|change|growth", re.I)
RATIOS = (2, 3, 4, 5, 6, 7, 8, 10, 15, 20, 25, 30, 40, 50, 100)     # of splits and depositary receipts
YEAR_SAME = .002                    # the release before the audit and the annual report: 16.97 and 16.96
SPLIT_ROUNDING = .005
MIN_YEAR_EPS = .1                   # a smaller figure is too coarse to tell a factor
NEWEST_YEARS, SAME_BASIS = 3, 3.3
COARSE = .05                        # 0.01 a share is no figure for an ADS of 16 shares
OWN_YEAR, OTHER_YEARS = (.7, 1.4), (.89, 1.12)      # share count of the quarter / of the year


def readings(pairs, text):
    """[((revenue, net income), filing day, per ADS, printed EPS)] of one document. pairs: what pairs_of read in it."""
    if not DILUTED.search(text):
        return []
    tables, found, wanted = announced.TABLE.findall(text), set(), defaultdict(set)
    for pair in pairs:
        wanted[pair.row[1]].add((pair.amounts, pair.day))
    for at, amounts in wanted.items():
        rows = announced.headed_rows(tables[at])
        after = announced.headed_rows(tables[at + 1]) if at + 1 < len(tables) else []
        printed, below = per_share(rows), per_share(after)
        if not printed and not below:
            continue
        sales = [numbers for label, _, numbers in rows if announced.REVENUE.search(label)]
        for (revenue, income), day in amounts:
            columns = {column for numbers in sales for column, value in numbers.items() if value == revenue
                       and any(announced.beside(other, column) == income for _, _, other in rows)}
            # a statement cut by a page break goes on in the next table, which repeats the net income
            carried = {column for _, _, numbers in after for column, value in numbers.items()
                       if value == income and any(abs(column - other) <= 2 for other in columns)}
            for part, where in ((printed, columns), (below, carried)):
                for ads, numbers in part:
                    found |= {((revenue, income), day, ads, value) for column in where
                              if (value := announced.beside(numbers, column))}
    return sorted(found)


def per_share(rows):
    """[(per ADS, {column: number})] of the diluted per-share rows; "Diluted" alone belongs to the heading above it."""
    found = []
    for label, heading, numbers in rows:
        name = label if PER_SHARE.search(label) else f"{heading} {label}"
        if DILUTED.search(name) and PER_SHARE.search(name) and not ANOTHER.search(name):
            found.append((bool(PER_ADS.search(name)), numbers))
    return found


def rounding(value):
    return .5 * 10 ** -max(2, len(f"{abs(value):.6f}".rstrip("0").split(".")[1]))


def factor_of(value, eps, ratio):
    """
    The factor between a printed annual EPS and the stored one, or None. The file's own bases are per share and per ADS
    (1 and ratio). Anything else is a split since, which a figure must show to half a percent, and only one ratio fit.
    """
    def fits(factor):
        return abs(value * factor - eps) <= max(rounding(value) * factor + .0051, YEAR_SAME * abs(eps))
    for factor in (1.0, float(ratio)):
        if fits(factor):
            return factor
    if rounding(value) > SPLIT_ROUNDING * abs(value):
        return None
    splits = {base * split for base in (1.0, float(ratio)) for n in RATIOS for split in (n, 1 / n)}
    found = [factor for factor in splits if fits(factor)]
    return found[0] if found and max(found) - min(found) < 1e-9 * max(found) else None


def matching(read, revenue, income):
    """The readings in the column of these amounts (units of the currency), whatever the scale of the table."""
    return [item for item in read if any(
        abs(printed[0] * scale - revenue) <= .51 * scale and abs(printed[1] * scale - income) <= .51 * scale
        and printed[0] >= announced.MIN_PRINTED * announced.QUARTER_SHARE[0]
        for printed in (item[0],) for scale in announced.SCALES)]


def bases(annual, ratio, read):
    """{year end: {per ADS: factors}}: what turns a figure printed for that year into the stored one."""
    stored = dict(zip(annual["end"], (annual.get("values") or {}).get("epsDiluted") or [], strict=False))
    found = {}
    for end, sales, profit in announced.years_of(annual):
        eps, shown = stored.get(end.isoformat()), defaultdict(set)
        for _, day, ads, value in matching(read, sales, profit) if eps else ():
            if value * eps > 0 and abs(value) >= MIN_YEAR_EPS and 0 < announced.days_after(day, end):
                factor = factor_of(value, eps, ratio)
                if factor:
                    shown[ads].add(factor)
        found[end.isoformat()] = dict(shown)
    return found


def share_counts(annual):
    """{year end: net income / stored EPS} of the years on the basis of the newest ones."""
    values = annual.get("values") or {}
    columns = (values.get(name) or [None] * len(annual["end"]) for name in ("netIncome", "epsDiluted"))
    counts = {end: profit / eps for end, profit, eps in zip(annual["end"], *columns, strict=False) if profit and eps and profit / eps > 0}
    if not counts:
        return {}
    middle = median(counts[end] for end in sorted(counts)[-NEWEST_YEARS:])
    return {end: count for end, count in counts.items() if middle / SAME_BASIS <= count <= middle * SAME_BASIS}


def quarter_eps(read, income, shares, known, limits):
    """The one EPS that the readings of a quarter give on the stored basis, or None."""
    fine = {}
    for _, _, ads, value in read:
        for factor in known.get(ads, ()) if value * income > 0 else ():
            room = rounding(value) * factor
            if room > max(.0051, COARSE * abs(value) * factor):
                continue
            least, most = abs(income) / (abs(value) * factor + room), abs(income) / max(abs(value) * factor - room, 1e-9)
            if least <= shares * limits[1] and most >= shares * limits[0]:
                eps = round(value * factor, 6)
                fine[eps] = min(room, fine.get(eps, room))
    if not fine:
        return None
    best = min(fine, key=lambda eps: (fine[eps], eps))
    return best if all(abs(eps - best) <= room + fine[best] + 1e-9 for eps, room in fine.items()) else None


def eps_of(document, proven, read):
    """
    {year end: {quarter end: diluted EPS on the basis of the stored annual EPS}}. proven: foreign_release_quarters.quarters.
    A file whose annual and quarterly EPS are not known to share a basis (no adrRatio) gets none.
    """
    if (document.get("adrRatio") or {}).get("periodScoped"):
        return {}  # a dated, per-column conversion; a single preferred scale is not admissible
    ratio, annual = (document.get("adrRatio") or {}).get("epsFactor"), document["annual"]
    if not ratio or not read:
        return {}
    known, found = bases(annual, ratio, read), {}
    others = defaultdict(set)
    for year in known.values():
        for ads, choices in year.items():
            others[ads] |= choices
    counts = share_counts(annual)
    for year, (_, quarters) in proven.items():
        if year not in counts:
            continue
        own = known.get(year)
        values = {end: quarter_eps(matching(read, sales, income), income, counts[year], own or others,
                                   OWN_YEAR if own else OTHER_YEARS)
                  for end, sales, income, printed in quarters if printed and income}
        if any(value is not None for value in values.values()):
            found[year] = {end: value for end, value in values.items() if value is not None}
    return found
