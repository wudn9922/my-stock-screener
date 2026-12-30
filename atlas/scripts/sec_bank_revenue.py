"""Revenue of banks that tag no total (offline, no request).

A bank's revenue is net interest income (before the provision for credit losses) + noninterest income: the total that
JPM, WFC, BAC, C or PNC tag as Revenues / RevenuesNetOfInterestExpense. Many smaller banks tag only the two lines. Their
sum is added to the payload as a concept of its own (CONCEPT), only where one filing states both lines for the same
start and end, so everything after it (nine-month differences, fourth quarters, filing receipts) works as usual.

The sum only fills periods without a tagged total, and only in a series that already speaks this definition (settle): the
nearest tagged or stored revenue on each side has to equal the sum of its own period, and so does, roughly, a revenue of
the same fiscal year in the other section. A series of gross revenue (with interest expense) or of the fee line alone
therefore keeps its gaps instead of getting a false jump; a section without any revenue has nothing to contradict.
Every filled period says so in its own column (COLUMN), as epsBasicConcept does for a partnership's EPS.
"""
import build_financials as fin

NET_INTEREST, NONINTEREST = "InterestIncomeExpenseNet", "NoninterestIncome"
CONCEPT = f"{NET_INTEREST}+{NONINTEREST}"
COLUMN = "revenueConcept"
DEPOSITS = "Deposits"           # mortgage REITs and industrial companies tag the two lines too; only banks take deposits
YEAR_DAYS = 300                 # a quarter ends 0-9 months before its year does


def _points(gaap, tag):
    """{(start, end, accession, form): fact} of one line; a filing that gives a period two values says nothing."""
    entry = gaap.get(tag)
    units = entry.get("units") if isinstance(entry, dict) else None
    points = units.get("USD") if isinstance(units, dict) else None
    found, unclear = {}, set()
    for point in points if isinstance(points, list) else ():
        if not isinstance(point, dict) or not point.get("start") or not point.get("accn") \
                or fin.finite_number(point.get("val")) is None:
            continue
        key = (point["start"], point.get("end"), point["accn"], point.get("form"))
        if found.setdefault(key, point)["val"] != point["val"]:
            unclear.add(key)
    return {key: point for key, point in found.items() if key not in unclear}


def with_bank_revenue(facts):
    """The companyfacts payload with the sum of a bank's two revenue lines as CONCEPT."""
    gaap = ((facts or {}).get("facts") or {}).get("us-gaap") if isinstance(facts, dict) else None
    if not isinstance(gaap, dict) or DEPOSITS not in gaap or CONCEPT in gaap:
        return facts
    interest, other = _points(gaap, NET_INTEREST), _points(gaap, NONINTEREST)
    added = [{**{name: value for name, value in point.items() if name != "frame"}, "val": point["val"] + other[key]["val"]}
             for key, point in interest.items() if key in other]
    if not added:
        return facts
    return {**facts, "facts": {**facts["facts"], "us-gaap": {**gaap, CONCEPT: {"units": {"USD": added}}}}}


def computed(row):
    return bool(row["extra"].get(COLUMN))


def drop(row):
    """Leave the computed revenue out of a period, in place."""
    row["values"].pop("revenue", None)
    row["extra"].pop(COLUMN, None)


def _end(row):
    return row["extra"].get("secEnd") or row["end"]


def agrees(row, sums, tolerance=fin.RESTATE_TOLERANCE):
    """The revenue of the row is the sum of its period's two lines (sums: {SEC end: sum})."""
    total = sums.get(_end(row))
    return total is not None and fin.relative_change(row["values"]["revenue"], total) <= tolerance


def fits(kind, sections, i, sums, tolerance=fin.RESTATE_TOLERANCE):
    """The sum may stand in sections[kind][i] (sections: {kind: rows, ascending}; sums: {kind: {SEC end: sum}})."""
    rows, other = sections[kind], "annual" if kind == "quarterly" else "quarterly"

    def filed(row):
        return row["values"].get("revenue") is not None and not computed(row)

    for side in (reversed(rows[:i]), rows[i + 1:]):
        near = next((row for row in side if filed(row)), None)
        if near is not None and not agrees(near, sums[kind], tolerance):
            return False
    for row in rows:        # growth compares the period with the one a year away
        if filed(row) and abs(abs(fin.days_between(_end(row), _end(rows[i]))) - 365) <= fin.SAME_PERIOD_DAYS \
                and _end(row) in sums[kind] and not agrees(row, sums[kind], fin.MISMATCH_TOLERANCE):
            return False
    for row in filter(filed, sections[other]):
        quarter, year = (rows[i], row) if kind == "quarterly" else (row, rows[i])
        if 0 <= fin.days_between(_end(quarter), _end(year)) < YEAR_DAYS and _end(row) in sums[other] \
                and not agrees(row, sums[other], fin.MISMATCH_TOLERANCE):
            return False
    return True


def settle(sections, sums, tolerance=fin.RESTATE_TOLERANCE):
    """Take the computed revenue out of the periods where it does not fit, in place → [(kind, end)] left out."""
    unfit = [(kind, row) for kind in ("annual", "quarterly") for i, row in enumerate(sections[kind])
             if computed(row) and not fits(kind, sections, i, sums, tolerance)]
    # Four quarters as first filed next to a year restated since (STBA 2012) are two versions of one definition
    for year in sections["annual"]:
        quarters = [row for row in sections["quarterly"] if 0 <= fin.days_between(_end(row), _end(year)) < YEAR_DAYS]
        total = sums["annual"].get(_end(year))
        if total and len(quarters) == 4 and all(map(computed, quarters)) and abs(
                sum(row["values"]["revenue"] for row in quarters) - total) > fin.MISMATCH_TOLERANCE * abs(total):
            unfit += [("quarterly", row) for row in quarters if not any(row is other for _, other in unfit)]
    for _, row in unfit:
        drop(row)
    return [(kind, row["end"]) for kind, row in unfit]
