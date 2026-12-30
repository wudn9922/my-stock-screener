"""Read EDGAR's actual XBRL instance attachment, including pre-inline filings.

The SEC filing index itself identifies the document with the EX-101.INS row. Never
select a guessed issuer/date name or a random .xml file (e.g. a calculation linkbase).
"""

from html.parser import HTMLParser
from urllib.parse import urlsplit

from filed_quarter_sources import Filing, LIMIT, XML_DOCUMENT


class _Index(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag == "td" and self.row is not None:
            self.cell = [[], []]
        elif tag == "a" and self.cell is not None:
            self.cell[1].append(dict(attrs).get("href", ""))

    def handle_data(self, data):
        if self.cell is not None:
            self.cell[0].append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None and self.row is not None:
            text, links = self.cell
            self.row.append((" ".join("".join(text).split()), links))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = self.cell = None


def legacy_index_name(filing: Filing):
    return filing.accession + "-index.htm"


def legacy_instance(blob, filing: Filing):
    """Return one official, same-accession XML exhibit filename or None.

    A wrong CIK or accession in the linked document path, malformed table row, more
    than one claimed instance, or a non-XML exhibit prevents selection.
    """
    if not blob or len(blob) > LIMIT:
        return None
    parser = _Index()
    try:
        parser.feed(blob.decode("utf-8", errors="replace"))
        parser.close()
    except (ValueError, UnicodeError):
        return None
    candidates = set()
    for row in parser.rows:
        # In legacy EDGAR rows (e.g. ALNT 2011 10-K), Description can
        # repeat the type verbatim. Only the official Type cell confirms it.
        if len(row) < 4 or row[3][0].upper() != "EX-101.INS":
            continue
        links = row[2][1]
        if len(links) != 1:
            return None
        try:
            target = urlsplit(links[0])
        except ValueError:
            return None
        if target.scheme not in ("", "https") or target.netloc not in ("", "www.sec.gov"):
            return None
        if target.query or target.fragment:
            return None
        prefix = f"/Archives/edgar/data/{filing.cik}/{filing.accession.replace('-', '')}/"
        filename = target.path.removeprefix(prefix)
        if filename == target.path or not XML_DOCUMENT.fullmatch(filename) or ".." in filename:
            return None
        candidates.add(filename)
    return next(iter(candidates)) if len(candidates) == 1 else None
