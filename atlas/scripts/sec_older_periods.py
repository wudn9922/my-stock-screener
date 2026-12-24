"""Years and quarters SEC has from before the first stored one (offline, no request).

A stored series is continued backwards only where it proves to be SEC's: every field on its own, by the periods that
both sides hold. A field whose stored values are not SEC's stays blank in the older periods, and per-share figures end
where the share count jumps. No stored period is touched.

on_stored_definition reads SEC the way the file does. Yahoo states some banks' net income after preferred dividends (HBAN,
FITB, MTB) and IBKR tags nothing else; when every stored year is that line to the dollar and none is NetIncomeLoss, it is
the file's net income. Where the tagged revenue is another scope than the stored one (a bank's fee line only), a bank's
sum of its two lines takes its place if the stored years agree with it, and no revenue at all otherwise.
"""
from copy import deepcopy

import build_financials as fin
import sec_bank_revenue as bank
from sec_lost_years import with_retired_revenue
import sec_parse
import sec_quarter_append as append
from sec_parent_income import MINORITY
from sec_quarter_append import CORE, Held, actual_end

INCOME, PROFIT, COMMON = "NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"
SAME = .002                     # the same figure (HBAN's to the dollar; FITB 2022: 2,328 and 2,330)
MIN_YEARS = 3
NEAR_DAYS = 3 * 366
PAIRS = 5                       # periods both sides hold that are compared, oldest first
KEEP = {"annual": fin.KEEP_ANNUAL, "quarterly": fin.KEEP_QUARTERLY}
STEP = {"annual": 365.25, "quarterly": 91.3125}
FULL = {"annual": 15, "quarterly": 60}
RULES = 1                       # raised when more old periods or cells can be found: every file is asked again
LABEL_DAYS = {"annual": 20, "quarterly": 25}


def short(document):
    """The file has fewer than 15 years or 60 quarters."""
    return any(len((document.get(kind) or {}).get("end") or []) < count for kind, count in FULL.items())


def asked(index):
    """The files with nothing more to find for 15 years under these rules (index.json)."""
    state = index.get(fin.OLDER_PERIODS_KEY)
    known = state.get("asked") if isinstance(state, dict) and state.get("rules") == RULES else None
    return set(known) if isinstance(known, list) else set()


def corrected(document, asked_on):
    """Values were proven wrong since the file was asked (correct_us_eps.py): older ones are now held against the right ones."""
    return any(r.get("kind") in fin.PROVEN_KINDS and (r.get("seen") or "") >= (asked_on or "")
               for r in (document.get("quality") or {}).get("revisions") or ())


def figures(document):
    """How many figures the file has."""
    return sum(value is not None for kind in KEEP for column in document[kind]["values"].values() for value in column)


def filed_years(facts, tag):
    """{period end: last filed value} of a tag's whole years."""
    found = {}
    points = ((facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}).get("USD") or []
    for r in sorted(points, key=lambda r: r.get("filed") or ""):
        if r.get("form") in sec_parse.ANNUAL_FORMS and fin.parse_day(r.get("start")) and fin.parse_day(r.get("end")) \
                and sec_parse.ANNUAL_DAYS[0] <= fin.days_between(r["start"], r["end"]) + 1 <= sec_parse.ANNUAL_DAYS[1]:
            found[r["end"]] = r["val"]
    return found


def compared(document, name, filed):
    """[(stored, filed)] of the stored years SEC has too."""
    return [(row["values"][name], value) for row in append.rows_of(document, "annual") if row["values"].get(name) is not None
            for end, value in filed.items() if abs(fin.days_between(actual_end(row), end)) <= fin.SAME_PERIOD_DAYS]


def on_stored_definition(document, facts, parsed, reference):
    """→ (facts, parsed) on the net income and revenue definition of the stored years; unchanged where they are SEC's."""
    if parsed.skip not in (None, "revenue-scope-mismatch"):
        return facts, parsed
    gaap = facts["facts"]["us-gaap"]
    common, usual = (compared(document, "netIncome", filed_years(facts, tag)) for tag in (COMMON, INCOME))
    if len(common) >= MIN_YEARS and all(fin.relative_change(a, b) <= SAME for a, b in common) and not any(
            fin.relative_change(a, b) <= SAME for a, b in usual):
        gaap = {**gaap, INCOME: gaap[COMMON]}
        gaap.pop("ProfitLoss", None)
    if parsed.skip == "revenue-scope-mismatch":
        gaap = {tag: entry for tag, entry in gaap.items() if tag not in REVENUE}
        pairs = compared(document, "revenue", filed_years(facts, bank.CONCEPT))
        if len(pairs) < MIN_YEARS or any(fin.relative_change(a, b) > fin.MISMATCH_TOLERANCE for a, b in pairs):
            gaap.pop(bank.CONCEPT, None)
    if gaap != facts["facts"]["us-gaap"]:
        facts = {**facts, "facts": {**facts["facts"], "us-gaap": gaap}}
        parsed = sec_parse.extract_periods(facts, reference)
    with_sales, tags = with_retired_revenue(facts, parsed)
    if tags:
        again = sec_parse.extract_periods(with_sales, reference)
        # The added years must not change what SEC's own revenue says about any other period
        after = {kind: {row["end"]: row["values"].get("revenue") for row in getattr(again, kind)} for kind in ("annual", "quarterly")}
        if again.skip == parsed.skip and all(row["values"].get("revenue") in (None, after[kind].get(row["end"]))
                                             for kind in after for row in getattr(parsed, kind)):
            return with_sales, again
    return facts, parsed


REVENUE = {tag for tag, _ in sec_parse.CONCEPTS["revenue"]} - {bank.CONCEPT}


def same(name, stored, filed, tolerance=fin.RESTATE_TOLERANCE):
    return fin.relative_change(stored, filed) <= tolerance or name in fin.PER_SHARE_FIELDS and abs(stored - filed) <= .0051


def proven_fields(view, kind):
    """{field: whether the oldest stored values are SEC's}; a field that neither section stores is not in it."""
    verdicts = {}
    for section in (kind, *({"annual", "quarterly"} - {kind})):
        pairs = [(item["values"], view.sec[section][actual_end(row)]["values"])
                 for item, row in zip(view.stored[section], view.rows[section], strict=True) if actual_end(row) in view.sec[section]]
        for name in {name for values, _ in pairs for name in values} - set(verdicts):
            both = [(ours[name], theirs[name]) for ours, theirs in pairs
                    if ours.get(name) is not None and theirs.get(name) is not None][:PAIRS]
            if both:
                scope = fin.MISMATCH_TOLERANCE if name == "revenue" and view.parsed.bank_revenue[section] else fin.RESTATE_TOLERANCE
                agree = [same(name, *pair, scope) for pair in both]
                verdicts[name] = agree[0] and sum(agree) * 3 >= len(agree) * 2
    return verdicts


def label(kind, first, end):
    """(fiscal year, quarter) of an end some whole number of periods before the first stored row, else None."""
    days = fin.days_between(end, actual_end(first))
    steps = round(days / STEP[kind])
    if steps < 1 or abs(days - steps * STEP[kind]) > LABEL_DAYS[kind] or type(first["fy"]) is not int:
        return None
    if kind == "annual":
        return first["fy"] - steps, None
    if first["fq"] not in (1, 2, 3, 4):
        return None
    at = first["fy"] * 4 + first["fq"] - 1 - steps
    return at // 4, at % 4 + 1


def one_profit(view, kind, new, rows):
    """
    The period takes ProfitLoss and the newer ones NetIncomeLoss (or the reverse), and the two are one figure: nothing
    was filed for minority owners, and the period's own common income is its profit or the two were never apart around
    that time. Its concept is then theirs.
    """
    tags = view.parsed.period_concepts[kind, new["end"]]
    known = {tag for row in rows[-3:] for tag in view.concepts(kind, actual_end(row), "netIncome")}
    if set(tags.get("netIncome") or ()) <= known or not known or {*tags.get("netIncome", ()), *known} != {INCOME, PROFIT}:
        return
    gaap, near = view.facts["facts"]["us-gaap"], {}
    for tag in (INCOME, PROFIT, COMMON, *MINORITY):
        for p in ((gaap.get(tag) or {}).get("units") or {}).get("USD") or []:
            if p.get("start") and p.get("end") and abs(fin.days_between(new["end"], p["end"])) <= NEAR_DAYS:
                near.setdefault(tag, {}).setdefault((p["start"], p["end"]), set()).add(p.get("val"))
    part = {at: any(near.get(tag, {}).get(at, {0}) != {0} for tag in MINORITY) for tag in MINORITY for at in near.get(tag, {})}
    own = [at for at in near.get(PROFIT, {}) if at[1] == new["end"]]
    if any(end == new["end"] and some for (_, end), some in part.items()):
        return
    both = near.get(INCOME, {}).keys() & near.get(PROFIT, {}).keys()
    if own and all(near[PROFIT][at] & near.get(COMMON, {}).get(at, set()) for at in own) or not any(part.values()) and both and all(
            near[INCOME][at] & near[PROFIT][at] for at in both):
        tags["netIncome"] = sorted(known)


def older_rows(view, kind):
    """
    → ([row] of SEC's periods before the first stored one, newest first, whether they are on the file's share basis);
    no rows unless the oldest stored ones are SEC's.
    """
    rows = view.rows[kind]
    if not rows:
        return [], True
    first, verdicts = rows[0], proven_fields(view, kind)
    if not verdicts.get("netIncome"):
        return [], True
    newer, found = sorted(rows, key=actual_end, reverse=True), []
    shares = all(verdicts.get(field, True) for field in fin.PER_SHARE_FIELDS)
    for end in sorted(view.sec[kind], reverse=True):
        if fin.days_between(end, actual_end(first)) <= fin.SAME_PERIOD_DAYS or len(rows) + len(found) >= KEEP[kind]:
            continue
        name = label(kind, first, end)
        if name is None or kind == "quarterly" and (name[1] == 4) != (end in view.raw["annual"]):
            break               # another fiscal calendar
        new = deepcopy(view.sec[kind][end])
        new.update(fy=name[0], fq=name[1], src="sec")
        for field in list(new["values"]):
            if new["values"][field] is None or not verdicts.get(field, field not in CORE and field not in fin.PER_SHARE_FIELDS):
                new["values"].pop(field)
                if field == "revenue":
                    new["extra"].pop(bank.COLUMN, None)
        summed = new["values"].pop("revenue", None) if bank.computed(new) else None
        one_profit(view, kind, new, newer)
        try:
            append.check_scope(newer, kind, new, view.parsed)
        except Held:
            break
        if summed is not None:
            new["values"]["revenue"] = summed
        try:
            view.settle(kind, newer, new)
            view.check_shares(newer, new)
        except Held:
            shares = False
        if not shares:
            for field in fin.PER_SHARE_FIELDS:
                new["values"].pop(field, None)
            new["extra"][fin.BASIS_UNPROVEN] = 1
        if new["values"].get("netIncome") is None:
            continue
        found.append(new)
        newer.append(new)
    return found, shares


def without(document, ends):
    """The file without these periods ({kind: ends})."""
    result = deepcopy(document)
    for kind, left_out in ends.items():
        series, count = result[kind], len(result[kind]["end"])
        keep = [i for i, end in enumerate(series["end"]) if end not in left_out]
        for block in (series, series["values"]):
            for name, column in block.items():
                if isinstance(column, list) and len(column) == count:
                    block[name] = [column[i] for i in keep]
    return result


def complete(series, row):
    """The per-share figures of a period stored without them, in place → whether there are any."""
    i, count = series["end"].index(row["end"]), len(series["end"])
    values = {name: row["values"][name] for name in fin.PER_SHARE_FIELDS if row["values"].get(name) is not None}
    for name, value in values.items():
        column = series["values"].setdefault(name, [None] * count)
        column[i] = value if column[i] is None else column[i]
    if values:
        series[fin.BASIS_UNPROVEN][i] = None
    return bool(values)


def reconciled(years, quarters):
    """Leave out a figure of the new quarters that does not add up to its year, in place."""
    for year in years:
        parts = [row for row in quarters if row["fy"] == year["fy"]]
        for name in CORE:
            values, total = [row["values"].get(name) for row in parts], year["values"].get(name)
            if len(parts) == 4 and total and None not in values and abs(sum(values) - total) > fin.MISMATCH_TOLERANCE * abs(total):
                for row in parts:
                    row["values"].pop(name)
                    if name == "revenue":
                        row["extra"].pop(bank.COLUMN, None)
