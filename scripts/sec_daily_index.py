"""Read EDGAR's public company-sorted daily index, shared by Form 4 and 8-K."""
from datetime import date
import re

_HEADER = re.compile(r"Company Name\s+Form Type\s+CIK\s+Date Filed\s+File\s*Name", re.I)
_SUFFIX = re.compile(
    r"\s+(\d{1,10})\s+(\S+)\s+"
    r"(?:Archives/)?(edgar/data/(\d+)/\d{10}-\d{2}-\d{6}\.txt)\s*$"
)


def index_lines(body):
    """Return the heading and rows, preserving the fixed-width form offset."""
    lines = body.decode("latin-1").splitlines()
    for i, line in enumerate(lines):
        if i and re.fullmatch(r"-{5,}\s*", line):
            heading = lines[i - 1]
            # SEC's form.20261204.idx and company.20261211.idx wrap after CIK.
            # Fold only this boundary, never a filing row or arbitrary preamble.
            if i >= 2 and re.fullmatch(r"\s*Date Filed\s+File\s*Name\s*", heading, re.I):
                if re.search(r"\bCIK\s*$", lines[i - 2], re.I):
                    heading = lines[i - 2] + " " + heading
            return heading, lines[i + 1:]
    return "", []


def company_rows(body, day, *, raw_ownership_dates=False):
    """Yield the same fields as master.idx. Never turn bad input into a zero day."""
    heading, rows = index_lines(body)
    if not _HEADER.fullmatch(heading.strip()):
        raise ValueError("invalid SEC company index header")
    split = heading.lower().index("form type")
    found = False
    for line in rows:
        if not line.strip():
            continue
        match = _SUFFIX.search(line)
        if not match or int(match[1]) != int(match[4]) or match.start(1) <= split:
            raise ValueError("invalid SEC company index row")
        # SEC fixed-width columns; a name or form can contain digits and spaces.
        name, form = line[:split].strip(), line[split:match.start(1)].strip()
        if raw_ownership_dates and name and form in {"4", "4/A"}:
            # The Form 4 collector audits source dates after checking the
            # accession. Other consumers retain strict validation here.
            found = True
            yield match[1], name, form, match[2], match[3]
            continue
        try:
            if not re.fullmatch(r"\d{4}-?\d{2}-?\d{2}", match[2]):
                raise ValueError
            filed = date.fromisoformat(match[2])
        except ValueError:
            raise ValueError("invalid SEC company index date") from None
        if not name or not form or filed > day:
            raise ValueError("invalid SEC company index filing")
        found = True
        yield match[1], name, form, filed.isoformat(), match[3]
    if not found:
        raise ValueError("empty SEC company index")
