"""Gaps and SEC refills of one stored foreign file (20-F / 40-F / 6-K issuers); pure, no network.

frequency / find_gaps: what the issuer reports and what the file lacks against that.
refresh: companyfacts of the stored currency and accounting basis (sec_ifrs) fill null cells of the same period and
add missing periods. Stored values never change; per-share figures only when the file's ADR ratio is proven by the
stored figures around them. rebuild_currency: the reporting currency changed, SEC and Yahoo both say so and agree on
the newest common year: the series is rebuilt in the new currency (build_financials.currency_switch's audit note).
"""
from copy import deepcopy
from datetime import date, timedelta, timezone
from decimal import Decimal
from functools import lru_cache

import build_financials as fin
import sec_ifrs

AMOUNTS = ("revenue", "netIncome", "totalAssets", "equity", "operatingCashFlow")
EPS_FIELDS = ("epsBasic", "epsDiluted")
CORE_FIELDS = ("revenue", "netIncome", *EPS_FIELDS, "operatingCashFlow", "equity", "totalAssets")
BASES = {"ifrs": sec_ifrs.IFRS_BASIS, "foreign-gaap": sec_ifrs.US_GAAP_FOREIGN_BASIS}
PROTECTED = ("secKeepAsReported", "secRestatementIssues", "yahooAnnualBackfill", "secFilingBasis")

QUARTER_STEP = (75, 120)
HALF_STEP = (150, 215)
YEAR_STEP = (350, 380)
FREQUENCY_DAYS = 1000                # reporting frequency is judged on about the last eleven quarters
ANNUAL_LATE_DAYS = 500               # a 20-F is due four months after the year end
QUARTER_LATE_DAYS = 215
HALF_LATE_DAYS = 320
OVERDUE_DAYS = 120                   # a period this long overdue is no longer "about to be filed"
FRESH_DAYS = 150                     # a null cell of a period this young may still be reported
ANNUAL_WINDOW, QUARTER_WINDOW, QUARTER_NULL_WINDOW = 10, 20, 12

EPS_TOLERANCE = 0.01
EPS_ROUNDING = 0.0051
EPS_PAIR_DAYS = 3 * 366
MIN_EPS_PAIRS = 2
SCOPE_PERIODS = 3
FISCAL_SHIFT_DAYS = 12


# ---------------------------------------------------------------------------------------------
# Frequency and gaps
# ---------------------------------------------------------------------------------------------
def steps(ends, bounds):
    return sum(bounds[0] <= fin.days_between(a, b) <= bounds[1] for a, b in zip(ends, ends[1:], strict=False))


def has_profit(item):
    return any(item["values"].get(name) is not None for name in ("netIncome", *EPS_FIELDS))


def is_statement(item):
    """A period with amounts; per-share figures alone (Yahoo's trailing-year points) are not a statement."""
    return any(item["values"].get(name) is not None for name in AMOUNTS)


def frequency(sections, today):
    """
    "quarterly": two single quarters in a row carry a profit. "semiannual": interim periods, none of them a run of
    quarters (Yahoo keeps the balance sheet of a half-year report and no single-quarter income). "annual": annual
    statements only. None: not enough recent history.
    """
    def recent(item):
        return (today - fin.parse_day(item["end"])).days <= FREQUENCY_DAYS

    interim = [item for item in sections["quarterly"] if recent(item)]
    if steps([item["end"] for item in interim if has_profit(item)], QUARTER_STEP):
        return "quarterly"
    ends = [item["end"] for item in interim]
    if steps(ends, HALF_STEP) or steps(ends, QUARTER_STEP):
        return "semiannual"
    years = [item["end"] for item in sections["annual"] if is_statement(item)]
    between = [end for end in ends if all(abs(fin.days_between(end, year)) > fin.SAME_PERIOD_DAYS for year in years)]
    if years and not between and (today - fin.parse_day(years[-1])).days <= ANNUAL_LATE_DAYS:
        return "annual"
    return None


def filed_frequency(facts, basis, currency, today):
    """The frequency of the 6-K profit facts themselves, or None."""
    index = sec_ifrs._index(facts, basis)
    lengths = {"quarter": set(), "half": set()}
    for name in ("netIncome", *EPS_FIELDS):
        for concept, _ in basis.concepts[name]:
            for fact in index.get(concept, {}).get(sec_ifrs._unit(name, currency), []):
                if (fact.form not in basis.interim_forms or fact.start is None
                        or (today - fact.end).days > FREQUENCY_DAYS):
                    continue
                days = (fact.end - fact.start).days
                kind = ("quarter" if sec_ifrs.QUARTER_DAYS[0] <= days <= sec_ifrs.QUARTER_DAYS[1]
                        else "half" if HALF_STEP[0] <= days <= HALF_STEP[1] else None)
                if kind:
                    lengths[kind].add(fact.end.isoformat())
    if steps(sorted(lengths["quarter"]), QUARTER_STEP):
        return "quarterly"
    return "semiannual" if lengths["half"] else None


def skipped(ends, length):
    """Periods of `length` days that are missing between the ends."""
    return sum(max(0, round(fin.days_between(a, b) / length) - 1) for a, b in zip(ends, ends[1:], strict=False))


def find_gaps(sections, reported, today):
    """
    → ({code: count}, True when some of it may still be reported). Codes: annualOld, annualMissing, annualNull;
    quarterOld, quarterMissing, quarterNull only for a quarterly reporter; halfOld only for a semi-annual one.
    """
    gaps, fresh = {}, False

    def old(code, end, limit):
        nonlocal fresh
        age = (today - fin.parse_day(end)).days if end else None
        if age is None or age > limit:
            gaps[code] = 1
            fresh = fresh or (age is not None and age <= limit + OVERDUE_DAYS)

    def nulls(code, items):
        nonlocal fresh
        for item in items:
            count = sum(item["values"].get(name) is None for name in CORE_FIELDS)
            if count:
                gaps[code] = gaps.get(code, 0) + count
                fresh = fresh or (today - fin.parse_day(item["end"])).days <= FRESH_DAYS

    years = [item for item in sections["annual"] if is_statement(item)][-ANNUAL_WINDOW:]
    old("annualOld", years[-1]["end"] if years else None, ANNUAL_LATE_DAYS)
    if missing := skipped([item["end"] for item in years], 365.25):
        gaps["annualMissing"] = missing
    nulls("annualNull", years)
    if reported == "quarterly":
        quarters = [item for item in sections["quarterly"] if has_profit(item)]
        old("quarterOld", quarters[-1]["end"] if quarters else None, QUARTER_LATE_DAYS)

        def last(count):
            if not quarters:
                return []
            first = fin.parse_day(quarters[-1]["end"]) - timedelta(days=round((count - 0.5) * 91.31))
            return [item for item in quarters if fin.parse_day(item["end"]) >= first]
        if missing := skipped([item["end"] for item in last(QUARTER_WINDOW)], 91.31):
            gaps["quarterMissing"] = missing
        nulls("quarterNull", last(QUARTER_NULL_WINDOW))
    elif reported == "semiannual":
        ends = [item["end"] for item in sections["annual"] + sections["quarterly"]]
        old("halfOld", max(ends, default=None), HALF_LATE_DAYS)
    return gaps, fresh


def data_conflict(document, sections):
    """Stored figures that contradict each other; no automatic fill may settle them."""
    if "quarter-annual-mismatch" in ((document.get("quality") or {}).get("issues") or []):
        return "quarter-annual-mismatch"
    if fin.drop_off_cycle(sections["annual"], []) != sections["annual"]:
        return "annual-off-cycle"
    return None


# ---------------------------------------------------------------------------------------------
# Refill in the stored currency
# ---------------------------------------------------------------------------------------------
def basis_of(document):
    issues = (document.get("quality") or {}).get("issues") or []
    return next((basis for code, basis in BASES.items() if code in issues), None)


def compare(ours, theirs, names=AMOUNTS):
    """(agreeing, differing) numbers of the amounts both sides hold."""
    same = [fin.relative_change(ours[name], theirs[name]) <= fin.RESTATE_TOLERANCE
            for name in names if ours.get(name) is not None and theirs.get(name) is not None]
    return sum(same), len(same) - sum(same)


def pairs(stored, filed):
    """[(stored period, SEC period)] of the same period ends, ascending."""
    return [(stored[i], filed[j]) for j, i in sorted(fin.same_period_matches(stored, filed).items())]


@lru_cache(maxsize=4096)
def ordinal(end):
    return date.fromisoformat(end).toordinal()


def distance(item, end):
    return abs(ordinal(item["end"]) - ordinal(end))


def too_coarse(value, factor):
    """Half a unit of the last filed EPS decimal is more than the tolerance, and `factor` would multiply it."""
    decimals = max(2, -Decimal(str(value)).as_tuple().exponent)
    return factor > 1 and 0.5 * 10 ** -decimals > EPS_TOLERANCE * abs(value)


class Evidence:
    """What the stored file proves about the SEC extraction: the scope of each concept and the EPS basis."""

    def __init__(self, document, sections, filed, facts, basis):
        self.sections, self.basis, self.currency = sections, basis, document["currency"]
        self.index, self.cache, self.overlaps = sec_ifrs._index(facts, basis), {}, {}
        self.common = {kind: pairs(sections[kind], filed[kind]) for kind in fin.PERIOD_TYPES}
        self.present = {name for kind in fin.PERIOD_TYPES for item in sections[kind] for name, value
                        in item["values"].items() if value is not None}
        ratio = document.get("adrRatio")
        settled = not isinstance(ratio, dict) or ratio.get("basis") == "ADR"
        self.factor = (fin.adr_eps_factor(document) or 1) if settled else None
        self.last_split = max((day for day, _ in sections["events"]), default="")

    def overlap(self, name, concept, kind):
        """[(end, stored value, SEC value)] of one concept, whichever concept the extraction preferred."""
        known = self.overlaps.get((name, concept, kind))
        if known is None:
            table = sec_ifrs._table(self.index, self.cache, concept, sec_ifrs._unit(name, self.currency), self.basis)
            rows = table[kind + "_instant" if name in sec_ifrs.INSTANT_FIELDS else kind]
            known = self.overlaps[name, concept, kind] = [
                (item["end"], item["values"][name], abs(fact.value) if name in sec_ifrs.OUTFLOW_FIELDS else fact.value)
                for item in self.sections[kind] if item["values"].get(name) is not None
                for end, fact in rows.items() if distance(item, end.isoformat()) <= fin.SAME_PERIOD_DAYS]
        return known

    def same_scope(self, name, row, kind):
        """The nearest stored values of the field are this concept's; a field the file never had needs a primary one."""
        concept = row["concepts"][name]
        for section in (kind, *(other for other in fin.PERIOD_TYPES if other != kind)):
            if known := self.overlap(name, concept, section):
                known = sorted(known, key=lambda pair: distance(row, pair[0]))
                return all(fin.relative_change(ours, theirs) <= fin.RESTATE_TOLERANCE
                           for _, ours, theirs in known[:SCOPE_PERIODS])
        return name not in self.present and dict(self.basis.concepts[name])[concept] == "primary"

    def scaled_eps(self, name, row, kind):
        """k × the filed EPS, or None when its last filed decimal is too coarse to be multiplied."""
        table = sec_ifrs._table(self.index, self.cache, row["concepts"][name], sec_ifrs._unit(name, self.currency),
                                self.basis)
        value = table[kind][date.fromisoformat(row["end"])].value
        return None if too_coarse(value, self.factor) else fin.clean_value(value * self.factor)

    def same_eps(self, ours, theirs):
        value = theirs * self.factor
        return abs(ours - value) <= max(EPS_TOLERANCE * abs(value), EPS_ROUNDING)

    def eps_proven(self, end):
        """k × SEC EPS reproduces the stored EPS of the periods around `end`, and no split came after it."""
        if self.factor is None or self.last_split > end:
            return False
        found = [self.same_eps(ours["values"][name], theirs["values"][name])
                 for kind in fin.PERIOD_TYPES for ours, theirs in self.common[kind] for name in EPS_FIELDS
                 if distance(theirs, end) <= EPS_PAIR_DAYS
                 and ours["values"].get(name) is not None and theirs["values"].get(name) is not None]
        return len(found) >= MIN_EPS_PAIRS and all(found)

    def usable(self, row, kind, income):
        """{field: value} of a SEC period on the file's bases; income: the period's net income."""
        proven = self.eps_proven(row["end"])
        values = {}
        for name, value in row["values"].items():
            if name in EPS_FIELDS:
                if proven and not (income and value and (income > 0) != (value > 0)):
                    scaled = self.scaled_eps(name, row, kind)
                    if scaled is not None:
                        values[name] = scaled
            elif self.same_scope(name, row, kind):
                values[name] = value
        return values


def mislabelled(facts, basis, currency):
    """Quarter ends whose 3-month profit or revenue is the 6-month figure of the same filing."""
    index, found = sec_ifrs._index(facts, basis), set()
    for name in ("revenue", "netIncome"):
        for concept, _ in basis.concepts[name]:
            rows = [fact for fact in index.get(concept, {}).get(currency, [])
                    if fact.start is not None and fact.form in basis.interim_forms and fact.value]
            half = {(fact.end, fact.accn, fact.value) for fact in rows
                    if HALF_STEP[0] <= (fact.end - fact.start).days <= HALF_STEP[1]}
            found |= {fact.end.isoformat() for fact in rows if (fact.end, fact.accn, fact.value) in half
                      and sec_ifrs.QUARTER_DAYS[0] <= (fact.end - fact.start).days <= sec_ifrs.QUARTER_DAYS[1]}
    return found


def off_calendar(end, year_ends, months):
    """The end is not a whole number of `months` from the fiscal year ends of the file."""
    length = 365.25 * months / 12
    offsets = [fin.days_between(year, end) % length for year in year_ends[-1:]]
    return any(min(offset, length - offset) > FISCAL_SHIFT_DAYS for offset in offsets)


def fill_section(kind, stored, rows, evidence, year_ends):
    """→ (periods, [(kind, end, fields, True when the period is new)], fiscal year moved)."""
    periods = [fin.period(p["end"], p["values"], p["src"], p["extra"]) for p in stored]
    match = fin.same_period_matches(stored, rows)
    done, moved = [], False
    low = YEAR_STEP[0] - 10 if kind == "annual" else QUARTER_STEP[0] - 5
    for j, row in enumerate(rows):
        if j in match:
            target = periods[match[j]]
            ours = target["values"]
            if any(target["extra"].get(name) for name in PROTECTED):
                continue
            same, differing = compare(ours, row["values"])
            eps = [evidence.factor is not None and evidence.same_eps(ours[name], row["values"][name])
                   for name in EPS_FIELDS if ours.get(name) is not None and row["values"].get(name) is not None]
            if differing or not (same or (eps and all(eps) and evidence.eps_proven(row["end"]))):
                continue
            income = ours.get("netIncome") if ours.get("netIncome") is not None else row["values"].get("netIncome")
            names = {name: value for name, value in evidence.usable(row, kind, income).items()
                     if ours.get(name) is None}
            if not names:
                continue
            ours.update(names)
            if target["src"] != "sec":
                target["extra"]["fieldSrc"] = {**(target["extra"].get("fieldSrc") or {}), **dict.fromkeys(names, "sec")}
            done.append((kind, target["end"], sorted(names), False))
            continue
        if any(distance(item, row["end"]) < low for item in periods):
            continue
        if off_calendar(row["end"], year_ends, 12 if kind == "annual" else 3):
            moved = moved or (kind == "annual" and row["end"] > max(year_ends))
            continue
        values = evidence.usable(row, kind, row["values"].get("netIncome"))
        if values.get("revenue") is None and values.get("netIncome") is None:
            continue
        periods.append(fin.period(row["end"], values, "sec", row.get("extra")))
        done.append((kind, row["end"], sorted(values), True))
    periods.sort(key=lambda item: item["end"])
    return periods, done, moved


def labelled(annual, quarterly, key, today_iso):
    """Fiscal labels as build_financials.update_document assigns them, in place → fyEndMonth."""
    from us_fiscal_basis import authoritative_fy_end_month, fiscal_transition

    transition = fiscal_transition(key, today_iso)
    month = authoritative_fy_end_month(annual, transition) or fin.fy_end_month([item["end"] for item in annual])
    fin.assign_fiscal_labels(annual, quarterly, fallback_end_month=month, prefer_sec=True, transition=transition,
                             eligible_quarter_ends=fin.fiscal_label_eligible_ends(annual, quarterly))
    return month or 12


DERIVED_ISSUES = {"missing-cashflow", "missing-balance", "short-history", "financial-sector-format", "negative-equity",
                  "quarter-annual-mismatch", "quarterly-ytd-suspected"}


def graded(document, annual, quarterly):
    old = document.get("quality") or {}
    kept = [code for code in old.get("issues") or [] if code not in DERIVED_ISSUES]
    grade = fin.quality(annual, quarterly, set(kept), True)
    grade["issues"] += sorted(set(kept).difference(fin.ISSUES))
    sec_ifrs.apply_gate(grade, annual)
    return {**old, **grade}


def assemble(document, sections, annual, quarterly, key, now):
    month = labelled(annual, quarterly, key, now.date().isoformat())
    return {
        **deepcopy(document),
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "source": fin.SOURCE_MIXED,
        "fyEndMonth": month,
        "annual": fin.write_section(annual, sections["extras"]["annual"], False),
        "quarterly": fin.write_section(quarterly, sections["extras"]["quarterly"], True),
        "quality": graded(document, annual, quarterly),
    }


def keeps_stored_values(before, after):
    """Every stored non-null value and period end is still there, unchanged."""
    for kind in fin.PERIOD_TYPES:
        periods = {item["end"]: item for item in after[kind]}
        for item in before[kind]:
            found = periods.get(item["end"])
            if found is None or found["src"] != item["src"] or any(
                    found["values"].get(name) != value for name, value in item["values"].items()):
                return False
    return True


def same_payload(facts, cik):
    return isinstance(facts, dict) and str(facts.get("cik")).zfill(10) == cik


def refresh(document, key, cik, facts, now):
    """One stored foreign file against its companyfacts → (document or None, [(kind, end, fields, new)], reason)."""
    if not same_payload(facts, cik):
        return None, [], "issuer-differs"
    basis = basis_of(document)
    if basis is None:
        return None, [], "basis-unknown"
    result = sec_ifrs.extract(facts, basis, currency=document["currency"])
    if not result.annual:
        return None, [], "currency-absent" if result.currencies or result.skip == "currency-absent" else "no-facts"
    sections = fin.read_sections(document)
    evidence = Evidence(document, sections, {"annual": result.annual, "quarterly": result.quarterly}, facts, basis)
    if not evidence.common["annual"]:
        return None, [], "anchor-unverified"
    same, differing = compare(evidence.common["annual"][-1][0]["values"], evidence.common["annual"][-1][1]["values"])
    if differing >= max(1, same):
        return None, [], "anchor-conflict"
    if not same:
        return None, [], "anchor-unverified"
    # A 12-month column whose period moved (a new fiscal year end) never joins the old calendar
    year_ends = [ours["end"] for ours, _ in evidence.common["annual"]]
    annual, done, moved = fill_section("annual", sections["annual"], result.annual, evidence, year_ends)
    wrong = mislabelled(facts, basis, document["currency"])
    quarterly, more, _ = fill_section("quarterly", sections["quarterly"], [
        row for row in result.quarterly if row["end"] not in wrong], evidence, year_ends)
    reason = "fiscal-year-changed" if moved else None
    if more:
        trial = assemble(document, sections, deepcopy(annual), deepcopy(quarterly), key, now)
        if "quarter-annual-mismatch" in set(trial["quality"]["issues"]).difference(document["quality"].get("issues") or []):
            quarterly, more, reason = sections["quarterly"], [], reason or "quarters-exceed-year"
    done += more
    if not done:
        return None, [], reason
    updated = assemble(document, sections, annual, quarterly, key, now)
    concepts = {name: set(used) for name, used in (document.get("secConcepts") or {}).items()}
    rows = {(kind, row["end"]): row for kind in fin.PERIOD_TYPES for row in getattr(result, kind)}
    for kind, end, names, _ in done:
        row = rows.get((kind, end)) or next(row for (k, e), row in rows.items()
                                           if k == kind and abs(fin.days_between(e, end)) <= fin.SAME_PERIOD_DAYS)
        for name in names:
            concepts.setdefault(name, set()).add(row["concepts"][name])
    updated["secConcepts"] = {name: sorted(used) for name, used in concepts.items()}
    if not keeps_stored_values(sections, fin.read_sections(updated)):
        raise ValueError(f"{key}: the SEC refill would change a stored value")
    return updated, done, reason


# ---------------------------------------------------------------------------------------------
# A changed reporting currency
# ---------------------------------------------------------------------------------------------
def presentation(facts):
    """
    (basis, currency, filing date) of the newest annual report, or None. The reporting currency is the only one
    with comparative years in that report; a convenience translation covers its last year alone.
    """
    best = None
    for basis in BASES.values():
        index, reports = sec_ifrs._index(facts, basis), {}
        for concept, _ in basis.concepts["netIncome"]:
            for unit, rows in index.get(concept, {}).items():
                for fact in rows:
                    if (fact.form in basis.annual_forms and fact.start is not None
                            and YEAR_STEP[0] <= (fact.end - fact.start).days <= YEAR_STEP[1]):
                        reports.setdefault((fact.filed, fact.accn), {}).setdefault(unit, set()).add(fact.end)
        if not reports:
            continue
        filed, _ = newest = max(reports)
        full = [unit for unit, ends in reports[newest].items() if len(ends) >= 2]
        if best is None or filed > best[2]:
            best = (basis, full[0] if len(full) == 1 else None, filed)
    return best if best and best[1] else None


def drop_coarse_eps(fresh, rebuilt):
    """Blank the multiplied EPS of `rebuilt` whose filed value in `fresh` is too coarse; → True when any was."""
    factor, dropped = fin.adr_eps_factor(rebuilt) or 1, False
    for kind in fin.PERIOD_TYPES:
        rows = {end: i for i, end in enumerate(rebuilt[kind]["end"])}
        for name in EPS_FIELDS:
            for end, value in zip(fresh[kind]["end"], fresh[kind]["values"].get(name) or [], strict=False):
                if value is not None and end in rows and too_coarse(value, factor):
                    rebuilt[kind]["values"][name][rows[end]] = None
                    dropped = True
    return dropped


def rebuild_currency(document, key, cik, facts, payload, target, now):
    """
    The stored series in the currency its issuer reports in now → (document or None, reason). target: the currency
    Yahoo sees; payload: Yahoo's timeseries, or None to only check SEC (a None reason then means "ask Yahoo").
    """
    if not same_payload(facts, cik):
        return None, "issuer-differs"
    found = presentation(facts)
    if found is None or found[1] != target or target == document["currency"]:
        return None, "currency-unconfirmed"
    basis = found[0]
    result = sec_ifrs.extract(facts, basis, currency=target)
    ends = [row["end"] for row in result.annual][-fin.CURRENCY_MIN_YEARS:]
    stored = fin.read_sections(document)
    today = now.date()
    if (len(ends) < fin.CURRENCY_MIN_YEARS or steps(ends, YEAR_STEP) != len(ends) - 1
            or (today - fin.parse_day(ends[-1])).days > fin.CURRENCY_MAX_ANNUAL_AGE
            or any(row["values"].get(name) is None for row in result.annual[-len(ends):] for name in ("revenue", "netIncome"))
            or (stored["annual"] and fin.days_between(stored["annual"][-1]["end"], ends[-1]) < -fin.SAME_PERIOD_DAYS)):
        return None, "currency-short-history"
    if payload is None:
        return None, None
    parsed = fin.parse_timeseries(payload, today, currency=target, explicit_units=True)
    if parsed["detected"] != target:
        return None, "currency-unconfirmed"
    yahoo = [fin.period(end, values) for end, values in sorted(parsed["annual"].items())]
    common = [(ours, theirs) for ours, theirs in pairs(result.annual, yahoo)
              if all(theirs["values"].get(name) is not None for name in ("revenue", "netIncome"))]
    if not common or compare(common[-1][0]["values"], common[-1][1]["values"], ("revenue", "netIncome")) != (2, 0) or \
            compare(common[-1][0]["values"], common[-1][1]["values"])[1]:
        return None, "currency-unconfirmed"
    stamp = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    fresh = sec_ifrs._document(result, key, now, basis)
    fresh["split"]["events"] = [list(event) for event in stored["events"]]
    fresh["currencyHistory"] = [*(document.get("currencyHistory") or []), {
        "from": document["currency"], "to": target, "firstSeen": stamp, "confirmedAt": stamp,
        "confirmedBy": f"SEC annual report filed {found[2]} and Yahoo",
        "previousGeneratedAt": document.get("generatedAt"), "previousSource": document.get("source"),
        "revisions": stored["revisions"], "previousAdrRatio": document.get("adrRatio"),
    }]
    # Yahoo's normal merge settles the EPS basis from scratch: the old ratio compared two currencies
    rebuilt, _ = fin.update_document(fresh, payload, key, now)
    if rebuilt is None or rebuilt["currency"] != target:
        return None, "currency-unconfirmed"
    if not (rebuilt.get("adrRatio") or {}).get("proof"):
        # There is no older amount in the NEW currency to preserve; never publish the
        # unconverted ordinary-share column or guess the listed-share unit from Yahoo.
        for kind in fin.PERIOD_TYPES:
            for name in EPS_FIELDS:
                if name in rebuilt[kind]["values"]:
                    rebuilt[kind]["values"][name] = [None] * len(rebuilt[kind]["end"])
        rebuilt["currencyHistory"][-1]["epsHold"] = "listed-share-terms-unconfirmed"
    elif drop_coarse_eps(fresh, rebuilt):
        rebuilt, _ = fin.update_document(rebuilt, payload, key, now)      # Yahoo's EPS for the periods it covers
    quarters = rebuilt["quarterly"]["end"]
    if stored["quarterly"] and (not quarters or quarters[-1] < stored["quarterly"][-1]["end"]):
        return None, "currency-short-history"
    return rebuilt, None
