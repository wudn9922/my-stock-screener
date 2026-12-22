"""Stored US files that sit on two share bases because nobody told them about a split.

A quarter filed after a split is appended on the new share count while the older periods keep the old one (RUSHA 3-for-2
on 2026-09-01: 80.2 million shares, then 120.5 million), so a year of EPS mixes both and the P/E is wrong. A share count
that jumps by a usual split ratio is only a reason to ask Yahoo for the company's split events: a merger or an IPO looks
the same and stays as filed. The restatement is the repository's own split step (sec_merge._adjust_splits).
"""
from copy import deepcopy
import math

import build_financials as fin
import sec_merge

RATIOS = (1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50, 100)
RATIO_MATCH = 0.05
INCOME_MATCH = 0.10             # EPS × shares against net income: the count belongs to this EPS
YEARS = 2                       # what a trailing year, a growth rate and the year before need
REPORT_DAYS = 45                # a report can already carry a split this long after its period end
PER_SHARE = ("epsDiluted", "epsBasic")


def split_sized_steps(document):
    """[(older end, newer end)] of neighbouring share counts of the last two years a usual split ratio apart."""
    rows = []
    if document.get("market") != "US" or fin.foreign_filer(document):
        return []
    for kind in ("annual", "quarterly"):
        block = document.get(kind) or {}
        values = block.get("values") or {}
        columns = [values.get(name) or [None] * len(block["end"]) for name in ("dilutedShares", "epsDiluted", "netIncome")]
        for end, source, shares, eps, income in zip(block.get("end") or [], block.get("src") or [], *columns, strict=False):
            if source == "sec" and shares and eps and income and abs(income / shares / eps - 1) <= INCOME_MATCH:
                rows.append((end, shares))
    rows.sort()
    found = []
    for (before, old), (after, new) in zip(rows, rows[1:], strict=False):
        step = new / old if new > old else old / new
        if fin.days_between(before, rows[-1][0]) <= YEARS * 366 and any(abs(step / ratio - 1) <= RATIO_MATCH for ratio in RATIOS):
            found.append((before, after))
    return found


def unexplained(document):
    """The steps no split in the file can explain."""
    events = (document.get("split") or {}).get("events") or []
    return [step for step in split_sized_steps(document) if not any(day > step[0] for day, _ in events)]


def follow(document, fetched):
    """→ the file on one share basis with the fetched split events, or None when they do not explain its steps."""
    events = fin.merge_events((document.get("split") or {}).get("events") or [], fetched)
    sections = fin.read_sections(document)
    annual, quarterly = sections["annual"], sections["quarterly"]
    before = {id(p): deepcopy(p["values"]) for p in (*annual, *quarterly)}
    implied = {id(p) for p in sec_merge._implied_shares(annual, quarterly)}
    counts = {id(p): fin.shares_of(p) for p in (*annual, *quarterly)}
    newest = max((p["end"] for p in (*annual, *quarterly)), default=None)
    # A split after the newest report is on no period yet: it would only fit an old one by accident (TOVX 2026-12-02).
    carried = [[day, ratio] for day, ratio in events if newest and fin.days_between(newest, day) <= REPORT_DAYS]
    if not sec_merge._adjust_splits(annual, quarterly, carried):
        return None
    result = deepcopy(document)
    result["split"] = {**(document.get("split") or {}), "events": events, "adjusted": True}
    moved = False
    for kind, periods in (("annual", annual), ("quarterly", quarterly)):
        block = result[kind]
        for period in periods:
            index, key = block["end"].index(period["end"]), id(period)
            if counts[key] and fin.shares_of(period) != counts[key] and key not in implied:
                block["values"]["dilutedShares"][index] = period["values"]["dilutedShares"]
            for name in PER_SHARE:
                old, new = before[key].get(name), period["values"].get(name)
                if old is not None and new != old:
                    block["values"][name][index] = new
                    moved = True
                    fact = (((result.get("secQ4EpsFacts") or {}).get(period["end"]) or {}).get(name)
                            if kind == "quarterly" else None)
                    if fact and new:
                        factor = sec_merge._suffix_factor(carried, period["end"], old / new)
                        fact.update(value=round(fact["value"] / factor, 4) + 0.0,
                                    splitFactor=fin.clean_ratio((fact.get("splitFactor") or 1) * factor))
    if not moved or not set(split_sized_steps(document)) - set(split_sized_steps(result)) or not all(math.isfinite(value) for period in (*annual, *quarterly) for value in period["values"].values()
                            if isinstance(value, float)):
        return None
    issues = result["quality"].get("issues") or []
    codes = {*issues, "split-adjusted"}
    result["quality"]["issues"] = [c for c in fin.ISSUES if c in codes] + [c for c in issues if c not in fin.ISSUES]
    return result
