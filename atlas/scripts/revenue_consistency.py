"""Revenue figures that contradict their own statements (offline, no request).

A filer can tag one narrow line item with a revenue concept, or type a value in another scale. Three facts of the
same statements show it: cost of revenue + gross profit, the four reported quarters of the year, and the revenue
an earlier or official version of the same year recorded (quality.revisions).

- repair_scale: a quarter whose revenue is exactly 10^3 / 10^6 short of cost + gross profit (PLXS 2025-06-28:
  960,751 against 960,751,000) takes the scaled value, and a Q4 derived from such quarters is recomputed.
- suspect: a fiscal year whose revenue is below its gross profit, or more than YEAR_GAP away from its four quarters.
- comparable_growth: revenue growth of a pair with a suspect year. The published figure stays when an independent
  figure or the statement itself supports it (a whole-statement recast after a spin-off keeps its quarters as first
  reported), otherwise growth of the proven revenue, otherwise None. Nothing is estimated.
- repair_document: writes only the two provable corrections (scale, proven revenue) into a stored US file, each with
  its old value in quality.revisions, and gives a Yahoo period without revenue the total of its own two lines.
"""
from copy import deepcopy
from datetime import date, timedelta
import math

SCALES = (1e3, 1e6)
EXACT = 0.001               # the same total, apart from rounding to thousands
SAME_TOTAL = 0.02           # one statement total against another version of it
LINE_ITEM = 0.15            # below this share of another version it is one line item of it (sec_parse.NARROW_REFILE_RATIO)
YEAR_GAP = 0.20             # a year this far from the sum of its four quarters is another concept or scope
SAME_GROWTH = 0.05          # growth factors of two sources that measure the same thing
SAME_RATIO = 0.20           # both years carry the same narrow (or wide) concept
SAME_END_DAYS = 10
NEIGHBOUR = 0.30            # a revenue restated to zero is only undone next to a year this close to the replaced one
FILED_WITHIN = 400          # days after a fiscal year end within which its 10-K (or a late one) is filed
UNPROVEN_STEP = 5           # without frames, a bigger change than this next to a replaced figure is not proven


def close(a, b, tolerance):
    return a is not None and b is not None and abs(a - b) <= tolerance * max(abs(a), abs(b))


def statement_total(period):
    """Cost of revenue + gross profit, the revenue those two lines were computed from."""
    cost, gross = period.get("cost"), period.get("gross")
    return None if cost is None or gross is None or cost + gross <= 0 else cost + gross


def scaled_revenue(period):
    """The revenue in the scale of the other lines when it is exactly 10^3 / 10^6 short of them, else None."""
    total, revenue = statement_total(period), period.get("rev")
    if total is None or not revenue or revenue < 0:
        return None
    return next((total for scale in SCALES if close(revenue * scale, total, EXACT)), None)


def repair_scale(quarterly, annual):
    """Put quarters filed in another scale (and the Q4 derived from them) on the statement's scale, in place."""
    repaired = set()
    for period in quarterly:
        if period.get("mixed"):
            continue
        if (total := scaled_revenue(period)) is not None:
            period["rev"] = total
            repaired.add(period["fy"])
    for year in annual:
        quarters = four_quarters(year, quarterly) if year["fy"] in repaired else None
        if not quarters or year["rev"] is None or any(q["rev"] is None for q in quarters[:3]):
            continue
        rest = year["rev"] - sum(q["rev"] for q in quarters[:3])
        if close(rest, statement_total(quarters[3]), EXACT):
            quarters[3]["rev"] = rest


def four_quarters(year, quarterly):
    """The year's Q1..Q4 when each occurs once and Q4 ends with the year, else None."""
    if year.get("mixed"):
        return None
    found = {}
    for period in quarterly:
        if period["fy"] == year["fy"]:
            if period.get("mixed") or period["fq"] in found:
                return None
            found[period["fq"]] = period
    if set(found) != {1, 2, 3, 4} or abs((found[4]["day"] - year["day"]).days) > SAME_END_DAYS:
        return None
    return [found[fq] for fq in (1, 2, 3, 4)]


def narrow(revenue, other):
    return 0 <= revenue < LINE_ITEM * other


def assess(year, quarterly, versions=()):
    """What the rest of the statements says about one fiscal year's revenue. versions: the year's revenue entries of
    quality.revisions (old, new, kind, accn, filed). →
    below: gross profit above revenue; apart: far from the four quarters (sum), or refiled as one line item of itself;
    coherent: cost + gross profit equals it; supported: coherent or its four quarters add up to it;
    proven: the revenue its own statements and another recorded version agree on; earlier: the version a later
    filing (filing) replaced."""
    revenue, gross, total = year["rev"], year.get("gross"), statement_total(year)
    quarters = four_quarters(year, quarterly)
    values = [q["rev"] for q in quarters] if quarters else [None]
    costs = [q.get("cost") for q in quarters] if quarters else [None]
    summed = None if None in values else sum(values)
    facts = {"revenue": revenue, "sum": summed, "costs": None if None in costs else sum(costs), "below": False,
             "apart": False, "coherent": False, "supported": False, "proven": None, "earlier": None, "filing": None}
    if revenue is None:
        return facts
    # A negative cost puts gross profit above revenue legitimately: cost + gross profit still equals revenue.
    coherent = close(revenue, total, SAME_TOTAL)
    below = gross is not None and gross > revenue and not coherent
    filing = next((entry for entry in versions if entry.get("kind") == "restated" and entry.get("new") == revenue
                   and entry.get("old") is not None and entry.get("accn") and entry.get("filed")), None)
    earlier = filing["old"] if filing else None
    # ... or less than half of a replaced figure that is exactly cost + gross profit (NCTY 2020: 95,860 for 625,488).
    refiled = earlier is not None and not coherent and (
        narrow(revenue, earlier) or 0 <= revenue < earlier / 2 and close(earlier, total, EXACT))
    apart = refiled if summed is None else abs(revenue - summed) > YEAR_GAP * abs(summed)
    # Another version only replaces a value that is one line item of it: a smaller recast is a real restatement.
    witnesses = [summed] if apart and not coherent and summed and narrow(revenue, summed) else []
    if below or not coherent and summed is None:
        witnesses.append(total)
    proven = next((value for entry in versions for value in (entry.get("new"), entry.get("old"))
                   if value and value > 0 and any(close(value, witness, SAME_TOTAL) for witness in witnesses)), None)
    return {**facts, "below": below, "apart": apart, "coherent": coherent, "proven": proven, "earlier": earlier,
            "filing": filing, "supported": coherent or summed is not None and not apart}


def suspect(facts):
    return facts["below"] or facts["apart"]


def nearer(clean, a, b):
    """The clean year's revenue is nearer (as a ratio) to a than to b."""
    return min(clean, a, b) > 0 and abs(math.log(clean / a)) < abs(math.log(clean / b))


def replaces(clean, proven, stored):
    """A neighbouring year speaks for the proven revenue instead of the stored one. A business moved to discontinued
    operations also leaves a small or zero revenue behind, and that restatement is real."""
    if clean <= 0:
        return False
    return close(clean, proven, NEIGHBOUR) if stored <= 0 else nearer(clean, proven, stored)


def one_filing(current, now, before):
    """The year-ago figure was restated next to the current one: a 10-K shows both years on one basis, so growth is
    like for like although the quarters of the restated year are still as first reported."""
    if before["filing"] is None or before["revenue"] <= 0:
        return False
    if now["filing"] is not None:
        if now["filing"]["accn"] != before["filing"]["accn"]:
            return False
        return not any(facts["below"] or narrow(facts["revenue"], facts["earlier"]) and not facts["coherent"]
                       for facts in (now, before))
    if not current["end"] < before["filing"]["filed"] <= (current["day"] + timedelta(days=FILED_WITHIN)).isoformat():
        return False
    # A line item refiled under the revenue tag is nowhere near the clean year; the replaced figure is.
    return not suspect(now) and nearer(now["revenue"], before["revenue"], before["earlier"])


def same_growth(a, b):
    """Two YoY percentages describe the same change (None proves nothing)."""
    return a is not None and b is not None and close(1 + a / 100, 1 + b / 100, SAME_GROWTH)


def recast(period, facts):
    """The whole statement was restated, not just the revenue tag: the other lines agree with this revenue."""
    if facts["coherent"]:
        return True
    cost, costs, revenue, summed = period.get("cost"), facts["costs"], facts["revenue"], facts["sum"]
    return bool(cost and costs and revenue and summed and not facts["below"]
                and close(costs / cost, summed / revenue, SAME_RATIO / 2))


def same_concept(current, base, now, before):
    """Both years are off in the same way and by the same share, so their growth is still like for like."""
    if now["apart"] and before["apart"] and now["sum"] and before["sum"]:
        return close(now["revenue"] / now["sum"], before["revenue"] / before["sum"], SAME_RATIO)
    if now["below"] and before["below"] and not (now["apart"] or before["apart"]):
        return close(now["revenue"] / current["gross"], before["revenue"] / base["gross"], SAME_RATIO)
    return False


def comparable_growth(current, base, now, before, published, growth, independent=None):
    """Revenue YoY of one annual pair. now / before: assess() of its two years; growth(a, b) → YoY %;
    independent: the same pair's YoY from SEC frames, used only as a witness, never published by itself."""
    if published is None or not (suspect(now) or suspect(before)) or same_growth(published, independent):
        return published

    def agreed(pair):
        """Growth of two trusted figures, when nothing speaks against it."""
        if None in pair or min(pair) <= 0:
            return None
        value = growth(*pair)
        if independent is not None:
            return value if same_growth(value, independent) else None
        for clean, facts, trusted in ((now, before, pair[1]), (before, now, pair[0])):
            if not suspect(clean) and not replaces(clean["revenue"], trusted, facts["revenue"]):
                return None
        return value if 1 / UNPROVEN_STEP <= pair[0] / pair[1] <= UNPROVEN_STEP else None

    def proven(facts):
        return facts["revenue"] if facts["supported"] and not suspect(facts) else facts["proven"]

    def summed(facts):
        if not suspect(facts):
            return facts["revenue"]
        contradicted = facts["earlier"] and facts["sum"] and not close(facts["earlier"], facts["sum"], SAME_TOTAL)
        return None if contradicted else facts["sum"]

    if (value := agreed([proven(now), proven(before)])) is not None:
        return value
    if independent is not None:
        return agreed([summed(now), summed(before)])
    if (one_filing(current, now, before) or same_concept(current, base, now, before)
            or all(not suspect(facts) or recast(period, facts) for period, facts in ((current, now), (base, before)))):
        return published
    return None


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def _rows(section):
    """The stored periods with a fiscal label, each with its column index."""
    values, ends = section.get("values") or {}, section.get("end") or []

    def cell(column, i):
        return column[i] if isinstance(column, list) and i < len(column) else None

    return [{"i": i, "end": end, "day": date.fromisoformat(end), "fy": cell(section.get("fy"), i),
             "mixed": bool((cell(section.get("yearBasis"), i) or {}).get("revenue")),
             "fq": cell(section.get("fq"), i), "rev": number(cell(values.get("revenue"), i)),
             "cost": number(cell(values.get("costOfRevenue"), i)), "gross": number(cell(values.get("grossProfit"), i))}
            for i, end in enumerate(ends) if type(cell(section.get("fy"), i)) is int]


def versions_of(document, day):
    """The entries of quality.revisions about the revenue of the fiscal year that ends on `day`."""
    revisions = (document.get("quality") or {}).get("revisions")
    found = []
    for entry in revisions if isinstance(revisions, list) else []:
        if isinstance(entry, dict) and entry.get("period") == "annual" and entry.get("field") == "revenue":
            try:
                gap = abs((date.fromisoformat(entry.get("end")) - day).days)
            except (TypeError, ValueError):
                continue
            if gap <= SAME_END_DAYS:
                found.append({**entry, "old": number(entry.get("old")), "new": number(entry.get("new"))})
    return found


def provable_years(document, annual, quarterly):
    """Put the proven revenue on suspect stored years, in place, newest first, when the year after speaks for it (the
    newest year: when it is the official figure recorded next to the stored one)."""
    newer = None
    for year in sorted(annual, key=lambda row: row["day"], reverse=True):
        if year.get("mixed"):
            newer = None
            continue
        versions = versions_of(document, year["day"])
        facts = assess(year, quarterly, versions)
        proven = facts["proven"] if suspect(facts) else None
        if proven is not None:
            if newer is None:
                right = any(entry.get("kind") == "yahoo-differs" and entry["new"] == proven for entry in versions)
            else:
                right = replaces(newer, proven, year["rev"])
            if right:
                year["rev"] = proven
        newer = year["rev"] if year["rev"] is not None else newer


def fill_yahoo_totals(document, sections):
    """Give periods Yahoo published without its total revenue cost of revenue + gross profit, in place. Only Yahoo's: a
    filing may tag a gross profit that leaves some revenue out."""
    # A rejected quarterly amount is not a missing total to be recovered from two vendor lines.
    # The actual 12/28 US rotation recreated the exact cross-vintage SDA amount this way.
    from filed_review_arbitration import rejected_vendor_amounts
    rejected = rejected_vendor_amounts(document)
    only_yahoo = str(document.get("source") or "").startswith("Yahoo")
    for kind, rows in sections:
        sources = (document.get(kind) or {}).get("src")
        for row in rows:
            source = sources[row["i"]] if isinstance(sources, list) and row["i"] < len(sources) else None
            if row["rev"] is None and (source == "yahoo" or source is None and only_yahoo):
                candidate = statement_total(row)
                if candidate != rejected.get((kind, row["end"], "revenue")):
                    row["rev"] = candidate


def repair_document(document, seen):
    """→ the stored US file with its provable revenue corrections, or None when there is nothing to correct."""
    if document.get("market") != "US":
        return None
    annual, quarterly = (_rows(document.get(kind) or {}) for kind in ("annual", "quarterly"))
    before = {(kind, row["i"]): row["rev"] for kind, rows in (("annual", annual), ("quarterly", quarterly)) for row in rows}
    fill_yahoo_totals(document, (("annual", annual), ("quarterly", quarterly)))
    repair_scale(quarterly, annual)
    provable_years(document, annual, quarterly)
    changed = [(kind, row, before[kind, row["i"]]) for kind, rows in (("annual", annual), ("quarterly", quarterly))
               for row in rows if row["rev"] != before[kind, row["i"]]]
    if not changed:
        return None
    result = deepcopy(document)
    if any(old is not None for _, _, old in changed):
        revisions = result.setdefault("quality", {}).setdefault("revisions", [])
    for kind, row, old in changed:
        value = int(row["rev"]) if float(row["rev"]).is_integer() else row["rev"]
        result[kind]["values"].setdefault("revenue", [None] * len(result[kind]["end"]))[row["i"]] = value
        if old is None:
            continue
        revisions.append({"kind": "scope-corrected", "period": kind, "end": row["end"], "field": "revenue",
                          "old": old, "new": value, "seen": seen})
    return result
