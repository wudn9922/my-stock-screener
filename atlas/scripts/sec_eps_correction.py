"""
Stored US per-share values that SEC's own filings prove wrong for that very period: another share class, the wrong sign
or an old version, and values left on a share basis that the rest of the file no longer has.

companyfacts knows no classes, and Yahoo's split list has spin-offs in it and lacks some splits, so a file can hold such
values for years. Next to the per-class facts (sec_class_eps) these rules tell, each from the same net income:
- split-missed: the value is the one SEC received before a split (PAGP, COKE); the later report of the period, or the
  filed value over the split ratio, takes its place. The split itself must show in the reports: the same periods and
  net income with EPS in its ratio. A split nobody lists is learned that way (UA's and CWEN's new classes).
- split-twice: the value was divided by a split ratio although its report already had it on the new basis (ISRG 2020).
- no-split: the value was divided by the ratio of an event that left the shares as they were (DELL's spin-off).
- other-class, sign, restated: the listed class has another EPS, in every filing with the row's net income.
- share-count: the count is one of a small class (FOUR): with the EPS of any class it gives a fraction of the net income.
Nothing is computed from net income and shares, and what no filing proves stays. Old values are in quality.revisions.
"""
from copy import deepcopy
from math import log, prod

import build_financials as fin
import sec_class_eps as classes
from sec_class_eps import CLEAR, EPS, EXACT, KINDS, MIN_MATCHES, SMALL, SPLIT_LAG, same

KIND, COUNT_KIND = "eps-class", "share-count"
SHARES = "dilutedShares"
SHARE_TAG = "WeightedAverageNumberOfDilutedSharesOutstanding"
DAYS = {"1": (80, 100), "4": (350, 380)}
PART = 0.1                      # a count that explains less of the net income belongs to a small class only
AROUND_DAYS = 370
ANY = float("inf")
LATE_DAYS = 14                  # a report this soon after a split can still be on the old basis
ONE_SPLIT = 0.05                # 1:49 read from rounded EPS is the listed 1:50 (STI)
CLOSE = 0.15                    # no split is this small
UNITS = (1000, 10 ** 6)         # EPS tagged in thousands or millions (ICE, BBSI), no split
BELONGS = 0.1                   # EPS x shares this near the net income: the count is on the basis of this EPS


def plain_filings(facts):
    """The companyfacts EPS, net income and share counts as sec_class_eps filings: {accession: {..., shares: {key: n}}}."""
    gaap, found = ((facts or {}).get("facts") or {}).get("us-gaap") or {}, {}
    tags = {**{tag: "eps" for tag, (_, _, kind) in classes.TAGS.items() if kind == "total"},
            **{tag: "ni" for tag in classes.INCOMES}, SHARE_TAG: "shares"}
    for tag, what in tags.items():
        for unit, records in ((gaap.get(tag) or {}).get("units") or {}).items():
            if unit != {"eps": "USD/shares", "ni": "USD", "shares": "shares"}[what]:
                continue
            for record in records:
                start, end, filed = (record.get(name) for name in ("start", "end", "filed"))
                if not (start and end and filed and record.get("accn")) or record.get("form") not in classes.FORMS:
                    continue
                days = fin.days_between(start, end)
                quarters = next((q for q, (low, high) in DAYS.items() if low <= days <= high), None)
                if quarters is None:
                    continue
                key, value = quarters + classes.month_end(end), record["val"]
                filing = found.setdefault(record["accn"], {"form": record.get("form"), "filed": filed, "ni": {},
                                                           "eps": {"": {}}, "shares": {}})
                if what == "eps":
                    filing["eps"][""][classes.TAGS[tag][0] + key] = value
                elif what == "shares":
                    filing["shares"][key] = value
                elif value not in filing["ni"].setdefault(key, []):
                    filing["ni"][key].append(value)
    return found


def merged(filings, plain):
    result = {name: {**filing, "shares": {}} for name, filing in filings.items()}
    for name, other in plain.items():
        ours = result.get(name)
        if ours is None:
            result[name] = other
            continue
        eps = {**ours["eps"], "": {**other["eps"][""], **(ours["eps"].get("") or {})}}
        incomes = {key: list(dict.fromkeys([*(ours["ni"].get(key) or ()), *(other["ni"].get(key) or ())]))
                   for key in {*ours["ni"], *other["ni"]}}
        result[name] = {**ours, "eps": eps, "ni": incomes, "shares": other["shares"]}
    return result


def near(a, b, limit):
    return a * b > 0 and abs(log(a / b)) <= limit


def moved_by(old, ratio, new):
    """Whether an EPS filed before a split is the one filed after it: both are rounded to the cent, a reverse split scales that up."""
    return same(round(old / ratio, 4), new) or near(old / ratio, new, CLOSE) and abs(old / ratio - new) <= classes.CENT * (1 + 1 / ratio)


class Evidence:
    """Every EPS SEC received for one stored file, with and without a class."""

    def __init__(self, document, filings, plain, cover, tickers, single_line, proven):
        self.statement = classes.Statement(document)
        events = self.statement.events          # Yahoo lists some splits twice, days apart (CENN 2023-12-01 and 12-08)
        self.statement.events = [event for i, event in enumerate(events) if not i or event[1] != events[i - 1][1]
                                 or fin.days_between(events[i - 1][0], event[0]) > LATE_DAYS]
        self.issuer = classes.Issuer(self.statement, merged(filings, plain), cover, tickers, single_line, proven)
        self.filings = self.issuer.filings
        self.proofs = self.issuer.proofs()
        self.unclear, self.open, self.agreeing = [], set(), {}
        rows = {(row["kind"], row["end"]): row["values"] for row in self.statement.rows.values()}
        self.corrected = {(item["period"], item["end"], item["field"]) for item in          # and not rebuilt since
                          (document.get("quality") or {}).get("revisions") or () if item.get("kind") == KIND
                          and rows.get((item["period"], item["end"]), {}).get(item["field"]) == item["new"]}
        cover = [member for member, (how, _) in self.proofs.items() if how == "cover" and member]
        self.listed = [member for member in self.proofs if member and (member in cover or any(
            self.issuer.side_by_side(member, other) for other in cover))]       # NRC's class A became its common stock
        self.plain = plain
        self.issuer.learned = [[day, ratio] for day, ratio in self.issuer.learned if self.same_ratio(day, ratio) and not any(
            near(ratio, theirs, ONE_SPLIT) and abs(fin.days_between(listed, day)) <= AROUND_DAYS and not self.twice(listed, day, ratio)
            for listed, theirs in self.issuer.events if [listed, theirs] not in self.issuer.learned)]       # FTLF: a report and its amendment
        self.issuer.events = [event for event in self.issuer.events if event in self.statement.events or event in self.issuer.learned]
        self.false = [event for event in self.statement.events if self.issuer.no_split(*event) and self.kept_since(
            event[0], classes.days_before(event[0], -LATE_DAYS)) and not self.window(*event)[0]]
        listed = [event for event in self.statement.events if event not in self.false and (event in self.issuer.events or not any(
            near(event[1], ratio, ONE_SPLIT) and abs(fin.days_between(event[0], day)) <= AROUND_DAYS for day, ratio in self.issuer.learned))]
        learned = []
        for lo, hi, ratio in sorted((*self.window(day, ratio), ratio) for day, ratio in self.issuer.learned if self.window(day, ratio)[0]):
            if learned and learned[-1][2] == ratio and lo <= learned[-1][1] and not self.twice(learned[-1][0], hi, ratio):
                learned[-1] = (learned[-1][0], hi, ratio)       # two pairs of reports around one split (SHOO 2018)
            else:
                learned.append((lo, hi, ratio))
        learned += [event for event in self.unlisted() if not any(
            event[0] < hi and lo < event[1] for lo, hi, _ in learned) and not any(event[0] < day <= event[1] for day, _ in listed)]
        # (last day before, first day after, ratio, whether reports from both sides show it)
        self.events = sorted([*((day, day, ratio, self.window(day, ratio)[0] is not None) for day, ratio in listed),
                              *((lo, hi, ratio, True) for lo, hi, ratio in learned)], key=lambda event: event[1])
        self.odd = self.jumps()

    def income(self, key):
        return self.statement.rows[key]["values"].get("netIncome")

    def agrees(self, accession, key, limit=EXACT):
        ours = self.income(key)
        return bool(ours) and any(fin.relative_change(ours, value) <= limit for value in self.filings[accession]["ni"].get(key) or ())

    def versions(self, cell, members, limit=EXACT):
        """[(filed, accession, member, value, tag)] of the filings with the row's net income, oldest first."""
        if (key := (cell[1], limit)) not in self.agreeing:
            self.agreeing[key] = [accession for accession in self.filings if self.agrees(accession, *key)]
        return sorted((filing["filed"], accession, member, *filing["members"][member][cell])
                      for accession in self.agreeing[key] for filing in (self.filings[accession],)
                      for member in members if cell in (filing["members"].get(member) or {}))

    def class_side_by_side(self, cell, accession, value):
        """Whether the filing shows this EPS for the period, but under another class (or without one)."""
        return any(same(abs(other), abs(value)) for member, cells in self.filings[accession]["members"].items()
                   if member not in self.listed for (_, key), (other, _) in cells.items() if key == cell[1])

    def unlisted(self):
        """[(last filing before, first after, ratio)] of a split that only the listed class shows: its filings give
        the stored periods, with the same net income, in one ratio."""
        shows = {}
        for cell, ours in self.statement.known.items():
            before = [day for day, _, _, value, _ in self.versions(cell, [""]) if same(value, ours)]
            for filed, accession, _, value, _ in self.versions(cell, self.listed)[:1]:
                before = [day for day in before if day < filed]
                if not before or min(abs(ours), abs(value)) < CLEAR / 2 or ours * value <= 0 \
                        or self.class_side_by_side(cell, accession, ours):
                    continue
                for ratio in classes.SPLITS:
                    if abs(ours / ratio - value) <= classes.CENT * (1 + 1 / ratio):
                        shows.setdefault(ratio, {})[abs(ours)] = (max(before), filed)
        ratio = max(shows, key=lambda one: len(shows[one]), default=None)
        if ratio is None or len(shows[ratio]) < MIN_MATCHES or self.kept_since(*(edge(day[i] for day in shows[ratio].values())
                                                                                for i, edge in enumerate((max, min)))):
            return []
        return [(max(day for day, _ in shows[ratio].values()), min(day for _, day in shows[ratio].values()), ratio)]

    def kept_since(self, before, after):
        """Whether one EPS is the same in filings from both sides."""
        return before >= after or any(
            cells[cell][0] == value for one in self.filings.values() if one["filed"] <= before
            for other in self.filings.values() if other["filed"] >= after
            for member, cells in other["members"].items() for cell, (value, _) in (one["members"].get(member) or {}).items()
            if abs(value) >= CLEAR and cell in cells)

    def twice(self, before, after, ratio):
        """Whether an EPS moved by the ratio twice between two days."""
        return any(abs(value) >= CLEAR and same(round(value / ratio ** 2, 4), cells[cell][0]) and not same(value / ratio, cells[cell][0])
                   for one in self.filings.values() if one["filed"] <= before for new in self.filings.values() if new["filed"] >= after
                   for member, cells in new["members"].items() for cell, (value, _) in (one["members"].get(member) or {}).items() if cell in cells)

    def same_ratio(self, day, ratio):
        """
        Whether every EPS that moved between the reports around an unlisted split moved by its ratio. In a merger the
        old shares can be counted anew twice (AAL: 14.98 to 7.52 for one year, 11.25 to 6.54 for the next).
        """
        first = min((old["filed"] for old in self.filings.values() if old["filed"] >= classes.days_before(day, 2 * AROUND_DAYS)), default=day)
        moved = [(value, cells[cell][0]) for one, old in self.filings.items() if first <= old["filed"] < day
                 for two, new in self.filings.items() if day <= new["filed"] <= classes.days_before(day, -AROUND_DAYS)
                 for member, cells in new["members"].items() for cell, (value, _) in (old["members"].get(member) or {}).items()
                 if cell in cells and min(abs(value), abs(cells[cell][0])) >= CLEAR and value * cells[cell][0] > 0
                 and not near(value, cells[cell][0], CLOSE) and self.issuer.same_income(cell[1], one, two)]
        return all(moved_by(value, ratio, new) or near(value / ratio, new, BELONGS) for value, new in moved)    # NHP's stock dividends

    def restated(self, accession, day, ratio):
        """Whether a report since the day shows a period and net income of this filing with its EPS in the split ratio."""
        if self.kept(accession, day):
            return False
        old = self.filings[accession]
        later = [prod(r for d, r in self.issuer.events if d > day and d <= new["filed"]) for new in self.filings.values()]
        return any(new["filed"] >= day and cell in cells and max(abs(value), abs(cells[cell][0])) >= CLEAR / 2 and self.issuer.same_income(cell[1], accession, name)
                   and any(not same(value, cells[cell][0]) and moved_by(value, by, cells[cell][0]) for by in (ratio, ratio * more))
                   for (name, new), more in zip(self.filings.items(), later, strict=True) for member, held in old["members"].items()
                   for cells in (new["members"].get(member) or {},) for cell, (value, _) in held.items())

    def kept(self, accession, day):
        """Whether a report since the day shows a period of this filing with the EPS it has here."""
        return any(cell in cells and abs(value) >= CLEAR and cells[cell][0] == value for new in self.filings.values() if new["filed"] >= day
                   for member, held in self.filings[accession]["members"].items()
                   for cells in (new["members"].get(member) or {},) for cell, (value, _) in held.items())

    def window(self, day, ratio):
        """(filing day of the last report that is shown to be from before a split, its own day)."""
        return max((filing["filed"] for accession, filing in self.filings.items()
                    if filing["filed"] < day and self.restated(accession, day, ratio)), default=None), day

    def jumps(self):
        """
        {filing day of the later report} where the EPS of one period and net income changes for good by a split ratio
        that is not known (SMTK 2023: -0.4 to -13.88, its 1:35 is not listed): what was filed before is on another basis.
        """
        shown, found = {}, {}
        for accession, filing in sorted(self.filings.items(), key=lambda item: item[1]["filed"]):
            for member, cells in filing["members"].items():
                for cell, (value, _) in cells.items():
                    shown.setdefault((member, cell), []).append((filing["filed"], accession, value))
        for (_, cell), versions in shown.items():
            for i, (two, second, new) in enumerate(versions[1:], 1):
                one, first, old = versions[i - 1]
                if old * new <= 0 or max(abs(old), abs(new)) < CLEAR or near(old, new, log(1.5)) or not (
                        self.issuer.same_income(cell[1], first, second)) or any(same(old, value) for _, _, value in versions[i + 1:]):
                    continue
                between = [ratio for before, after, ratio, _ in self.events
                           if classes.days_before(one, SPLIT_LAG) < after and before <= classes.days_before(two, -SPLIT_LAG)]
                rest = [old / prod(between[lo:hi]) for lo in range(len(between) + 1) for hi in range(lo, len(between) + 1)]
                times = min((max(value / new, new / value) for value in rest), default=1)
                if 1.5 < times < UNITS[1] and round(times) != UNITS[0] and any(moved_by(value, by, new) for value in rest for by in (
                        round(times), 1 / round(times))):
                    found.setdefault(two, set()).add((cell[1], times > (3 if min(abs(old), abs(new)) >= 2 * SMALL else 20)))
        # One alone can be a mistake (WY's twice too large, LCID's -0.05)
        return {day for day, seen in found.items() if len({key for key, _ in seen}) >= MIN_MATCHES or any(clear for _, clear in seen)}

    def factor(self, filed, accession):
        """The splits since a filing as one ratio; None when they are not all shown or it is not clear which came later."""
        if any(filed < day for day in self.odd):
            return None
        whole = 1
        for before, after, ratio, shown in self.events:
            if filed >= after:
                continue
            sure = filed <= before if before != after else filed < classes.days_before(after, SPLIT_LAG)
            if shown and (sure or accession and self.restated(accession, after, ratio)):
                whole *= ratio
            elif not shown or not accession or not self.kept(accession, after):
                return None
        return whole

    def on_scale(self, key, value, day):
        """Whether an EPS is on the share basis of the reports of its time: they have as much net income per EPS."""
        ours = self.income(key)
        scales = sorted(self.income(cell[1]) / eps for cell in self.statement.known if self.income(cell[1]) and abs(
            fin.days_between(classes.iso(cell[1][1:]), classes.iso(key[1:]))) <= 400
            for filed, _, _, eps, _ in self.versions(cell, [*self.listed, ""]) if filed <= day and abs(eps) >= CLEAR)
        return bool(ours and scales) and near(ours / value, scales[len(scales) // 2], CLOSE)

    def receipt(self, cell):
        """
        (day, filing) a value was taken from as it was filed: the class facts, or the earnings release or table of a
        reviewed fourth quarter. None when there is no such note.
        """
        name, key = cell
        row = self.statement.rows[key]
        held = ((self.statement.document[row["kind"]].get(classes.COLUMN) or {row["i"]: None})[row["i"]] or {}).get(name)
        if held and held.get("accession") in self.filings and same(held["reported"], self.statement.known[cell]):
            return held["filed"], held["accession"]
        if name != "epsDiluted" or key[0] != "1":
            return None
        day = ((self.statement.document.get("q4EpsSources") or {}).get(row["end"]) or {}).get("filingDate")
        return day and self.on_scale(key, self.statement.known[cell], day) and (day, None) or None

    def basis(self):
        """{cell: (new value, reason, (filed, accession, member, filed value, tag))} of values on another share basis."""
        found = {}
        for cell, ours in self.statement.known.items():
            row = self.statement.rows[cell[1]]
            if not ours or (row["kind"], row["end"], cell[0]) in self.corrected:
                continue
            versions = self.versions(cell, [*self.listed, ""], fin.RESTATE_TOLERANCE)
            before = [version for version in versions if same(version[3], ours) and near(version[3], ours, CLOSE)]
            if not before and (receipt := self.receipt(cell)):
                before = [(*receipt, "", ours, None)]
            other = not before and not versions and self.versions(cell, [*self.listed, ""], ANY)
            if other and (before := [version for version in other if same(version[3], ours)]):
                versions = other        # filed so next to another net income (AZIO 2022-03)
            if before:
                whole = self.factor(*before[-1][:2])
                if whole is None:
                    self.open.add(cell)
                if not whole or near(whole, 1, classes.SAME) or same(ours / whole, ours):
                    continue
                if abs(ours) < SMALL and self.statement.known.get(("epsBasic", cell[1]), ours) * (self.income(cell[1]) or 0) < 0:
                    self.unclear.append(cell)       # FFAI 2023: 0.01 next to a loss
                elif other and abs(ours) < SMALL:
                    self.open.add(cell)
                elif (new := self.after(ours, whole, versions, before[-1])):
                    found[cell] = (new[0], "split-missed", new[1])
            elif again := self.divided(cell, ours, versions):
                found[cell] = again
            elif self.false:
                for version in versions:
                    if any(same(round(version[3] / factor, 4), ours) for factor in fin.split_factors(self.false, version[0])):
                        found[cell] = (version[3], "no-split", version)
                        break
        unclear = self.unclear
        while True:
            self.unclear = [*unclear]
            result = self.between({**found})
            alone = [cell for cell, (_, why, _) in result.items() if why == "split-twice" and not self.fits(cell, result)]
            if not alone:
                return result
            for cell in alone:
                del found[cell]

    def fits(self, cell, found):
        """Whether a new EPS gives the share count of the periods around it: the 2022 report of ISRG has some of 2020 from before its split."""
        income, ours, new = self.income(cell[1]), self.statement.known[cell], found[cell][0]
        known = self.statement.known | {other: value for other, (value, why, _) in found.items() if why != "split-twice"}
        counts = sorted(self.income(other[1]) / value for other, value in known.items() if found.get(other, "  ")[1] != "split-twice"
                        and self.income(other[1]) and abs(value) >= SMALL and self.income(other[1]) / value > 0 and abs(
                            fin.days_between(classes.iso(other[1][1:]), classes.iso(cell[1][1:]))) <= AROUND_DAYS)
        middle = counts[len(counts) // 2] if len(counts) >= MIN_MATCHES else None
        return bool(middle and income / new > 0) and abs(log(income / new / middle)) < abs(log(new / ours)) / 2

    def divided(self, cell, ours, versions):
        """What basis() finds for a value that is a filed one over a split ratio, when that report shows other EPS moved by it already."""
        whole = self.factor(*versions[-1][:2]) if versions else None
        if not whole or any(same(version[3], ours) for version in self.versions(cell, [*self.listed, ""], ANY)):
            return None
        filed, accession, _, value, _ = versions[-1]
        today = round(value / whole, 4) + 0.0
        return next(((today, "split-twice", versions[-1]) for before, _, ratio, shown in self.events if shown and filed > before
                     and near(ratio, today / ours, classes.SAME + 1e-4 / abs(ours)) and self.moved(accession, ratio)), None)

    def moved(self, accession, ratio):
        """Whether a report shows a period and net income with the EPS of an earlier report over the ratio."""
        new = self.filings[accession]
        return any(old["filed"] < new["filed"] and cell in cells and max(abs(value), abs(cells[cell][0])) >= CLEAR / 2
                   and not same(value, cells[cell][0]) and moved_by(value, ratio, cells[cell][0]) and self.issuer.same_income(cell[1], name, accession)
                   for name, old in self.filings.items() for member, held in old["members"].items()
                   for cells in (new["members"].get(member) or {},) for cell, (value, _) in held.items())

    def between(self, found):
        """
        found with the cells next to them that no filing with this net income shows, such as a fourth quarter that is the
        year less nine months. Nothing at all when one stays unclear: a series on two bases is a false growth rate.
        """
        ratios = {cell: self.statement.known[cell] / new for cell, (new, why, _) in found.items() if why == "split-missed" and new}
        last = {name: max((key[1:] for other, key in ratios if other == name), default="") for name in EPS}
        products = fin.split_factors([(after, ratio) for _, after, ratio, _ in self.events], "")
        waiting = {cell for cell, ours in self.statement.known.items() if ours and cell not in found and (
            cell in self.open or cell[1][1:] <= last[cell[0]]) and (
            self.statement.rows[cell[1]]["kind"], self.statement.rows[cell[1]]["end"], cell[0]) not in self.corrected}
        for cell in sorted(waiting, key=lambda cell: (cell[1][1:], cell), reverse=True):        # from one to the one before it
            ours = self.statement.known[cell]
            around = [other for other in ratios if other[0] == cell[0] and abs(fin.days_between(
                classes.iso(other[1][1:]), classes.iso(cell[1][1:]))) <= AROUND_DAYS]
            if not around or self.settled(cell) or (year := self.rest_of_year(cell, self.statement.known)) and all(map(self.settled, year)):
                if ratios and not around and cell in self.open:
                    self.unclear.append(cell)
                continue        # on today's basis already
            if cell in self.open and any(version[0] < day for version in self.versions(cell, [*self.listed, ""], ANY)[-1:] for day in (
                    *self.odd, *(before for before, _, _, shown in self.events if not shown))):
                self.unclear.append(cell)       # also from before a split no report shows, or nobody lists: its neighbours do not tell (ELDN, ASTI)
                continue
            wholes = {min(products, key=lambda one: abs(log(one / ratios[other]))) for other in around}
            whole = self.old_basis(cell, ours, around, ratios, wholes)
            if whole:
                found[cell] = (round(ours / whole, 4) + 0.0, "split-missed", None)
                ratios[cell] = whole
            elif whole is None and max(abs(ours), *(abs(ours / one) for one in wholes)) >= SMALL:
                self.unclear.append(cell)
        if self.unclear or self.shrinks(found) or len({how[1] for how in found.values()} - {"split-twice"}) > 1:     # BURU never restated one of its splits
            return {} if ratios else found
        return found

    def shrinks(self, found):
        """Whether a corrected EPS and the ones after it show a share count that falls by three quarters: another split is missed (QXO's 1:30 of 2015)."""
        for name, quarters in {(name, key[0]) for (name, key), (_, why, _) in found.items() if why == "split-missed"}:
            series = [(cell in found, income / value) for cell, ours in sorted(self.statement.known.items(), key=lambda item: item[0][1])
                      if cell[0] == name and cell[1][0] == quarters and (income := self.income(cell[1]))
                      and (value := found[cell][0] if cell in found else ours) and income / value > 0]
            for i in range(1, len(series)):
                if series[i - 1][0] and not series[i][0]:
                    old, new = (sorted(count for _, count in part) for part in (series[max(0, i - 4):i], series[i:i + 4]))
                    if new[len(new) // 2] < old[len(old) // 2] / 4:
                        return True
        return False

    def settled(self, cell):
        """Whether a report shows that a value is on today's basis."""
        ours = self.statement.known[cell]
        return any(same(version[3], ours) and version[0] >= self.events[-1][1] or (since := self.factor(*version[:2]))
                   and same(round(version[3] / since, 4), ours) for version in self.versions(cell, [*self.listed, ""], ANY))

    def rest_of_year(self, cell, among):
        """The year and its first three quarters when this fourth quarter is what they leave, all of them among the given cells."""
        (name, key), known = cell, self.statement.known
        year = (name, "4" + key[1:])
        nine = [other for other in among if other[0] == name and other[1][0] == "1" and 60 < fin.days_between(
            classes.iso(other[1][1:]), classes.iso(key[1:])) < 300]
        if key[0] == "1" and year in among and len(nine) == 3 and abs(
                known[year] - sum(known[other] for other in nine) - known[cell]) <= 4 * classes.CENT:
            return [year, *nine]
        return []

    def old_basis(self, cell, ours, around, ratios, wholes):
        """The ratio of the split a value is from before, 0 when it is on today's basis, None when nothing tells."""
        income = self.income(cell[1])
        filed = [filing["filed"] for filing in self.filings.values() for value, _ in [
            (filing["members"].get("") or {}).get(cell) or (None, None)] if value == ours]
        if filed and len(wholes) == 1 and max(filed) <= min(before for before, *_ in self.events):
            return max(wholes)          # filed so, next to another net income
        if len(wholes) == 1 and self.rest_of_year(cell, around):
            return max(wholes)
        shown = [whole for whole in wholes for version in self.versions(cell, [*self.listed, ""]) if version[0] >= self.events[-1][1]
                 and max(abs(ours), abs(version[3])) >= CLEAR / 2 and moved_by(ours, whole, version[3])]
        if shown:
            return shown[-1]
        steps = {}
        for other in around:
            theirs = self.income(other[1])
            if income and theirs and income / ours * theirs / self.statement.known[other] > 0:
                whole = min(wholes, key=lambda one: abs(log(one / ratios[other])))
                steps.setdefault(whole, []).append(log(income / ours / (theirs / self.statement.known[other])))
        middle = {whole: sorted(found, key=abs)[len(found) // 2] for whole, found in steps.items()}
        old = [whole for whole, step in middle.items() if abs(step) <= CLOSE + log(1 + classes.CENT / abs(ours))]
        if len(old) == 1:
            return old[0]
        return 0 if not old and middle and all(abs(step - log(whole)) < abs(step) / 2 for whole, step in middle.items()) else None

    def after(self, ours, whole, versions, filed):
        """(the value on today's basis, its source): the one a report since the last split shows, else the filed one over the ratio."""
        since = [version for version in versions if version[0] >= max(after for _, after, _, _ in self.events)]
        since = [version for version in since if version[2] in self.listed] or since
        if not since:
            return round(ours / whole, 4) + 0.0, filed
        return None if classes.differs(ours / whole, whole, since[-1][3], 1) else (since[-1][3], since[-1])

    def classed(self):
        """The same for cells whose listed class has another EPS."""
        found, disputed = {}, self.issuer.disputed(self.issuer.all_factors(self.proofs))
        for cell, ours in self.statement.known.items():
            key = cell[1]
            if not self.statement.rows[key]["target"] or self.statement.rows[key]["reviewed"]:
                continue
            versions = self.versions(cell, self.listed, fin.RESTATE_TOLERANCE)
            wholes = [self.factor(*version[:2]) for version in versions]
            if not versions or not all(wholes):
                continue
            whole, reported = wholes[-1], versions[-1]
            # From before a split that the reports show: CVNA's 3.60 is 0.72 today
            versions = [(*version[:3], round(version[3] / by, 4) if by != 1 else version[3], version[4])
                        for version, by in zip(versions, wholes, strict=True)]
            if any(not same(version[3], versions[-1][3]) and (abs(version[3] - versions[-1][3]) > 2 * classes.CENT
                                                                              or same(version[3], ours)) for version in versions) \
                    or not self.agrees(versions[-1][1], key):
                continue
            newest = versions[-1]
            filed, accession, member, value, _ = newest
            if same(value, ours) or len(versions) == 1 and (accession, member) in disputed or (
                    len({version[1] for version in versions}) == 1 and value * self.income(key) < 0) \
                    or not value and fin.days_between(
                        classes.iso(key[1:]), versions[0][0]) > classes.OWN_REPORT_DAYS:
                continue
            if any(self.part_of_period(version[1], cell) for version in versions):
                continue
            if same(value, -ours):
                why = "sign"
            elif any(self.class_side_by_side(cell, version[1], ours * by) for version, by in zip(versions, wholes, strict=True)):
                why = "other-class"
            elif whole == 1 and fin.relative_change(ours, value) > fin.RESTATE_TOLERANCE and self.one_basis(cell, ours, newest):
                why = "restated"
            else:
                continue
            found[cell] = (value, why, reported)
        for (name, key), (value, why, _) in list(found.items()):
            twin = (EPS[EPS.index(name) - 1], key)
            other = found[twin][0] if twin in found else self.statement.known.get(twin)
            if why == "restated" and near(self.statement.known[name, key], value or 0, ANY) and other and not near(other, value, log(2)):
                del found[name, key]        # SNAL: one of basic and diluted alone would move to another basis
        for cell in self.other_line(found):
            found[cell] = (None, "class-unproven", None)
        return found

    def part_of_period(self, accession, cell):
        """METC 2023: the classes only have the months since they were created, the line without a class has the year."""
        members = self.filings[accession]["members"]
        whole = (members.get("") or {}).get(cell)
        shown = [value for member, held in members.items() if member for (_, key), (value, _) in held.items() if key == cell[1]]
        return bool(whole) and not any(same(abs(whole[0]), abs(value)) for value in shown) and (
            len(set(shown)) > 1 or sum(cell in held for member, held in members.items() if member) < 2)

    def other_line(self, found):
        """
        Cells up to a year from a value of another class, from the same line without a class, for which no filing shows
        the listed one (NRC before its two classes): next to the corrected value they would only give a false growth rate.
        """
        moved = {cell for cell, (value, why, _) in found.items() if why == "other-class" and value and not near(
            self.statement.known[cell], value, CLOSE)}
        return [cell for cell, ours in self.statement.known.items() if cell not in found and any(
            cell[0] == name and cell[1][0] == key[0] and abs(fin.days_between(classes.iso(cell[1][1:]), classes.iso(key[1:]))) <= AROUND_DAYS
            for name, key in moved) and not any(cell in (filing["members"].get(member) or {}) and not self.part_of_period(accession, cell)
                                                for accession, filing in self.filings.items() for member in self.listed)]

    def one_basis(self, cell, ours, newest):
        """
        Not a split nobody lists: the EPS is close or has the other sign, or its filing shows another period as the file
        has it. UHAL-B's new class came with a dividend of its own, so that no exact ratio tells (57.29 and 5.58).
        """
        value = newest[3]
        return ours * value <= 0 or near(ours, value, CLOSE) or any(
            cells[other][0] == stored and abs(stored) >= SMALL
            for other, stored in self.statement.known.items() if other[1] != cell[1]
            for member, cells in self.filings[newest[1]]["members"].items() if member in (*self.listed, "") and other in cells)

    def counts(self, moved):
        """{key: (new count, reason, filing)} of share counts that belong to the EPS moved, or to one small class."""
        found = {}
        for key, row in self.statement.rows.items():
            shares, income = row["values"].get(SHARES), row["values"].get("netIncome")
            if not shares or not income:
                continue
            for name in EPS:
                new, why, _ = moved.get((name, key)) or (None, None, None)
                ours = row["values"].get(name)
                if why not in ("split-missed", "no-split") or not new or why == "split-missed" and abs(
                        ours * shares / income - 1) > BELONGS + classes.CENT / abs(ours) and not any(
                            (filing.get("shares") or {}).get(key) == shares and ours in [
                                (cells.get((name, key)) or (None,))[0] for cells in filing["members"].values()]
                            for filing in self.filings.values()):
                    continue        # not the count of this EPS: neither by its size nor side by side in a report
                factor = self.count_factor(key, shares, ours / new, why)
                if factor:
                    found[key] = (fin.clean_value(round(shares * factor)), why, None)
                    break
            if key in found or key[0] not in KINDS.values():
                continue
            for accession, filing in self.filings.items():
                filed = (filing.get("shares") or {}).get(key)
                sizes = {member: [abs(value) for (_, period), (value, _) in cells.items() if period == key]
                         for member, cells in filing["members"].items() if member}
                sizes = {member: values for member, values in sizes.items() if values}
                if filed == shares and len(sizes) > 1 and self.agrees(accession, key) and SMALL <= max(map(max, sizes.values())) \
                        < PART * abs(income) / shares and all(self.ours_sign(cells, key, income) for cells in filing["members"].values()):
                    found[key] = (None, "small-class", (filing["filed"], accession, "", shares, SHARE_TAG))
        return found

    @staticmethod
    def ours_sign(cells, key, income):
        return all(value * income >= 0 for (_, period), (value, _) in cells.items() if period == key)

    def count_factor(self, key, shares, factor, why):
        """The ratio between the stored count and the right one."""
        if why == "split-missed":
            ratios = fin.split_factors([(after, ratio) for _, after, ratio, _ in self.events], "")
            return min(ratios, key=lambda one: abs(one / factor - 1))
        filed = [filing["shares"][key] for filing in self.filings.values() if (filing.get("shares") or {}).get(key)]
        return next((count / shares for count in filed if any(
            abs(shares / count / one - 1) <= classes.SAME for one in fin.split_factors(self.false, ""))), None)


def refilled(document):
    """[(kind, end, field, value)] of cells that another step filled again with the value this one had to take out."""
    return [(kind, end, name, value) for kind in KINDS if document.get(kind) for name in (*EPS, SHARES)
            for end, value in zip(document[kind]["end"], document[kind]["values"].get(name) or (), strict=False)
            if value is not None and fin.refuted(document, kind, end, name, value)]


def put(document, statement, evidence, cells, counts, seen):
    result = deepcopy(document)
    revisions = result.setdefault("quality", {}).setdefault("revisions", [])
    # An empty cell stays one only with its revision: sec_history_heal reads it (fin.refuted)
    for (name, key), (new, why, source) in [*sorted(cells.items(), key=lambda item: item[0][1][1:]),
                                            *(((SHARES, key), found) for key, found in sorted(counts.items()))]:
        row = statement.rows[key]
        series, i, end = result[row["kind"]], row["i"], row["end"]
        old = series["values"][name][i]
        series["values"][name][i] = new = fin.clean_value(new)
        entry = {"kind": COUNT_KIND if name == SHARES else KIND, "period": row["kind"], "end": end, "field": name,
                 "old": old, "new": new, "seen": seen, "why": why}
        if source and source[1]:
            filed, accession, member, reported, tag = source
            entry |= {"accn": accession, "filed": filed}
            if name != SHARES:
                receipts = series.setdefault(classes.COLUMN, [None] * len(series["end"]))
                receipts[i] = {**(receipts[i] or {}), name: {
                    "member": member, "accession": accession, "filed": filed, "form": evidence.filings[accession]["form"],
                    "concept": tag, "reported": reported, "proof": why}}
        if not any({**item, "seen": seen} == entry for item in revisions):
            revisions.append(entry)
        fact = ((result.get("secQ4EpsFacts") or {}).get(end) or {}).get(name) if row["kind"] == "quarterly" else None
        if fact and new and why.startswith("split-"):
            fact.update(value=new, splitFactor=fin.clean_ratio((fact.get("splitFactor") or 1) * old / new))
        if (series.get("src") or ["yahoo"] * len(series["end"]))[i] != "sec":
            sources = series.setdefault("fieldSrc", [None] * len(series["end"]))
            sources[i] = {**(sources[i] or {}), name: "sec"}
    fin.read_sections(result)
    return result


def correct(document, filings, facts, seen, cover=None, tickers=1, single_line=False, proven=None):
    """→ (corrected document or None, [(kind, end, field, old, new, reason)])."""
    changed, done, plain, settled = document, [], plain_filings(facts), False
    if again := refilled(document):
        changed = deepcopy(document)
        for kind, end, name, _ in again:
            changed[kind]["values"][name][changed[kind]["end"].index(end)] = None
        done += [(*cell, None, "refilled") for cell in again]
    for step in (*["basis"] * 4, "classed"):    # a corrected cell can prove its neighbour; a class can only be told apart on one share basis
        if step == "basis" and settled:
            continue
        evidence = Evidence(changed, filings, plain, cover, tickers, single_line, proven)
        cells = getattr(evidence, step)()
        counts = evidence.counts(cells) if step == "basis" else {}
        if not cells and not counts:
            settled = True
            continue
        rows = evidence.statement.rows
        done += [(rows[key]["kind"], rows[key]["end"], name, rows[key]["values"][name], new, why)
                 for (name, key), (new, why, _) in [*cells.items(), *(((SHARES, key), found) for key, found in counts.items())]]
        changed = put(changed, evidence.statement, evidence, cells, counts, seen)
    return (changed, done) if done else (None, [])
