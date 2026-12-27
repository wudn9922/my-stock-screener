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
PUBLIC_FLOAT = "EntityPublicFloat"  # lifecycle proof only; never a returned financial field
ACCESSION = re.compile(r"\d{10}-\d{2}-\d{6}")
PRIMARY = re.compile(r"[\w.\-]+\.htm", re.ASCII | re.IGNORECASE)
XML_DOCUMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.xml", re.ASCII | re.IGNORECASE)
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

    def document_url(self, filename):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", filename) or ".." in filename:
            raise ValueError("unsafe filing document")
        return f"https://www.sec.gov/Archives/edgar/data/{self.cik}/{self.accession.replace('-', '')}/{filename}"

    def index_url(self):
        return self.document_url(self.accession + "-index.htm")

    def url(self, xml=False):
        if not self.primary:
            return self.index_url()
        return self.document_url(self.primary[:-4] + "_htm.xml" if xml else self.primary)


@dataclass(frozen=True)
class Original:
    """An instance bound to its SEC-listed file rather than an assumed _htm.xml URL."""

    blob: bytes
    filename: str

    def url(self, filing):
        return filing.document_url(self.filename)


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


@dataclass(frozen=True)
class ParsedOriginal:
    """Bounded evidence parsed from the authenticated SEC instance."""

    facts: list[Fact]
    focus: dict[str, str]
    filename: str


def unit_for(tag):
    return "USD" if any(tag in tags for tags in AMOUNTS.values()) else "USD/shares"


def company_facts(payload, cik):
    gaap = ((payload or {}).get("facts") or {}).get("us-gaap") or {}
    if str((payload or {}).get("cik", "")).lstrip("0") != str(int(cik)):
        return []
    amounts = [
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
    public = (((payload.get("facts") or {}).get("dei") or {}).get(PUBLIC_FLOAT) or {})
    amounts.extend(
        Fact(PUBLIC_FLOAT, row["end"], row["end"], number(row["val"]), row["accn"],
             row["filed"], row["form"], fy=row.get("fy"), fp=row.get("fp", ""))
        for row in (public.get("units") or {}).get("USD", [])
        if "start" not in row and day(row.get("end")) and day(row.get("filed"))
        and row["end"] <= row["filed"] and row.get("form") == "10-K"
        and ACCESSION.fullmatch(row.get("accn", "")) and (number(row.get("val")) or 0) > 0
    )
    return amounts


LIST_COLUMNS = ("form", "filingDate", "reportDate", "accessionNumber", "primaryDocument")


def project_submissions(obj, historical=False):
    """Keep the original proof-critical columns, descriptors and SEC items in a resumable cache."""
    if not isinstance(obj, dict):
        return obj

    def columns(block):
        if not isinstance(block, dict):
            return block
        return {k: v for k, v in block.items() if k in (*LIST_COLUMNS, "items")}

    if historical:
        return columns(obj)
    filings = obj.get("filings")
    if not isinstance(filings, dict):
        return {k: obj[k] for k in ("cik", "filings") if k in obj}
    return {
        "cik": obj.get("cik"),
        "filings": {
            "recent": columns(filings.get("recent")),
            "files": filings.get("files"),
        },
    }


class Listing:
    """A negative answer needs both neighbours AND the complete relevant filing-date window.

    SEC's old submissions shards are named by the issuer's primary submissions response.
    Each shard's bounds and count are checked against that descriptor. An incomplete,
    corrupt, conflicting or non-covered window can still return valid listed originals
    but must NOT establish absence.
    """

    def __init__(self, obj, cik, pages=None):
        self.valid, self.rows, self.first, self.last, self.older = False, [], "", "", []
        self.other_forms = []
        self._descriptors, self._loaded, self._complete_manifest = {}, set(), True
        if not isinstance(obj, dict) or str(obj.get("cik", "")).lstrip("0") != str(cik):
            return
        filings = obj.get("filings") or {}
        if not isinstance(filings, dict):
            return
        recent = self._read(filings.get("recent"), cik)
        older = filings.get("files")
        if recent is None or not isinstance(older, list):
            return
        for descriptor in older:
            if not isinstance(descriptor, dict):
                self._complete_manifest = False
                continue
            lo, hi = descriptor.get("filingFrom"), descriptor.get("filingTo")
            name, count = descriptor.get("name"), descriptor.get("filingCount")
            if not day(lo) or not day(hi) or lo > hi:
                self._complete_manifest = False
                continue
            self.older.append((lo, hi))
            if (
                not isinstance(name, str)
                or not re.fullmatch(fr"CIK{cik:010d}-submissions-[0-9]+\.json", name)
                or type(count) is not int
                or count <= 0
                or name in self._descriptors
            ):
                self._complete_manifest = False
                continue
            self._descriptors[name] = (lo, hi, count)
        all_items, self.first, self.last = recent
        for name, (lo, hi, count) in self._descriptors.items():
            page = self._read((pages or {}).get(name), cik)
            if page is None:
                continue
            rows, start, stop = page
            # Strict equality avoids granting a full negative receipt from a truncated cache.
            if start != lo or stop != hi or len(rows) != count:
                continue
            self._loaded.add(name)
            all_items.extend(rows)
            self.first, self.last = min(self.first, lo), max(self.last, hi)
        accessions = {}
        for form, filed, end, acc, primary, items in all_items:
            row = (form, filed, end, acc, primary, items)
            if acc in accessions and accessions[acc] != row:
                # Conflicting official blocks: not even safe to identify one original.
                self.rows, self.other_forms = [], []
                self._complete_manifest = False
                return
            accessions[acc] = row
        for form, filed, end, acc, primary, items in accessions.values():
            if form in FORMS:
                self.rows.append(Filing(cik, end, acc, form, filed, primary))
            else:
                self.other_forms.append((form, filed, end, acc, items))
        self.valid = True

    @staticmethod
    def _read(columns, cik):
        if not isinstance(columns, dict):
            return None
        arrays = [columns.get(n) for n in LIST_COLUMNS]
        if not all(isinstance(a, list) and a for a in arrays) or len({len(a) for a in arrays}) != 1:
            return None
        count = len(arrays[0])
        items = columns.get("items", [""] * count)
        if not isinstance(items, list) or len(items) != count:
            return None
        rows = []
        for form, filed, end, acc, primary, item in zip(*arrays, items, strict=True):
            if (
                not isinstance(form, str)
                or not day(filed)
                or not isinstance(acc, str)
                or not ACCESSION.fullmatch(acc)
                or (form in FORMS and not day(end))
            ):
                return None
            rows.append((form, filed, end, acc, primary if isinstance(primary, str) else "",
                         item if isinstance(item, str) else ""))
        return rows, min(arrays[1]), max(arrays[1])

    def missing_pages(self, lo, hi):
        """Fetch only old files which can include filings of a reported date in this window."""
        if not day(lo) or not day(hi) or lo > hi:
            return []
        stop = plus(hi, 110)
        return [
            name for name, (first, last, _) in sorted(
                self._descriptors.items(), key=lambda row: row[1][1], reverse=True
            ) if name not in self._loaded and first <= stop and lo <= last
        ]

    def covered(self, lo, hi):
        return (
            self.valid
            and self._complete_manifest
            and day(lo) is not None and day(hi) is not None and lo <= hi
            and self.first <= lo <= hi <= self.last
            and all(
                name in self._loaded
                for name, (first, last, _) in self._descriptors.items()
                if first <= hi and lo <= last
            )
        )

    def no_quarter(self, lo, hi):
        following = [f.filed for f in self.rows if f.end == hi]
        return (
            bool(following)
            and self.covered(lo, max(hi, min(following)))
            and any(f.end == lo for f in self.rows)
            and not any(lo < f.end < hi for f in self.rows)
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

    def lexical(value):
        # Old SEC XBRL instances commonly indent the lexical values. Strip
        # surrounding XML whitespace only; the exact QName/ISO date/CIK
        # validations below are unchanged.
        return value.strip() if value is not None else None

    def qname(value):
        prefix, _, local = (lexical(value) or "").rpartition(":")
        return namespaces.get(prefix, "") + "#" + local

    for ctx in root.findall(X + "context"):
        identifier = ctx.find(X + "entity/" + X + "identifier")
        if identifier is None or identifier.get("scheme") not in (
            "http://www.sec.gov/CIK",
            "https://www.sec.gov/CIK",
        ):
            continue
        if (lexical(identifier.text) or "").lstrip("0") != str(filing.cik):
            continue
        segments = ctx.findall(X + "entity/" + X + "segment") + ctx.findall(X + "scenario")
        member = ""
        if segments:
            dimensions = list(segments[0])
            if (
                len(segments) != 1
                or len(dimensions) != 1
                or dimensions[0].tag != DIM + "explicitMember"
                or lexical(dimensions[0].get("dimension")) != "dei:LegalEntityAxis"
                or not lexical(dimensions[0].text)
            ):
                continue
            member = lexical(dimensions[0].text)
        period = ctx.find(X + "period")
        if period is None:
            continue
        ident = ctx.get("id")
        if not ident or ident in contexts:
            raise ValueError("missing or duplicate context ID")
        contexts[ident] = (
            lexical(period.findtext(X + "startDate")),
            lexical(period.findtext(X + "endDate")) or lexical(period.findtext(X + "instant")),
            member,
        )
    unit_ids = set()
    for row in root.findall(X + "unit"):
        unit_id = row.get("id")
        if not unit_id or unit_id in unit_ids:
            raise ValueError("missing or duplicate unit ID")
        unit_ids.add(unit_id)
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
            and not member
            and (
                end == filing.end
                and tag in ("DocumentType", "DocumentPeriodEndDate", "DocumentFiscalPeriodFocus", "DocumentFiscalYearFocus")
                or day(end) and filing.end <= end <= filing.filed
                and tag in ("EntityShellCompany", "SecurityExchangeName")
            )
        ):
            value = lexical(node.text)
            if tag == "EntityShellCompany":
                value = value.lower()
                value = {"0": "false", "1": "true"}.get(value, value)
            focus.setdefault(tag, set()).add(value)
        if (
            re.fullmatch(r"\{https?://xbrl\.sec\.gov/dei/[^/]+", ns)
            and tag == PUBLIC_FLOAT and not member and start is None
            and day(end) and end <= filing.filed and filing.form == "10-K"
            and units.get(node.get("unitRef")) == "USD"
            and (number(node.text) or 0) > 0
        ):
            facts.append(Fact(tag, end, end, number(node.text), filing.accession, filing.filed, filing.form))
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
        or any(len(v) != 1 for k, v in focus.items()
               if k not in ("EntityShellCompany", "SecurityExchangeName"))
    ):
        raise ValueError("CIK, filing type or end not authenticated")
    return facts, {k: next(iter(v)) for k, v in focus.items() if len(v) == 1}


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
        return None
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


def legacy_index_name(filing):
    from filed_quarter_legacy_source import legacy_index_name as name

    return name(filing)


def legacy_instance(blob, filing):
    from filed_quarter_legacy_source import legacy_instance as choose

    return choose(blob, filing)
