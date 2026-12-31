"""Supplement the normal refresh, never replace it. Frames suggest fiscal ends, not EPS."""
from calendar import monthrange
from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import time

import build_financials as fin
from build_valuation_us import read_json, write_atomic
import sec_client
import sec_merge
import sec_parse
from sec_bank_revenue import with_bank_revenue
from sec_lost_years import filed_form
from sec_parent_income import with_parent_income

# Separate from both Yahoo's time budget and the manually reviewed 8-K writer.
MAX_FACTS = 32
BUDGET_SECONDS = 90
CHECKED = "secGapCheckedAt"
EPS = ("epsBasic", "epsDiluted")
FIELDS = ("revenue", "netIncome", "dilutedShares", *EPS)


def holes(document):
    """SEC periods with neither EPS field; Q4 retains its separate manual gate."""
    for kind, limit in (("quarterly", 20), ("annual", 10)):
        series = document.get(kind)
        if not series:
            continue
        count = len(series["end"])
        for i in range(count - 1, max(-1, count - limit - 1), -1):
            if kind == "quarterly" and series["fq"][i] not in (1, 2, 3):
                continue
            if (series.get("src", ["yahoo"] * count)[i] == "sec"
                    and series["values"].get("dilutedShares", [None] * count)[i]
                    and all(series["values"].get(key, [None] * count)[i] is None for key in EPS)
                    and all(series["values"].get(key, [None] * count)[i] is not None for key in FIELDS[:2])):
                yield kind, i


def near_month_end(end):
    day = fin.parse_day(end)
    return monthrange(day.year, day.month)[1] - day.day <= fin.SAME_PERIOD_DAYS


def candidates(frames, index, out, turnover, today):
    """Rotate independent checks; prefer new quarters but reserve 1 in 4 for historical gaps."""
    if not isinstance(frames, dict) or frames.get("version") != 1 or not fin.parse_day(frames.get("asOf")):
        return []
    if not 0 <= (today - fin.parse_day(frames["asOf"])).days <= 7:
        return []
    latest, older = [], []
    for raw in frames.get("rows") or []:
        if not isinstance(raw, list) or len(raw) != len(frames.get("fields") or []):
            continue
        row = dict(zip(frames["fields"], raw, strict=True))
        key, cik, end = row.get("symbol"), row.get("cik"), row.get("qEnd")
        if not isinstance(key, str):
            continue
        item = index["items"].get(key)
        if (key not in turnover or key in fin.FOREIGN_MANUAL or fin.financials_key(key) != key
                or not item or item.get("market") != "US" or item.get("currency") != "USD"
                or not isinstance(cik, int) or isinstance(cik, bool) or cik <= 0 or row.get("f")
                or not fin.parse_day(end) or not 0 <= (today - fin.parse_day(end)).days <= 150):
            continue
        checked = fin.parse_day(item.get(CHECKED))
        state, doc = fin.load_document(out / (key + ".json"), key)
        if state != "ok" or not eligible(doc, key):
            continue
        quarter = doc.get("quarterly") or {}
        if (not quarter.get("end") or not quarter.get("fq")
                or len(quarter["fq"]) != len(quarter["end"])
                or not isinstance(quarter.get("fy", [None])[-1], int)):
            continue
        # One contiguous 10-Q only. An SEC end published since the last
        # historical scan should not have to wait out the historical interval.
        new = (quarter.get("src") and quarter["src"][-1] == "sec"
               and all((quarter["values"].get(k) or [None])[-1] is not None
                       for k in ("epsDiluted", "dilutedShares", "revenue", "netIncome"))
               and near_month_end(end)
               and quarter["fq"][-1] in (1, 2, 4)
               and 80 <= fin.days_between(quarter["end"][-1], end) <= 100)
        if checked and (today - checked).days < (7 if new else 90):
            continue
        if new or any(holes(doc)):
            (latest if new else older).append((checked or datetime.min.date(), -int(end[:7].replace("-", "")),
                                               -turnover[key], key, sec_client.cik10(cik), end))
    return [row[3:] for row in fin.interleave(sorted(latest), sorted(older), 0.25)]


def eligible(doc, key):
    return (doc.get("statementBasis") != "bdc-investment-operations" and doc.get("symbol") == key and doc.get("market") == "US" and doc.get("currency") == "USD"
            and isinstance(doc.get("quality"), dict) and not fin.foreign_filer(doc)
            and not doc.get("adrRatio") and not doc.get("currencyHistory")
            and "split-check-pending" not in (doc.get("quality", {}).get("issues") or []))


def evidence(facts, parsed, kind, row, fy, fq, today, fields=FIELDS, quarter_days=(80, 100)):
    """Require one original filing and one duration for every named field (default: with whole-company EPS)."""
    end = row["end"]
    annual = kind == "annual"
    form, fp = ("10-K", "FY") if annual else ("10-Q", f"Q{fq}")
    concepts = parsed.period_concepts[kind, end]
    matches = None
    for name in fields:
        tags = concepts.get(name, [])
        value = row["values"].get(name)
        if (len(tags) != 1 or tags[0] in sec_parse.CONTINUING_CONCEPTS or value is None
                or (name in EPS and abs(value) >= 1000) or (name == "dilutedShares" and value <= 0)):
            return None
        unit = sec_parse.FIELD_UNITS[name]
        records = facts["facts"]["us-gaap"][tags[0]]["units"][unit]
        found = set()
        for r in records:
            if (r.get("end") != end or r.get("form") != form or r.get("fp") != fp or r.get("fy") != fy
                    or not fin.parse_day(r.get("start")) or not fin.parse_day(r.get("filed"))
                    or not end <= r["filed"] <= today or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", r.get("accn") or "")):
                continue
            days = fin.days_between(r["start"], end) + 1
            if not (350 <= days <= 380 if annual else quarter_days[0] <= days <= quarter_days[1]):
                continue
            if r.get("val") != value:  # conflicting original facts are not a basis for automatic edits
                return None
            found.add((r["accn"], r["filed"], r["start"]))
        matches = found if matches is None else matches & found
    if len(matches) != 1:
        return None
    accession, filed, start = matches.pop()
    return dict(cik=parsed.cik, accession=accession, filed=filed, start=start, end=end, form=form)


def receipt_annual_end(doc, annual, parsed, facts, now):
    """Only attach the SEC 10-K end date if the existing annual basis fully agrees."""
    series = doc["annual"]
    if not series.get("end") or not annual or (series.get("src") or [None])[-1] == "sec":
        return False
    label = series["end"][-1]
    fy = (series.get("fy") or [None])[-1]
    if (series.get("secEnd") or [None])[-1] or type(fy) is not int:
        return False
    within = [r for end, r in annual.items() if end != label and abs(fin.days_between(label, end)) <= 14]
    if len(within) != 1:
        return False
    row = within[0]
    if any(row["values"].get(name) is None or (series["values"].get(name) or [None])[-1] != row["values"][name]
           for name in FIELDS):
        return False
    receipt = evidence(facts, parsed, "annual", row, fy, None, now.date().isoformat())
    if not receipt:
        return False
    count = len(series["end"])
    series.setdefault("secEnd", [None] * count)[-1] = row["end"]
    filings = series.setdefault("epsFiling", [None] * count)
    filings[-1] = filings[-1] or receipt        # the gap fill may have stored its own receipt, which stays
    return True


def append_row(document, kind, row, columns, issues):
    """Add one period after the stored ones; every column gets a cell and no stored cell changes."""
    series = document[kind]
    n = len(series["end"])
    values = series["values"]
    for name in set(values) | set(row["values"]):
        values.setdefault(name, [None] * n).append(row["values"].get(name))
    columns = {**row["extra"], "end": row["end"], "src": "sec", **columns}
    for name in columns:
        series.setdefault(name, [None] * n)
    for name, column in series.items():
        if isinstance(column, list) and len(column) == n:
            column.append(columns.get(name))
    grade = document["quality"]
    grade["quarters" if kind == "quarterly" else "annualYears"] = n + 1
    added = sorted(issues)
    if row["values"].get("equity", 1) <= 0:
        added.append("negative-equity")
    grade["issues"] = list(dict.fromkeys(grade["issues"] + added))


def repair(doc, key, cik, end, facts, now):
    """Preserve stored rows/overlays verbatim except proven empty SEC EPS cells."""
    if not eligible(doc, key) or not facts:
        return None
    stored = fin.read_sections(doc)
    parsed = sec_parse.extract_periods(facts, sec_merge.reference_from_document(doc))
    if parsed.skip or parsed.cik != cik or "foreign-filer" in parsed.issues:
        return None
    current = {kind: {p["end"]: p for p in getattr(parsed, kind)} for kind in ("annual", "quarterly")}
    result = deepcopy(doc)
    today = now.date().isoformat()
    last_split = max((day for day, _ in stored["events"]), default="")
    changed = set()
    for kind, i in holes(doc):
        series = result[kind]
        prior = stored[kind][i]
        extra = prior["extra"]
        actual = extra.get("secEnd") or prior["end"]
        row = current[kind].get(actual)
        if (not row or actual < last_split or prior["end"] != series["end"][i] or extra.get("epsQuality")
                or extra.get("secKeepAsReported") or extra.get("secRestatementIssues")
                or any((extra.get("fieldSrc") or {}).get(k, "sec") != "sec" for k in FIELDS)
                or not prior["values"].get("dilutedShares")
                or any(prior["values"][name] != row["values"].get(name)
                       for name in FIELDS[:3] if name in prior["values"])):
            continue
        receipt = evidence(facts, parsed, kind, row, series["fy"][i],
                           series["fq"][i] if kind == "quarterly" else None, today)
        if not receipt:
            continue
        for name in EPS:
            series["values"].setdefault(name, [None] * len(series["end"]))[i] = row["values"][name]
        series.setdefault("epsFiling", [None] * len(series["end"]))[i] = receipt
        changed.add((kind, actual))

    q = result["quarterly"]
    previous = stored["quarterly"][-1]
    anchor = previous["extra"].get("secEnd") or previous["end"]
    prior = current["quarterly"].get(anchor)
    new = current["quarterly"].get(end)
    # Allow a single missing quarter, not a restatement of earlier periods.
    # A later Yahoo month-end label must also fall inside the normal merge window.
    if (new and prior and max(current["quarterly"]) == end and anchor >= last_split
            and previous["src"] == "sec" and q["fq"][-1] in (1, 2, 4)
            and 80 <= fin.days_between(anchor, end) <= 100
            and near_month_end(end)
            and all(previous["values"].get(k) is not None and previous["values"][k] == prior["values"].get(k)
                    for k in ("revenue", "netIncome", "epsDiluted", "dilutedShares"))
            and not fin.share_jump([[previous, new]])):
        fy, fq = q["fy"][-1] + int(q["fq"][-1] == 4), q["fq"][-1] % 4 + 1
        receipt = evidence(facts, parsed, "quarterly", new, fy, fq, today)
        from sec_quarter_aliases import alias_evidence

        # An exact SEC end or a Yahoo month-end alias already in the file is
        # not new history. Do not silently discard/rewrite an existing row here.
        # Keep the standalone 10-Q evidence and succession guards as before.
        already_stored = any(
            existing == end or alias_evidence(
                key, {**new, "extra": {**new["extra"], "epsFiling": receipt}}, stored["quarterly"][i],
                (fy, fq), (q["fy"][i], q["fq"][i]),
            )
            for i, existing in enumerate(q["end"])
        ) if receipt else False
        if receipt and not already_stored and fin.days_between(anchor, receipt["start"]) == 1:
            append_row(result, "quarterly", new, {"fy": fy, "fq": fq, "epsFiling": receipt},
                       parsed.period_issues["quarterly", end])
            changed.add(("quarterly", end))
    if not changed:
        return None
    concepts = result.setdefault("secConcepts", {})
    for identity in sorted(changed):
        for field, tags in parsed.period_concepts[identity].items():
            if field in EPS or identity == ("quarterly", end):
                concepts[field] = sorted(set(concepts.get(field, [])) | set(tags))
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    fin.read_sections(result)
    return result


def run(report, out, now, client, clock=time.monotonic):
    start = clock()
    state, index = sec_merge.read_index(out)
    if state != "ok":
        return 0, 0
    turnover = {fin.financials_key(key): volume or 0 for key, volume in
                fin.universe_rows(read_json(report / "universe.json"), "US")}
    queue = candidates(read_json(report / "fundamentals/us-sec.json"), index, out, turnover, now.date())
    if not queue or clock() - start >= BUDGET_SECONDS:
        return 0, 0
    checked = written = 0
    try:
        tickers = client.ticker_map()
        for key, cik, end in queue:
            if checked >= MAX_FACTS or clock() - start >= BUDGET_SECONDS:
                break
            if tickers.get(key) != cik:
                continue
            path = out / (key + ".json")
            facts = with_bank_revenue(with_parent_income(client.company_facts(cik)))
            checked += 1
            item = index["items"][key]
            try:
                updated = repair(read_json(path), key, cik, end, facts, now)
            except (AttributeError, KeyError, ValueError, TypeError, IndexError, OverflowError):
                print(f"::warning::{key}: no usable SEC evidence; retaining normal refresh")
                updated = None
            if updated:
                write_atomic(str(path), updated)
                item["latestQuarter"] = updated["quarterly"]["end"][-1]
                written += 1
            item[CHECKED] = now.date().isoformat()
    except (sec_client.FetchError, sec_client.TooManyFailures, sec_client.SecForbidden):
        print("SEC gap check stopped; preserving normal financial history")
    if checked:
        write_atomic(str(out / "index.json"), index)
    return checked, written



# ---------------------------------------------------------------------------------------------
# Fill-only SEC re-check of empty EPS cells (no new periods, no stored value ever changed)
#
# The full SEC re-seed (seed_financials_sec.py) rewrites history with the latest filed versions and stays a local,
# manual step. This lane only reaches what it can prove: a stored period (SEC, or a Yahoo label of the same
# period) whose diluted and basic EPS are both empty gets the EPS that SEC reports directly for that period.
# A value is taken only when:
# - exactly one extracted SEC period lies within SAME_PERIOD_DAYS of it and its net income agrees with the stored
#   one (RESTATE_TOLERANCE); a stored share count may not disagree with SEC's by more than FILL_TOLERANCE;
# - the period is not a fourth quarter (Q4 keeps its separate gate) and carries no reviewed overlay;
# - every filed version of that EPS for the period is one value, reported for the period itself (a 10-K year or a
#   3-month value, never a difference), and its first filing is the receipt (epsFiling);
# - it has net income's sign and lies within FILL_TOLERANCE (3%, the per-share rule used elsewhere) of the stored
#   net income / share count; a partnership's per-unit net income (sec_parse.lp_unit_eps) stands in only when SEC
#   has no EPS for the period, and is marked epsBasicConcept so that no Q4 is derived from it;
# - or, for filers with preferred dividends, it lies within FILL_TOLERANCE of SEC's net income available to common
#   shareholders over its share count (basic: SEC's basic weighted average; the receipt names that basis).
# Periods ending before the last stored split are left alone. Filled cells of a Yahoo-labelled period record
# fieldSrc "sec".
# ---------------------------------------------------------------------------------------------
FILL_CHECKED = "secFillCheckedAt"
MAX_FILL_FACTS = 24
FILL_BUDGET_SECONDS = 150
FILL_RECHECK_DAYS = 30            # a file whose empty cells are all older
FILL_RECENT_RECHECK_DAYS = 7      # a file whose newest annual or quarter is empty and recent
FILL_RECENT_DAYS = 150
# One manual run that works through the whole queue (workflow_dispatch input sec_fill_all): no file cap, a time
# budget well inside the job's timeout so that the growth rebuild and the publish step still run.
FILL_ALL_BUDGET_SECONDS = 40 * 60
FILL_ALL_ENV = "SEC_FILL_ALL"
FILL_INDEX_EVERY = 50
FILL_TOLERANCE = sec_parse.CONTINUING_TOLERANCE
FILL_PROTECTED = (fin.BASIS_UNPROVEN, "epsQuality", "secKeepAsReported", "secRestatementIssues", "yahooAnnualBackfill")
COMMON_INCOME = {
    "epsBasic": ("NetIncomeLossAvailableToCommonStockholdersBasic",),
    "epsDiluted": ("NetIncomeLossAvailableToCommonStockholdersDiluted",
                   "NetIncomeLossAvailableToCommonStockholdersBasic"),
}
BASIC_SHARES = "WeightedAverageNumberOfSharesOutstandingBasic"


def fillable(document):
    """(kind, index) of the newest 15 annual / 60 quarterly periods with net income and no EPS at all."""
    annual_ends = list((document.get("annual") or {}).get("end") or [])
    for kind, limit in (("annual", 15), ("quarterly", 60)):
        series = document.get(kind)
        if not isinstance(series, dict) or not series.get("end"):
            continue
        count = len(series["end"])
        values = series.get("values") or {}

        def cell(name, i, values=values, count=count):
            column = values.get(name)
            return column[i] if isinstance(column, list) and len(column) == count else None

        for i in range(count - 1, max(-1, count - limit - 1), -1):
            if kind == "quarterly":
                fq = (series.get("fq") or [None] * count)[i]
                if fq not in (1, 2, 3) or any(abs(fin.days_between(series["end"][i], end)) <= fin.SAME_PERIOD_DAYS
                                              for end in annual_ends):
                    continue
            if any(isinstance(series.get(key), list) and len(series[key]) == count and series[key][i]
                   for key in FILL_PROTECTED):
                continue
            if cell("netIncome", i) and all(cell(name, i) is None for name in EPS):
                yield kind, i


def _direct(facts, tag, unit, kind, end, today):
    """Filed records of one us-gaap tag reported for the period itself (a 10-K year or a 3-month value)."""
    records = ((facts.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}
    records = (records.get("units") or {}).get(unit) or []
    forms = sec_parse.ANNUAL_FORMS if kind == "annual" else sec_parse.QUARTERLY_FORMS | sec_parse.ANNUAL_FORMS
    bounds = sec_parse.ANNUAL_DAYS if kind == "annual" else (80, 100)
    found = []
    for r in records:
        if r.get("end") != end or r.get("form") not in forms or not fin.parse_day(r.get("start")):
            continue
        filed = fin.parse_day(r.get("filed"))
        if not filed or filed > today or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", r.get("accn") or ""):
            continue
        if not bounds[0] <= fin.days_between(r["start"], end) + 1 <= bounds[1]:
            continue
        found.append(r)
    return found


def _single(facts, tag, unit, kind, end, today):
    """The one value every filed version of a tag reports for the period, else None."""
    values = {r.get("val") for r in _direct(facts, tag, unit, kind, end, today)}
    value = values.pop() if len(values) == 1 else None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _filing(facts, tags, kind, end, value, today):
    """The first filing of an EPS reported for the period itself, when every filed version agrees, else None."""
    if len(tags) != 1:
        return None
    found = _direct(facts, tags[0], sec_parse.FIELD_UNITS["epsDiluted"], kind, end, today)
    if not found or any(r.get("val") != value for r in found):
        return None
    first = min(found, key=lambda r: (r["filed"], r["accn"]))
    return dict(accession=first["accn"], filed=first["filed"], start=first["start"], end=end,
                form=filed_form(first), concept=tags[0])


def _common_eps(facts, name, kind, end, shares, today):
    """
    (value, receipt) of an EPS that SEC reports for the period and that agrees, within FILL_TOLERANCE, with the
    net income available to common shareholders over its own share count (diluted: the checked diluted count;
    basic: SEC's basic weighted average), else None. Preferred dividends make such an EPS far from net income /
    shares (sec_parse drops it as an outlier), so it is proven against SEC's common figure instead.
    """
    unit = sec_parse.FIELD_UNITS["epsDiluted"]
    tags = [tag for tag, how in sec_parse.CONCEPTS[name] if how == "value"]
    offered = [(tag, _single(facts, tag, unit, kind, end, today)) for tag in tags]
    offered = [(tag, value) for tag, value in offered if value is not None]
    if not offered or len({value for _, value in offered}) != 1:
        return None
    tag, value = offered[0]
    common = next(((concept, amount) for concept in COMMON_INCOME[name]
                   if (amount := _single(facts, concept, "USD", kind, end, today)) is not None), None)
    if name == "epsBasic":
        shares = _single(facts, BASIC_SHARES, "shares", kind, end, today)
    if not common or not common[1] or not value or not shares or shares <= 0:
        return None
    if (value > 0) != (common[1] > 0) or abs(value - common[1] / shares) > FILL_TOLERANCE * abs(value):
        return None
    receipt = _filing(facts, [tag], kind, end, value, today)
    if not receipt:
        return None
    return value, {**receipt, "basis": common[0]}


def share_jump(newer, shares):
    """The next share count the file holds is on another basis: an EPS filed before the split does not belong here."""
    near = next((count for row in newer if (count := row["values"].get("dilutedShares"))), None)
    return bool(near) and not fin.SHARE_JUMP_DOWN < shares / near < fin.SHARE_JUMP_UP


def fill(doc, key, cik, facts, now, parsed=None, *, hold_tail=False):
    """→ (document, [(kind, end, fields)]) with proven empty EPS cells filled, or (None, []) when none is."""
    if not eligible(doc, key) or not facts:
        return None, []
    targets = list(fillable(doc))
    if hold_tail:
        tail = ("quarterly", len(doc["quarterly"]["end"]) - 1)
        targets = [target for target in targets if target != tail]
    if not targets:
        return None, []
    parsed = parsed or sec_parse.extract_periods(facts, sec_merge.reference_from_document(doc))
    if parsed.skip or parsed.cik != cik or "foreign-filer" in parsed.issues:
        return None, []
    stored = fin.read_sections(doc)
    last_split = max((day for day, _ in stored["events"]), default="")
    partnership = sec_parse.lp_unit_eps(facts)
    today = now.date()
    result = deepcopy(doc)
    filled, used = [], set()
    for kind, i in targets:
        prior = stored[kind][i]
        actual = prior["extra"].get("secEnd") or prior["end"]
        if actual < last_split:
            continue
        rows = [p for p in getattr(parsed, kind) if abs(fin.days_between(p["end"], actual)) <= fin.SAME_PERIOD_DAYS]
        if len(rows) != 1:
            continue
        row = rows[0]
        income = prior["values"].get("netIncome")
        if not income or not row["values"].get("netIncome") or (
                fin.relative_change(income, row["values"]["netIncome"]) > fin.RESTATE_TOLERANCE):
            continue
        stored_shares, sec_shares = prior["values"].get("dilutedShares"), row["values"].get("dilutedShares")
        if stored_shares and sec_shares and fin.relative_change(stored_shares, sec_shares) > FILL_TOLERANCE:
            continue
        shares = stored_shares or sec_shares
        if not shares or shares <= 0 or not stored_shares and share_jump(stored[kind][i + 1:], shares):
            continue
        concepts = parsed.period_concepts.get((kind, row["end"]), {})
        offered = {name: (row["values"].get(name), concepts.get(name, [])) for name in EPS}
        taken = {}
        for name, (value, tags) in offered.items():
            if (value is None or not value or (value > 0) != (income > 0)
                    or abs(value - income / shares) > FILL_TOLERANCE * abs(value)):
                continue
            receipt = _filing(facts, tags, kind, row["end"], value, today)
            if receipt:
                taken[name] = (value, receipt)
        for name in EPS:
            if name not in taken:
                common = _common_eps(facts, name, kind, row["end"], shares, today)
                if common:
                    taken[name] = common
        if not taken and all(value is None for value, _ in offered.values()):
            unit = partnership.get(kind, {}).get(row["end"])
            if (unit is not None and unit and (unit > 0) == (income > 0)
                    and abs(unit - income / shares) <= FILL_TOLERANCE * abs(unit)):
                receipt = _filing(facts, [sec_parse.LP_UNIT_EPS_CONCEPT], kind, row["end"], unit, today)
                if receipt:
                    taken["epsBasic"] = (unit, receipt)
        taken = {name: found for name, found in taken.items() if not fin.refuted(doc, kind, prior["end"], name, found[0])}
        if not taken:
            continue
        series = result[kind]
        count = len(series["end"])
        names = list(taken)
        if stored_shares is None and sec_shares:
            names.append("dilutedShares")
        for name in names:
            value = taken[name][0] if name in taken else sec_shares
            series["values"].setdefault(name, [None] * count)[i] = fin.clean_value(value)
        receipt = taken.get("epsDiluted", taken.get("epsBasic"))[1]
        series.setdefault("epsFiling", [None] * count)[i] = receipt
        if receipt["concept"] == sec_parse.LP_UNIT_EPS_CONCEPT:
            series.setdefault(fin.EPS_BASIC_CONCEPT, [None] * count)[i] = sec_parse.LP_UNIT_EPS_CONCEPT
        if prior["src"] != "sec":
            sources = series.setdefault("fieldSrc", [None] * count)
            sources[i] = {**(sources[i] or {}), **dict.fromkeys(names, "sec")}
        used.update((name, taken[name][1]["concept"]) for name in taken
                    if taken[name][1]["concept"] != sec_parse.LP_UNIT_EPS_CONCEPT)
        filled.append((kind, prior["end"], names))
    if not filled:
        return None, []
    secconcepts = result.setdefault("secConcepts", {})
    for name, tag in used:
        secconcepts[name] = sorted(set(secconcepts.get(name, [])) | {tag})
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    fin.read_sections(result)
    if not only_filled(doc, result):
        raise ValueError(f"{key}: the empty-EPS fill would change a stored value")
    return result, filled


def only_filled(before, after):
    """True when after keeps every period and every non-null stored value of before (cells may only go from null)."""
    for kind in ("annual", "quarterly"):
        old, new = before.get(kind) or {}, after.get(kind) or {}
        if old.get("end") != new.get("end") or old.get("src") != new.get("src"):
            return False
        for name, column in (old.get("values") or {}).items():
            fresh = (new.get("values") or {}).get(name)
            if not isinstance(fresh, list) or len(fresh) != len(column):
                return False
            if any(a is not None and a != b for a, b in zip(column, fresh, strict=True)):
                return False
        for name, column in old.items():
            if name in ("values", "fieldSrc") or not isinstance(column, list):
                continue
            fresh = new.get(name)
            if not isinstance(fresh, list) or len(fresh) != len(column):
                return False
            if any(a is not None and a != b for a, b in zip(column, fresh, strict=True)):
                return False
    return all(after.get(name) == value for name, value in before.items()
               if name not in ("annual", "quarterly", "generatedAt", "secConcepts"))


def fill_candidates(index, out, turnover, today):
    """Files with empty EPS cells, recent gaps first, then the oldest check; each checked at most per its interval."""
    queue = []
    for key, item in sorted(index["items"].items()):
        if (not isinstance(item, dict) or item.get("market") != "US" or item.get("currency") != "USD"
                or key in fin.FOREIGN_MANUAL or fin.financials_key(key) != key):
            continue
        state, doc = fin.load_document(out / (key + ".json"), key)
        if state != "ok" or not eligible(doc, key) or not fin.has_sec(doc):
            continue
        holes_found = list(fillable(doc))
        if not holes_found:
            continue
        recent = any(i == len(doc[kind]["end"]) - 1 and fin.parse_day(doc[kind]["end"][i])
                     and 0 <= (today - fin.parse_day(doc[kind]["end"][i])).days <= FILL_RECENT_DAYS
                     for kind, i in holes_found)
        checked = fin.parse_day(item.get(FILL_CHECKED))
        if checked and (today - checked).days < (FILL_RECENT_RECHECK_DAYS if recent else FILL_RECHECK_DAYS):
            continue
        queue.append((not recent, checked or datetime.min.date(), -turnover.get(key, 0), key))
    return [row[-1] for row in sorted(queue)]


def run_fill(report, out, now, client, clock=time.monotonic, max_facts=MAX_FILL_FACTS, budget=FILL_BUDGET_SECONDS):
    """→ (companyfacts fetched, files written). Stops on the first SEC refusal; never touches other files."""
    start = clock()
    state, index = sec_merge.read_index(out)
    if state != "ok":
        return 0, 0
    turnover = {fin.financials_key(key): volume or 0 for key, volume in
                fin.universe_rows(read_json(report / "universe.json"), "US")}
    queue = fill_candidates(index, out, turnover, now.date())
    print(f"SEC empty-EPS fill: {len(queue)} files due")
    if not queue or clock() - start >= budget:
        return 0, 0
    checked = written = 0
    try:
        tickers = client.ticker_map()
        for key in queue:
            if (max_facts is not None and checked >= max_facts) or clock() - start >= budget:
                break
            cik = tickers.get(key)
            if not cik:
                continue
            path = out / (key + ".json")
            facts = with_bank_revenue(with_parent_income(client.company_facts(cik)))
            checked += 1
            try:
                updated, filled = fill(read_json(path), key, cik, facts, now)
            except (AttributeError, KeyError, ValueError, TypeError, IndexError, OverflowError):
                print(f"::warning::{key}: no usable SEC evidence for empty EPS; file kept")
                updated, filled = None, []
            if updated:
                write_atomic(str(path), updated)
                written += 1
                print(f"{key}: filled " + ", ".join(f"{kind} {end} {'/'.join(names)}" for kind, end, names in filled))
            index["items"][key][FILL_CHECKED] = now.date().isoformat()
            if checked % FILL_INDEX_EVERY == 0:
                write_atomic(str(out / "index.json"), index)
    except (sec_client.FetchError, sec_client.TooManyFailures, sec_client.SecForbidden):
        print("SEC empty-EPS check stopped; files already written kept")
    if checked:
        write_atomic(str(out / "index.json"), index)
    return checked, written

if __name__ == "__main__":
    if os.environ.get("SEC_USER_AGENT", "").strip():
        client = sec_client.SecClient(sec_client.resolve_user_agent(os.environ), backoff=(), stop_on_forbidden=True,
                                      archive=sec_client.facts_archive(os.environ))
        report = Path(os.environ.get("ATLAS_REPORT_DIR", "../docs/report"))
        out = Path(os.environ.get("ATLAS_FINANCIALS_DIR", report / "financials"))
        now = datetime.now(timezone.utc)
        print("SEC gap check (checked, written):", run(report, out, now, client))
        if os.environ.get(FILL_ALL_ENV, "").strip() == "1":
            limits = dict(max_facts=None, budget=FILL_ALL_BUDGET_SECONDS)
        else:
            limits = {}
        print("SEC empty-EPS fill (checked, written):", run_fill(report, out, now, client, **limits))
    else:
        print("SEC gap check inactive: SEC_USER_AGENT not configured")
