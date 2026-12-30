"""Quarters SEC keeps under the other company of a combined report (offline, SEC's nightly archive only).

A parent and its subsidiary often file one 10-Q together (OGE Energy and Oklahoma Gas & Electric, Vornado and its
partnership). companyfacts lists such a report under one of the two CIKs only, and which one changes from quarter to
quarter, so the parent's own payload misses quarters the parent did file. The numbers there are the parent's: the same
report repeats last year's quarter and the last year end, and those are in the parent's payload.

A company that reorganized files under a new CIK (Avago, Broadcom Limited, Broadcom Inc.; Google, Alphabet). Its first
annual reports repeat the years before, which finds the CIK that filed them first; the reports of that one are added from
the newest to the oldest once two years of net income and a whole report are the same (with_predecessor), without their
per-share lines unless both CIKs show the same share count or EPS. A CIK that is another listed company is never a predecessor.

A report is added only when that repetition proves whose it is: net income, a figure of the parent's shareholders and
total assets, equity or EPS as the parent filed them, and no different net income, equity or total assets. A subsidiary's own
report (QVC Inc., Howard Hughes Corp.) fails this. A line whose repeated figure differs is left out of the report.
"""
from collections import defaultdict
from copy import deepcopy
import json
import re
import zipfile
import zlib

import build_financials as fin
import sec_parse

FORMS = sec_parse.ANNUAL_FORMS | sec_parse.QUARTERLY_FORMS
# Figures of the parent's shareholders; total profit, assets and earnings per unit are the same for its partnership
PARENT = {"NetIncomeLoss", "StockholdersEquity"}
IDENTITY = {name: {tag for tag, _ in sec_parse.CONCEPTS[name]} for name in ("netIncome", "totalAssets", "equity")}
# A split changes the repeated figure; the share-basis check of the file decides about those
PER_SHARE = {tag for name in ("epsBasic", "epsDiluted", "dilutedShares") for tag, _ in sec_parse.CONCEPTS[name]}
EPS = {tag for name in ("epsBasic", "epsDiluted") for tag, _ in sec_parse.CONCEPTS[name]}
# Legal forms that differ between the spellings of one name ("KILROY REALTY CORP", "KILROY REALTY CORPORATION")
LEGAL = re.compile(r"\b(THE|INC|CORP|CORPORATION|CO|COMPANY|COMPANIES|LTD|LLC|LP|PLC|TRUST|NEW|HOLDINGS?)\b")
NAME = re.compile(rb'"entityName"\s*:\s*("(?:[^"\\]|\\.)*")')
FILER = re.compile(rb'"accn": ?"(\d{10})-\d\d-')
MAX_SENT = 20                           # more companies than this under one sender: a filing agent, not a parent
MEMBER = re.compile(r"CIK(\d{10})\.json$")
INCOME, PROFIT, CASH = "NetIncomeLoss", "ProfitLoss", "NetCashProvidedByUsedInOperatingActivities"
MARKS = (INCOME, PROFIT, CASH)          # a year of these identifies a company; none is a round number
YEAR = re.compile(rb'\{"start": ?"(\d{4})-(\d\d)-\d\d", ?"end": ?"((\d{4})-(\d\d)-\d\d)", ?"val": ?(-?\d+)[^}]*?"form": ?"10-K')
MIN_MARK = 100_000
SAME_YEARS = 2
SINCE = "2011-06-30"                    # a company with its own years from before this has fifteen of them
OWN = "ownFacts"                        # the payload before the reports of an earlier CIK were added
CHAIN = 4                               # CIKs one after the other (Avago Technologies, Broadcom Limited, Broadcom Inc.)
RECAST_LINES, RECAST_SHARE = 20, .6     # figures of the shared years that are the same although net income was recast
SHARES = {tag for tag, _ in sec_parse.CONCEPTS["dilutedShares"]}
SALES = {tag for tag, _ in sec_parse.CONCEPTS["revenue"]}


def plain_name(name):
    return re.sub(r"[^A-Z0-9]", "", LEGAL.sub("", name.upper().replace(".", "")))


class CombinedReports:
    """Finds the other payloads that may hold a company's reports; the archive is read through once, when first asked."""

    def __init__(self, archive, listed=()):
        self.archive, self.listed = archive, set(listed)
        self.by_key = self.keys = self.by_year = None

    def _scan(self):
        self.by_key, self.keys, self.by_year = defaultdict(set), {}, defaultdict(set)
        for member in self.archive.names:
            found = MEMBER.search(member)
            if not found:
                continue
            try:
                body = self.archive.members.read(member)
            except (OSError, zipfile.BadZipFile, zlib.error):
                continue
            cik, name = found[1], NAME.search(body[:1000])
            try:
                own = plain_name(json.loads(name[1])) if name else ""
            except ValueError:
                own = ""
            self.keys[cik] = own
            # An accession number starts with the CIK of whoever sent the report: often the parent itself
            for key in {own, *(filer.decode() for filer in FILER.findall(body))} - {"", cik}:
                self.by_key[key].add(cik)
            for mark in marks(body):
                self.by_year[mark].add(cik)

    def relatives(self, cik):
        if self.by_key is None:
            self._scan()
        sent, named = self.by_key.get(cik, set()), self.by_key.get(self.keys.get(cik) or None, set())
        return sorted(((sent if len(sent) <= MAX_SENT else set()) | named) - {cik})

    def with_reports(self, cik, facts):
        """The payload with every combined report that proves to be this company's; the same object without one."""
        for relative in self.relatives(cik) if facts else ():
            facts = with_proven(facts, self.archive.company_facts(relative))
        for _ in range(CHAIN if facts else 0):
            found = {candidate: reports(self.archive.company_facts(candidate)) for candidate in self.predecessors(cik, facts)}
            longer = with_predecessor(facts, found)
            if longer is facts:
                break
            facts = longer
        return facts

    def predecessors(self, cik, facts):
        """CIKs, none of them another listed company, that filed two or more of the first years of a short history."""
        own = {(tag, p["end"], p["val"]) for tag in MARKS for p in years(facts, tag) if abs(p["val"]) >= MIN_MARK}
        if not own or min(end for _, end, _ in own) <= SINCE:
            return []
        found = defaultdict(set)
        for tag, end, value in own:
            for other in self.by_year.get((tag, end, value), ()):
                found[other].add(end)
        return sorted(other for other, ends in found.items() if len(ends) >= SAME_YEARS and other != cik and other not in self.listed)


def marks(body):
    """{(tag, period end, value)} of the whole years a raw payload has in its 10-Ks."""
    found = set()
    for tag in MARKS:
        at = body.find(f'"{tag}":'.encode())
        if at < 0:
            continue
        until = body.find(b"}]}}", at)
        for first, month, end, last, closing, value in YEAR.findall(body, at, until + 1 if until > 0 else len(body)):
            if 11 <= (int(last) - int(first)) * 12 + int(closing) - int(month) <= 13 and abs(int(value)) >= MIN_MARK:
                found.add((tag, end.decode(), int(value)))
    return found


def years(facts, tag):
    """The whole years of a tag in the 10-Ks of a payload."""
    points = ((((facts.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}).get("units") or {}).get("USD") or []
    return [p for p in points if p.get("form") in sec_parse.ANNUAL_FORMS and p.get("start") and p.get("end")
            and sec_parse.ANNUAL_DAYS[0] <= fin.days_between(p["start"], p["end"]) + 1 <= sec_parse.ANNUAL_DAYS[1]
            and isinstance(p.get("val"), (int, float))]


def reports(facts):
    """{accession: {(tag, unit): [facts]}} of the 10-Qs and 10-Ks in a payload."""
    found = defaultdict(lambda: defaultdict(list))
    for tag, concept in (((facts or {}).get("facts") or {}).get("us-gaap") or {}).items():
        for unit, points in (concept.get("units") or {}).items():
            for point in points:
                if point.get("form") in FORMS and point.get("accn"):
                    found[point["accn"]][tag, unit].append(point)
    return found


def proven_lines(report, known):
    """The lines of a report that is this company's, without those that repeat another figure than it filed; else None."""
    same, different = set(), set()
    for (tag, unit), points in report.items():
        for point in points:
            values = known.get((tag, unit, point.get("start"), point.get("end")))
            if values:
                (same if point.get("val") in values else different).add(tag)
    if any(different & tags for tags in IDENTITY.values()) or len(different) > len(same) or not (
            same & PARENT and same & IDENTITY["netIncome"]
            and same & (IDENTITY["totalAssets"] | IDENTITY["equity"] | EPS)):
        return None
    return {line: points for line, points in report.items() if line[0] in PER_SHARE or line[0] not in different}


def with_points(facts, added):
    """The payload with the lines of these reports."""
    result = {**facts, "facts": {**facts["facts"], "us-gaap": deepcopy(facts["facts"]["us-gaap"])}}
    for lines in added:
        for (tag, unit), points in lines.items():
            units = result["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"]
            units[unit] = sorted([*units.get(unit, []), *points], key=lambda p: (p.get("end") or "", p.get("filed") or ""))
    return result


def filed(report):
    return max(p.get("filed") or "" for points in report.values() for p in points)


def learn(known, report):
    for (tag, unit), points in report.items():
        for point in points:
            known[tag, unit, point.get("start"), point.get("end")].add(point.get("val"))


def with_proven(facts, other):
    own, theirs = reports(facts), reports(other)
    known = defaultdict(set)
    for report in own.values():
        learn(known, report)
    added = []
    missing = theirs.keys() - own.keys()
    for accession in sorted(missing, key=lambda accn: (filed(theirs[accn]), accn)):
        lines = proven_lines(theirs[accession], known)
        if lines:
            learn(known, lines)
            added.append(lines)
    return with_points(facts, added) if added else facts


# ---------------------------------------------------------------------------------------------
# The CIK before this one
# ---------------------------------------------------------------------------------------------
def same_basis(theirs, known):
    """The company repeats a share count or an EPS of the reports before it, and no other share count."""
    same, different = set(), set()
    for (tag, unit), points in ((line, points) for report in theirs for line, points in report.items() if line[0] in PER_SHARE):
        for point in points:
            values = known.get((tag, unit, point.get("start"), point.get("end")))
            if values:
                (same if point.get("val") in values else different).add(tag)
    return bool(same) and not different & SHARES and (bool(same & SHARES) or not different)


def recast(theirs, known):
    """
    One company whose net income of the shared years was restated after the reorganization (Alphabet and Google): sales and
    operating cash flow of two years are the same, and so are most of the other lines.
    """
    same, different = set(), 0
    for report in theirs:
        for (tag, unit), points in report.items():
            for p in points if unit == "USD" else ():
                values = known.get((tag, unit, p.get("start"), p.get("end")))
                if p.get("start") and values and abs(p.get("val") or 0) >= MIN_MARK:
                    if p["val"] in values:
                        same.add((tag, p["start"], p["end"]))
                    else:
                        different += 1
    return all(len({end for tag, start, end in same if tag in tags and fin.days_between(start, end) > 300}) >= SAME_YEARS
               for tags in (SALES, {CASH})) and len(same) >= max(RECAST_LINES, RECAST_SHARE * (len(same) + different))


def chained(own, theirs):
    """The reports of another CIK from before the company's own first annual one that prove to be this company's."""
    first = min((filed(report) for report in own.values() if any(
        p.get("form") in sec_parse.ANNUAL_FORMS for tag in MARKS for p in report.get((tag, "USD"), ()))), default="")
    known, last, added = defaultdict(set), {}, []
    for report in sorted(own.values(), key=filed):
        learn(known, report)
        last |= {(tag, p.get("start"), p.get("end")): p.get("val") for (tag, unit), points in report.items()
                 if tag in (INCOME, PROFIT) and unit == "USD" for p in points}
    before = sorted((accn for accn in theirs.keys() - own.keys() if filed(theirs[accn]) < first),
                    key=lambda accn: (filed(theirs[accn]), accn), reverse=True)
    # The last word of the company itself: a first annual report of the acquired one is recast later (NorthStar, Colony)
    same = {p["end"] for accn in before for tag in (INCOME, PROFIT) for p in theirs[accn].get((tag, "USD"), ())
            if fin.days_between(p.get("start") or p["end"], p["end"]) > 300 and last.get((tag, p["start"], p["end"])) == p["val"]}
    if not (len(same) >= SAME_YEARS and any(proven_lines(theirs[accn], known) for accn in before)
            or recast([theirs[accn] for accn in before], known)):
        return []
    basis = same_basis([theirs[accn] for accn in before], known)
    for accession in before:
        report = theirs[accession]
        lines = proven_lines(report, known)
        if lines is None:
            # A year restated since, or none in common any more: what this filer said about earlier periods only
            lines = {line: points for line, rows in report.items() if (points := [
                p for p in rows if not known.get((*line, p.get("start"), p.get("end")))])}
        if not basis:
            lines = {line: points for line, points in lines.items() if line[0] not in PER_SHARE}
        learn(known, lines)
        added.append(lines)
    return added


def with_predecessor(facts, candidates):
    """The payload with the older reports of the one CIK that came before ({CIK: reports}); the same object without one."""
    own = reports(facts)
    found = {cik: added for cik, theirs in candidates.items() if (added := chained(own, theirs))}
    values = defaultdict(set)
    for added in found.values():
        told = defaultdict(set)
        for lines in added:
            learn(told, {line: points for line, points in lines.items() if line[0] in (INCOME, PROFIT)})
        for at, amounts in told.items():
            values[at].add(frozenset(amounts))
    if not found or any(not frozenset.intersection(*amounts) for amounts in values.values()):
        return facts                    # two companies with other figures both fit: nobody can tell which one it was
    seen, added = set(), []
    for lines in (lines for reports_of in found.values() for lines in reports_of):
        accession = next(iter(lines.values()))[0]["accn"] if lines else None
        if accession and accession not in seen:
            seen.add(accession)
            added.append(lines)
    return {**with_points(facts, added), OWN: facts.get(OWN, facts)} if added else facts
