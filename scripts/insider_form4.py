"""Deterministic SEC Ownership XML and amended-filing aggregation.

Only normalized public ownership/transaction facts are retained, not XML, remarks,
signatures, or owner addresses. This module does not perform network or disk I/O.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re
from xml.etree import ElementTree as ET

if __package__:
    from .sec_daily_index import index_lines
else:
    from sec_daily_index import index_lines


class FormError(ValueError):
    """Malformed, incomplete or mismatched upstream filing."""


_ARCHIVE = re.compile(r"(?:Archives/)?edgar/data/(\d+)/((\d{10})-\d{2}-\d{6})\.txt$")
_FORM = re.compile(r"^(4(?:/A)?)\s")
_INDEX_FIELDS = re.compile(r"\s([0-9]{1,10})\s+(\S+)\s+(\S+)\s*$")
_OWNERSHIP = re.compile(rb"<(?:[\w.-]+:)?ownershipDocument(?:\s[^>]*|)>.*?</(?:[\w.-]+:)?ownershipDocument\s*>", re.S)
_PLAN = re.compile(r"\b10b5[\s\-‐‑–—]*1\b", re.I)
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}")
_XML_DATE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(?:Z|[+-](?:(?:0[0-9]|1[0-3]):[0-5][0-9]|14:00))")
_CENT = Decimal(".01")


def parse_date(text: str, *, ownership_xml=False) -> date:
    # EDGAR Ownership XML uses YYYY-MM-DD; daily indexes/SGML use YYYYMMDD.
    # Do not guess locale, accept a mixed separator, or truncate a timestamp.
    if ownership_xml and isinstance(text, str) and (match := _XML_DATE.fullmatch(text)):
        # xs:date denotes a calendar date; do not shift it through UTC.
        text = match[1]
    if isinstance(text, str) and _DATE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            pass
    raise FormError("invalid filing date")


class DateAudit:
    """Only recover source date defects, never malformed identity or transport."""

    def __init__(self, warn):
        self.warn = warn
        self.skipped = Counter()
        self.uncertain_amendments = set()
        self.undated_amendments = {}

    def read(self, value, field, accession, row=0):
        try:
            return parse_date(value.strip(), ownership_xml=field.startswith("xml."))
        except FormError:
            self.skipped[field] += 1
            if self.skipped.total() <= 8:
                # No response body, names, arbitrary tokens or workflow commands.
                sample = value[:32] if re.fullmatch(r"[0-9TtZz:/+. -]*", value) else "<redacted>"
                if len(value) > 32:
                    sample += "..."
                ref = accession if re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession) else "?"
                self.warn(f"invalid filing date: {field} accession={ref} row={row} raw={sample!r}")
            return None


def parse_form_index(raw: bytes, index_day: date, *, audit=None) -> dict[str, dict]:
    """Parse the SEC form-sorted index (fixed-width company name, not CSV)."""
    heading, rows = index_lines(raw)
    if not re.fullmatch(r"Form Type\s+Company Name\s+CIK\s+Date Filed\s+File\s*Name", heading.strip(), re.I):
        raise FormError("invalid EDGAR form index header")
    activity = {}
    skipped = 0
    for row, line in enumerate(rows, 1):
        match = _FORM.match(line)
        if not match:
            continue
        form = match[1]
        fields = _INDEX_FIELDS.search(line)
        path = _ARCHIVE.fullmatch(fields[3]) if fields else None
        if fields is None or path is None or int(fields[1]) != int(path[1]):
            raise FormError("invalid EDGAR Form 4 index row")
        raw_day = fields[2]
        filing_day = audit.read(raw_day, "index.dateFiled", path[2], row) if audit else parse_date(raw_day)
        if filing_day is None:
            if form == "4/A":
                # Only the XML can identify which issuer may have a correction.
                audit.undated_amendments[path[2]] = f"edgar/data/{path[1]}/{path[2]}.txt"
            skipped += 1
            continue
        if filing_day > index_day:
            raise FormError("future EDGAR filing date")
        accession = path[2]
        filer = _cik(path[1])
        record = {"accession": accession, "form": form, "filed": filing_day.isoformat(),
                  "path": f"edgar/data/{path[1]}/{accession}.txt", "filers": [filer]}
        if accession in activity:
            if any(activity[accession][k] != record[k] for k in ("form", "filed")):
                raise FormError("conflicting EDGAR accession in index")
            if filer not in activity[accession]["filers"]:
                activity[accession]["filers"].append(filer)
            continue  # joint issuer/owner index rows can repeat the same accession
        activity[accession] = record
    if skipped and not activity:
        raise FormError(f"no valid EDGAR Form 4 index dates; skipped={skipped}")
    return activity


def _text(node: ET.Element, path: str) -> str:
    return " ".join((node.findtext(path) or "").split())


def _truth(value: str) -> bool:
    return value.casefold() in {"1", "true", "y", "yes"}


def _cik(value: str) -> str:
    if not re.fullmatch(r"[0-9]{1,10}", value) or int(value) == 0:
        raise FormError("invalid EDGAR CIK")
    return value.zfill(10)


def _money(value: str) -> Decimal | None:
    try:
        val = Decimal(value)
    except InvalidOperation:
        return None
    return val if val.is_finite() and Decimal(0) < val < Decimal("1e15") else None


def normalize_symbol(raw: str) -> str:
    return raw.strip().upper().replace("-", ".")


def _ownership_document(raw: bytes, form: str) -> ET.Element:
    """Read either standalone XML or the XML document embedded in the indexed text."""
    docs = _OWNERSHIP.findall(raw)
    if len(docs) != 1:
        raise FormError("missing or multiple EDGAR ownership XML documents")
    try:
        root = ET.fromstring(docs[0])
    except ET.ParseError as exc:
        raise FormError("invalid EDGAR ownership XML") from exc
    # Some producers use an XML namespace; ownership tags remain the same.
    for el in root.iter():
        el.tag = el.tag.rsplit("}", 1)[-1]
    if _text(root, "documentType") != form:
        raise FormError("index/XML Form 4 type mismatch")
    return root


def filing_issuer(raw: bytes, form: str) -> tuple[str, str]:
    issuer = _ownership_document(raw, form).find("issuer")
    if issuer is None:
        raise FormError("missing EDGAR issuer")
    return _cik(_text(issuer, "issuerCik")), normalize_symbol(_text(issuer, "issuerTradingSymbol"))


def amendment_issuer(raw: bytes) -> str:
    """No guesses about an undated amendment or its trading activity."""
    return _cik(_text(_ownership_document(raw, "4/A"), "issuer/issuerCik"))


def parse_filing(raw: bytes, record: dict, *, audit=None) -> dict | None:
    root = _ownership_document(raw, record["form"])
    filed = parse_date(record["filed"])
    issuer = _cik(_text(root, "issuer/issuerCik"))
    symbol = normalize_symbol(_text(root, "issuer/issuerTradingSymbol"))
    owners = {}
    for owner in root.findall("reportingOwner"):
        key = _cik(_text(owner, "reportingOwnerId/rptOwnerCik"))
        name = _text(owner, "reportingOwnerId/rptOwnerName")
        title = _text(owner, "reportingOwnerRelationship/officerTitle")
        role = title or " / ".join(
            friendly for flag, friendly in [
                ("isDirector", "董事"), ("isOfficer", "高階主管"),
                ("isTenPercentOwner", "持股逾一成股東"), ("isOther", "其他內部人"),
            ]
            if _truth(_text(owner, f"reportingOwnerRelationship/{flag}"))
        ) or "未申報職稱"
        if not name:
            raise FormError("missing reporting owner name")
        owners[key] = {"name": name, "title": role}

    if not owners:
        raise FormError("missing EDGAR reporting owner")

    def xml_date(node, field, row=0):
        value = node.findtext(field) or ""
        if audit is None:
            return parse_date(value.strip(), ownership_xml=True)
        return audit.read(value, "xml." + field, record["accession"], row)

    amended = record["form"] == "4/A"
    report_period = xml_date(root, "periodOfReport")
    original = xml_date(root, "dateOfOriginalSubmission") if amended else None
    if original and original > filed:
        raise FormError("amendment predates original")
    if not report_period or (amended and not original):
        if amended:
            audit.uncertain_amendments.add((issuer, original))
        return None
    footnotes = {f.get("id"): " ".join(f.itertext()) for f in root.findall("footnotes/footnote")}
    plan_filing = _truth(_text(root, "aff10b5One")) or bool(_PLAN.search(_text(root, "remarks")))
    trades = []
    for row, txn in enumerate(root.findall("nonDerivativeTable/nonDerivativeTransaction"), 1):
        # Keep row identity for amendments even when the corrected trade no
        # longer qualifies (e.g. P corrected to S, or flagged as a plan).
        day = xml_date(txn, "transactionDate/value", row)
        if day is None:
            if amended:
                # A P -> S correction with no matching date cannot safely
                # leave the original purchase in the output.
                audit.uncertain_amendments.add((issuer, original))
            continue
        security = _text(txn, "securityTitle/value").casefold()
        ownership = _text(txn, "ownershipNature/directOrIndirectOwnership/value").upper()
        code = _text(txn, "transactionCoding/transactionCode").upper()
        direction = _text(txn, "transactionAmounts/transactionAcquiredDisposedCode/value").upper()
        shares = _money(_text(txn, "transactionAmounts/transactionShares/value"))
        price = _money(_text(txn, "transactionAmounts/transactionPricePerShare/value"))
        plan_txn = any(_PLAN.search(footnotes.get(ref.get("id"), "")) for ref in txn.iter("footnoteId"))
        lag = (filed - day).days
        amount = None
        if code == "P" and direction == "A" and shares and price and 0 <= lag <= 30 and not (plan_filing or plan_txn):
            amount = str(shares * price)
        trades.append({"date": day.isoformat(), "security": security, "ownership": ownership, "amount": amount})

    return {"accession": record["accession"], "issuer": issuer, "symbol": symbol,
            "filed": filed.isoformat(), "original": original.isoformat() if original else None,
            "period": report_period.isoformat(), "owners": owners, "plan": plan_filing, "trades": trades}


def _amend_key(doc):
    return doc["issuer"], tuple(sorted(doc["owners"])), doc["original"] or doc["filed"]


def _txn_key(txn):
    return txn["date"], txn["security"], txn["ownership"]


def reconciled(filings: list[dict]) -> list[dict]:
    """Apply partial amendments without silently counting ambiguous duplicates."""
    originals = defaultdict(list)
    amendments = []
    for doc in sorted(filings, key=lambda row: (row["filed"], row["accession"])):
        if doc["original"]:
            amendments.append(doc)
        else:
            originals[_amend_key(doc)].append(dict(doc))
    for amend in amendments:
        group = originals[_amend_key(amend)]
        same_period = [doc for doc in group if doc["period"] == amend["period"]]
        candidates = same_period or group
        if len(candidates) != 1:
            # A corrected row could duplicate any matching original. Suppress the
            # ambiguous originals rather than report a false cluster or amount.
            for doc in candidates:
                group.remove(doc)
            continue
        current = candidates[0]
        old_rows = current["trades"]
        corrected = {_txn_key(t) for t in amend["trades"]}
        # The filing-wide checkbox can correct prior rows not repeated in a partial amendment.
        current["trades"] = amend["trades"] + [
            row for row in old_rows
            if not amend["plan"] and _txn_key(row) not in corrected
        ] if corrected <= {_txn_key(row) for row in old_rows} else amend["trades"]
        current["owners"] = amend["owners"]
        current["symbol"] = amend["symbol"] or current["symbol"]
    return [doc for group in originals.values() for doc in group]


def _format_amount(value: Decimal) -> float:
    with localcontext() as context:
        context.prec = 48  # handle decimal cents even for large aggregated values
        return float(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def aggregate(filings: list[dict], symbols: set[str], as_of: date) -> dict:
    """Group joint reporting owners conservatively and count each purchase once."""
    by_symbol = defaultdict(list)
    names = {normalize_symbol(symbol): symbol for symbol in sorted(symbols)}
    start, cluster_start = as_of - timedelta(days=89), as_of - timedelta(days=29)
    for doc in reconciled(filings):
        symbol = names.get(doc["symbol"])
        if not symbol:
            continue
        for txn in doc["trades"]:
            if txn["amount"] is None or not start <= parse_date(txn["date"]) <= as_of:
                continue
            by_symbol[symbol].append((txn, doc["owners"]))
    output = {}
    for symbol, rows in sorted(by_symbol.items()):
        # Connected joint reports are treated as a single reporting group. Do not
        # multiply their dollar volume or manufacture three buyers from one joint account.
        groups = []
        for txn, owners in sorted(rows, key=lambda row: row[0]["date"]):
            touching = [group for group in groups if group["owners"].keys() & owners.keys()]
            team = {}
            for group in touching:
                team.update(group["owners"])
            team.update(owners)
            trades = [trade for group in touching for trade in group["trades"]] + [txn]
            groups = [group for group in groups if group not in touching] + [{"owners": team, "trades": trades}]
        insiders = []
        recent = 0
        total = Decimal(0)
        for group in groups:
            a = sum((Decimal(txn["amount"]) for txn in group["trades"]), Decimal(0))
            total += a
            last = max(txn["date"] for txn in group["trades"])
            recent += parse_date(last) >= cluster_start
            people = [owner for _, owner in sorted(group["owners"].items())]
            insiders.append({"name": " / ".join(x["name"] for x in people),
                             "title": " / ".join(dict.fromkeys(x["title"] for x in people)),
                             "amount": _format_amount(a), "lastDate": last})
        insiders.sort(key=lambda item: (-item["amount"], item["name"]))
        output[symbol] = {"insiderCount": len(insiders), "totalAmount": _format_amount(total),
                          "lastDate": max(x["lastDate"] for x in insiders),
                          "clusterBuy": recent >= 3, "insiders": insiders}
    return output
