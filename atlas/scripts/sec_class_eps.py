"""
Per-class EPS from SEC's quarterly "Financial Statement Data Sets", for the empty EPS cells of stored US statements.

Companies with several share classes tag their EPS with a class (ClassOfStock=CommonClassA). SEC's companyfacts leaves
such facts out, so the EPS of V, HSY, BRK-A or DELL's older years stays empty there. The data sets carry them.

  read_quarter(zip)   one quarterly file -> {cik: {accession: filing}}, only the per-share facts needed, and
                      {cik: [filed, accession]} of every company's newest report
  parse_cover(html)   a filing's cover page -> [{symbol, title, member}]
  fill(document, ...) a stored statement -> its copy with proven cells filled, and why the others stay empty

A class is never guessed (Issuer.belongs). Its figures are the ticker's only when
- cover: SEC's cover page lists the ticker under that class or tracking group; or
- match: they equal the EPS already known for the ticker (stored, or tagged without a class by the same company) in
  at least two periods, and hardly ever differ; cells accepted this way carry the proof on to older filings; or
- same-eps: every common class of the filing reports the same EPS.
Where no filing states a total for the class, it is the continuing plus the discontinued line of one filing, as
sec_line_totals does without classes (DELL's fiscal 2017); the period's lineTotals column says so.
Whatever the cover page gives to another class is out. A value is a filed one, on the split basis that the
filing's other periods show next to the known ones (a file does not list every split); net income only decides which
filed version belongs to the row, never the EPS itself.
"""
from calendar import monthrange
from copy import deepcopy
from datetime import date, timedelta
from html import unescape
from math import log, prod
import re
import zipfile

import build_financials as fin
from refresh_sec_eps_gaps import only_filled
import sec_line_totals as line_totals
import sec_parse
import recent_revenue_faces as revenue_faces

EPS = ("epsDiluted", "epsBasic")
KINDS = {"annual": "4", "quarterly": "1"}           # the data sets' number of quarters
LIMITS = {"annual": 15, "quarterly": 60}
FORMS = {"10-K", "10-K/A", "10-KT", "10-KT/A", "10-Q", "10-Q/A", "10-QT", "10-QT/A"}
REVIEWED = ("epsQuality", "secKeepAsReported")      # rows whose EPS was judged on its own evidence
NOTED = ("secRestatementIssues", "yahooAnnualBackfill")     # rows of several versions: the filing must show the row's income
ONE_LINE = "one line"
COLUMN = "epsClass"                                 # per-period receipts of the cells filled here

# tag -> (letter of the store, the fields it gives, kind)
TAGS = {
    "EarningsPerShareDiluted": ("D", ("epsDiluted",), "total"),
    "EarningsPerShareBasic": ("B", ("epsBasic",), "total"),
    "EarningsPerShareBasicAndDiluted": ("X", EPS, "total"),
    "NetIncomeLossNetOfTaxPerOutstandingLimitedPartnershipUnitDiluted": ("U", ("epsDiluted",), "unit"),
    sec_parse.LP_UNIT_EPS_CONCEPT: ("V", ("epsBasic",), "unit"),
    "IncomeLossFromContinuingOperationsPerDilutedShare": ("d", ("epsDiluted",), "continuing"),
    "IncomeLossFromContinuingOperationsPerBasicShare": ("b", ("epsBasic",), "continuing"),
    "IncomeLossFromContinuingOperationsPerBasicAndDilutedShare": ("x", EPS, "continuing"),
    **{tag: (letter, (name,), "discontinued") for letter, name in (("e", "epsDiluted"), ("c", "epsBasic"))
       for tag in line_totals.DISCONTINUED[name] if "BasicAnd" not in tag},
    **{tag: ("y", EPS, "discontinued") for tag in line_totals.DISCONTINUED["epsBasic"] if "BasicAnd" in tag},
}
LINES = {"epsDiluted": ("dx", "ey"), "epsBasic": ("bx", "cy")}      # letters of the two lines that add up to a total
CODES = {code: (tag, fields, kind) for tag, (code, fields, kind) in reversed(TAGS.items())}
NOT_TOTAL = "!"                     # a continuing-operations line next to a discontinued result
INCOMES = ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic")
CONTINUING = "IncomeLossFromContinuingOperations"
AXES = {"ClassOfStock", "EconomicPerformanceGroup", "ConsolidatedEntities", "CapitalUnitsByClass",
        "PartnerTypeOfPartnersCapitalAccount", "LimitedPartnersCapitalAccountByClass"}
COVER_ONLY = ("EconomicPerformanceGroup=", "ConsolidatedEntities=")    # a part of the company, unless the cover page names it
NOT_COMMON = re.compile(r"Preferred|Restricted|vested|Warrant|Previous|Restat|Adjust|Scenario|Split|ProForma|Redeem|Redempt", re.I)

CENT = 0.0051                       # filed EPS are rounded to the cent
SAME = 0.002                        # ... and large ones by Yahoo to four digits
MIN_MATCHES, MATCH_SHARE = 2, 0.75
SMALL = 0.05                        # an EPS too small to tell two classes apart
CHAIN_DAYS = 3 * 366                # evidence this near a period is about the same class
SPLIT_LAG = 75                      # a split this shortly before the filing may not be in it
OWN_REPORT_DAYS = 120               # a period's own report comes this soon after its end
NEWEST_DAYS = 400
CLEAR = 0.2                         # EPS large enough to show the ratio of a split
RECAST = 0.1
SPLITS = [ratio for n in range(2, 51) for ratio in (float(n), 1 / n)] + [1.5, 2 / 3]
NEAR = 8
SAME_RATIO = 0.0002                 # a listed ratio has six decimals: 0.006536 is 1/153
VERSIONS = 0.005
EXACT = 0.001                       # the same net income up to its rounding
MIXED_DAYS = 2 * 366                # stored EPS on another split basis this near leave a gap a gap
FEWEST_SHARES = 1000
ROUNDING = 0.02                     # a cent may be this much of an EPS that a reverse split scales up
OFF_SCALE = 20                      # times the usual EPS per net income of the periods around it
IMPLAUSIBLE = 3                     # times net income / shares


# ---------------------------------------------------------------------------------------------
# One quarterly file
# ---------------------------------------------------------------------------------------------
def table(archive, name):
    with archive.open(name) as lines:
        header = next(iter(lines)).decode().rstrip("\r\n").split("\t")
        yield header
        yield from lines


def wanted_tag(tag):
    return tag in _TAGS or b"DiscontinuedOperation" in tag and (
        b"IncomeLoss" in tag and b"Tax" not in tag.replace(b"NetOfTax", b"") or tag.endswith(b"Share"))


_TAGS = {tag.encode() for tag in (*TAGS, *INCOMES, CONTINUING)}


def read_quarter(path, ciks, *, recent_revenue=None):
    """{cik: {accession: {form, filed, ni: {quarters+day: [incomes]}, eps: {member: {letter+quarters+day: value}}}}}, {cik: newest report}"""
    with zipfile.ZipFile(path) as archive:
        lines = table(archive, "sub.txt")
        at = {name: i for i, name in enumerate(next(lines))}
        filings, scopes = {}, {}
        for line in lines:
            row = line.decode("utf-8", "replace").rstrip("\r\n").split("\t")
            if row[at["form"]] in FORMS and int(row[at["cik"]]) in ciks:
                filings[row[at["adsh"]].encode()] = (int(row[at["cik"]]), row[at["form"]], row[at["filed"]])
                if (recent_revenue is not None and row[at["form"]] in ("10-Q", "10-K")
                        and "period" in at and re.fullmatch(r"[0-9]{8}", row[at["period"]])
                        and re.fullmatch(r"[0-9]{8}", row[at["filed"]])):
                    scopes[row[at["adsh"]].encode()] = (row[at["cik"]], row[at["period"]].encode(), row[at["filed"]])
        try:
            faces = revenue_faces.Faces(archive, scopes) if scopes else None
        except (KeyError, ValueError, UnicodeError, StopIteration):
            faces = None  # Optional presentation evidence never prevents the normal class EPS pass.

        lines = table(archive, "num.txt")
        header = next(lines)
        if header[:9] != ["adsh", "tag", "version", "ddate", "qtrs", "uom", "segments", "coreg", "value"]:
            raise ValueError("num.txt has other columns")
        kept = {}
        for line in lines:
            start = line.index(b"\t")
            tag = line[start + 1:line.index(b"\t", start + 1)]
            if faces and line[:start] in faces.tags:
                faces.observe(line[:start], tag, line)
            if not wanted_tag(tag) or line[:start] not in filings:
                continue
            _, tag, _, day, quarters, _, segments, other, value = line.decode("utf-8", "replace").rstrip("\r\n").split("\t")[:9]
            if quarters in KINDS.values() and not other and value:
                kept.setdefault(line[:start], []).append((tag, quarters + day, segments.rstrip(";"), float(value)))
    if faces:
        recent_revenue.update(faces.receipts())
    found, newest = {}, {}
    for accession, (cik, _, filed) in filings.items():
        newest[cik] = max(newest.get(cik, ["", ""]), [iso(filed), accession.decode()])
    for accession, rows in kept.items():
        eps = classes(rows)
        if not any(member or any(CODES[key[0]][2] == "unit" for key in facts) for member, facts in eps.items()):
            continue
        cik, form, filed = filings[accession]
        incomes = {}
        for tag, period, segment, value in rows:
            if tag in INCOMES and not segment and value not in incomes.setdefault(period, []):
                incomes[period].append(value)
        days = {key[1:] for facts in eps.values() for key in facts}
        found.setdefault(cik, {})[accession.decode()] = {
            "form": form, "filed": iso(filed), "eps": eps,
            "ni": {period: values for period, values in sorted(incomes.items()) if period in days}}
    return found, newest


def classes(rows):
    """The per-share facts of one filing under one class (or none): {member: {letter + quarters + day: value}}."""
    found, twice = {}, set()
    for tag, period, segment, value in rows:
        if tag not in TAGS or segment and not is_class(segment):
            continue
        letter, _, kind = TAGS[tag]
        key = letter + period
        if kind == "continuing" and not is_total(rows, segment, period):
            key += NOT_TOTAL
        if found.setdefault(segment, {}).setdefault(key, value) != value:
            twice.add((segment, key))
    for segment, key in twice:
        del found[segment][key]
    # A discontinued line is only of use next to a continuing one, and not where a third one (JEF: the gain on the sale) is part of the total
    more = {(segment, period) for tag, period, segment, value in rows
            if value and "Discontinued" in tag and tag.endswith("Share") and tag not in TAGS}
    for member, facts in found.items():
        for key in [key for key in facts if key[0] in "ecy" and ({(member, key[1:]), ("", key[1:])} & more or not {
                f"{letter}{key[1:]}{NOT_TOTAL}" for letter in "dbx"} & set(facts))]:
            del facts[key]
    return {member: dict(sorted(facts.items())) for member, facts in sorted(found.items()) if facts}


def is_class(segment):
    axis, _, member = segment.partition("=")
    return ";" not in segment and axis in AXES and not NOT_COMMON.search(member)


def is_total(rows, member, period):
    """A continuing-operations EPS is the whole EPS: the filing has no discontinued result for the period."""
    lines = [(day, value) for tag, day, segment, value in rows if "Discontinued" in tag and segment in ("", member)]
    if not lines:
        return True
    here = [value for day, value in lines if day == period]
    if here:
        return not any(here)
    amounts = {tag: value for tag, day, segment, value in rows if day == period and not segment and tag in (CONTINUING, *INCOMES)}
    return CONTINUING in amounts and amounts[CONTINUING] in [amounts.get(tag) for tag in INCOMES]


# ---------------------------------------------------------------------------------------------
# Which class a ticker is: the cover page
# ---------------------------------------------------------------------------------------------
GENERIC = {"common", "stock", "share", "shares", "class", "series", "unit", "units", "group", "and", "ordinary", "capital",
           "equivalent", "undefined", "limited", "partner", "partners", "partnership", "interest", "interests", "member", "voting"}


def words(member):
    """CommonClassAAndClassB -> ({"A", "B"}, set()); LibertyFormulaOneGroup -> (set(), {"liberty", "formula", "one"})."""
    name = re.sub(r"(?<=[A-Z])and(?=[A-Z])", "And", member.partition("=")[2] or member)
    tokens = re.findall(r"[A-Z][a-z]+|[A-Z]\d*(?![a-z])|\d+|[a-z]+", name)
    letters = {token for token in tokens if re.fullmatch(r"[A-Z]\d*", token)} if re.search("Class|Series", name) else set()
    return letters, {token.lower() for token in tokens if token not in letters} - GENERIC


def parse_cover(html):
    """[{symbol, title, member}] of the securities listed on an XBRL cover page (R1.htm)."""
    found, entry = [], {"member": ""}
    for row in re.findall(r"<tr.*?</tr>", html, re.S):
        heading = re.search(r"defref_[\w-]+?=[\w-]*?_(\w+?)Member'", row)
        if heading and "TradingSymbol" not in row:
            entry = {"member": heading[1]}
            continue
        name = re.search(r"defref_dei_(Security12bTitle|TradingSymbol)'", row)
        if not name:
            continue
        cells = [" ".join(unescape(re.sub(r"<[^>]+>", " ", cell)).split()) for cell in re.findall(r"<td.*?</td>", row, re.S)[1:]]
        text = next((cell for cell in cells if cell), "")
        entry["title" if name[1] == "Security12bTitle" else "symbol"] = text
        if entry.get("symbol") and entry.get("title"):
            symbol = fin.financials_key(re.split(r"[:\s]", entry["symbol"])[-1].replace("/", "."))
            found.append({"symbol": symbol or entry["symbol"], "title": entry["title"], "member": entry["member"]})
            entry = {"member": entry["member"]}
    return found


def on_cover(member, symbol, cover):
    """True: the cover page lists the ticker under this class. False: under another one. None: it does not say."""
    listed = [row for row in cover or () if row["symbol"] == symbol]
    if not listed or any(row["title"] != listed[0]["title"] for row in listed):     # once per exchange
        return None
    title, name = listed[0]["title"], member.partition("=")[2]
    if name and name in {row["member"] for row in cover}:
        return name == listed[0]["member"]
    letters, own = words(name)
    of_title = set(re.findall(r"\b(?:Class|Series|CLASS|SERIES) ([A-Z]\d*)\b", title)) or words(listed[0]["member"])[0]
    known = {word.lower() for word in re.findall(r"[A-Za-z]+", title)} | words(listed[0]["member"])[1]
    if letters:
        if not of_title:
            return None
        return (True if own <= known else None) if of_title & letters else False
    if own:
        return True if own <= known and len(own) > 1 else None
    if of_title or "common" not in known:
        return None
    if not name:                            # an EPS per partnership unit without a class
        return True if known & {"unit", "units"} else None
    units = "Unit" in name
    return True if re.search("Common|Unit", name) and units == bool(known & {"unit", "units"}) else None


def added_up(facts, name, key):
    """(continuing + discontinued EPS, "tag+tag") of one filing and class, None without both or where the lines dwarf the total."""
    lines = [[(facts[letter + key + mark], CODES[letter][0]) for letter in letters if letter + key + mark in facts]
             for letters, mark in zip(LINES[name], (NOT_TOTAL, ""), strict=True)]
    if not all(lines):
        return None
    (one, first), (other, second) = lines[0][0], lines[1][0]
    total = round(one + other, 4) + 0.0
    large = max(abs(one), abs(other)) > line_totals.LARGE_LINE * max(abs(total), .1)
    return None if large else (total, f"{first}+{second}")


# ---------------------------------------------------------------------------------------------
# One ticker
# ---------------------------------------------------------------------------------------------
def month_end(day):
    """The data sets give every period end as the nearest month end."""
    parsed = fin.parse_day(day)
    last = date(parsed.year, parsed.month, monthrange(parsed.year, parsed.month)[1])
    before = parsed.replace(day=1) - timedelta(days=1)
    return (last if (last - parsed) <= (parsed - before) else before).strftime("%Y%m%d")


def iso(day):
    return f"{day[:4]}-{day[4:6]}-{day[6:]}"


def days_before(day, count):
    return (fin.parse_day(day) - timedelta(days=count)).isoformat()


def same(a, b):
    return abs(a - b) <= max(CENT, SAME * max(abs(a), abs(b)))


def differs(a, factor, b, other):
    """Two filed versions of one EPS on the file's basis are not the same up to a cent as filed."""
    return abs(a - b) > 2 * CENT / min(factor, other, 1) + VERSIONS * abs(b)


def whole_split(ratio):
    """1/30 where the file has 0.033333: rounded ratios show in every EPS they scale up (-17.9992)."""
    parts = round(1 / ratio) if 0 < ratio < 1 else 0
    return 1 / parts if parts and abs(1 / ratio / parts - 1) <= SAME_RATIO else ratio


class Statement:
    """The EPS cells of one stored file by (field, quarters + month end)."""

    def __init__(self, document):
        self.document, self.symbol = document, document["symbol"]
        self.rows, self.known, self.newest = {}, {}, {}
        self.events = [[day, whole_split(ratio)] for day, ratio in fin.read_sections(document)["events"]]
        for kind, quarters in KINDS.items():
            block = document.get(kind) or {}
            ends, values = block.get("end") or [], block.get("values") or {}
            actual = block.get("secEnd") or [None] * len(ends)
            keys = [quarters + month_end(actual[i] or end) for i, end in enumerate(ends)]
            for i, key in enumerate(keys):
                if keys.count(key) > 1:
                    continue
                cells = {name: column[i] for name, column in values.items()}
                self.rows[key] = {
                    "kind": kind, "i": i, "end": ends[i], "values": cells, "target": i >= len(ends) - LIMITS[kind],
                    **{note: any(isinstance(block.get(name), list) and block[name][i] for name in names)
                       for note, names in (("reviewed", REVIEWED), ("noted", NOTED))}}
                for name in EPS:
                    if cells.get(name) is not None:
                        self.known[name, key] = cells[name]

    def empty(self):
        return [(name, key) for key, row in self.rows.items() if row["target"] for name in EPS
                if row["values"].get(name) is None]

    def ratio(self, key, value):
        """EPS over net income / shares; None where they do not tell anything."""
        income, shares = (self.rows[key]["values"].get(name) for name in ("netIncome", "dilutedShares"))
        if not income or not shares or abs(income / shares) < 0.1 or abs(value) < 0.1:
            return None
        return value / (income / shares)


class Issuer:
    """The class facts of one company, read for one of its tickers."""

    def __init__(self, statement, filings, cover=None, tickers=1, single_line=False, proven=None):
        self.statement, self.cover, self.tickers, self.proven = statement, cover, tickers, proven or {}
        self.filings = {}
        for accession, filing in filings.items():
            members = {}
            for member, facts in filing["eps"].items():
                cells = members.setdefault(member, {})
                # A total line stands before a per-unit one, that before a proven continuing-operations line
                for key, value in sorted(facts.items(), key=lambda item: "DBXUVdbxecy".index(item[0][0]), reverse=True):
                    if key.endswith(NOT_TOTAL) or key[0] in "ecy":
                        continue
                    tag, fields, _ = CODES[key[0]]
                    for name in EPS if single_line and tag == "EarningsPerShareBasic" else fields:
                        cells[name, key[1:]] = (value, tag)
            plain = filing["eps"].get("") or {}
            for cells in (cells for member, cells in members.items() if member):
                for (name, key), (value, _) in list(cells.items()):
                    # LAD's classes carry the continuing-operations EPS under the total's name
                    if value in [plain.get(letter + key + NOT_TOTAL) for letter in LINES[name][0]] and (
                            members[""].get((name, key)) or (value,))[0] != value:
                        del cells[name, key]
            self.filings[accession] = {**filing, "members": members}
        self.stated = {(member, cell) for filing in self.filings.values() for member, cells in filing["members"].items() for cell in cells}
        self.known = {cell: (value, None) for cell, value in statement.known.items()}
        self.names = sorted({member for filing in self.filings.values() for member in filing["members"] if member})
        self.listed = {member: on_cover(member, statement.symbol, cover) for member in (*self.names, "")
                       if member or tickers == 1}
        self.events = [event for event in statement.events if not self.no_split(*event)]
        self.learned, self.unclear = self.unlisted()
        self.events = sorted([*self.events, *self.learned])
        self.unsplit = self.missed_splits()
        ratios = sorted(abs(ratio) for (_, key), value in statement.known.items() if (ratio := statement.ratio(key, value)))
        self.usual = ratios[len(ratios) // 2] if ratios else None

    def no_split(self, day, ratio):
        """
        A listed "split" that left the shares as they were (DELL's VMware spin-off, 1.973): reports from both sides of
        it show the same EPS for the same periods, or the file has the EPS filed before it next to a share count that
        does not change afterwards.
        """
        before = [filing for filing in self.filings.values() if filing["filed"] < days_before(day, SPLIT_LAG)]
        after = [filing for filing in self.filings.values() if filing["filed"] >= day]
        alike, other = set(), 0
        for old in before:
            for member, cells in old["members"].items():
                for new in after:
                    theirs = new["members"].get(member) or {}
                    for cell in cells.keys() & theirs.keys():
                        if abs(cells[cell][0]) >= CLEAR:
                            equal = cells[cell][0] == theirs[cell][0]
                            alike |= {abs(cells[cell][0])} if equal else set()
                            other += not equal and same(round(cells[cell][0] / ratio, 4), theirs[cell][0])
        if len(alike) >= MIN_MATCHES or other:
            return not other
        counts = sorted((row["end"], row["values"]["dilutedShares"], key) for key, row in self.statement.rows.items()
                        if row["values"].get("dilutedShares"))
        old = [count for count in counts if days_before(day, 2 * NEWEST_DAYS) <= count[0] < days_before(day, SPLIT_LAG)]
        new = [shares for end, shares, _ in counts if day <= end <= days_before(day, -NEWEST_DAYS)]
        filed = {(cell, value) for filing in before for cells in filing["members"].values() for cell, (value, _) in cells.items()}
        alike = {abs(value) for _, shares, key in old for name in EPS if new and (value := self.statement.known.get((name, key)))
                 and abs(value) >= CLEAR and ((name, key), value) in filed
                 and all(abs(log(count / shares)) < abs(log(ratio)) / 4 for count in new)}
        return len(alike) >= MIN_MATCHES

    def unlisted(self):
        """Splits the file does not list (V 2015, COKE and ODC 2025): two reports show the same periods and net income in one split ratio."""
        order, learned = sorted(self.filings, key=lambda name: (self.filings[name]["filed"], name)), []
        unclear, equal = [], []
        days = {name: fin.parse_day(self.filings[name]["filed"]) for name in order}
        near = sorted(((one, two) for i, one in enumerate(order) for two in order[i + 1:]), key=lambda pair: days[pair[1]] - days[pair[0]])
        for one, two in near:
            old, new = self.filings[one], self.filings[two]
            both = [(cell[1], value, new["members"][member][cell][0]) for member, cells in old["members"].items()
                    for cell, (value, _) in cells.items() if cell in (new["members"].get(member) or {})]
            sizes = [(key, a, b) for key, a, b in both if min(abs(a), abs(b)) >= CLEAR and a * b > 0]
            if any(a == b for _, a, b in sizes):
                equal.append((old["filed"], new["filed"]))
                continue
            if not sizes:
                continue
            window = [event for event in (*self.events, *([day, ratio] for _, day, ratio in learned)) if days_before(old["filed"], SPLIT_LAG) < event[0]
                      <= days_before(new["filed"], -SPLIT_LAG)]
            shows = {ratio: {a for key, a, b in sizes if abs(a / ratio - b) <= CENT * (1 + 1 / ratio) and self.same_income(key, one, two)}
                     for ratio in {*fin.split_factors(window, ""), *SPLITS}}
            if any(len(shows[ratio]) >= MIN_MATCHES for ratio in fin.split_factors(window, "")):
                continue
            ratio = max(SPLITS, key=lambda ratio: (len(shows[ratio]), -abs(log(ratio))))
            if len(shows[ratio]) >= MIN_MATCHES and 2 * len(shows[ratio]) > len({a for _, a, _ in sizes}):
                same_one = next((event for event in learned if event[2] == ratio and event[0] < new["filed"] and old["filed"] < event[1]), None)
                if same_one:        # two pairs of reports around one split
                    same_one[:2] = max(same_one[0], old["filed"]), min(same_one[1], new["filed"])
                else:
                    learned.append([old["filed"], new["filed"], ratio])
            elif len(shows[ratio]) == len({a for _, a, _ in sizes}) == 1:       # one EPS is too little to tell a split from a wrong tag
                unclear.append((old["filed"], new["filed"]))
        return [[day, ratio] for _, day, ratio in learned], [day for start, day in unclear if not any(
            one <= start and two >= day for one, two in equal) and not any(lo < day and start < hi for lo, hi, _ in learned)]

    def missed_splits(self):
        """Stored periods that still have the EPS filed before a split: the file is on two bases around them."""
        found = set()
        for filing in self.filings.values():
            whole = prod(ratio for day, ratio in self.events if day > days_before(filing["filed"], -SPLIT_LAG))
            if abs(whole - 1) > SAME:
                found |= {key for member, cells in filing["members"].items() if self.listed.get(member) is not False
                          for (name, key), (value, _) in cells.items() if (ours := self.known.get((name, key))) and abs(value) >= SMALL
                          and same(value, ours[0]) and not same(round(value / whole, 4), ours[0])}
        return found

    def pairs(self, member, filing):
        cells = filing["members"].get(member) or {}
        return [(key, value, self.known[name, key][0]) for (name, key), (value, _) in cells.items() if (name, key) in self.known]

    def compared(self, pairs, factor):
        """(periods whose filed EPS is the known one, {period: size}; periods where it is not)."""
        differ = {key for key, value, ours in pairs if not same(round(value / factor, 4), ours)}
        return {key: abs(value) for key, value, _ in pairs if key not in differ and abs(value) >= SMALL}, differ

    def factor(self, pairs, filing):
        """The split factor between a filing and the file, shown by a period both have; None when nothing shows it."""
        after = days_before(filing["filed"], SPLIT_LAG)
        factors = {factor: set(self.compared(pairs, factor)[0]) for factor in (1.0, *fin.split_factors(self.events, after))}
        if not any(factors.values()):       # a split nothing lists
            sizes = [(key, value, ours) for key, value, ours in pairs if min(abs(value), abs(ours)) >= CLEAR]
            for factor in SPLITS:
                agree = {key: ours for key, value, ours in sizes if same(round(value / factor, 4), ours)}
                if len(set(agree.values())) >= MIN_MATCHES:
                    factors[factor] = set(agree)
            if not any(factors.values()):   # restated by a few percent: no split does that
                near = {factor: {key for key, value, ours in sizes if abs(value / factor / ours - 1) <= RECAST}
                        for factor in factors}
                factors = {factor: periods for factor, periods in near.items()
                           if 2 * len(periods) >= len({key for key, _, _ in sizes})} or factors
        best = max(factors, key=lambda factor: len(factors[factor]))
        # Rows on two bases do not show which one an empty cell is on
        clear = factors[best] and all(periods <= factors[best] for periods in factors.values())
        return best if clear and self.expected(best, filing) else None

    def expected(self, factor, filing):
        """Whether the splits listed after a filing allow the factor (rows that miss a listed split are on a basis of their own)."""
        later = fin.split_factors(self.events, filing["filed"])
        if not later:
            return True
        whole = prod(ratio for day, ratio in self.events if day > filing["filed"])
        lag = [event for event in self.events if event[0] <= filing["filed"]]
        return any(abs(factor / whole / by - 1) <= SAME for by in (1.0, *fin.split_factors(lag, days_before(filing["filed"], SPLIT_LAG))))

    def all_factors(self, proofs):
        """{accession: split factor or None}: every filing next to the file, or next to a filing that is settled."""
        members = {accession: [member for member in filing["members"] if member in proofs or not member and self.tickers == 1]
                   or (list(filing["members"]) if self.same_everywhere(filing) else [])
                   for accession, filing in self.filings.items()}
        # Lines that are no total EPS still show a split between two filings
        lines = {accession: [(cell, value) for member in members[accession] for cell, value in (
            *((cell, value) for cell, (value, _) in filing["members"][member].items()),
            *(((key[0], key[1:].rstrip(NOT_TOTAL)), value) for key, value in filing["eps"][member].items()))]
            for accession, filing in self.filings.items()}
        basis = {cell: {value} for cell, (value, _) in self.known.items()}
        order = sorted(self.filings, key=lambda accession: (self.filings[accession]["filed"], accession), reverse=True)
        found = {}

        def settle(accession, factor):
            found[accession] = factor
            for cell, value in lines[accession]:
                basis.setdefault(cell, set()).add(round(value / factor, 4))

        def spread():
            waiting = True
            while waiting:
                waiting = False
                for accession in order:
                    if accession in found:
                        continue
                    pairs = [(cell[1], value, ours) for cell, value in lines[accession] for ours in basis.get(cell, ())]
                    if factor := self.factor(pairs, self.filings[accession]):
                        settle(accession, factor)
                        waiting = True

        spread()
        # Nothing stored to compare with: the newest reports are on today's basis when no split followed them
        newest = max((self.statement.document[kind]["end"][-1] for kind in KINDS
                      if (self.statement.document.get(kind) or {}).get("end")), default="")
        for accession in order:
            filed = self.filings[accession]["filed"]
            if accession not in found and members[accession] and filed >= days_before(newest, NEWEST_DAYS) and not (
                    fin.split_factors([event for event in self.events if event not in self.learned or event[0] > filed],
                                      days_before(filed, SPLIT_LAG))):
                settle(accession, 1.0)
                spread()
        # Between two filings on one basis there was no split
        for at, accession in enumerate(order):
            if accession not in found:
                newer = next((found[other] for other in reversed(order[:at]) if other in found), None)
                older = next((found[other] for other in order[at + 1:] if other in found), None)
                if newer and newer == older and self.expected(newer, self.filings[accession]):
                    settle(accession, newer)
        spread()
        return found

    def matched(self, member):
        """(share of periods that agree, those periods) when they prove that the class is the ticker's, else None."""
        agree, differ = {}, set()
        for filing in self.filings.values():
            if member in filing["members"]:
                yes, no = self.compared(self.pairs(member, filing), self.factor(self.pairs(member, filing), filing) or 1.0)
                agree |= yes
                differ |= no
            if self.tickers == 1 and member:            # the same figures tagged without a class
                plain, cells = filing["members"].get("") or {}, filing["members"].get(member) or {}
                both = [cell for cell in cells if cell in plain]
                agree |= {key: abs(cells[name, key][0]) for name, key in both
                          if cells[name, key][0] == plain[name, key][0] and abs(cells[name, key][0]) >= SMALL}
                differ |= {key for name, key in both if cells[name, key][0] != plain[name, key][0]}
        before = set(self.proven.get(member) or ())     # matched earlier; a refresh can drop the EPS that showed it
        periods = before | set(agree)
        differ -= periods
        share = len(periods) / (len(periods) + len(differ)) if periods else 0
        enough = before or len(agree) >= MIN_MATCHES and len(set(agree.values())) >= MIN_MATCHES
        return (share, periods) if enough and share >= MATCH_SHARE else None

    def side_by_side(self, member, other):
        """Two classes in the filings that show both: False when an EPS differs, True when enough are the same."""
        alike = set()
        for filing in self.filings.values():
            ours, theirs = (filing["members"].get(name) or {} for name in (member, other))
            for cell in ours.keys() & theirs.keys():
                if ours[cell][0] != theirs[cell][0]:
                    return False
                if abs(ours[cell][0]) >= SMALL:
                    alike.add(abs(ours[cell][0]))
        return True if len(alike) >= MIN_MATCHES else None

    def same_everywhere(self, filing):
        """Every common class of the filing has the same EPS: which one the ticker is does not matter."""
        common = [cells for member, cells in filing["members"].items() if member.startswith("ClassOfStock=")
                  and (words(member)[0] or "Common" in member)]
        if len(common) < 2 or any(cells.keys() != common[0].keys() for cells in common):
            return False
        values = {abs(value) for value, _ in common[0].values() if abs(value) >= SMALL}
        return len(values) >= MIN_MATCHES and all(cells == common[0] for cells in common)

    def proofs(self):
        """{member: (how, evidence periods or None for the cover page)} of the classes that are the ticker's."""
        found, shares = {}, {}
        for member in (*self.names, ""):
            if self.listed.get(member) is False:
                continue
            if self.listed.get(member):
                found[member] = ("cover", None)
            elif not member.startswith(COVER_ONLY) and (member or self.tickers == 1) and (match := self.matched(member)):
                shares[member], found[member] = match[0], ("match", match[1])
        listed = [member for member, (how, _) in found.items() if how == "cover" and member]
        for member in self.names:
            if member not in found and self.listed[member] is None and not member.startswith(COVER_ONLY) and any(
                    self.side_by_side(member, other) for other in listed):
                found[member] = ("cover", None)         # another name of the listed class
        # Of two classes with different EPS only the listed one, else the one that agrees better, can be the ticker's
        beaten = {member for member in shares if member and any(
            self.side_by_side(member, other) is False for other in (
                *listed, *(other for other in shares if other and other != member and shares[other] >= shares[member])))}
        return {member: proof for member, proof in found.items() if member not in beaten}

    def same_income(self, key, one, other):
        """Whether two filings show the same net income for a period, so that their EPS are the same version."""
        ours, theirs = (self.filings[accession]["ni"].get(key) for accession in (one, other))
        few, more = sorted((ours or [], theirs or []), key=len)
        return all(any(fin.relative_change(a, b) <= EXACT for b in more) for a in few)

    def disputed(self, factors):
        """{(accession, member)} of filings whose EPS of a class mostly differ from the ones of other filings (a wrong tag)."""
        shown = {}
        for accession, factor in factors.items():
            for member, cells in self.filings[accession]["members"].items() if factor else ():
                for cell, (value, _) in cells.items():
                    shown.setdefault((member, cell), []).append((accession, value / factor, factor))
        marks = {}
        for (member, (_, key)), versions in shown.items():
            for accession, value, factor in versions:
                others = [differs(value, factor, *other) for name, *other in versions
                          if name != accession and self.same_income(key, accession, name)]
                if others:
                    marks.setdefault((accession, member), []).append(2 * sum(others) >= len(others))
        return {name for name, found in marks.items() if sum(found) >= MIN_MATCHES and 2 * sum(found) >= len(found)}

    def adds_up(self, name, key, value):
        """Whether the four quarters add up to the year with this EPS, for a year or a quarter whose other figures are known."""
        months = int(key[1:5]) * 12 + int(key[5:7])
        for last in range(months, months + (1 if key[0] == KINDS["annual"] else 12), 3):
            ends = [date(at // 12, at % 12 + 1, 1) - timedelta(days=1) for at in (last, last - 3, last - 6, last - 9)]
            cells = [(name, kind + end.strftime("%Y%m%d")) for kind, end in (("4", ends[0]), *(("1", end) for end in ends))]
            year, *quarters = [value if cell[1] == key else self.known.get(cell, (None,))[0] for cell in cells]
            if None not in (year, *quarters):
                return abs(sum(quarters) - year) <= 5 * CENT + VERSIONS * abs(year)
        return False

    def offers(self, cell, proofs, factors):
        """[(filed, accession, member, value on the file's basis, filed value, tag, proof)] and why others are refused."""
        name, key = cell
        found, refused = [], set()
        for accession, filing in self.filings.items():
            alike = self.same_everywhere(filing)
            factor = factors.get(accession)
            for member, cells in filing["members"].items():
                if cell in cells:
                    value, tag = cells[cell]
                elif added := added_up(filing["eps"][member], name, key):
                    value, tag = added
                    if (member, cell) in self.stated or not member or not filing["ni"].get(key):
                        refused.add("discontinued-operations")      # a total is filed elsewhere, or nothing shows the version
                        continue
                else:
                    if any(fact[1:] == key + NOT_TOTAL for fact in filing["eps"][member]):
                        refused.add("discontinued-operations")
                    continue
                how, periods = proofs.get(member, ("same-eps", None) if alike and member else (None, None))
                if not member and CODES_KIND.get(tag) != "unit":
                    continue        # companyfacts has it, and the other steps judge it
                if how is None:
                    refused.add("other-class" if self.listed.get(member) is False else "class-unproven")
                    continue
                if periods and min(abs(fin.days_between(iso(key[1:]), iso(p[1:]))) for p in periods) > CHAIN_DAYS:
                    refused.add("class-unproven")
                    continue
                agree, differ = self.compared(self.pairs(member, filing), factor or 1.0)
                if factor is None or not agree and len(differ) >= MIN_MATCHES:
                    refused.add("share-basis")
                    continue
                if factor < 1 and CENT > ROUNDING * abs(value) > 0:     # -0.20 before a 1-for-33 split is -6.4 to -6.8 now
                    refused.add("rounding")
                    continue
                found.append((filing["filed"], accession, member, round(value / factor, 4) + 0.0, value, tag, how))
        return found, refused

    def choose(self, cell, proofs, factors, disputed=()):
        """→ (offer, None) or (None, why the cell stays empty; None when the data sets have nothing for it)."""
        name, key = cell
        row = self.statement.rows[key]
        found, refused = self.offers(cell, proofs, factors)
        if not found:
            return None, next((code for code in REASONS if code in refused), None)
        if row["reviewed"]:
            return None, "reviewed-row"
        latest = max((day for day, _ in self.events), default="")
        if iso(key[1:]) < latest and any(abs(fin.days_between(iso(key[1:]), iso(other[1:]))) <= MIXED_DAYS for other in self.unsplit):
            return None, "share-basis"
        found = [offer for offer in found if not any(offer[0] < day for day in self.unclear)]
        if not found:
            return None, "share-basis"
        ours = row["values"].get("netIncome")
        if ours:
            # The filed version that belongs to the row: its filing shows the row's net income
            agreeing = []
            for offer in found:
                incomes = self.filings[offer[1]]["ni"].get(key)
                if not incomes and not row["noted"] or any(fin.relative_change(ours, income) <= fin.RESTATE_TOLERANCE for income in incomes or ()):
                    agreeing.append(offer)
            if not agreeing:
                return None, "income-differs"
            exact = [offer for offer in agreeing if any(
                fin.relative_change(ours, income) <= EXACT for income in self.filings[offer[1]]["ni"].get(key) or ())]
            found = exact or agreeing
        newest = max(offer[:2] for offer in found)
        last = [offer for offer in found if offer[:2] == newest]
        if any(how == "cover" for *_, how in last):
            last = [offer for offer in last if offer[-1] == "cover"]
        if len({offer[3] for offer in last}) > 1:
            return None, "classes-differ"
        offer = last[0]
        filing = self.filings[offer[1]]["members"]
        plain = (filing.get("") or {}).get(cell)
        if offer[2] and plain and all(cells[cell][0] != plain[0] for member, cells in filing.items() if member and cell in cells):
            return None, "classes-differ"   # METC 2023: the classes only have the months since they were created
        if (offer[1], offer[2]) in disputed or any(
                other[2] == offer[2] and self.same_income(key, offer[1], other[1])
                and differs(offer[3], factors[offer[1]], other[3], factors[other[1]]) for other in found):
            return None, "versions-differ"
        group = offer[2].partition("=")[2].endswith("Group")        # a tracking group has no net income of its own here
        if (ours or 0) * offer[3] < 0 and not group and not self.adds_up(name, key, offer[3]):
            return None, "implausible"      # CRD's 10-K shows the losses of two quarters without their sign
        if ours and not offer[3] and not any(
                not value and member == offer[2] and fin.days_between(iso(key[1:]), filed) <= OWN_REPORT_DAYS
                for filed, _, member, value, *_ in found):
            return None, "zero-eps"         # a later table may show 0 for a period without this class
        if ours and abs(offer[3]) * FEWEST_SHARES > abs(ours):
            return None, "implausible"      # KIDZ tags the net loss itself as its EPS
        ratio = self.statement.ratio(key, offer[3])
        if ratio is not None and not group:
            near = 1 / IMPLAUSIBLE <= ratio <= IMPLAUSIBLE or (
                ratio > 0 and self.usual and 0.5 <= ratio / self.usual <= 2)
            if not near:
                return None, "implausible"
        return offer, None


CODES_KIND = {tag: kind for tag, (_, _, kind) in TAGS.items()}
REASONS = ("share-basis", "rounding", "discontinued-operations", "class-unproven", "other-class")


def one_line(documents, filings, before=False):
    """
    The company reports one EPS line and no diluted one because nothing dilutes it (Berkshire): no filing has a diluted
    figure, and the stored diluted EPS of its tickers always equals the basic one, which equals the filed line.
    """
    if any(key[0] in "DXUdx" for filing in filings.values() for facts in filing["eps"].values() for key in facts):
        return False
    lines = {}
    for filing in filings.values():
        for facts in filing["eps"].values():
            for key, value in facts.items():
                if key[0] == "B":
                    lines.setdefault(key[1:], set()).add(value)
    agree = set()
    for document in documents:
        known = Statement(document).known
        for (name, key), value in known.items():
            if name != "epsDiluted":
                continue
            if not same(known.get(("epsBasic", key), value), value):
                return False
            if any(same(value, line) for line in lines.get(key, ())):
                agree.add(key)
    return before or len(agree) >= MIN_MATCHES      # before: seen earlier; a refresh can drop the diluted EPS that showed it


def remember(proven, symbol, cells, single_line=False):
    """Note the periods filled from a class that equal figures proved: {ticker: {member: [periods]}}."""
    if single_line and cells:
        proven.setdefault(symbol, {})[ONE_LINE] = []
    for kind, end, _, offer in cells:
        if offer[-1] == "match" and offer[2]:
            members = proven.setdefault(symbol, {})
            members[offer[2]] = sorted({*members.get(offer[2], ()), KINDS[kind] + month_end(end)})


def fill(document, filings, cover=None, tickers=1, single_line=False, proven=None):
    """→ (document with the proven cells filled or None, [(kind, end, field, offer)], {(kind, end, field): reason})."""
    statement = Statement(document)
    issuer = Issuer(statement, filings, cover, tickers, single_line, proven)
    empty = set(statement.empty())
    taken, reasons = {}, {}
    while True:                             # accepted cells are evidence for older filings
        proofs = issuer.proofs()
        factors = issuer.all_factors(proofs)
        disputed, fresh = issuer.disputed(factors), {}
        for cell in sorted(empty - set(taken), key=lambda cell: (cell[1][1:], cell), reverse=True):
            offer, why = issuer.choose(cell, proofs, factors, disputed)
            if offer:
                fresh[cell] = offer
                reasons.pop(cell, None)
            elif why:
                reasons[cell] = why
        if not fresh:
            break
        taken |= fresh
        issuer.known |= {cell: (offer[3], offer[1]) for cell, offer in fresh.items()}
    for cell in off_scale(statement, taken):
        del taken[cell]
        reasons[cell] = "implausible"
    label = {cell: (statement.rows[cell[1]]["kind"], document[statement.rows[cell[1]]["kind"]]["end"][statement.rows[cell[1]]["i"]],
                    cell[0]) for cell in empty}
    held = {label[cell]: why for cell, why in reasons.items()}
    if not taken:
        return None, [], held
    result = write(document, statement, issuer, taken)
    if not unchanged(document, result):
        raise ValueError(f"{document['symbol']}: the class EPS fill would change a stored value")
    fin.read_sections(result)
    return result, [(*label[cell], offer) for cell, offer in sorted(taken.items(), key=lambda item: item[0][1])], held


def unchanged(before, after):
    """only_filled, where a period's receipts may also get another field."""
    notes, kinds = (COLUMN, line_totals.COLUMN), [kind for kind in KINDS if before.get(kind)]
    for kind in kinds:
        for name in notes:
            fresh = after[kind].get(name) or ()
            for i, old in enumerate(before[kind].get(name) or ()):
                if old and (i >= len(fresh) or {**(fresh[i] or {}), **old} != fresh[i]):
                    return False
    return only_filled(*({**document, **{kind: {name: column for name, column in document[kind].items() if name not in notes}
                                         for kind in kinds}} for document in (before, after)))


def off_scale(statement, taken):
    """Filled cells whose EPS next to the net income of the row is on another scale than in the periods around them."""
    values = {**statement.known, **{cell: offer[3] for cell, offer in taken.items()}}
    ratios = {(name, key): abs(value / income) for (name, key), value in values.items()
              if value and (income := statement.rows[key]["values"].get("netIncome"))}
    found = []
    for name, key in taken:
        near = sorted((abs(fin.days_between(iso(key[1:]), iso(other[1:]))), ratio)
                      for (field, other), ratio in ratios.items() if field == name and other != key)[:NEAR]
        middle = sorted(ratio for _, ratio in near)[len(near) // 2] if near else None
        if middle and (name, key) in ratios and not 1 / OFF_SCALE <= ratios[name, key] / middle <= OFF_SCALE:
            found.append((name, key))
    return found


def write(document, statement, issuer, taken):
    result = deepcopy(document)
    for (name, key), offer in taken.items():
        row = statement.rows[key]
        series, i = result[row["kind"]], row["i"]
        count = len(series["end"])
        filed, accession, member, value, reported, tag, how = offer
        series["values"].setdefault(name, [None] * count)[i] = fin.clean_value(value)
        receipts = series.setdefault(COLUMN, [None] * count)
        receipts[i] = {**(receipts[i] or {}), name: {
            "member": member, "accession": accession, "filed": filed, "form": issuer.filings[accession]["form"],
            "concept": tag, "reported": reported, "proof": how}}
        if "+" in tag:
            sums = series.setdefault(line_totals.COLUMN, [None] * count)
            sums[i] = {**(sums[i] or {}), name: tag}
        if tag == sec_parse.LP_UNIT_EPS_CONCEPT:
            series.setdefault(fin.EPS_BASIC_CONCEPT, [None] * count)[i] = tag
        if (series.get("src") or ["yahoo"] * count)[i] != "sec":
            sources = series.setdefault("fieldSrc", [None] * count)
            sources[i] = {**(sources[i] or {}), name: "sec"}
    return result
