"""
Close the gaps inside a stored domestic US statement from the companyfacts payload the rotation already holds.

heal() moves stored per-share figures onto a proven split basis, appends the newest quarters (sec_quarter_append),
inserts missing interior quarters and years, fills empty cells, and names every gap that is left (gap_codes). Stored
values change only through the repository's own rules: split adjustment (build_financials.adjust_splits), the audited
restatement of a recast year (sec_restatements), the shareholders' part of a stored total profit (sec_parent_income),
a mixed-version fourth quarter (sec_q4_repair) and the curated duplicate quarters (sec_quarter_aliases).
A provisional Yahoo tail may be replaced as one verified 10-Q before the append-only history pass.

A period or a cell is taken only when the stored rows next to it are the ones SEC reports, on the same concept and
share basis; quarters are single quarters, and a fourth quarter is the year minus nine months of one version.
"""
from copy import deepcopy
import math
import re

import build_financials as fin
import refresh_sec_eps_gaps as eps_gaps
from refresh_sec_eps_gaps import EPS, eligible
from repair_sec_quarter_aliases import candidates as duplicate_quarters, cleaned
import sec_bank_correction
import sec_bank_revenue as bank
from sec_combined_reports import OWN
import sec_line_totals as line_totals
from sec_lost_years import with_lost_years
import sec_merge
import sec_older_periods as earlier
import sec_parent_income
import sec_restatements
import sec_q4_repair
import sec_total_debt
import sec_parse
import sec_quarter_append as append
from sec_quarter_append import CORE, SUPPORT, Held, actual_end
import split_follow

STEP = {"quarterly": sec_parse.QUARTER_DAYS, "annual": sec_parse.ANNUAL_DAYS}
FORMS = {"quarterly": sec_parse.QUARTERLY_FORMS | sec_parse.ANNUAL_FORMS, "annual": sec_parse.ANNUAL_FORMS}
SHORT = {"quarterly": "q", "annual": "a"}
NEAR_ROWS = 5                   # a neighbour further away says nothing about the cell
BASIS_ROWS = 8
WHOLE_SPLIT = 0.001             # 1 for 40 reads as 40.0003: counts are rounded, fractional shares paid out
CONCEPT_ROWS = 3                # newest first to third quarters that show which revenue concept the file is on
RECENT_COUNTS = 3               # quarters with a share count (a Q4 has none)
CENT_ROUNDING = 0.0051          # one side rounded to cents after a split, the other divided
WHOLE = 0.002                   # events round their ratios: 0.028571, 1.998
SPLIT_RATIO = 1.4               # versions of one share count this far apart: SEC restated it for a split

# What an audit of the files looks at (gaps)
WATCHED = ("revenue", "netIncome", "epsBasic", "epsDiluted", "totalAssets", "equity", "operatingCashFlow")
WINDOW = {"quarterly": 60, "annual": 15}
AUDITED = {"quarterly": (20, 12), "annual": (10, 10)}   # rows, cells
HOLE_DAYS = {"quarterly": 125, "annual": 400}
DUPLICATE_DAYS = 60
FILING_LIST_FROM = "2011-01-01"      # earliest *missing* quarter eligible for the SEC filing-list lane
RECENT_FROM = "2025-01-01"           # pre-existing priority lane and duration corrections retain this window
BANK_PARTS = ("InterestAndDividendIncomeOperating", "InterestIncomeExpenseNet", "NoninterestIncome",
              "InterestIncomeExpenseAfterProvisionForLoanLoss")
CODE_OF = {"original-needed": "filing-list-pending", "filing-unverified": "unproven", "q4-unreconciled": "year-recast", "restated": "year-recast",
           "concept-changed": "scope-changed", "share-basis": "share-basis", "period-label": "calendar-change"}

# Days until a file whose gaps are all classified is asked again (new SEC quarters bring a check of their own)
RECHECK_DAYS = {**dict.fromkeys(fin.SEC_GAPS_PENDING, 14), **dict.fromkeys(fin.SEC_GAPS_HELD, 30),
                **dict.fromkeys(fin.SEC_GAPS_NONE, 180)}
NEW_GAP_DAYS = 7
# {entry field: (version, cells)}: raised when a new rule can fill these cells, so that a gap checked under an older one
# is asked again
RULES = {"revenueRules": (2, ("revenue",)), "lineRules": (2, line_totals.FIELDS)}


# ---------------------------------------------------------------------------------------------
# Gaps of a stored file, without SEC
# ---------------------------------------------------------------------------------------------
def gaps(document, recent=False):
    """
    Targets of the gaps of the last 60 quarters / 15 years: "q:<end>/<end>" a missing quarter between two stored ones
    ("a:" a year), "q:<end>:<field>" an empty cell, "q:*:<field>" a field without any value there, "d:<end>/<end>" two
    rows too close to be two quarters. recent: only those the daily audit counts, as far back as a statement is expected
    to be whole (AUDITED), and no cell from before the first value there.
    """
    found = []
    for kind, short in SHORT.items():
        section = document.get(kind) or {}
        ends = section.get("end") or []
        rows, count = AUDITED[kind] if recent else (WINDOW[kind], WINDOW[kind])
        for older, newer in zip(ends[-rows:], ends[-rows:][1:], strict=False):
            days = fin.days_between(older, newer)
            if days > HOLE_DAYS[kind]:
                found.append(f"{short}:{older}/{newer}")
            elif kind == "quarterly" and days < DUPLICATE_DAYS:
                found.append(f"d:{older}/{newer}")
        cells = ends[-count:]
        for name in WATCHED if cells else ():
            column = ((section.get("values") or {}).get(name) or [None] * len(ends))[-len(cells):]
            first = next((i for i, value in enumerate(column) if value is not None), None)
            if first is None:
                found.append(f"{short}:*:{name}")
            else:
                found += [f"{short}:{cells[i]}:{name}" for i in range(first if recent else 0, len(cells)) if column[i] is None]
    return found


def packed(targets, document):
    """
    Targets in few words: "q:<end>~<end>[,...]:<field>[,...]" is every cell from one period to the other ("q:<end>:" one).
    Fields with equal periods are merged, then periods with equal fields.
    """
    cells, fields, periods = {}, {}, {}
    for target in targets:
        short, end, name = (*target.split(":"), None)[:3]
        if name is not None:
            cells.setdefault((short, name), set()).add(end)
    kinds = {short: kind for kind, short in SHORT.items()}
    for (short, name), blank in cells.items():
        order = {end: i for i, end in enumerate(((document or {}).get(kinds[short]) or {}).get("end") or [])}
        runs = []
        for end in sorted(blank, key=lambda end: (order.get(end, -1), end)):
            if runs and end in order and order.get(runs[-1][-1]) == order[end] - 1:
                runs[-1].append(end)
            else:
                runs.append([end])
        ends = ",".join(sorted(run[0] if len(run) == 1 else f"{run[0]}~{run[-1]}" for run in runs))
        fields.setdefault((short, ends), []).append(name)
    for (short, ends), names in fields.items():
        periods.setdefault((short, ",".join(names)), []).append(ends)
    return sorted(target for target in targets if target.count(":") == 1) + sorted(
        f"{short}:{','.join(sorted(ends))}:{names}" for (short, names), ends in periods.items())


def unpacked(targets, document):
    """The single targets of packed() in this file; a run whose periods the file no longer has is gone."""
    found = []
    for target in targets:
        short, ends, names = (*target.split(":"), None)[:3]
        if names is None:
            found.append(target)
            continue
        known = ((document or {}).get("quarterly" if short == "q" else "annual") or {}).get("end") or []
        for part in ends.split(","):
            first, run, last = part.partition("~")
            for end in [end for end in known if first <= end <= last] if run else [part]:
                found += [f"{short}:{end}:{name}" for name in names.split(",")]
    return found


def awaits_filing_list(target):
    """filed_quarter_recovery reads the filing list of quarterly holes that end here or later; nothing asks for other ones."""
    if not target.startswith("q:") or target.count("/") != 1:
        return False
    lo, hi = (fin.parse_day(d) for d in target[2:].split("/"))
    return bool(lo and hi and (hi - lo).days > HOLE_DAYS["quarterly"]
                and (hi - fin.parse_day(FILING_LIST_FROM)).days >= 80)


def verified_gap_groups(entry, document):
    """A missing companyfacts point is not evidence the issuer did not file. Sanitize old ledgers on read."""
    groups = dict((entry or {}).get("gaps") or {})
    # A carried-forward ledger may describe a removed quarter, an ineligible ADR or a fiscal
    # transition that the old-period queue will never process. Do not display an imaginary queue.
    pending = groups.pop("filing-list-pending", ())
    checked = None

    def legacy_targets():
        nonlocal checked
        if checked is None:
            import filed_quarter_recovery as original
            checked = {f"q:{a[0]}/{b[0]}": bool(original.labels(a, b))
                       for a, b in original.holes(document or {}, era="legacy")
                       } if document and eligible(document, document.get("symbol")) else {}
        return checked

    def historic(target):
        if not target.startswith("q:") or "/" not in target:
            return False
        lo, hi = target[2:].split("/", 1)
        return hi < RECENT_FROM or (lo < RECENT_FROM and target in legacy_targets())

    for target in pending:
        code = "unproven" if historic(target) and not legacy_targets().get(target) else "filing-list-pending"
        groups[code] = [*groups.get(code, ()), target]
    old = groups.pop("no-filed-period", ())
    proof = (document or {}).get("secAbsentPeriods") or {}
    for target in old:
        if not awaits_filing_list(target):
            # A window the recovery worker never visits is neither queued nor proof of non-filing.
            code = "unproven" if target.startswith("q:") and "/" in target else "no-filed-period"
            groups[code] = [*groups.get(code, ()), target]
            continue
        note = proof.get(target) or {}
        code = "no-filed-period" if (note.get("form") == "10-Q" and isinstance(note.get("cik"), int)
               and fin.parse_day(note.get("from")) and fin.parse_day(note.get("through"))
               and note["from"] <= (note.get("previousFiledEnd") or note.get("previous") or "")
               and note["through"] >= (note.get("nextFiledEnd") or note.get("next") or "")
               and target == f"q:{note.get('previous')}/{note.get('next')}"
               and (not historic(target) or note.get("coverageEvidence") == "complete-submissions-v1")) else (
                   # The recovery worker asks for every hole it can label, whatever this older ledger said.
                   "unproven" if historic(target) and not legacy_targets().get(target) else "filing-list-pending")
        groups[code] = [*groups.get(code, ()), target]
    return groups


def codes_of(entry, document):
    """{target: code} of an index entry, with the whole-column targets of the audited cells next to those of the window."""
    known = {target: code for code, targets in verified_gap_groups(entry, document).items() for target in unpacked(targets, document)}
    for target in gaps(document, recent=True):
        short, _, rest = target.partition(":")
        if rest.startswith("*:") and target not in known:
            newest = f"{short}:{document['quarterly' if short == 'q' else 'annual']['end'][-1]}:{rest[2:]}"
            if newest in known:
                known[target] = known[newest]
    return known


def rules_of(targets):
    """{entry field: version} of the rules that concern the empty cells among the targets."""
    empty = {target.rpartition(":")[2] for target in targets}
    return {rule: version for rule, (version, names) in RULES.items() if empty & set(names)}


def due(document, entry, today):
    """The file has gaps that were never checked, or not since their code allows a new look."""
    targets = gaps(document)
    if not targets:
        return False
    checked = fin.parse_day((entry or {}).get("on"))
    if not checked or checked > today:
        return True
    if any(entry.get(rule) != version for rule, version in rules_of(targets).items()):
        return True
    known = codes_of(entry, document)
    wait = min(NEW_GAP_DAYS if target not in known else RECHECK_DAYS.get(known[target], NEW_GAP_DAYS)
               for target in targets)
    return (today - checked).days >= wait


def gap_entry(document, codes, today):
    """The index entry of the gaps still in the file; a target without a code is left out, so it counts as pending."""
    grouped = {}
    for target in gaps(document):
        if target in codes:
            grouped.setdefault(codes[target], []).append(target)
    return {"on": today.isoformat(), "gaps": {code: packed(items, document) for code, items in sorted(grouped.items())},
            **rules_of([target for items in grouped.values() for target in items])}


# ---------------------------------------------------------------------------------------------
# One file next to one payload
# ---------------------------------------------------------------------------------------------
def coverage():
    import fill_us_sec_coverage     # it imports the rotation, which imports this module
    return fill_us_sec_coverage


def records(facts, tag, name, kind, end):
    """Filed facts of one tag for exactly this period (a single quarter, a full year, or the balance-sheet day)."""
    units = (facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}
    found = []
    for r in units.get(sec_parse.FIELD_UNITS[name]) or []:
        if r.get("end") != end or r.get("form") not in FORMS[kind] or fin.finite_number(r.get("val")) is None:
            continue
        if name in sec_parse.INSTANT_FIELDS:
            if not r.get("start"):
                found.append(r)
        elif fin.parse_day(r.get("start")) and STEP[kind][0] <= fin.days_between(r["start"], end) <= STEP[kind][1]:
            found.append(r)
    return found


def next_label(kind, row, step=1):
    if kind == "annual":
        return row["fy"] + step, None
    index = row["fy"] * 4 + row["fq"] - 1 + step
    return index // 4, index % 4 + 1


def same_count(a, b):
    return abs(a / b - 1) <= sec_parse.RESTATED_MIN_CHANGE


def share_ratio(ratio):
    """Shares split by whole numbers: 10 for 1, 3 for 2, 1 for 35."""
    return any(abs(way * parts - round(way * parts)) <= WHOLE * way * parts for way in (ratio, 1 / ratio) if way > 1 / 2 for parts in (1, 2, 3, 4))


class View:
    """The stored rows and SEC's extraction, with SEC's per-share figures on the split basis of the file."""

    def __init__(self, document, parsed, facts, split_checked=False):
        self.parsed, self.facts, self.split_checked = parsed, facts, split_checked
        self.left_out = set()
        self.events = fin.known_splits({**(document.get("split") or {}), "events": fin.read_sections(document)["events"]})
        sections = {kind: deepcopy(getattr(parsed, kind)) for kind in SHORT}
        implied = sec_merge._implied_shares(sections["annual"], sections["quarterly"])
        # A file moved over a split no report carries yet (split_follow.carry): its own count is what SEC's rows follow.
        carried = (document.get("split") or {}).get("carried")
        count = next((shares for shares in reversed((document.get("quarterly") or {}).get("values", {}).get("dilutedShares") or [])
                      if shares), None)
        today = [{"end": carried, "src": "stored", "values": {"dilutedShares": count}}] if carried and count else []
        sec_merge._adjust_splits(sections["annual"], sections["quarterly"] + today, self.events)
        for item in implied:
            del item["values"]["dilutedShares"]
        self.sec = {kind: {p["end"]: p for p in rows} for kind, rows in sections.items()}
        self.raw = {kind: {p["end"]: p for p in getattr(parsed, kind)} for kind in SHORT}
        self.stored = {kind: append.rows_of(document, kind) for kind in SHORT}
        self.rows = {kind: [self.proven(kind, row) or row for row in rows] for kind, rows in self.stored.items()}

    def proven(self, kind, row):
        """A Yahoo row as the SEC row of the same period, once its figures are SEC's; else None."""
        if row["src"] != "yahoo":
            return None
        filed = coverage().sec_row(list(self.sec[kind].values()), row, kind)
        if filed is None or any(other["src"] == "sec" and actual_end(other) == filed["end"]
                                for other in self.stored[kind]):
            return None
        same = all(row["values"].get(name) and row["values"][name] == filed["values"].get(name) for name in CORE)
        fourth = kind == "quarterly" and filed["end"] in self.sec["annual"]
        if not same and coverage().contradiction(row, filed, fourth):
            return None
        found = {**deepcopy(filed), "fy": row["fy"], "fq": row["fq"], "extra": {**row["extra"], "secEnd": filed["end"]}}
        if bank.computed(filed):        # the stored cell says whether it is the computed revenue
            found["values"]["revenue"] = row["values"].get("revenue")
        return found

    def rebase(self, kind, row):
        """A row of the extraction whose filed figures have been verified takes the file's share basis, in place."""
        filed = self.sec[kind][row["end"]]["values"]
        for name in fin.PER_SHARE_FIELDS:
            if row["values"].get(name) is not None:
                row["values"][name] = filed[name]

    def settle(self, kind, newer, row):
        """
        A row from before a split whose share count does not continue the newer rows': its filed per-share figures move,
        in place, over exactly the splits after the day they were last filed (share issues in between keep the split step
        from recognising one: AVGO 2015). A fourth quarter files none: its EPS is computed from the year. → whether moved
        """
        end, level = actual_end(row), append.share_level(row)
        if not any(day > end for day, _ in self.events) or level is None:
            return False
        near = min((other for other in newer if 0 < fin.days_between(end, actual_end(other)) <= fin.SHARE_GAP_DAYS
                    and append.share_level(other)), key=actual_end, default=None)
        if near and fin.SHARE_JUMP_DOWN < level / append.share_level(near) < fin.SHARE_JUMP_UP:
            return False
        for name in [name for name in fin.PER_SHARE_FIELDS if row["values"].get(name) is not None]:
            if row.get("fq") == 4:
                row["values"].pop(name)
                continue
            value = self.raw[kind][end]["values"].get(name)
            filed = [r["filed"] for tag in self.concepts(kind, end, name) for r in records(self.facts, tag, name, kind, end)
                     if r.get("filed") and r["val"] == value]
            if not filed:
                raise Held("share-basis")
            since = [ratio for day, ratio in self.events if day > max(filed)]
            if not all(map(share_ratio, since)):        # a spin-off's price ratio left the shares as they were (DXC)
                raise Held("share-basis")
            factor = math.prod(since)
            row["values"][name] = fin.clean_value(value * factor) if name == "dilutedShares" else round(value / factor, 4) + 0.0
        return True

    def check_basis(self):
        """Stored per-share figures from before a split are what SEC's filed ones give on the file's basis."""
        rows = self.rows["quarterly"]
        if not rows or actual_end(rows[-1]) >= max((day for day, _ in self.events), default="") or (
                (end := self.next_end()) and self.states_basis(end)):
            return
        compared = 0
        for row in rows[-BASIS_ROWS:]:
            filed = self.sec["quarterly"].get(actual_end(row), {"values": {}})["values"]
            for name in fin.PER_SHARE_FIELDS:
                ours, theirs = row["values"].get(name), filed.get(name)
                if row["fq"] == 4 or ours is None or theirs is None or row["src"] != "sec":
                    continue
                if fin.relative_change(ours, theirs) > sec_parse.RESTATED_MIN_CHANGE and (
                        name not in EPS or abs(ours - theirs) > CENT_ROUNDING):
                    raise Held("share-basis")
                compared += 1
        if not compared:
            raise Held("share-basis")

    def check_shares(self, rows, new):
        """
        As sec_quarter_append.check_shares; a jump Yahoo and SEC's own comparatives do not call a split is real, and so
        is one next to last year's count as the file has it in the very same report.
        """
        try:
            append.check_shares(rows, new)
        except Held:
            if not self.states_basis(new["end"]) and (not self.split_checked or not self.issued(new["end"])):
                raise

    def next_end(self):
        """End of SEC's first period after the stored quarters, or None."""
        last = actual_end(self.stored["quarterly"][-1])
        return min((day for rows in self.raw.values() for day in rows
                    if fin.days_between(last, day) > fin.SAME_PERIOD_DAYS), default=None)

    def told(self, kind, name, day, by=None):
        """What the period's own report (by=None), or the one of the period `by`, says about a field, if it is one value."""
        def own(end):
            return {r["accn"] for tag in self.concepts(kind, end, "dilutedShares") for r in records(
                self.facts, tag, "dilutedShares", kind, end) if r.get("filed") and r.get("accn")
                and fin.days_between(end, r["filed"]) <= append.ORIGINAL_DAYS}
        reports = own(by or day)
        values = {r["val"] for tag in self.concepts(kind, day, name)
                  for r in records(self.facts, tag, name, kind, day) if r.get("accn") in reports}
        return values.pop() if len(values) == 1 else None

    def report_day(self, end):
        """The day the period's own report was filed."""
        return min(r["filed"] for kind in SHORT for tag in self.concepts(kind, end, "dilutedShares")
                   for r in records(self.facts, tag, "dilutedShares", kind, end) if r.get("filed"))

    def year_ago(self, end):
        """(kind, stored row a year before, its share count in the report of the period `end`), or None."""
        kind = "annual" if end in self.raw["annual"] else "quarterly"
        for row in self.stored[kind]:
            if row["values"].get("dilutedShares") and row["src"] == "sec" and (
                    350 <= fin.days_between(actual_end(row), end) <= 380):
                told = self.told(kind, "dilutedShares", actual_end(row), end)
                return (kind, row, told) if told else None
        return None

    def states_basis(self, end):
        """
        The report of the period `end` has last year's share count as the file has it (a company restates it for every
        split before the report), and the newest stored count is on that basis too: what was split after its own report
        is what the file moved it by.
        """
        rows = self.stored["quarterly"]
        last = next((row for row in reversed(rows) if row["values"].get("dilutedShares")), None)
        found = self.year_ago(end)
        if not found or last is None or last["src"] != "sec" or not same_count(found[2], found[1]["values"]["dilutedShares"]):
            return False
        kind, row, told = found
        first = self.told(kind, "dilutedShares", actual_end(row))
        filed = self.told("quarterly", "dilutedShares", actual_end(last))
        if not first or not filed:
            return False
        moved, split = last["values"]["dilutedShares"] / filed, told / first
        if not same_count(split, 1):
            before = self.year_ago(actual_end(last))
            original = before and self.told("quarterly", "dilutedShares", actual_end(before[1]))
            if not original:
                return False
            split /= before[2] / original
        # Without a count the newest stored quarter does not show which side of a split it is on
        return same_count(moved, split) and (last is rows[-1] or same_count(split, 1))

    def issued(self, end):
        """SEC repeats last year's share count (else EPS) unchanged in a later filing: nothing was split since."""
        for name in ("dilutedShares", *EPS):
            for day, row in self.raw["quarterly"].items():
                if 350 <= fin.days_between(day, end) <= 380 and row["values"].get(name):
                    filed = {r["accn"]: abs(r["val"]) for tag in self.concepts("quarterly", day, name)
                             for r in records(self.facts, tag, name, "quarterly", day) if r["val"]}
                    if len(filed) > 1:
                        return max(filed.values()) / min(filed.values()) < SPLIT_RATIO
        return False

    def concepts(self, kind, end, name):
        return self.parsed.period_concepts.get((kind, end), {}).get(name, [])

    def unlike_year(self, kind, i, name):
        """
        Why an amount of the fourth quarter in row i cannot be taken from its year, or None. As fourth_quarter: the
        three stored quarters and the cell make up the year, and no filing shows the year (or, in the year's own 10-K,
        the one before) on another scope.
        """
        row = self.rows[kind][i]
        end = actual_end(row)
        if kind == "annual" or name not in sec_parse.ADDITIVE_FIELDS or end not in self.sec["annual"]:
            return None
        tags, total = self.concepts("annual", end, name), self.sec["annual"][end]["values"].get(name)
        filed = [r for tag in tags for r in records(self.facts, tag, name, "annual", end)]
        if total is None or not filed:
            return "not-derivable"
        own = min(filed, key=lambda r: (r["filed"], r["accn"]))
        if append.year_recast(self.facts, tags, name, end) or append.recast(
                self.facts, tags, name, {"start": own["start"], "accession": own["accn"]}):
            return "year-recast"
        quarters = self.rows["quarterly"][max(0, i - 3):i]
        parts = [quarter["values"].get(name) for quarter in quarters]
        value = self.sec["quarterly"].get(end, {"values": {}})["values"].get(name)
        if [(q["fy"], q["fq"]) for q in quarters] != [(row["fy"], n) for n in (1, 2, 3)] or None in (*parts, value):
            return "not-derivable"
        fits = abs(sum(parts) + value - total) <= sec_parse.Q4_TOLERANCE * max(abs(total), sum(map(abs, parts)))
        if not fits:
            return "year-recast"
        # A year on a narrower scope than its quarters leaves a remainder that is no quarter's sales
        usual = sum(parts) / 3
        if name in ("revenue", "costOfRevenue") and not (
                usual > 0 and 1 / append.SCOPE_RATIO <= value / usual <= append.SCOPE_RATIO):
            return "unproven"
        return None

    def on_stored_basis(self, kind, row, filed):
        """The newest stored quarter's report after the split the file was moved over, when SEC's next report proves that one."""
        raw = self.raw[kind][actual_end(row)]["values"] if filed else {}
        count, own = row["values"].get("dilutedShares"), raw.get("dilutedShares")
        if count and own and abs(count / own - 1) <= WHOLE_SPLIT and any(day > actual_end(row) for day, _ in self.events):
            return {**filed, "values": {**filed["values"], "dilutedShares": count}}      # moved here, or restated by SEC
        if (not count or not own or same_count(count, own) or kind != "quarterly" or row["end"] != self.stored[kind][-1]["end"]
                or not (end := self.next_end()) or not self.states_basis(end)):
            return filed
        factor = whole(count / own) if same_count(whole(count / own), count / own) else count / own
        moved = {name: round(raw[name] / factor, 4) + 0.0 for name in EPS if raw.get(name) is not None}
        return {**filed, "values": {**filed["values"], **moved, "dilutedShares": fin.clean_value(own * factor)}}

    def check_row(self, kind, row):
        """Held unless the stored row is SEC's; False when it is an earlier filed version than SEC's current one."""
        end = actual_end(row)
        filed = self.on_stored_basis(kind, row, self.sec[kind].get(end))
        try:
            append.check_anchor(row, filed)
            return True
        except Held as held:
            if held.args[0] != "anchor-conflict":
                raise
        split = any(day > end for day, _ in self.events)
        values = dict(filed["values"])
        for name in append.ANCHOR:
            stored = row["values"].get(name)
            if stored is None or values.get(name) is None or (split and name in fin.PER_SHARE_FIELDS):
                continue
            # A later filing may reclassify cash flows; the other figures identify the quarter
            if name == "operatingCashFlow" or any(r["val"] == stored for tag in self.concepts(kind, end, name)
                                                  for r in records(self.facts, tag, name, kind, end)):
                values[name] = stored
        append.check_anchor(row, {**filed, "values": values})
        return False


def on_stored_revenue(document, parsed, facts, reference):
    """
    The extraction on the revenue concept of the stored quarters. A filer that tags two revenue lines (PTEN: contract
    revenue and, with leases, the total) may be stored on the one the extraction does not prefer; when the newest
    stored quarters are to the dollar what was filed under that one, the file continues on it.
    """
    if bank.CONCEPT in facts["facts"]["us-gaap"]:       # one of a bank's lines is no total to continue on
        return parsed
    rows = [row for row in append.rows_of(document, "quarterly") if row["src"] == "sec" and row["fq"] != 4
            and row["values"].get("revenue")][-CONCEPT_ROWS:]
    chosen = {p["end"]: p["values"].get("revenue") for p in parsed.quarterly}
    if len(rows) < CONCEPT_ROWS or not chosen.get(actual_end(rows[-1])) or any(
            row["values"]["revenue"] == chosen.get(actual_end(row)) for row in rows):
        return parsed
    for tag in tags_of("revenue"):
        if all(row["values"]["revenue"] in append.quarter_values(facts, tag, actual_end(row)) for row in rows):
            return sec_parse.extract_periods(facts, {**reference, "arbiter": {"revenue": [tag]}})
    return parsed


# ---------------------------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------------------------
def newer_rows(view):
    end = actual_end(view.rows["quarterly"][-1]) if view.rows["quarterly"] else ""
    # A fourth quarter has no share count: its year carries the basis
    return [row for kind in SHORT for day, row in sorted(view.sec[kind].items())
            if end and fin.days_between(end, day) > fin.SAME_PERIOD_DAYS]


def one_basis(view):
    """The stored rows and SEC's newer periods are on one share basis (or there is nothing newer to follow)."""
    newer = newer_rows(view)
    if not newer:
        return True
    try:
        view.check_basis()
        for row in newer:
            view.check_shares([r for r in view.rows["quarterly"] if r["src"] == "sec"], deepcopy(row))
    except Held:
        return False
    return True


def rebased(document, view, events):
    """
    The file after build_financials.adjust_splits with these events, seen next to SEC's newer quarters: every row
    moves by one factor. Where a share issue keeps the split step from following older rows, the factor is that of the
    newest rows if it is exactly the splits the file did not know; else None.
    """
    sections = fin.read_sections(document)
    later = {kind: [deepcopy(p) for day, p in view.raw[kind].items()
                    if not sections[kind] or fin.days_between(actual_end(sections[kind][-1]), day) > fin.SAME_PERIOD_DAYS]
             for kind in SHORT}
    annual, quarterly = (sections[kind] + later[kind] for kind in ("annual", "quarterly"))
    counts = [(p, p["values"]["dilutedShares"]) for kind in ("annual", "quarterly") for p in sections[kind]
              if fin.shares_of(p)]
    sec_merge._implied_shares(annual, quarterly)
    sec_merge._adjust_splits(annual, quarterly, events)
    factors = [round(p["values"]["dilutedShares"] / count, 4) for p, count in counts]
    if not factors:
        return None
    if len(set(factors)) > 1:
        anchor = actual_end(view.rows["quarterly"][-1])
        unknown = [ratio for day, ratio in events if [day, ratio] not in view.events]
        if set(factors[-RECENT_COUNTS:]) != {round(math.prod(unknown), 4)} or any(
                day <= anchor for day, ratio in events if [day, ratio] not in view.events):
            return None
    if factors[-1] == 1:
        return {**deepcopy(document), "split": {**(document.get("split") or {}), "events": events}}
    return split_follow.scaled(document, events, factors[-1])


def stated_factor(view):
    """
    Last year's share count in SEC's next report over the stored one, when the stored rows of the last two years are on
    one basis: each its own report's count times one factor. → (factor, the net income is unchanged) or None
    """
    end = view.next_end()
    found = view.year_ago(end) if end else None
    if not found:
        return None
    kind, row, told = found
    moved = [(own := view.told(each, "dilutedShares", actual_end(old))) and old["values"]["dilutedShares"] / own
             for each, count in (("quarterly", BASIS_ROWS), ("annual", 2)) for old in view.stored[each][-count:]
             if old["values"].get("dilutedShares")]
    moved = [one for one in moved if one]
    if not moved or max(moved) >= SPLIT_RATIO * min(moved):
        return None
    income = view.told(kind, "netIncome", actual_end(row), end)
    return told / row["values"]["dilutedShares"], income is not None and income == row["values"].get("netIncome")


def whole(factor):
    return round(factor) if factor > 1 else 1 / round(1 / factor)


def split_of(stated, events, anchor):
    """The known split a stated factor is, else None."""
    known = fin.split_factors(events, anchor) if stated else ()
    return next((whole(one) if same_count(whole(one), one) else one for one in known if same_count(one, stated[0])), None)


def undated_split(stated, events, anchor):
    """A split no event source knows: a whole number to three decimals, and nothing else restated."""
    if not stated or not stated[1] or fin.split_factors(events, anchor):
        return None
    size = max(stated[0], 1 / stated[0])
    return whole(stated[0]) if round(size) > 1 and abs(size - round(size)) <= WHOLE_SPLIT else None


def on_one_basis(document, view, key, splits):
    """→ (document, view) with the stored rows moved over the splits SEC's newer quarters already carry, if proven."""
    if one_basis(view):
        return document, view
    checked, stated, anchor = False, stated_factor(view), actual_end(view.stored["quarterly"][-1])
    old = document.get("split") or {}

    def proven(events, factor, dated=True):
        events = [event for event in events if event not in (old.get("proven") or [])]
        if factor:
            moved = split_follow.scaled(document, events, factor)
            # A dated event for this split may arrive later: the file says it has followed it (fin.known_splits)
            through = view.report_day(view.next_end())
            moved["split"] = {**moved["split"], "carried": max(through, old.get("carried") or "")}
            if not dated:
                moved["split"]["proven"] = [*(old.get("proven") or []), [through, fin.clean_ratio(factor)]]
            candidate = View(moved, view.parsed, view.facts, checked)
            if candidate.states_basis(candidate.next_end()) and one_basis(candidate):
                return moved, candidate
        moved = rebased(document, view, events)
        candidate = moved and View(moved, view.parsed, view.facts, checked)
        return (moved, candidate) if moved and one_basis(candidate) else None

    events = view.events
    if found := proven(events, split_of(stated, events, anchor)):
        return found
    if splits is not None:
        try:
            events = fin.merge_events(events, fin.parse_splits(splits.fetch_chart(key)))
            checked = True
        except Exception:  # noqa: BLE001 - without Yahoo's split events SEC's own statement has to do
            pass
    if checked and (found := proven(events, split_of(stated, events, anchor))):
        return found
    return proven(events, undated_split(stated, events, anchor), dated=False) or (document, view)


# ---------------------------------------------------------------------------------------------
# Missing periods
# ---------------------------------------------------------------------------------------------
def later_receipt(view, kind, new, today):
    """The latest filing that reports the period's core figures together, e.g. as next year's comparatives."""
    def filings(name):
        tags = view.concepts(kind, new["end"], name)
        if len(tags) != 1 or tags[0] in sec_parse.CONTINUING_CONCEPTS:
            return set()
        return {(r["filed"], r["accn"], r["start"], r["form"])
                for r in records(view.facts, tags[0], name, kind, new["end"])
                if r["val"] == new["values"][name] and new["end"] <= (r.get("filed") or "") <= today
                and re.fullmatch(r"\d{10}-\d{2}-\d{6}", r.get("accn") or "")}

    core = [filings(name) for name in CORE if new["values"].get(name) is not None]
    common = set.intersection(*core) if core else set()
    if not common and bank.computed(new):
        bank.drop(new)
        common = filings("netIncome") if new["values"].get("netIncome") is not None else set()
    if new["values"].get("netIncome") is None or not common or not any(
            new["values"].get(name) is not None for name in SUPPORT):
        raise Held("filing-unverified")
    best = max(common)
    for name in fin.PER_SHARE_FIELDS:
        if new["values"].get(name) is not None and best not in filings(name):
            del new["values"][name]
    return dict(zip(("filed", "accession", "start", "form"), best, strict=True), cik=view.parsed.cik, end=new["end"])


def original_fourth(view, prior, end, fy, filer_fy):
    """
    The Q4 of a year that a later 10-K recast: the year as its own 10-K first reported it minus the nine months of the
    10-Q before it, both on the concept of the three stored quarters and adding up with them. → (row, columns, year)
    """
    quarters = prior[-3:]
    if [(row["fy"], row["fq"]) for row in quarters] != [(fy, 1), (fy, 2), (fy, 3)] or any(
            row["src"] != "sec" for row in quarters):
        raise Held("q4-unreconciled")
    gaap, third = view.facts["facts"]["us-gaap"], actual_end(quarters[2])

    def filed(tag, name, form, fp, day):
        return [r for r in ((gaap.get(tag) or {}).get("units") or {}).get(sec_parse.FIELD_UNITS[name]) or []
                if (r.get("end"), r.get("form"), r.get("fp"), r.get("fy")) == (day, form, fp, filer_fy)
                and fin.finite_number(r.get("val")) is not None and re.fullmatch(
                    r"\d{10}-\d{2}-\d{6}", r.get("accn") or "") and fin.parse_day(r.get("filed"))]

    def years(name, tag):
        return [r for r in filed(tag, name, "10-K", "FY", end) if fin.parse_day(r.get("start"))
                and STEP["annual"][0] <= fin.days_between(r["start"], end) <= STEP["annual"][1]]

    def tag_of(name):
        used = {tuple(view.concepts("quarterly", actual_end(row), name)) for row in quarters}
        return next(iter(used))[0] if len(used) == 1 and len(next(iter(used))) == 1 else None

    income = years("netIncome", tag_of("netIncome"))
    if len({(r["accn"], r["start"], r["val"]) for r in income}) != 1:
        raise Held("q4-unreconciled")
    ten_k = {"accession": income[0]["accn"], "filed": income[0]["filed"], "start": income[0]["start"], "end": end,
             "form": "10-K"}
    first = fin.days_between(ten_k["start"], actual_end(quarters[0]))
    if not STEP["quarterly"][0] <= first <= STEP["quarterly"][1]:
        raise Held("quarter-gap")
    new = fin.period(end, {}, "sec", {sec_parse.DERIVED: 1, "secEnd": end})
    new.update(fy=fy, fq=4)
    year = {"end": end, "fy": fy, "fq": None, "src": "sec", "values": {}, "extra": {}}
    for name in sec_parse.ADDITIVE_FIELDS:
        tag, parts = tag_of(name), [row["values"].get(name) for row in quarters]
        total = {r["val"] for r in years(name, tag) if (r["accn"], r["start"]) == (ten_k["accession"], ten_k["start"])}
        nine = {r["val"] for r in filed(tag, name, "10-Q", "Q3", third) if r.get("start") == ten_k["start"]}
        value = None
        if len(total) == len(nine) == 1 and None not in parts:
            total, nine = sec_parse._norm(tag, total.pop()), sec_parse._norm(tag, nine.pop())
            if abs(sum(parts) - nine) <= sec_parse.Q4_TOLERANCE * max(abs(nine), sum(abs(part) for part in parts)):
                value = total - nine
                year["values"][name] = total
        if value is None or append.recast(view.facts, [tag], name, ten_k) or (
                value < 0 and name in sec_parse.NON_NEGATIVE_FIELDS):
            if name in CORE and None not in parts and tag != bank.CONCEPT:
                raise Held("q4-unreconciled")
            continue
        new["values"][name] = fin.clean_value(value)
        if tag == bank.CONCEPT:
            new["extra"][bank.COLUMN] = tag
    for name in ("equity", "totalAssets", "cash"):
        values = {r["val"] for tag in view.concepts("annual", end, name) if tag == tag_of(name)
                  for r in filed(tag, name, "10-K", "FY", end) if r["accn"] == ten_k["accession"]}
        if len(values) == 1:
            new["values"][name] = values.pop()
    if new["values"].get("netIncome") is None or not any(new["values"].get(name) is not None for name in SUPPORT):
        raise Held("q4-unreconciled")
    if not any(day > end for day, _ in view.events):
        for name in fin.PER_SHARE_FIELDS:
            values = {r["val"] for tag in view.concepts("annual", end, name)[:1]
                      for r in years(name, tag) if r["accn"] == ten_k["accession"]}
            if len(values) == 1:
                year["values"][name] = values.pop()
    basis = {"accn": ten_k["accession"], "filed": ten_k["filed"], "start": ten_k["start"], "end": end,
             "asReported": True}
    return new, {"secFilingBasis": basis, "secRestatementIssues": ["quarterly-as-reported"]}, year


def chain(view, kind, first, last):
    """→ ({end: (fiscal label, end before it or None)}, anchors) of SEC's periods between two stored rows, or Held."""
    low, high = STEP[kind]
    start, stop = actual_end(first), actual_end(last)
    ends = sorted(end for end in {*view.raw[kind], *(view.raw["annual"] if kind == "quarterly" else ())}
                  if fin.days_between(start, end) >= low and fin.days_between(end, stop) >= low)
    if not ends:
        raise Held("quarter-gap")
    if any(type(row["fy"]) is not int or (kind == "quarterly" and row["fq"] not in (1, 2, 3, 4))
           for row in (first, last)):
        raise Held("period-label")
    labels, day = {}, start
    for end in ends:
        if not low <= fin.days_between(day, end) <= high:
            break
        labels[end], day = (next_label(kind, first, len(labels) + 1), day), end
    if low <= fin.days_between(day, stop) <= high:
        if next_label(kind, first, len(labels) + 1) != next_label(kind, last, 0):
            raise Held("period-label")
        return labels, (first, last)
    anchors, step, day = ((first,) if labels else ()), 0, stop
    for end in reversed([end for end in ends if end not in labels]):
        if not low <= fin.days_between(end, day) <= high:
            break
        step, day = step + 1, end
        labels[end] = next_label(kind, last, -step), None
    if not labels:
        raise Held("quarter-gap")
    return labels, (*anchors, *((last,) if step else ()))


def check_neighbour(view, kind, rows, row, after):
    """
    View.check_row; a fourth quarter SEC no longer supports because a later 10-K recast its year (the stored value is
    from the original) leaves the proof to the row behind it.
    """
    try:
        return view.check_row(kind, row)
    except Held:
        i = rows.index(row)
        j = i + 1 if row is after else i - 1
        end = actual_end(row)
        if row["fq"] != 4 or not 0 <= j < len(rows) or not any(append.year_recast(
                view.facts, view.concepts("annual", end, name), name, end) for name in CORE) or not (
                STEP[kind][0] <= abs(fin.days_between(actual_end(rows[j]), end)) <= STEP[kind][1]):
            raise
        return view.check_row(kind, rows[j])


def missing_periods(view, kind, today, defer_recent_q4=False):
    """→ ([(row, columns, issues, concepts)], {(end, end) of the stored neighbours: why nothing could be proven})."""
    rows, inserted, reasons = view.rows[kind], [], {}
    for first, last in zip(rows, rows[1:], strict=False):
        if fin.days_between(actual_end(first), actual_end(last)) <= STEP[kind][1]:
            continue
        hole = first["end"], last["end"]
        try:
            labels, anchors = chain(view, kind, first, last)
            current = all([check_neighbour(view, kind, rows, row, last) for row in anchors])
        except Held as held:
            reasons[hole] = held.args[0]
            continue
        for end, (label, before) in sorted(labels.items()):
            if defer_recent_q4 and kind == "quarterly" and end >= FILING_LIST_FROM and (label[1] == 4 or end < RECENT_FROM):
                # The scheduled source lane checks the actual 10-K before any YTD fallback.
                # Leave the hole intact, particularly its EPS; the filing-index ledger owns the verdict.
                reasons[hole] = "original-needed"
                continue
            known = sorted([*rows, *(row for row, *_ in inserted)], key=lambda row: row["end"])
            try:
                if any((row["fy"], row["fq"]) == label for row in known):
                    raise Held("period-label")
                anchor = first if first in anchors else last
                inserted.append(prove_period(view, kind, end, label, before, known, anchor, current, today))
            except Held as held:
                reasons[hole] = held.args[0]
    return inserted, reasons


def prove_period(view, kind, end, label, before, known, anchor, current, today):
    fy, fq = label
    filer_fy = fy + append.filer_year_offset(view.facts, view.parsed, anchor)
    prior = [row for row in known if row["end"] < end]
    # The rows on the side of the neighbour that was verified, nearest last
    near = prior if anchor["end"] < end else sorted((row for row in known if row["end"] > end),
                                                    key=lambda row: row["end"], reverse=True)
    concepts, issues = view.parsed.period_concepts.get((kind, end), {}), set(view.parsed.period_issues.get((kind, end), ()))
    columns, year = {}, None
    if kind == "quarterly" and (fq == 4) != (end in view.raw["annual"]):
        raise Held("period-label")
    if fq == 4:
        try:
            if end not in view.raw["quarterly"]:
                raise Held("q4-unreconciled")
            new, year = deepcopy(view.raw["quarterly"][end]), deepcopy(view.raw["annual"][end])
            new.update(fy=fy, fq=4)
            append.fourth_quarter(view.facts, view.parsed, prior, new, {**year, "fy": fy, "fq": None}, fy, filer_fy, today)
            years = [row for row in view.rows["annual"] if row["fy"] == fy]
            view.rebase("quarterly", new)
        except Held as held:
            if held.args[0] == "quarter-gap":
                raise
            new, columns, year = original_fourth(view, prior, end, fy, filer_fy)
            years, issues = [year], {fin.Q4_ISSUE}
            concepts = {name: view.concepts("quarterly", actual_end(prior[-1]), name) for name in new["values"]}
        if fin.fill_q4_eps(years, [*prior[-3:], new]):
            issues.add(fin.Q4_ISSUE)
    else:
        new = deepcopy(view.raw[kind][end])
        new.update(fy=fy, fq=fq)
        append.check_scope(near, kind, new, view.parsed)
        try:
            receipt = append.filed_receipt(view.facts, view.parsed, kind, new, filer_fy, fq, today, any_year=True)
        except Held:
            # A figure restated since: SEC's current one belongs next to rows that are SEC's current ones too
            if not current:
                raise
            new = {**deepcopy(view.raw[kind][end]), "fy": fy, "fq": fq}
            append.check_scope(near, kind, new, view.parsed)
            receipt = later_receipt(view, kind, new, today)
        if before and fin.days_between(before, receipt["start"]) != 1:
            raise Held("period-label")
        view.rebase(kind, new)
        moved = True
        try:
            moved = view.settle(kind, view.rows[kind], new)
            view.check_shares(near, new)
        except Held:
            if not moved:
                raise
            for name in fin.PER_SHARE_FIELDS:       # next to stored figures from before the split
                new["values"].pop(name, None)
        if any(new["values"].get(name) is not None for name in EPS):
            columns["epsFiling"] = receipt
    return new, {**columns, "fy": fy, **({"fq": fq} if kind == "quarterly" else {})}, issues, concepts


def later_years(view, kind, today):
    """Years after the last stored annual row that their own 10-K proves (a year left out beside its Q4)."""
    rows, added = view.rows["annual"], []
    while rows:
        last = [*rows, *(row for row, *_ in added)][-1]
        end = next((end for end in sorted(view.raw["annual"])
                    if STEP["annual"][0] <= fin.days_between(actual_end(last), end) <= STEP["annual"][1]), None)
        if end is None or last["src"] != "sec" or type(last["fy"]) is not int:
            break
        try:
            current = view.check_row("annual", last) if not added else True
            added.append(prove_period(view, "annual", end, next_label("annual", last), actual_end(last),
                                      [*rows, *(row for row, *_ in added)], last, current, today))
        except Held:
            break
    return added


def earlier_periods(document, view, key, splits):
    """
    Put SEC's periods from before the first stored one in front (sec_older_periods), in place → issues, or None. Rows put
    there without a proven share basis (fin.BASIS_UNPROVEN) get their per-share figures once a split explains it.
    """
    known_rows = {kind: {row["end"] for row in view.stored[kind] if row["extra"].get(fin.BASIS_UNPROVEN)} for kind in SHORT}
    start = earlier.without(document, known_rows) if any(known_rows.values()) else document
    if start is not document:
        view = View(start, view.parsed, view.facts, view.split_checked)
    found = {kind: earlier.older_rows(view, kind) for kind in SHORT}
    if not all(sound for rows, sound in found.values() if rows) and splits is not None:
        try:
            events = fin.merge_events(view.events, fin.parse_splits(splits.fetch_chart(key)))
        except Exception:  # noqa: BLE001 - without Yahoo's split events the per-share figures wait
            events = view.events
        split = {**(document.get("split") or {}), "events": events}
        moved = {kind: earlier.older_rows(View({**start, "split": split}, view.parsed, view.facts, True), kind) for kind in SHORT}
        if all(sound for rows, sound in moved.values() if rows):
            found, document["split"] = moved, split
    earlier.reconciled([*found["annual"][0], *view.rows["annual"]], found["quarterly"][0])
    issues, known, changed = set(), document.setdefault("secConcepts", {}), False
    for kind, (rows, sound) in found.items():
        for row in rows:
            if row["end"] not in known_rows[kind]:
                insert_row(document, kind, row, {"fy": row["fy"], **({"fq": row["fq"]} if kind == "quarterly" else {})})
            elif not sound or not earlier.complete(document[kind], row):
                continue
            changed = True
            issues |= view.parsed.period_issues.get((kind, row["end"]), set())
            for name in row["values"]:
                known[name] = sorted({*(known.get(name) or []), *view.concepts(kind, row["end"], name)})
    return issues if changed else None


def insert_row(document, kind, row, columns):
    """One period into its place; every column gets a cell and no stored cell changes."""
    series = document[kind]
    count = len(series["end"])
    at = sum(end < row["end"] for end in series["end"])
    values = series["values"]
    for name in set(values) | set(row["values"]):
        values.setdefault(name, [None] * count).insert(at, row["values"].get(name))
    columns = {**row["extra"], "end": row["end"], "src": "sec", **columns}
    for name in columns:
        series.setdefault(name, ["yahoo" if name == "src" else None] * count)
    for name, column in series.items():
        if isinstance(column, list) and len(column) == count:
            column.insert(at, columns.get(name))


# ---------------------------------------------------------------------------------------------
# Empty cells
# ---------------------------------------------------------------------------------------------
def continues(view, kind, i, name):
    """The stored values of the field around the cell are SEC's, reported under the concept the cell would take."""
    rows, stored = view.rows[kind], view.stored[kind]
    concept = view.concepts(kind, actual_end(rows[i]), name)
    if not any(row["values"].get(name) is not None for row in stored):
        return name not in CORE
    agreed = 0
    for side in (range(i - 1, max(-1, i - 1 - NEAR_ROWS), -1), range(i + 1, min(len(rows), i + 1 + NEAR_ROWS))):
        j = next((j for j in side if stored[j]["values"].get(name) is not None
                  and name not in (stored[j]["extra"].get(line_totals.COLUMN) or {})), None)
        end = actual_end(rows[j]) if j is not None else None
        value = view.sec[kind][end]["values"].get(name) if end in view.sec[kind] else None
        if value is None:
            continue
        if (fin.relative_change(stored[j]["values"][name], value) > fin.RESTATE_TOLERANCE
                or view.concepts(kind, end, name) != concept):
            return False
        agreed += 1
    return agreed > 0


def other_eps(view, kind, item, end, name, today):
    """The missing one of the two EPS, filed for the period, when the stored one is SEC's; else None."""
    other = EPS[1 - EPS.index(name)]
    raw, filed = view.raw[kind][end]["values"], view.sec[kind][end]["values"]
    ours, income = item["values"].get(other), filed.get("netIncome")
    value = filed.get(name)
    if item["extra"].get(fin.BASIS_UNPROVEN) or ours is None or value is None or filed.get(other) is None or abs(ours - filed[other]) >= coverage().SAME_CENT:
        return None
    # BH: only the basic one was restated for its new share classes, so no filing states both
    both = [[r for tag in view.concepts(kind, end, each) for r in records(view.facts, tag, each, kind, end)] for each in EPS]
    basic, diluted = ({r["accn"] for r in rows if r["val"] == raw[each]} for each, rows in zip(EPS, both, strict=True))
    if not basic & diluted and any(len({r["val"] for r in rows}) > 1 for rows in both):
        return None
    basic, diluted = (value, ours) if name == "epsBasic" else (ours, value)
    if not income or (value and (value > 0) != (income > 0)) or basic * (1 if income > 0 else -1) + coverage().SAME_CENT < abs(diluted):
        return None
    if kind == "quarterly" and end in view.raw["annual"]:
        return None
    receipt = eps_gaps._filing(view.facts, view.concepts(kind, end, name), kind, end, raw[name], today)
    return (value, receipt) if receipt else None


def fill_cells(document, view, today):
    """Fill the empty cells of stored rows in place → ([(kind, end, fields)], issues, {(kind, end): why a row was left})."""
    filled, issues, held = [], set(), {}
    for kind in SHORT:
        series, count = document[kind], len(view.stored[kind])
        for i, (item, row) in enumerate(zip(view.stored[kind], view.rows[kind], strict=True)):
            end = actual_end(row)
            filed = view.sec[kind].get(end)
            names = [name for name in (*coverage().MONEY, *EPS) if filed and filed["values"].get(name) is not None
                     and item["values"].get(name) is None and not fin.refuted(document, kind, item["end"], name, filed["values"][name])]
            if not names:
                continue
            if any(item["extra"].get(name) for name in coverage().PROTECTED):
                held[kind, item["end"]] = "reviewed-row"
                continue
            try:
                same = row["src"] == "sec" and view.check_row(kind, row if item["src"] != "sec" else item)
            except Held:
                fourth = kind == "quarterly" and end in view.sec["annual"]
                same = (row["src"] == "sec" and item["values"].get("netIncome") is None
                        and coverage().contradiction(item, filed, fourth) is None)
            if not same:
                # The two lines of a bank need the same income statement, not the share count or cash flow it had then
                income = item["values"].get("netIncome")
                if row["src"] != "sec" or "revenue" not in names or not bank.computed(filed) or income is None \
                        or fin.relative_change(income, filed["values"].get("netIncome") or 0) > sec_parse.RESTATED_MIN_CHANGE:
                    held[kind, item["end"]] = "conflict"
                    continue
                names = ["revenue"]
            taken = {}
            for name in names:
                if name in EPS:
                    found = other_eps(view, kind, item, end, name, today)
                    if found:
                        taken[name] = found[0]
                        if not (item["extra"].get("epsFiling")):
                            series.setdefault("epsFiling", [None] * count)[i] = found[1]
                elif name == "revenue" and bank.computed(filed):
                    # A fourth quarter is already proven against its nine months, on the sum (sec_parse)
                    if bank.fits(kind, view.stored, i, view.parsed.bank_revenue):
                        taken[name] = filed["values"][name]
                        series.setdefault(bank.COLUMN, [None] * count)[i] = bank.CONCEPT
                elif not view.unlike_year(kind, i, name) and continues(view, kind, i, name):
                    taken[name] = filed["values"][name]
            taken = {k:v for k,v in taken.items() if not fin.refuted(document, kind, item["end"], k, v)}
            if not taken:
                continue
            known = document.setdefault("secConcepts", {})
            for name, value in taken.items():
                series["values"].setdefault(name, [None] * count)[i] = value
                known[name] = sorted({*(known.get(name) or []), *view.concepts(kind, end, name)})
            if item["src"] != "sec":
                series.setdefault("fieldSrc", [None] * count)[i] = {**(item["extra"].get("fieldSrc") or {}),
                                                                   **dict.fromkeys(taken, "sec")}
                if not item["extra"].get("secEnd"):
                    series.setdefault("secEnd", [None] * count)[i] = end
            if filed["extra"].get(sec_parse.DERIVED) and kind == "quarterly":
                series.setdefault(sec_parse.DERIVED, [None] * count)[i] = 1
            issues |= view.parsed.period_issues.get((kind, end), set()) & {"debt-approx", "q4-derived", "capex-sign"}
            filled.append((kind, item["end"], sorted(taken)))
    return filled, issues, held


def fill_fourth_eps(document, view):
    """build_financials.fill_q4_eps with Yahoo rows that are proven SEC's as inputs → [(end, field)] filled in place."""
    rows = deepcopy(view.rows)
    for item, row in zip(view.stored["quarterly"], rows["quarterly"], strict=True):
        if row["fq"] == 4 and item["src"] != "sec":
            row["src"] = "yahoo"        # an input only
    filled = fin.fill_q4_eps(rows["annual"], rows["quarterly"])
    series = document["quarterly"]
    count = len(series["end"])
    by_end = {row["end"]: (i, row) for i, row in enumerate(rows["quarterly"])}
    for end, name in filled:
        i, row = by_end[end]
        series["values"].setdefault(name, [None] * count)[i] = row["values"][name]
        series.setdefault(fin.DERIVED_COLUMN, [None] * count)[i] = 1
    return filled


# ---------------------------------------------------------------------------------------------
# What is left
# ---------------------------------------------------------------------------------------------
def tagged(facts, tags):
    return any(points for tag in tags for points in ((facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}).values())


def tags_of(name):
    return [tag for tag, _ in sec_parse.CONCEPTS[name] if tag not in sec_parse.ARBITER_ONLY_CONCEPTS]


def field_code(view, kind, name, row=None):
    """Why SEC gives no value for one cell (row) or for the whole recent column."""
    tags = tags_of(name)
    if not tagged(view.facts, tags):
        return "components-only" if name == "revenue" and tagged(view.facts, BANK_PARTS) else "no-concept"
    if row is None:
        return "scope-changed" if any(p["values"].get(name) is not None and not (
            name == "revenue" and bank.computed(p)) for _, p in sorted(
            view.sec[kind].items())[-WINDOW[kind]:]) else "not-reported"
    if name in EPS and row["fq"] == 4:
        return "q4-eps-underivable"
    end = actual_end(row)
    longer = [r for tag in tags for r in ((view.facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}).get(
        sec_parse.FIELD_UNITS[name]) or [] if r.get("end") == end and r.get("start")]
    return "not-derivable" if name in sec_parse.ADDITIVE_FIELDS and longer else "not-reported"


def gap_codes(document, view, holes, held):
    """{target: code} of the gaps left in the healed file (codes: build_financials.SEC_GAPS_*)."""
    rows = {(kind, item["end"]): (at, view.rows[kind][at], item) for kind in SHORT
            for at, item in enumerate(view.stored[kind])}
    newest = max((*view.raw["quarterly"], *view.raw["annual"]), default="")
    kinds = {short: kind for kind, short in SHORT.items()}
    transition = {r["end"] for tag in ("NetIncomeLoss", "ProfitLoss") for points in (
        (view.facts["facts"]["us-gaap"].get(tag) or {}).get("units") or {}).values()
        for r in points if r.get("form") in ("10-KT", "10-KT/A", "10-QT", "10-QT/A") and fin.parse_day(r.get("end"))}
    ends = sorted(view.raw["annual"])
    # A fiscal-year change leaves two year ends that are not whole years apart
    changes = [(a, b) for a, b in zip(ends, ends[1:], strict=False)
               if not any(abs(fin.days_between(a, b) - 365.25 * n) <= 15 for n in range(1, 30))]
    codes = {}
    for target in gaps(document):
        short, _, rest = target.partition(":")
        if short == "d":
            codes[target] = "duplicate-quarter"
            continue
        kind = kinds[short]
        if "/" in rest:
            older, newer = rest.split("/")
            reason = holes.get((older, newer) if kind == "quarterly" else (kind, older, newer))
            if any(older < day <= newer for day in transition) or any(a < newer and older < b for a, b in changes):
                codes[target] = "calendar-change"
            elif reason in (None, "quarter-gap"):
                codes[target] = ("not-filed-yet" if newest <= older else "filing-list-pending" if awaits_filing_list(target)
                                 else "unproven" if short == "q" else "no-filed-period")
            else:
                codes[target] = CODE_OF.get(reason, "conflict")
            continue
        end, _, name = rest.partition(":")
        if end == "*":
            codes[target] = field_code(view, kind, name)
            continue
        at, row, item = rows[kind, end]
        filed = view.sec[kind].get(actual_end(row)) or (
            coverage().sec_row(list(view.sec[kind].values()), item, kind) if item["src"] == "yahoo" else None)
        if name in EPS and item["extra"].get(fin.BASIS_UNPROVEN):
            codes[target] = "share-basis"
        elif filed is None:
            codes[target] = "not-filed-yet" if actual_end(row) > newest else "no-filed-period"
        elif name == "revenue" and bank.computed(filed):
            codes[target] = held.get((kind, end)) or "components-only"     # the stored revenue has another definition
        elif filed["values"].get(name) is None:
            codes[target] = (view.unlike_year(kind, at, name) if tagged(view.facts, tags_of(name)) else None
                             ) or field_code(view, kind, name, row)
        else:
            codes[target] = held.get((kind, end)) or (
                "conflict" if row["src"] != "sec" else view.unlike_year(kind, at, name)
                or ("unproven" if name in EPS else "scope-changed"))
    return codes


# ---------------------------------------------------------------------------------------------
# One file
# ---------------------------------------------------------------------------------------------
def restated(document, view, now):
    """The seeder's audited restatement (sec_restatements) of the stored years SEC recast; None without one."""
    reference = sec_merge.reference_from_document(document)
    selected = sec_parse.extract_periods(view.facts, reference, prefer_latest_filing=True, current=document)
    if not selected.restatement_revisions:
        return None
    updated, _ = sec_merge.merge_into_document(document, selected, document["symbol"], now)
    if updated is None or fin.same_content(document, updated):
        return None
    audited = {(r.get("period"), r["end"], r.get("field"), r.get("new"))
               for r in updated["quality"].get("revisions") or [] if r.get("kind") == "restated"}
    for kind in SHORT:
        ends = document[kind]["end"]
        if updated[kind]["end"] != ends:
            return None
        added = [set(cell or ()) for cell in document[kind].get(line_totals.COLUMN) or [None] * len(ends)]
        for name, column in document[kind]["values"].items():
            after = updated[kind]["values"].get(name) or [None] * len(ends)
            # A total added up here is in no SEC column: it is added up again from the new version
            if any(old is not None and old != new and (kind, end, name, new) not in audited
                   and not (new is None and name in own)
                   for end, old, new, own in zip(ends, column, after, added, strict=True)):
                return None         # the merge would change a figure no restatement explains
    return updated


def kept(before, after):
    """Every stored period, value and note is still there; only empty cells and new periods were added."""
    for kind in SHORT:
        old, new = before.get(kind) or {}, after.get(kind) or {}
        count, at = len(old.get("end") or []), {end: i for i, end in enumerate(new.get("end") or [])}
        if any(end not in at for end in old.get("end") or []):
            return False
        for source, target in ((old.get("values") or {}, new.get("values") or {}), (old, new)):
            for name, column in source.items():
                if name in ("values", "fieldSrc", fin.BASIS_UNPROVEN):
                    continue
                if not isinstance(column, list) or len(column) != count:
                    if target.get(name) != column:
                        return False
                elif any(value is not None and (target.get(name) or {})[at[end]] != (
                        # a note on added-up totals may get another field
                        value if name != line_totals.COLUMN else {**(target[name][at[end]] or {}), **value})
                         for end, value in zip(old["end"], column, strict=True)):
                    return False
    return True


def heal(document, key, cik, facts, now, splits=None, *, exhibit=None, defer_recent_q4=False):
    """
    → (updated document or None, why it is still not at SEC's newest quarter or None, {gap target: code}).

    splits: a sec_client.SplitChecker, asked for Yahoo's split events only when SEC's newer share counts jump.
    """
    def whole(code):
        return dict.fromkeys(gaps(document), code)

    if not eligible(document, key):
        return None, "unsupported-basis", whole("unsupported-basis")
    original = document
    copies = [entry for entry in duplicate_quarters(document) if entry["approved"]]
    if copies:
        document = cleaned(document, copies)

    def result(reason, codes):
        if document == original:
            return None, reason, codes
        return {**document, "generatedAt": now.isoformat().replace("+00:00", "Z")}, reason, codes

    if not facts:
        return result("no-company-facts", whole("no-company-facts"))
    filed, reference = facts, sec_merge.reference_from_document(document)
    facts = with_lost_years(filed)
    parsed = sec_parse.extract_periods(facts, reference)
    if parsed.cik != cik:
        return result("identity-mismatch", whole("identity-mismatch"))
    facts, parsed = earlier.on_stored_definition(document, facts, parsed, reference)
    if "foreign-filer" not in parsed.issues:
        debt = sec_total_debt.Debts(filed)
        if corrected := sec_total_debt.repair_document(document, debt, cik, now.date().isoformat()):
            document = corrected
            coverage().regrade(document, set())
    if parsed.skip or "foreign-filer" in parsed.issues:
        reason = "short-history" if parsed.skip == "short-history" else "unsupported-basis"
        return result(reason, whole(reason))
    today = now.date()
    parsed = on_stored_revenue(document, parsed, facts, reference or {})
    # What was added only fills blanks: a stored profit is judged by what the company itself files as net income
    filed = sec_parent_income.with_parent_income(filed[OWN]) if OWN in filed else filed
    own = parsed if facts is filed or not sec_parent_income.mixed(document) else sec_parse.extract_periods(filed, reference)
    before_corrections = document
    if not own.skip and (corrected := sec_parent_income.repair_document(document, own, filed, today.isoformat(), exhibit)):
        document = corrected
    if corrected := sec_restatements.reconcile_revenue(document, filed, today.isoformat()):
        document = corrected
    if corrected := sec_bank_correction.repair_document(document, parsed, today.isoformat()):
        document = corrected
    if document is not before_corrections:
        coverage().regrade(document, set())

    document, view = on_one_basis(document, View(document, parsed, facts), key, splits)
    updated, reason = append.append_quarters(document, key, cik, facts, now, view)
    document = updated or document
    if "restated" in view.left_out:
        document = restated(document, view, now) or document
    # Check the stored quarters before gap filling can supply a missing input. Only the current
    # issuer's filings may establish the two original accessions, never stitched predecessors.
    if corrected := sec_q4_repair.repair_document(document, filed, today.isoformat()):
        document = corrected
        coverage().regrade(document, {fin.Q4_ISSUE})
    base, checked = document, view.split_checked
    document, holes, healed, issues = deepcopy(document), {}, False, set()
    for kind in ("annual", "quarterly"):        # a year first: its Q4 EPS needs it
        view = View(document, parsed, facts, checked)
        inserted, reasons = missing_periods(view, kind, today.isoformat(), defer_recent_q4)
        holes |= {pair if kind == "quarterly" else (kind, *pair): why for pair, why in reasons.items()}
        if kind == "annual":
            inserted += later_years(view, kind, today.isoformat())
        for row, columns, found, concepts in inserted:
            insert_row(document, kind, row, columns)
            issues |= found
            known = document.setdefault("secConcepts", {})
            for name, tags in concepts.items():
                if row["values"].get(name) is not None:
                    known[name] = sorted({*(known.get(name) or []), *tags})
        healed = healed or bool(inserted)
    history = earlier_periods(document, View(document, parsed, facts, checked), key, splits)
    issues |= history or set()
    # A rejected Yahoo quarter must not be partially upgraded by the later cell passes.
    hold_tail = bool(reason and (document["quarterly"].get("src") or [None])[-1] == "yahoo")

    def cell_view():
        candidate = View(document, parsed, facts, checked)
        if hold_tail:
            candidate.rows["quarterly"][-1] = candidate.stored["quarterly"][-1]
        return candidate

    filled, step = False, True
    while step:             # a filled cell is the proven neighbour of the next one
        step, found, held = fill_cells(document, cell_view(), today)
        filled, issues = filled or bool(step), issues | found
    lone, _ = eps_gaps.fill(document, key, cik, facts, now, parsed, hold_tail=hold_tail)
    document = lone or document
    totals, step = False, True
    while step:             # a quarter of the cash flow needs the ones before it
        step = line_totals.fill(document, cell_view(), today, coverage().PROTECTED)
        totals = totals or bool(step)
    fourth = fill_fourth_eps(document, View(document, parsed, facts, checked))
    if fourth:
        issues.add(fin.Q4_ISSUE)
    if healed or history is not None or filled or lone or totals or fourth:
        coverage().regrade(document, issues)
        if not kept(base, document):
            raise ValueError(f"{key}: healing would change a stored value")
    else:
        document = base
    codes = gap_codes(document, View(document, parsed, facts, checked), holes, held)
    fin.read_sections(document)
    return result(reason, codes)
