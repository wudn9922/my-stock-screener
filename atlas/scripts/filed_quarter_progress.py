"""Bounded public evidence for a *single interrupted* historical interval.

Do not copy SEC documents into published reports. Only authenticated selected facts,
the index-selected filename, and temporary compact submissions columns are retained.
Absent responses are not evidence that the company did not file.
"""

import base64
import json
import re
import zlib
from dataclasses import astuple
from xml.etree.ElementTree import ParseError

import filed_quarter_sources as src

MAX_CHECKPOINT = 250_000
MAX_EXPANDED = src.LIMIT
NO_FILE = ""
COVER_FILE = re.compile(r"[a-z0-9_][a-z0-9_.-]*\.(?:html?|txt)", re.ASCII | re.IGNORECASE)


def unpack(note):
    # Never trust a previous public artifact to dictate unbounded decompression or URLs.
    if not isinstance(note, str) or len(note) > MAX_CHECKPOINT:
        return {}
    try:
        dec = zlib.decompressobj()
        raw = dec.decompress(base64.b64decode(note, validate=True), MAX_EXPANDED + 1)
        if not dec.eof or dec.unused_data or len(raw) > MAX_EXPANDED:
            return {}
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except (TypeError, ValueError, zlib.error):
        return {}


def packed(obj):
    def encode(d):
        return base64.b64encode(zlib.compress(json.dumps(d, separators=(",", ":")).encode(), 6)).decode()

    # Per-filing authenticated facts come first. Dropped source pages are revalidated next run.
    result = encode(obj)
    if len(result) <= MAX_CHECKPOINT:
        return result
    reduced = {k: v for k, v in obj.items() if k.startswith(("index:", "facts:", "cover:"))}
    result = encode(reduced)
    return result if len(result) <= MAX_CHECKPOINT else ""


class HistoricalEvidence:
    def __init__(self, source, cik, lo, hi, journal, companyfacts=()):
        self.source, self.cik, self.lo, self.hi, self.journal = source, cik, lo, hi, journal
        self.companyfacts = companyfacts

    def page(self, name, url, historical):
        key = "page:" + name
        if key not in self.journal:
            raw = self.source.get(name, url, "application/json")
            if not raw:
                return None
            try:
                self.journal[key] = src.project_submissions(json.loads(raw), historical)
            except (ValueError, TypeError):
                return None
        return self.journal[key]

    def listing(self):
        base = "https://data.sec.gov/submissions/"
        obj = self.page(f"sub-{self.cik}", f"{base}CIK{self.cik:010d}.json", False)
        result = src.Listing(obj, self.cik)
        # A reverse merger can occur years after this quarter under the same CIK. Fetch the
        # declared intervening shards as well: a missing 8-K 5.06 is not proof of continuity.
        pages = {name: self.page(name, base + name, True)
                 for name in result.missing_pages(self.lo, max(self.hi, result.last))}
        return src.Listing(obj, self.cik, pages) if pages else result

    def original(self, filing):
        if filing.cik != self.cik:
            return None
        index_key = "index:" + filing.accession
        proof_key = "facts:" + filing.accession
        if proof_key not in self.journal:
            blob, filename = None, None
            inline = src.PRIMARY.fullmatch(filing.primary) is not None
            # Before broad inline adoption use the actual filing index, never guess an old .xml basename.
            if inline and filing.filed >= "2019-01-01":
                blob = self.source.original(filing)
                if blob:
                    filename = filing.primary[:-4] + "_htm.xml"
            if not blob:
                if index_key not in self.journal:
                    raw = self.source.get(src.legacy_index_name(filing), filing.index_url(), "text/html")
                    self.journal[index_key] = src.legacy_instance(raw, filing) or NO_FILE
                filename = self.journal[index_key]
                if filename:
                    blob = self.source.get(filing.accession + "--" + filename, filing.document_url(filename),
                                           "application/xml")
            try:
                facts, focus = src.parse_xml(blob, filing)
            except (ParseError, ValueError):
                self.journal[proof_key] = None
                return None
            # Dates outside the interval are not inputs to the old-gap proof (CIK/form/fiscal end
            # and lifecycle fields are already checked separately). Include preceding 12 months
            # of filed start/end anchors to authenticate both neighbours and annual-minus-nine.
            facts = [r for r in facts if src.plus(self.lo, -380) <= r.end <= src.plus(self.hi, 110)]
            self.journal[proof_key] = [filename, focus, [astuple(f) for f in facts]]
        note = self.journal[proof_key]
        if not note or not isinstance(note, list) or len(note) != 3:
            return None
        try:
            filename, focus, rows = note
            filing.document_url(filename)
            if focus.get("DocumentType") != filing.form or focus.get("DocumentPeriodEndDate") != filing.end:
                return None
            facts = [src.Fact(*row) for row in rows]
            if any((r.accession, r.filed, r.form) != (filing.accession, filing.filed, filing.form) for r in facts):
                return None
            # Even if the income statement has no admissible quarter, the cover may prove
            # WHY it must stay empty (e.g. a pre-combination shell). Don't call that "no evidence".
            if COVER_FILE.fullmatch(filing.primary) and ".." not in filing.primary and (
                not focus.get("EntityShellCompany") or (not focus.get("SecurityExchangeName") and
                cover_can_change_result(filing, [*facts, *(r for r in self.companyfacts if r.accession == filing.accession)]))
            ):
                from filed_quarter_cover import cover_facts
                # A declared cover in the *same* filing, not a current ticker lookup. An older taxonomy
                # often omitted narrative checkboxes; a missing or ambiguous checkbox is not "No".
                key = "cover:" + filing.accession
                if key not in self.journal:
                    doc = self.source.get(filing.accession + "--" + filing.primary,
                                          filing.document_url(filing.primary), "text/html")
                    self.journal[key] = cover_facts(doc) if doc else {}
                cover = self.journal[key]
                if any(k in focus and k == "EntityShellCompany" and
                       (str(focus[k]).lower() in ("1", "true", "yes")) != (v == "true")
                       for k, v in cover.items()):
                    return None
                if cover.keys() - focus.keys():
                    focus = {**cover, **focus, "coverSource": filing.document_url(filing.primary)}
            return src.ParsedOriginal(facts, focus, filename)
        except (TypeError, ValueError, AttributeError):
            return None

def cover_can_change_result(filing, facts):
    """Do not spend a request on a cover when no filed revenue/net income could make a row."""
    tags = {*src.AMOUNTS["revenue"], *src.AMOUNTS["netIncome"]}
    dated = {(r.tag, r.start, r.end) for r in facts if r.tag in tags and not r.member}
    for tag, start, end in dated:
        if end != filing.end:
            continue
        if 79 <= src.days(start, end) <= 104:
            return True
        if any(t == tag and s == start and 80 <= src.days(e, end) <= 105 for t, s, e in dated):
            return True
    return False
