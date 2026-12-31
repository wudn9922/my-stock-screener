"""Prove the registrant of actual S-1/F-1/424B facts, not a pre-merger shell.

Companyfacts ordinarily contains no DEI strings. Read those from the *same* SEC-listed
registration instance when available, and never use a cover to certify another accession.
"""

import re
from xml.etree import ElementTree as ET

from filed_quarter_sources import Filing, LIMIT, PRIMARY, X, NI

TAGS = {
    "EntityRegistrantName",
    "EntityShellCompany",
    "EntityCentralIndexKey",
    "DocumentType",
}
DEI = re.compile(r"\{https?://xbrl\.sec\.gov/dei/[^/}]+\}(\w+)")


def verified(blob, cik, sub_name, form):
    if (
        not blob
        or len(blob) > LIMIT
        or b"<!DOCTYPE" in blob.upper()
        or b"<!ENTITY" in blob.upper()
    ):
        return False
    try:
        root = ET.fromstring(blob)
    except ET.ParseError:
        return False
    if root.tag != X + "xbrl":
        return False
    ctx, seen = set(), set()
    for node in root.findall(X + "context"):
        cid = node.get("id")
        if not cid or cid in seen:
            return False
        seen.add(cid)
        idnode = node.find(X + "entity/" + X + "identifier")
        if (
            idnode is None
            or idnode.get("scheme")
            not in {"http://www.sec.gov/CIK", "https://www.sec.gov/CIK"}
            or (idnode.text or "").strip().zfill(10) != cik
            or node.find(X + "entity/" + X + "segment") is not None
            or node.find(X + "scenario") is not None
        ):
            continue
        ctx.add(cid)
    fields = {tag: set() for tag in TAGS}
    for n in root:
        m = DEI.fullmatch(n.tag)
        if (
            m
            and m[1] in TAGS
            and n.get("contextRef") in ctx
            and n.get(NI) not in {"1", "true"}
            and n.text
        ):
            fields[m[1]].add(" ".join(n.text.split()).casefold())
    return (
        bool(sub_name)
        and fields["EntityRegistrantName"] == {" ".join(sub_name.split()).casefold()}
        and fields["EntityShellCompany"] in ({"false"}, {"0"}, {"no"})
        and len(fields["EntityCentralIndexKey"]) == 1
        and next(iter(fields["EntityCentralIndexKey"])).zfill(10) == cik
        and fields["DocumentType"] == {form.casefold()}
    )


def filing_for(cik, acc, r):
    primary = r["primaryDocument"]
    if r["isInlineXBRL"] != "1" or not PRIMARY.fullmatch(primary) or ".." in primary:
        return None
    return Filing(int(cik), "", acc, r["form"], r["filingDate"], primary)
