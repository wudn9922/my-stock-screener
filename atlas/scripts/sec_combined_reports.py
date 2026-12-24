"""Quarters SEC keeps under the other company of a combined report (offline, SEC's nightly archive only).

A parent and its subsidiary often file one 10-Q together (OGE Energy and Oklahoma Gas & Electric, Vornado and its
partnership). companyfacts lists such a report under one of the two CIKs only, and which one changes from quarter to
quarter, so the parent's own payload misses quarters the parent did file. The numbers there are the parent's: the same
report repeats last year's quarter and the last year end, and those are in the parent's payload.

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


def plain_name(name):
    return re.sub(r"[^A-Z0-9]", "", LEGAL.sub("", name.upper().replace(".", "")))


class CombinedReports:
    """Finds the other payloads that may hold a company's reports; the archive is read through once, when first asked."""

    def __init__(self, archive):
        self.archive = archive
        self.by_key = self.keys = None

    def _scan(self):
        self.by_key, self.keys = defaultdict(set), {}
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

    def relatives(self, cik):
        if self.by_key is None:
            self._scan()
        sent, named = self.by_key.get(cik, set()), self.by_key.get(self.keys.get(cik) or None, set())
        return sorted(((sent if len(sent) <= MAX_SENT else set()) | named) - {cik})

    def with_reports(self, cik, facts):
        """The payload with every combined report that proves to be this company's; the same object without one."""
        for relative in self.relatives(cik) if facts else ():
            facts = with_proven(facts, self.archive.company_facts(relative))
        return facts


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


def with_proven(facts, other):
    own, theirs = reports(facts), reports(other)
    known = defaultdict(set)

    def learn(report):
        for (tag, unit), points in report.items():
            for point in points:
                known[tag, unit, point.get("start"), point.get("end")].add(point.get("val"))

    for report in own.values():
        learn(report)
    added = []
    missing = theirs.keys() - own.keys()
    for accession in sorted(missing, key=lambda accn: (max(p.get("filed") or "" for v in theirs[accn].values() for p in v), accn)):
        lines = proven_lines(theirs[accession], known)
        if lines:
            learn(lines)
            added.append(lines)
    if not added:
        return facts
    result = {**facts, "facts": {**facts["facts"], "us-gaap": deepcopy(facts["facts"]["us-gaap"])}}
    for lines in added:
        for (tag, unit), points in lines.items():
            units = result["facts"]["us-gaap"].setdefault(tag, {"units": {}})["units"]
            units[unit] = sorted([*units.get(unit, []), *points], key=lambda p: (p.get("end") or "", p.get("filed") or ""))
    return result
