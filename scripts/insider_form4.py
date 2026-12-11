"""Deterministic SEC Ownership XML and amended-filing aggregation.

Only normalized public ownership/transaction facts are retained, not XML, remarks,
signatures, or owner addresses. This module does not perform network or disk I/O.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re
from xml.etree import ElementTree as ET


class FormError(ValueError):
    """Malformed, incomplete or mismatched upstream filing."""


_ARCHIVE = re.compile(r"(?:Archives/)?edgar/data/(\d+)/((\d{10})-\d{2}-\d{6})\.txt$")
_FORM = re.compile(r"^(4(?:/A)?)\s")
_INDEX_FIELDS = re.compile(r"\s(\d+)\s+(\d{4}-?\d{2}-?\d{2})\s+(\S+)\s*$")
_OWNERSHIP = re.compile(rb"<(?:[\w.-]+:)?ownershipDocument(?:\s[^>]*|)>.*?</(?:[\w.-]+:)?ownershipDocument\s*>", re.S)
_PLAN = re.compile(r"\b10b5[\s\-‐‑–—]*1\b", re.I)
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}$")
_CENT = Decimal(".01")


def parse_date(text: str) -> date:
    if _DATE.fullmatch(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            pass
    raise FormError("invalid filing date")


def parse_form_index(raw: bytes, index_day: date) -> dict[str, dict]:
    """Parse the SEC form-sorted index (fixed-width company name, not CSV)."""
    lines = raw.decode("latin-1").splitlines()
    separator = next(
        (i for i, line in enumerate(lines) if re.fullmatch(r"-{5,}\s*", line)),
        -1,
    )
    if separator < 1 or not re.search(r"Form Type\s+Company Name\s+CIK\s+Date Filed\s+File\s*Name", lines[separator - 1], re.I):
        raise FormError("invalid EDGAR form index header")
    activity = {}
    for line in lines[separator + 1:]:
        match = _FORM.match(line)
        if not match:
            continue
        form = match[1]
        fields = _INDEX_FIELDS.search(line)
        path = _ARCHIVE.fullmatch(fields[3]) if fields else None
        if fields is None or path is None or int(fields[1]) != int(path[1]):
            raise FormError("invalid EDGAR Form 4 index row")
        raw_day = fields[2]
        filing_day = parse_date(raw_day if len(raw_day) == 10 else f"{raw_day[:4]}-{raw_day[4:6]}-{raw_day[6:]}")
        if filing_day > index_day:
            raise FormError("future EDGAR filing date")
        accession = path[2]
        record = {"accession": accession, "form": form, "filed": filing_day.isoformat(), "path": f"edgar/data/{path[1]}/{accession}.txt"}
        if accession in activity:
            if any(activity[accession][k] != record[k] for k in ("form", "filed")):
                raise FormError("conflicting EDGAR accession in index")
            continue  # joint issuer/owner index rows can repeat the same accession
        activity[accession] = record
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


def parse_filing(raw: bytes, record: dict) -> dict:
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
    if _text(root, "documentType") != record["form"]:
        raise FormError("index/XML Form 4 type mismatch")
    filed = parse_date(record["filed"])
    report_period = parse_date(_text(root, "periodOfReport"))
    original = None
    if record["form"] == "4/A":
        original = parse_date(_text(root, "dateOfOriginalSubmission"))
        if original > filed:
            raise FormError("amendment predates original")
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
    footnotes = {f.get("id"): " ".join(f.itertext()) for f in root.findall("footnotes/footnote")}
    plan_filing = _truth(_text(root, "aff10b5One")) or bool(_PLAN.search(_text(root, "remarks")))
    trades = []
    for txn in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        # Keep row identity for amendments even when the corrected trade no
        # longer qualifies (e.g. P corrected to S, or flagged as a plan).
        day = parse_date(_text(txn, "transactionDate/value"))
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
