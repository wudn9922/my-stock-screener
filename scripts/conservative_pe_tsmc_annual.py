"""TSMC's annual report on SEC Form 20-F: net revenue by geography (China share), read automatically.

TSMC's own investor site turns GitHub's runners away, so the quarterly Management Report is often unread.
The 20-F that TSMC files on EDGAR carries the same "revenue by geography" table as inline XBRL facts.
`fetch` makes one submissions request and, only when a newer 20-F is listed, one request for its main
document. It keeps the China share and the total in the SEC releases cache folder (saved by the same step).
`receipts` is offline and gives 2330.TW one geography source row for the analysis. When the filing changes
shape, nothing new is kept and the last year's row stays until it is too old to use.
"""

from __future__ import annotations

import argparse
import datetime as dt
from html import unescape
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/conservative-pe/sec-releases/issuer-tsmc-annual-geography.json"
SYMBOL = "2330.TW"
CIK = "0001046179"
VERSION = 1
KEEP_DAYS = 540  # an annual filing stays usable about as long as the reviewed annual rows
REVENUE = ("ifrs-full:Revenue", "ifrs-full:RevenueFromContractsWithCustomers",
           "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax", "us-gaap:Revenues")
CONTEXT = re.compile(r"<xbrli:context\b[^>]*\bid=\"([^\"]+)\"[^>]*>(.*?)</xbrli:context>", re.S | re.I)
MEMBER = re.compile(r"<xbrldi:explicitMember\b[^>]*\bdimension=\"([^\"]+)\"[^>]*>\s*([^<\s]+)\s*</xbrldi:explicitMember>",
                    re.S | re.I)
TYPED = re.compile(r"<xbrldi:typedMember\b", re.I)
START = re.compile(r"<xbrli:startDate>\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*</xbrli:startDate>", re.I)
END = re.compile(r"<xbrli:endDate>\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*</xbrli:endDate>", re.I)
FACT = re.compile(r"<ix:nonFraction\b([^>]*)>(.*?)</ix:nonFraction>", re.S | re.I)
ATTRIBUTE = re.compile(r"([A-Za-z:_-]+)=\"([^\"]*)\"")
DOCUMENT = re.compile(r"[A-Za-z0-9_.-]+\.html?")
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")


def china_member(member):
    """country:CN, srt:ChinaMember, tsm:ChinaMember and the like; never Taiwan or Hong Kong alone."""
    local = member.split(":", 1)[-1]
    return member.casefold() == "country:cn" or re.fullmatch(r"(?:Mainland)?China(?:Member)?", local, re.I) is not None


def contexts(body):
    """id -> (start, end, dimensions) for duration contexts without typed members."""
    found = {}
    for cid, inner in CONTEXT.findall(body):
        start, end = START.search(inner), END.search(inner)
        if not start or not end or TYPED.search(inner):
            continue
        found[cid] = (start[1], end[1], tuple(sorted(MEMBER.findall(inner))))
    return found


def number(attributes, text):
    value = re.sub(r"<[^>]+>", "", unescape(text)).strip().replace(",", "").replace(" ", "")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        return None
    if attributes.get("format", "").endswith(("numcommadecimal", "num-comma-decimal")):
        return None  # 1.234,5 style; TSMC uses dot decimals, so an unusual format is left unread
    amount = float(value) * 10 ** int(attributes.get("scale", "0") or 0)
    return -amount if attributes.get("sign") == "-" else amount


def parse(body):
    """China's share of the latest fiscal year's revenue, or None with a reason printed."""
    text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
    known = contexts(text)
    totals, china, axes = {}, {}, {}
    for raw, inner in FACT.findall(text):
        attributes = dict(ATTRIBUTE.findall(raw))
        if attributes.get("name") not in REVENUE or attributes.get("contextRef") not in known:
            continue
        start, end, dims = known[attributes["contextRef"]]
        days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
        if not 350 <= days <= 380:
            continue
        amount = number(attributes, inner)
        if amount is None or amount <= 0:
            continue
        for dimension, member in dims:
            if "geograph" in dimension.casefold():
                axes.setdefault(dimension, set()).add(member)
        if not dims:
            totals.setdefault((attributes["name"], end), amount)
        elif len(dims) == 1 and "geograph" in dims[0][0].casefold() and china_member(dims[0][1]):
            china.setdefault((attributes["name"], end), amount)
    paired = sorted((end, name) for name, end in china if (name, end) in totals)
    if not paired:
        members = sorted(m for values in axes.values() for m in values)[:12]
        print(f"TSMC 20-F: China revenue not found (contexts={len(known)} geography axes={sorted(axes)[:4]} "
              f"members={members} china={len(china)} totals={len(totals)})", flush=True)
        return None
    end, name = paired[-1]
    part, whole = china[(name, end)], totals[(name, end)]
    if not 0 < part < whole:
        return None
    return dict(end=end, china=part, total=whole)


def read(path=CACHE):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    keys = {"version", "accession", "url", "date", "end", "china", "total"}
    if not isinstance(data, dict) or set(data) != keys or data["version"] != VERSION:
        return None
    if (not isinstance(data["url"], str)
            or not data["url"].startswith(f"https://www.sec.gov/Archives/edgar/data/{int(CIK)}/")
            or not all(type(data[k]) in (int, float) and data[k] > 0 for k in ("china", "total"))
            or not data["china"] < data["total"]):
        return None
    try:
        dt.date.fromisoformat(data["date"]), dt.date.fromisoformat(data["end"])
    except (TypeError, ValueError):
        return None
    return data


def newest_20f(submissions):
    recent = submissions.get("filings", {}).get("recent", {})
    rows = zip(recent.get("form", []), recent.get("accessionNumber", []), recent.get("filingDate", []),
               recent.get("primaryDocument", []), strict=False)
    for form, accession, day, document in rows:  # EDGAR lists the newest first
        if form == "20-F" and ACCESSION.fullmatch(str(accession)) and DOCUMENT.fullmatch(str(document)):
            return dict(accession=accession, date=day, document=document)
    return None


def fetch(path=CACHE, *, http=None):
    """Returns 'kept', 'current' or 'unchanged'. Never raises for an outage."""
    if http is None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from build_sec_radar import SecHttp
        http = SecHttp({})
    try:
        filing = newest_20f(json.loads(http.get(f"https://data.sec.gov/submissions/CIK{CIK}.json")))
        if filing is None:
            print("TSMC 20-F: none listed", flush=True)
            return "unchanged"
        old = read(path)
        if old and old["accession"] == filing["accession"]:
            return "current"
        url = (f"https://www.sec.gov/Archives/edgar/data/{int(CIK)}/{filing['accession'].replace('-', '')}/"
               f"{filing['document']}")
        found = parse(http.get(url))
    except Exception as error:  # noqa: BLE001 - optional context; the analysis goes on without it
        print(f"TSMC 20-F not read ({type(error).__name__})", flush=True)
        return "unchanged"
    if not found:
        return "unchanged"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(path).with_suffix(".tmp")
    temporary.write_text(json.dumps(dict(version=VERSION, accession=filing["accession"], url=url,
                                         date=filing["date"], **found)))
    temporary.replace(path)
    print(f"TSMC 20-F FY{found['end'][:4]}: China {found['china'] / found['total']:.1%} of revenue", flush=True)
    return "kept"


def receipts(public, today, *, path=CACHE):
    """One geography row for TSMC: the China share of its newest annual report."""
    from scripts import conservative_pe_quantitative as quantitative

    if public.get("symbol") != SYMBOL:
        return []
    data = read(path)
    if not data:
        return []
    day, end = dt.date.fromisoformat(data["date"]), dt.date.fromisoformat(data["end"])
    if not end <= day <= today or (today - end).days > KEEP_DAYS:
        return []
    share = round(data["china"] / data["total"] * 100, 1)
    figure = f"{share:g}%"
    excerpt = (f"FY{end.year} Form 20-F net revenue by geography: China {figure} of net revenue "
               f"(NT${data['china'] / 1e6:,.1f} million of NT${data['total'] / 1e6:,.1f} million).")
    return [quantitative.source_row("geography", "official-filing", data["url"], day.isoformat(), excerpt,
                                    figure, share / 100, period=end.isoformat())]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["fetch"])
    cli.parse_args()
    print(f"TSMC 20-F geography: {fetch()}")


if __name__ == "__main__":
    main()
