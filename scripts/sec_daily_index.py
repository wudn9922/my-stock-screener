"""Read EDGAR's public company-sorted daily index, shared by Form 4 and 8-K."""
from datetime import date
import re

_HEADER = re.compile(r"Company Name\s+Form Type\s+CIK\s+Date Filed\s+File\s*Name", re.I)
_SUFFIX = re.compile(
    r"\s+(\d{1,10})\s+(\d{4}-?\d{2}-?\d{2})\s+"
    r"(?:Archives/)?(edgar/data/(\d+)/\d{10}-\d{2}-\d{6}\.txt)\s*$"
)


def company_rows(body, day):
    """Yield the same fields as master.idx. Never turn bad input into a zero day."""
    lines = body.decode("latin-1").splitlines()
    header = next((i for i, line in enumerate(lines) if _HEADER.fullmatch(line.strip())), None)
    if header is None or header + 1 >= len(lines) or not re.fullmatch(r"-{5,}\s*", lines[header + 1]):
        raise ValueError("invalid SEC company index header")
    split = lines[header].lower().index("form type")
    found = False
    for line in lines[header + 2:]:
        if not line.strip():
            continue
        match = _SUFFIX.search(line)
        if not match or int(match[1]) != int(match[4]) or match.start(1) <= split:
            raise ValueError("invalid SEC company index row")
        # SEC fixed-width columns; a name or form can contain digits and spaces.
        name, form = line[:split].strip(), line[split:match.start(1)].strip()
        try:
            filed = date.fromisoformat(match[2])
        except ValueError:
            raise ValueError("invalid SEC company index date") from None
        if not name or not form or filed > day:
            raise ValueError("invalid SEC company index filing")
        found = True
        yield match[1], name, form, filed.isoformat(), match[3]
    if not found:
        raise ValueError("empty SEC company index")
