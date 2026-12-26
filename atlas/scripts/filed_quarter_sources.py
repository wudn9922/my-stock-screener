"""Identity-, context- and period-checked SEC sources for the bounded US missing-quarter rotation."""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.etree import ElementTree as ET

# Only additive, entity-wide income-statement measures; never turn YTD EPS into a quarter.
AMOUNTS = {
    "revenue": (
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "SalesRevenueNet",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
    ),
    "netIncome": ("NetIncomeLoss",),
    "operatingCashFlow": ("NetCashProvidedByUsedInOperatingActivities",),
}
PER_SHARE = {
    "epsBasic": ("EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"),
    "epsDiluted": ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
}
JOINT = "NetIncomeLossPerOutstandingLimitedPartnershipAndGeneralPartnershipUnitBasicAndDiluted"
LP = {
    "epsBasic": ("NetIncomeLossPerOutstandingLimitedPartnershipUnitBasicNetOfTax", JOINT),
    "epsDiluted": ("NetIncomeLossNetOfTaxPerOutstandingLimitedPartnershipUnitDiluted", JOINT),
}
TAGS = {t for group in (AMOUNTS, PER_SHARE, LP) for tags in group.values() for t in tags}
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
PRIMARY = re.compile(r"[\w.\-]+\.htm", re.ASCII | re.IGNORECASE)
X = "{http://www.xbrl.org/2003/instance}"
DIM = "{http://xbrl.org/2006/xbrldi}"
NI = "{http://www.w3.org/2001/XMLSchema-instance}nil"
FORMS = {"10-Q", "10-K", "10-Q/A", "10-K/A", "10-QT", "10-KT", "10-QT/A", "10-KT/A"}
LIMIT = 25_000_000


def day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) and len(value) == 10 else None
    except ValueError:
        return None


def days(a, b):
    return (day(b) - day(a)).days if day(a) and day(b) else -10_000


def plus(value, n):
    return (day(value) + timedelta(days=n)).isoformat()


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = Decimal(str(value))
        if not n.is_finite() or abs(n) >= Decimal("1e20") or (n and abs(n) < Decimal("1e-12")):
            return None
        return int(n) if n == n.to_integral() else float(n)
    except (ValueError, InvalidOperation, OverflowError):
        return None


@dataclass(frozen=True)
class Filing:
    cik: int
    end: str
    accession: str
    form: str
    filed: str
    primary: str

    def url(self, xml=False):
        base = f"https://www.sec.gov/Archives/edgar/data/{self.cik}/{self.accession.replace('-', '')}/"
        if not self.primary:
            return base + self.accession + "-index.htm"
        return base + (self.primary[:-4] + "_htm.xml" if xml else self.primary)


@dataclass(frozen=True)
class Fact:
    tag: str
    start: str
    end: str
    value: float
    accession: str
    filed: str
    form: str
    member: str = ""
    fy: int | None = None
    fp: str = ""


def unit_for(tag):
    return "USD" if any(tag in tags for tags in AMOUNTS.values()) else "USD/shares"


def company_facts(payload, cik):
    gaap = ((payload or {}).get("facts") or {}).get("us-gaap") or {}
    if str((payload or {}).get("cik", "")).lstrip("0") != str(int(cik)):
        return []
    return [
        Fact(
            tag,
            row["start"],
            row["end"],
            number(row["val"]),
            row["accn"],
            row["filed"],
            row["form"],
            fy=row.get("fy"),
            fp=row.get("fp", ""),
        )
        for tag in TAGS & gaap.keys()
        for row in (gaap[tag].get("units") or {}).get(unit_for(tag), [])
        if day(row.get("start"))
        and day(row.get("end"))
        and day(row.get("filed"))
        and row.get("form") in FORMS
        and ACCESSION.fullmatch(row.get("accn", ""))
        and number(row.get("val")) is not None
    ]


class Listing:
    """A negative answer needs both neighbouring filings AND complete coverage of the filing-date range."""

    def __init__(self, obj, cik):
        self.valid, self.rows, self.first, self.last, self.older = False, [], "", "", []
        if not isinstance(obj, dict) or str(obj.get("cik", "")).lstrip("0") != str(cik):
            return
        filings = obj.get("filings") or {}
        columns = filings.get("recent") or {}
        names = ("form", "filingDate", "reportDate", "accessionNumber", "primaryDocument")
        arrays = [columns.get(n) for n in names]
        if not all(isinstance(a, list) and a for a in arrays) or len({len(a) for a in arrays}) != 1:
            return
        older = filings.get("files")
        if not isinstance(older, list) or any(
            not day(f.get("filingFrom")) or not day(f.get("filingTo")) for f in older
        ):
            return
        for form, filed, end, acc, primary in zip(*arrays, strict=True):
            if not day(filed):
                return
            if form in FORMS:
                if not day(end) or not day(filed) or not isinstance(acc, str) or not ACCESSION.fullmatch(acc):
                    return
                self.rows.append(Filing(cik, end, acc, form, filed, primary if isinstance(primary, str) else ""))
        self.older = [(r["filingFrom"], r["filingTo"]) for r in older]
        self.valid, self.first, self.last = True, min(arrays[1]), max(arrays[1])

    def no_quarter(self, lo, hi):
        return (
            self.valid
            and self.first <= lo
            and self.last >= hi
            and any(f.end <= lo for f in self.rows)
            and any(f.end >= hi for f in self.rows)
            and not any(lo < f.end < hi for f in self.rows)
            and not any(end >= lo for _, end in self.older)
        )


def parse_xml(blob, filing):
    """Return directly reported facts including a separate audit-only legal-entity list. No segment is publishable."""
    if not blob or len(blob) > LIMIT or b"<!DOCTYPE" in blob.upper() or b"<!ENTITY" in blob.upper():
        raise ValueError("missing/invalid instance")
    root = ET.fromstring(blob)
    if root.tag != X + "xbrl":
        raise ValueError("not an XBRL instance")
    contexts, units, focus, facts = {}, {}, {}, []
    namespaces = {}
    for event, value in ET.iterparse(BytesIO(blob), events=("start-ns", "start")):
        if event == "start":
            break
        namespaces[value[0]] = value[1]

    def qname(value):
        prefix, _, local = (value or "").rpartition(":")
        return namespaces.get(prefix, "") + "#" + local

    for ctx in root.findall(X + "context"):
        identifier = ctx.find(X + "entity/" + X + "identifier")
        if identifier is None or identifier.get("scheme") not in (
            "http://www.sec.gov/CIK",
            "https://www.sec.gov/CIK",
        ):
            continue
        if (identifier.text or "").lstrip("0") != str(filing.cik):
            continue
        segments = ctx.findall(X + "entity/" + X + "segment") + ctx.findall(X + "scenario")
        member = ""
        if segments:
            dimensions = list(segments[0])
            if (
                len(segments) != 1
                or len(dimensions) != 1
                or dimensions[0].tag != DIM + "explicitMember"
                or dimensions[0].get("dimension") != "dei:LegalEntityAxis"
                or not dimensions[0].text
            ):
                continue
            member = dimensions[0].text
        period = ctx.find(X + "period")
        if period is None:
            continue
        ident = ctx.get("id")
        if ident in contexts:
            raise ValueError("duplicate context")
        contexts[ident] = (
            period.findtext(X + "startDate"),
            period.findtext(X + "endDate") or period.findtext(X + "instant"),
            member,
        )
    for row in root.findall(X + "unit"):
        direct = row.findtext(X + "measure")
        num = row.findtext(X + "divide/" + X + "unitNumerator/" + X + "measure")
        den = row.findtext(X + "divide/" + X + "unitDenominator/" + X + "measure")
        if qname(direct) == "http://www.xbrl.org/2003/iso4217#USD" and len(row) == 1:
            units[row.get("id")] = "USD"
        if (
            qname(num) == "http://www.xbrl.org/2003/iso4217#USD"
            and qname(den) == "http://www.xbrl.org/2003/instance#shares"
        ):
            units[row.get("id")] = "USD/shares"
    for node in root:
        context = contexts.get(node.get("contextRef"))
        if not context or not node.text or node.get(NI) == "true":
            continue
        start, end, member = context
        ns, _, tag = node.tag.rpartition("}")
        if (
            re.fullmatch(r"\{https?://xbrl\.sec\.gov/dei/[^/]+", ns)
            and end == filing.end
            and not member
            and tag
            in ("DocumentType", "DocumentPeriodEndDate", "DocumentFiscalPeriodFocus", "DocumentFiscalYearFocus")
        ):
            focus.setdefault(tag, set()).add(node.text)
        if not re.fullmatch(r"\{https?://fasb\.org/us-gaap/[^/]+", ns) and not re.fullmatch(
            r"\{https?://xbrl\.fasb\.org/us-gaap/[^/]+", ns
        ):
            continue
        if tag in TAGS and units.get(node.get("unitRef")) == unit_for(tag) and day(start) and day(end):
            val = number(node.text)
            if val is not None:
                facts.append(Fact(tag, start, end, val, filing.accession, filing.filed, filing.form, member))
    if (
        focus.get("DocumentType") != {filing.form}
        or focus.get("DocumentPeriodEndDate") != {filing.end}
        or any(len(v) != 1 for v in focus.values())
    ):
        raise ValueError("CIK, filing type or end not authenticated")
    return facts, {k: next(iter(v)) for k, v in focus.items()}


def unique(rows, tags, start, end, accession=None):
    """Do not choose between conflicting total concepts or versions. Repeated identical facts are harmless."""
    chosen = [
        r
        for r in rows
        if not r.member
        and r.tag in tags
        and r.start == start
        and r.end == end
        and (accession is None or r.accession == accession)
    ]
    if len({r.value for r in chosen}) != 1:
        return None
    return max(chosen, key=lambda r: (r.filed, -tags.index(r.tag), r.accession))


def common_lp_symbol(blob, filing, symbol):
    """DEI cover-page pair in the same CIK/end/context: exclude preferred units, notes and multiple common classes."""
    try:
        parse_xml(blob, filing)  # identity, form, DEI end and decoding validated first
    except (ValueError, ET.ParseError):
        return False
    root = ET.fromstring(blob)
    valid = {
        ctx.get("id")
        for ctx in root.findall(X + "context")
        if (ctx.findtext(X + "entity/" + X + "identifier") or "").lstrip("0") == str(filing.cik)
        and (ctx.findtext(X + "period/" + X + "instant") or ctx.findtext(X + "period/" + X + "endDate")) == filing.end
    }
    by_context = {}
    for node in root:
        ns, _, tag = node.tag.rpartition("}")
        if not (
            node.get("contextRef") in valid
            and re.fullmatch(r"\{https?://xbrl\.sec\.gov/dei/[^/]+", ns)
            and tag in ("Security12bTitle", "TradingSymbol")
            and node.text
        ):
            continue
        by_context.setdefault(node.get("contextRef"), {}).setdefault(tag, set()).add(node.text.strip())
    common = set()
    for fields in by_context.values():
        titles, symbols = fields.get("Security12bTitle") or set(), fields.get("TradingSymbol") or set()
        if len(titles) == len(symbols) == 1:
            title = next(iter(titles)).lower()
            if (
                "common" in title
                and "unit" in title
                and not any(word in title for word in ("preferred", "warrant", "option", "debt"))
            ):
                common |= symbols
    return common == {symbol}
