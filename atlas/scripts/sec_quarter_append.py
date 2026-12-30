"""
Append the filed SEC quarters a stored domestic statement is missing, oldest first; only a provisional Yahoo tail can be replaced.

Each quarter needs its own original filing: a 10-Q (Q1-Q3), or the 10-K of the year (Q4, by subtraction as in
sec_parse: year minus the three stored quarters, checked field by field). The walk stops at the first quarter that
cannot be proven and says why (build_financials.SEC_MARKET_HELD_REASONS); quarters proven before it are kept.
sec_history_heal.py calls it with a View: splits and Yahoo rows proven there no longer end the walk, and one quarter that
the year cannot give, that SEC does not have or that no filing proves is left out when the next one proves itself.
"""
from copy import deepcopy
from types import SimpleNamespace

import build_financials as fin
import sec_bank_revenue as bank
import sec_merge
import sec_parse
from refresh_sec_eps_gaps import EPS, append_row, eligible, evidence, receipt_annual_end

CORE = ("revenue", "netIncome")
# Facts that identify the stored quarter in SEC's data without any per-share figure
SUPPORT = ("revenue", "equity", "totalAssets", "operatingCashFlow", "dilutedShares")
SAME_TOTAL = 0.001              # thousands next to millions, not another figure
ANCHOR = (*CORE, "dilutedShares", "epsDiluted", "equity", "totalAssets", "operatingCashFlow")
# start..end inclusive, as evidence() counts: 12- to 17-week quarters, far below a six-month total
QUARTER_DAYS = tuple(days + 1 for days in sec_parse.QUARTER_DAYS)
ORIGINAL_DAYS = 100             # a year's or quarter's next appearance, as a comparative, is a year later
# Without net income on both sides, these to the dollar are still no other quarter
IDENTITY = {"revenue", "equity", "totalAssets"}
INCOME_TWINS = ("ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic")
SCOPE_ROWS = {"quarterly": 8, "annual": 4}
SCOPE_RATIO = 2
OTHER = {"annual": "quarterly", "quarterly": "annual"}


class Held(Exception):
    """The next quarter is not proven; args[0] is one of SEC_MARKET_HELD_REASONS."""


def actual_end(row):
    return row["extra"].get("secEnd") or row["end"]


def rows_of(document, kind):
    """Stored periods with their fiscal labels, in stored order."""
    series = document.get(kind) or {}
    ends = series.get("end") or []
    if ends != sorted(ends):
        raise ValueError("stored periods are not in order")
    rows = fin.read_section(series)[0] if ends else []
    for i, row in enumerate(rows):
        row["fy"] = (series.get("fy") or [None] * len(rows))[i]
        row["fq"] = (series.get("fq") or [None] * len(rows))[i]
    return rows


def check_anchor(row, filed):
    """The last stored quarter is the same quarter, version and scope as SEC's; fields null on a side prove nothing."""
    if filed is None:
        raise Held("anchor-unverified")
    sources = row["extra"].get("fieldSrc") or {}
    agreed = set()
    for name in ANCHOR:
        if name == "epsDiluted" and row["fq"] == 4:
            continue            # derived or reviewed separately, not filed for the quarter
        stored, sec = row["values"].get(name), filed["values"].get(name)
        if stored is None or sec is None or sources.get(name, "sec") != "sec":
            continue
        if name == "revenue" and stored != sec and (bank.computed(row) or bank.computed(filed)):
            continue            # a bank's computed revenue is no filed figure: another definition is no conflict
        # Two subtractions of one year may round differently; a filed figure has to be identical
        if stored == sec or (row["fq"] == 4 and name in sec_parse.ADDITIVE_FIELDS
                             and fin.relative_change(stored, sec) <= sec_parse.RESTATED_MIN_CHANGE):
            agreed.add(name)
        elif name in (*CORE, "dilutedShares", "epsDiluted") or fin.relative_change(stored, sec) > fin.RESTATE_TOLERANCE:
            raise Held("anchor-conflict")
    missing = row["values"].get("netIncome") is None or filed["values"].get("netIncome") is None
    if not (missing and agreed >= IDENTITY) and ("netIncome" not in agreed or not agreed.intersection(SUPPORT)):
        raise Held("anchor-unverified")


def filer_year_offset(facts, parsed, row):
    """0 or -1: how the filer's own fiscal-year name (WMT 2027, TGT 2026) differs from the stored end-year label."""
    end = actual_end(row)
    form, fp = ("10-K", "FY") if row["fq"] == 4 else ("10-Q", f"Q{row['fq']}")
    kind = "annual" if row["fq"] == 4 else "quarterly"
    offsets = []
    for tag in parsed.period_concepts.get((kind, end), {}).get("netIncome", []):
        offsets += [(r.get("filed") or "", r["fy"] - row["fy"])
                    for r in facts["facts"]["us-gaap"][tag]["units"]["USD"]
                    if r.get("end") == end and r.get("form") == form and r.get("fp") == fp and type(r.get("fy")) is int]
    return -1 if offsets and min(offsets)[1] == -1 else 0


def check_scope(rows, kind, new, parsed):
    """A line item tagged differently from the stored history must not continue it as if it were the same total."""
    concepts = parsed.period_concepts[kind, new["end"]]
    recent = rows[-SCOPE_ROWS[kind]:]
    for name in CORE:
        if new["values"].get(name) is None:
            continue
        if name == "revenue" and bank.computed(new):
            if not bank.fits(kind, {kind: [*rows, new], OTHER[kind]: []}, len(rows), parsed.bank_revenue):
                bank.drop(new)
            continue
        stored = [row for row in recent if row["values"].get(name) is not None]
        if name == "revenue" and stored and bank.computed(stored[-1]) and not bank.agrees(new, parsed.bank_revenue[kind]):
            del new["values"][name]     # the bank now tags another definition of its revenue
            continue
        known = {tag for row in stored
                 for tag in parsed.period_concepts.get((kind, actual_end(row)), {}).get(name, [])}
        if set(concepts.get(name, [])) <= known:
            continue
        if name == "netIncome":
            if known:
                raise Held("concept-changed")       # e.g. ProfitLoss, which includes minority interests
        elif not (stored and stored[-1]["values"][name] > 0
                  and 1 / SCOPE_RATIO <= new["values"][name] / stored[-1]["values"][name] <= SCOPE_RATIO):
            del new["values"][name]


def share_level(row):
    values = row["values"]
    shares = values.get("dilutedShares")
    eps = values.get("epsBasic") if values.get("epsDiluted") is None else values["epsDiluted"]
    if not shares and (eps is None or abs(eps) < sec_parse.IMPLIED_MIN_EPS):
        return None             # cent rounding hides the basis
    return fin.share_basis(shares, values.get("netIncome"), eps)


def check_shares(rows, new):
    """New per-share figures are on the stored share basis, else hold (a split or issue the file does not know)."""
    if all(new["values"].get(name) is None for name in fin.PER_SHARE_FIELDS):
        return
    level = share_level(new)
    if level is None:
        for name in EPS:
            new["values"].pop(name, None)
        return
    end = actual_end(new)
    stored = next((value for row in reversed(rows) if fin.days_between(actual_end(row), end) <= fin.SHARE_GAP_DAYS
                   and (value := share_level(row))), None)
    if stored and not fin.SHARE_JUMP_DOWN < level / stored < fin.SHARE_JUMP_UP:
        raise Held("share-basis")


def quarter_values(facts, tag, end):
    """The figures filed under one tag for exactly the quarter, not a difference of year-to-date ones."""
    units = (facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}
    return {r.get("val") for r in units.get("USD") or [] if r.get("end") == end and fin.parse_day(r.get("start"))
            and QUARTER_DAYS[0] <= fin.days_between(r["start"], end) + 1 <= QUARTER_DAYS[1]}


def filed_receipt(facts, parsed, kind, new, fy, fq, today, any_year=False):
    """
    The one original filing of revenue and net income; per-share figures it does not directly report, and a revenue
    it only gives for the year to date, are left out. A net income given that way needs the same figure for the quarter
    on another line of the report. any_year: filers name the fiscal year differently from one report to the next; the
    filing date then tells the original from next year's comparative.
    """
    concepts = dict(parsed.period_concepts[kind, new["end"]])
    if kind == "quarterly":
        if not any(quarter_values(facts, tag, new["end"]) for tag in concepts.get("revenue", [])):
            bank.drop(new)
        if not any(quarter_values(facts, tag, new["end"]) for tag in concepts.get("netIncome", [])):
            concepts["netIncome"] = [tag for tag in INCOME_TWINS
                                     if new["values"].get("netIncome") in quarter_values(facts, tag, new["end"])][:1]
    if new["values"].get("netIncome") is None and any(new["values"].get(name) is None for name in IDENTITY) or not any(
            new["values"].get(name) is not None for name in SUPPORT):
        raise Held("filing-unverified")
    core = tuple(name for name in CORE if new["values"].get(name) is not None)
    used = SimpleNamespace(cik=parsed.cik, period_concepts={(kind, new["end"]): concepts})

    def proof(*names, named=fy):
        return evidence(facts, used, kind, new, named, fq, today, fields=(*core, *names), quarter_days=QUARTER_DAYS)

    def original():
        """(receipt, the fiscal year the filing calls it) or (None, fy)."""
        if (receipt := proof()) or not any_year:
            return receipt, fy
        named = {r["fy"] for name in core for tag in concepts.get(name, []) for r in facts["facts"]["us-gaap"][tag]["units"]["USD"]
                 if r.get("end") == new["end"] and type(r.get("fy")) is int}
        return next(((found, other) for other in sorted(named - {fy}) if (found := proof(named=other))
                     and fin.days_between(new["end"], found["filed"]) <= ORIGINAL_DAYS), (None, fy))

    receipt, called = original()
    if not receipt and bank.computed(new):      # one filing did not state both lines; the period stands without them
        bank.drop(new)
        core = tuple(name for name in core if name != "revenue")
        receipt, called = original()
    if not receipt:
        raise Held("filing-unverified")
    for name in fin.PER_SHARE_FIELDS:
        if new["values"].get(name) is not None and proof(name, named=called) != receipt:
            del new["values"][name]
    return receipt


def recast(facts, tags, name, receipt):
    """The year's own 10-K shows another prior-year figure than was filed before: its year has another scope."""
    for tag in tags:
        years = {}
        for r in facts["facts"]["us-gaap"][tag]["units"][sec_parse.FIELD_UNITS[name]]:
            if (r.get("form") in sec_parse.ANNUAL_FORMS and fin.parse_day(r.get("start")) and fin.parse_day(r.get("end"))
                    and 0 < fin.days_between(r["end"], receipt["start"]) <= fin.SAME_PERIOD_DAYS
                    and 350 <= fin.days_between(r["start"], r["end"]) + 1 <= 380):
                years.setdefault(r.get("accn") == receipt["accession"], []).append(r["val"])
        if True in years and False in years and any(
                fin.relative_change(old, new) > fin.RESTATE_TOLERANCE for old in years[False] for new in years[True]):
            return True
    return False


def year_recast(facts, tags, name, end):
    """The filings give different totals for one year: the nine months may belong to another version than the year."""
    totals = [r["val"] for tag in tags
              for r in ((facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}).get(sec_parse.FIELD_UNITS[name]) or []
              if r.get("end") == end and r.get("form") in sec_parse.ANNUAL_FORMS and fin.parse_day(r.get("start"))
              and fin.finite_number(r.get("val")) is not None
              and sec_parse.ANNUAL_DAYS[0] <= fin.days_between(r["start"], end) <= sec_parse.ANNUAL_DAYS[1]]
    return bool(totals) and max(totals) - min(totals) > SAME_TOTAL * max(map(abs, totals))


def fourth_quarter(facts, parsed, rows, new, year, fy, filer_fy, today):
    """Keep the Q4 values that, with the three stored quarters, make up the year this one 10-K reports."""
    receipt = filed_receipt(facts, parsed, "annual", year, filer_fy, None, today)
    quarters = rows[-3:]
    if [(row["fy"], row["fq"]) for row in quarters] != [(fy, 1), (fy, 2), (fy, 3)] or any(
            row["src"] != "sec" for row in quarters):
        raise Held("q4-unreconciled")
    first = fin.days_between(receipt["start"], actual_end(quarters[0]))
    if not sec_parse.QUARTER_DAYS[0] <= first <= sec_parse.QUARTER_DAYS[1] or (
            len(rows) > 3 and rows[-4]["fq"] == 4 and fin.days_between(actual_end(rows[-4]), receipt["start"]) != 1):
        raise Held("quarter-gap")
    for name in sec_parse.ADDITIVE_FIELDS:
        value, total = new["values"].get(name), year["values"].get(name)
        tags = parsed.period_concepts["annual", year["end"]].get(name, [])
        summed = name == "revenue" and (bank.computed(new) or bank.computed(year))
        if summed:              # the quarter and its year on one definition
            total, tags = parsed.bank_revenue["annual"].get(year["end"]), [bank.CONCEPT]
        parts = [row["values"].get(name) if (row["extra"].get("fieldSrc") or {}).get(name, "sec") == "sec" else None
                 for row in quarters]
        known = total is not None and None not in parts
        fits = known and value is not None and abs(sum(parts) + value - total) <= sec_parse.Q4_TOLERANCE * max(
            abs(total), sum(abs(part) for part in parts))
        changed = known and (recast(facts, tags, name, receipt) or year_recast(facts, tags, name, year["end"]))
        if name in CORE and known and changed and not summed:
            raise Held("restated")
        if name in CORE and known and not fits and not summed:
            raise Held("q4-unreconciled")
        if not fits or changed:
            new["values"].pop(name, None)
            if summed:
                bank.drop(new)
    if new["values"].get("netIncome") is None:
        raise Held("q4-unreconciled")
    for name in EPS:            # only fill_q4_eps may derive it, from the stored basis
        new["values"].pop(name, None)
    return receipt


def next_year(years, year, receipt, fy):
    """The 10-K's year continues the stored annual rows (a year already stored, or a gap, is left alone)."""
    last = years[-1] if years else None
    return bool(last and last["fy"] == fy - 1 and last["src"] == "sec"
                and fin.days_between(actual_end(last), receipt["start"]) == 1)


def only_appended(before, after):
    """Every stored cell is still there: columns only grew, except the annual end receipt that fills a null."""
    for kind in ("annual", "quarterly"):
        old, new = before.get(kind) or {}, after.get(kind) or {}
        columns = [(old.get("values") or {}, new.get("values") or {}, name) for name in old.get("values") or {}]
        columns += [(old, new, name) for name in old if name != "values"]
        for source, target, name in columns:
            if isinstance(source[name], list):
                kept = (target.get(name) or [])[:len(source[name])]
                nullable = kind == "annual" and name in ("secEnd", "epsFiling")
                if len(kept) != len(source[name]) or any(
                        a != b and not (nullable and a is None) for a, b in zip(source[name], kept, strict=True)):
                    return False
            elif target.get(name) != source[name]:
                return False
    return True


def filed_value(facts, tags, name, receipt):
    """One 10-Q, one quarter (or closing balance). Never attribute a YTD subtraction to this filing."""
    parts = []
    for tag in tags:
        points = facts["facts"]["us-gaap"][tag]["units"][sec_parse.FIELD_UNITS[name]]
        values = {p["val"] for p in points if p.get("accn") == receipt["accession"]
                  and p.get("form") == receipt["form"] and p.get("filed") == receipt["filed"]
                  and p.get("end") == receipt["end"] and not p.get("segment")
                  and p.get("start") == (None if name in sec_parse.INSTANT_FIELDS else receipt["start"])
                  and fin.finite_number(p.get("val")) is not None}
        if len(values) > 1:
            raise Held("filing-conflict")
        if not values:
            return None
        parts.append(values.pop())
    if parts:
        value = sum(parts)
        return fin.clean_value(abs(value) if name in sec_parse.OUTFLOW_FIELDS else value)
    return None


def provisional_quarter(rows, facts, parsed, today):
    """Match the vendor date to one original 10-Q, including 52/53-week fiscal calendars."""
    old, prior = rows[-1], rows[:-1]
    fy, fq = old["fy"], old["fq"]
    if type(fy) is not int or fq not in (1, 2, 3, 4):
        raise Held("period-label")
    if fq == 4:
        raise Held("no-direct-quarter")  # a 10-K minus nine months is not a filed quarter
    if any(old["extra"].get(k) for k in ("epsClass", "secKeepAsReported", "secRestatementIssues", fin.BASIS_UNPROVEN)):
        raise Held("reviewed-row")
    window = 0 if old["extra"].get("secEnd") else sec_merge.YAHOO_QUARTER_MATCH_DAYS
    candidates = [row for row in parsed.quarterly if abs(fin.days_between(actual_end(old), row["end"])) <= window]
    if not candidates:
        raise Held("quarter-not-filed")
    if len(candidates) != 1:
        raise Held("period-label")
    new = deepcopy(candidates[0])
    end = new["end"]
    if any(row["end"] == end for row in parsed.annual) or any(
            actual_end(row) == end or (row["fy"], row["fq"]) == (fy, fq) for row in prior):
        raise Held("period-label")
    new.update(fy=fy, fq=fq)
    concepts = parsed.period_concepts["quarterly", end]
    gaap = facts["facts"]["us-gaap"]
    # Older history may be mapped to income available to common shareholders.
    # That mapping does not establish the parent amount for a new 10-Q.
    if (concepts.get("netIncome") != ["NetIncomeLoss"]
            or gaap.get("NetIncomeLoss") is gaap.get("NetIncomeLossAvailableToCommonStockholdersBasic")):
        raise Held("parent-unverified")
    check_scope(prior, "quarterly", new, parsed)
    if prior and type(prior[-1]["fy"]) is not int:
        raise Held("period-label")
    offset = filer_year_offset(facts, parsed, prior[-1]) if prior else 0
    receipt = filed_receipt(facts, parsed, "quarterly", new, fy + offset, fq, today)
    if fin.days_between(end, receipt["filed"]) > ORIGINAL_DAYS:
        raise Held("filing-unverified")
    if prior:
        last = prior[-1]
        if last["fq"] not in (1, 2, 3, 4) or (last["fy"], last["fq"]) != (fy - int(fq == 1), (fq - 2) % 4 + 1):
            raise Held("period-label")
        gap = fin.days_between(actual_end(last), receipt["start"])
        if gap != 1 and (last["src"] == "sec" or abs(gap - 1) > sec_merge.YAHOO_QUARTER_MATCH_DAYS):
            raise Held("quarter-gap")

    values = new["values"]
    if "epsDiluted" not in values:
        raise Held("diluted-eps-unverified")
    for name in list(values):
        direct = filed_value(facts, concepts.get(name, []), name, receipt)
        if direct != values[name]:
            if direct is not None or name in (*CORE, *fin.PER_SHARE_FIELDS):
                raise Held("filing-conflict")
            del values[name]
    if values["epsDiluted"] and values["netIncome"] * values["epsDiluted"] <= 0:
        raise Held("parent-unverified")
    if any(name in candidates[0]["values"] and name not in values for name in fin.PER_SHARE_FIELDS):
        raise Held("filing-conflict")
    return new, receipt


def verify_share_basis(document, rows, new, facts, parsed, view):
    old, prior = rows[-1], rows[:-1]
    end = new["end"]
    # Compare to previous SEC counts, not to a provisional ADS count (GPCR). Rebase only
    # after proving the raw figures, and never undo a split carried by the stored history.
    split = document.get("split") or {}
    events = [day for day, _ in fin.known_splits(split) if day > end]
    if events:
        if not split.get("adjusted") or (split.get("carried") or "") < max(events):
            raise Held("share-basis")
        if view is None:
            from sec_history_heal import View
            view = View(document, parsed, facts)
        view.check_basis()
        view.rebase("quarterly", new)
        if not share_level(old):
            raise Held("share-basis")
        check_shares([old], new)
    if not share_level(new):
        raise Held("share-basis")
    if not new["values"].get("dilutedShares"):
        # An implied count is a check only. Do not carry over incompatible Yahoo shares.
        if events or not share_level(old):
            raise Held("share-basis")
        check_shares([old], new)
    # Entirely Yahoo histories and unproven older backfills have no SEC share anchor.
    for candidates in (prior, rows_of(document, "annual")):
        previous = [row for row in candidates if row["src"] == "sec" and not row["extra"].get(fin.BASIS_UNPROVEN)
                    and 0 < fin.days_between(actual_end(row), end) <= fin.SHARE_GAP_DAYS and share_level(row)]
        if previous:
            (view.check_shares if view else check_shares)(previous, new)
            return
    raise Held("anchor-not-sec")


# Below this share of the vendor's total, the tagged borrowings are one part of the debt (MAR, HOOD), not the total
PARTIAL_DEBT = 0.5


def replace_yahoo(document, rows, facts, parsed, today, view):
    """Write one validated quarter in place. Keep the vendor key and identify every fallback."""
    old = rows[-1]
    new, receipt = provisional_quarter(rows, facts, parsed, today)
    verify_share_basis(document, rows, new, facts, parsed, view)
    values, end = new["values"], new["end"]
    if values.get("totalDebt") is not None and values["totalDebt"] < PARTIAL_DEBT * (old["values"].get("totalDebt") or 0):
        del values["totalDebt"]
    series = document["quarterly"]
    count = len(series["end"])
    sources = old["extra"].get("fieldSrc") or {}
    fallback = {name: sources.get(name, "yahoo") for name in old["values"] if name not in values}
    grade = {}
    for name in EPS:
        if name in values:
            grade.update({name: "A", name + "Filed": receipt["filed"], name + "End": end})
    for name, value in values.items():
        column = series["values"].setdefault(name, [None] * count)
        if column[-1] is not None and column[-1] != value:
            change = fin.revision("sec-quarter", "quarterly", old["end"], name, column[-1], value, today)
            change.update(source=sources.get(name, "yahoo"), accession=receipt["accession"], filed=receipt["filed"])
            document["quality"].setdefault("revisions", []).append(change)
        column[-1] = value
    columns = {"src": "sec", "secEnd": end, "epsFiling": receipt, "epsQuality": grade, "fieldSrc": fallback or None,
               "derived": None, "secQuarterVerified": True}
    if "revenue" in values:
        columns[bank.COLUMN] = new["extra"].get(bank.COLUMN)
    for name, value in columns.items():
        if value is not None or name in series:
            series.setdefault(name, [None] * count)[-1] = value
    document["source"] = fin.SOURCE_MIXED
    from fill_us_sec_coverage import regrade  # imports the rotation, so load after module initialization
    regrade(document, parsed.period_issues["quarterly", end])
    return new


def append_quarters(doc, key, cik, facts, now, view=None):
    """→ (updated document or None, why the file is still not at SEC's newest quarter or None)."""
    if not eligible(doc, key):
        return None, "unsupported-basis"
    if not facts:
        return None, "no-company-facts"
    parsed = view.parsed if view else sec_parse.extract_periods(facts, sec_merge.reference_from_document(doc))
    if parsed.cik != cik:
        return None, "identity-mismatch"
    if parsed.skip or "foreign-filer" in parsed.issues:
        return None, "short-history" if parsed.skip == "short-history" else "unsupported-basis"
    today = now.date().isoformat()
    result = deepcopy(doc)
    current = {kind: {p["end"]: p for p in getattr(parsed, kind)} for kind in ("annual", "quarterly")}
    rows, years = (list(view.rows[kind]) if view else rows_of(doc, kind) for kind in ("quarterly", "annual"))
    # An annual-only file (e.g. XLAB or NVA) is valid, but there is no
    # verified quarterly calendar/share anchor from which to append.
    # The caller can still audit and repair the annual section.
    if not rows:
        return None, "anchor-not-sec"
    share_check = view.check_shares if view else check_shares
    added, reason, left_out = [], None, None
    baseline = doc
    try:
        anchor = actual_end(rows[-1])
        newer = sorted(end for end in {*current["quarterly"], *current["annual"]}
                       if fin.days_between(anchor, end) > fin.SAME_PERIOD_DAYS)
        stored = view.stored["quarterly"] if view else rows
        if stored[-1]["src"] == "yahoo":
            newer = [day for day in newer if fin.days_between(anchor, day) > sec_merge.YAHOO_QUARTER_MATCH_DAYS]
            # An incomplete anchor followed by a newer SEC quarter still uses the
            # existing conservative gap-fill and append path.
            if not newer or (len(stored) > 1 and stored[-1]["fq"] != 4
                             and all(name in stored[-1]["values"] for name in CORE)):
                new = replace_yahoo(result, stored, facts, parsed, today, view)
                anchor = new["end"]
                rows[-1] = new
                added.append(("quarterly", anchor, new["values"]))
                baseline = deepcopy(result)
        if not newer:
            if added:
                if result.get("annual"):
                    receipt_annual_end(result, current["annual"], parsed, facts, now)
                return finish(result, baseline, key, added, parsed, now), None
            raise Held("no-newer-quarter")
        if rows[-1]["src"] != "sec":
            raise Held("anchor-not-sec")
        if view:
            view.check_basis()
        elif anchor < max((day for day, _ in fin.read_sections(doc)["events"]), default=""):
            raise Held("share-basis")
        if type(rows[-1]["fy"]) is not int or rows[-1]["fq"] not in (1, 2, 3, 4):
            raise Held("period-label")
        if view:
            view.check_row("quarterly", rows[-1])
        else:
            check_anchor(rows[-1], current["quarterly"].get(anchor))
        offset = filer_year_offset(facts, parsed, rows[-1])
        last = rows[-1]
        for end in newer:
            fy, fq = last["fy"] + int(last["fq"] == 4), last["fq"] % 4 + 1
            before, first = actual_end(last), (1, 1)
            days = fin.days_between(before, end)
            if view and last is rows[-1] and fq != 3 and 2 * sec_parse.QUARTER_DAYS[0] <= days <= 2 * sec_parse.QUARTER_DAYS[1]:
                # SEC has no report for the quarter between; it stays a named gap if this one proves itself
                left_out, first = "quarter-gap", sec_parse.QUARTER_DAYS
                fy, fq = fy + int(fq == 4), fq % 4 + 1
            elif not sec_parse.QUARTER_DAYS[0] <= days <= sec_parse.QUARTER_DAYS[1]:
                raise Held("quarter-gap")
            if (fq == 4) != (end in current["annual"]) or any((row["fy"], row["fq"]) == (fy, fq) for row in rows):
                raise Held("period-label")
            year, columns = None, {"fy": fy, "fq": fq}
            try:
                if end not in current["quarterly"]:
                    raise Held("q4-unreconciled")   # sec_parse saw the year and the interim totals disagree
                new = deepcopy(current["quarterly"][end])
                new.update(fy=fy, fq=fq)
                if fq == 4:
                    year = deepcopy(current["annual"][end])
                    year.update(fy=fy, fq=None)
                    check_scope(years, "annual", year, parsed)
                    receipt = fourth_quarter(facts, parsed, rows, new, year, fy, fy + offset, today)
                    if view:
                        view.rebase("annual", year)
                    share_check(rows, year)
            except Held as held:
                if not view or held.args[0] not in ("q4-unreconciled", "restated"):
                    raise
                left_out, last = held.args[0], {"end": end, "fy": fy, "fq": fq, "extra": {}}
                view.left_out.add(left_out)
                continue
            if fq != 4:
                try:
                    check_scope(rows, "quarterly", new, parsed)
                    receipt = filed_receipt(facts, parsed, "quarterly", new, fy + offset, fq, today, bool(view))
                except Held as held:
                    if not view or held.args[0] not in ("filing-unverified", "concept-changed") or first != (1, 1):
                        raise
                    left_out, last = held.args[0], {"end": end, "fy": fy, "fq": fq, "extra": {}}
                    continue
                if not first[0] <= fin.days_between(before, receipt["start"]) <= first[1]:
                    raise Held("quarter-gap")
            if view:
                view.rebase("quarterly", new)
            share_check(rows, new)
            if year:
                if next_year(years, year, receipt, fy):
                    share_check(years, year)
                    filing = receipt if any(year["values"].get(name) is not None for name in EPS) else None
                    append_row(result, "annual", year, {"fy": fy, "epsFiling": filing},
                               parsed.period_issues["annual", end])
                    years.append(year)
                    added.append(("annual", end, year["values"]))
                stored_year = [row for row in years if row["fy"] == fy]
                if fin.fill_q4_eps(stored_year, [*rows[-3:], new]):
                    parsed.period_issues["quarterly", end].add(fin.Q4_ISSUE)
            elif any(new["values"].get(name) is not None for name in EPS):
                columns["epsFiling"] = receipt
            append_row(result, "quarterly", new, columns, parsed.period_issues["quarterly", end])
            rows.append(new)
            added.append(("quarterly", end, new["values"]))
            left_out, last = None, new
        reason = left_out
    except Held as held:
        reason = left_out or held.args[0]
    receipted = receipt_annual_end(result, current["annual"], parsed, facts, now) if result.get("annual") else False
    if not added and not receipted:
        return None, reason
    return finish(result, baseline, key, added, parsed, now), reason


def finish(result, baseline, key, added, parsed, now):
    concepts = result.setdefault("secConcepts", {})
    for kind, end, values in added:
        for name, tags in parsed.period_concepts[kind, end].items():
            if values.get(name) is not None:
                concepts[name] = sorted(set(concepts.get(name, [])) | set(tags))
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    fin.read_sections(result)
    if not only_appended(baseline, result):
        raise ValueError(f"{key}: the append would change a stored value")
    return result
