"""Conservative 10-Q supplement for the latest Yahoo EPS-only quarter."""
from collections import defaultdict
from copy import deepcopy
import re

from build_financials import PER_SHARE_FIELDS, SOURCE_MIXED, finite_number, parse_day, read_sections
from sec_parse import QUARTER_DAYS, YAHOO_QUARTER_MATCH_DAYS


# Direct, consolidated US GAAP income statement tags only. No YTD subtraction,
# bank/segment proxies or combining fields from different accessions.
TAGS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "grossProfit": ("GrossProfit",),
    "operatingIncome": ("OperatingIncomeLoss",),
    "netIncome": ("NetIncomeLoss",),
    "epsDiluted": ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
}

REQUIRED = tuple(k for k in TAGS if k != "operatingIncome")


def missing_receipted_operating_income(document):
    q = document.get("quarterly") or {}
    n = len(q.get("end") or ())
    values = q.get("values") or {}
    filings = q.get("secIncomeFiling") or ()
    return bool(n >= 2 and len(filings) == n and isinstance(filings[-1], dict)
                and (q.get("src") or [None])[-1] == "sec"
                and (values.get("operatingIncome") or [None])[-1] is None)


def supplement(document, cik, facts, now):
    """Return a new document only for a uniquely corroborated quarter."""
    if (not isinstance(facts, dict) or str(facts.get("cik")).zfill(10) != cik
            or document.get("market") != "US" or document.get("currency") != "USD"
            or document.get("foreignReporter")):
        return None
    q = document["quarterly"]
    n = len(q["end"])
    retrofit = missing_receipted_operating_income(document)
    if n < 2 or (not retrofit and q.get("src", ["yahoo"])[-1] != "yahoo"):
        return None
    fields = {k: v[-1] for k, v in q["values"].items() if v[-1] is not None}
    if "epsDiluted" not in fields or (not retrofit and fields.keys() - set(PER_SHARE_FIELDS)):
        return None
    fy, fq = q["fy"][-1], q["fq"][-1]
    if not fy or fq not in (1, 2, 3):
        return None
    label = parse_day(q["end"][-1])
    previous = parse_day((q.get("secEnd") or [None] * n)[-2] or q["end"][-2])
    gaap = facts.get("facts", {}).get("us-gaap", {})
    candidates = defaultdict(lambda: defaultdict(set))
    for field, tags in TAGS.items():
        unit = "USD/shares" if field == "epsDiluted" else "USD"
        for tag in tags:
            for fact in gaap.get(tag, {}).get("units", {}).get(unit, []):
                if (fact.get("form") != "10-Q" or fact.get("segment") is not None
                        or fact.get("fy") != fy or fact.get("fp") != f"Q{fq}"
                        or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", fact.get("accn") or "")
                        or finite_number(fact.get("val")) is None):
                    continue
                start, end, filed = (parse_day(fact.get(name)) for name in ("start", "end", "filed"))
                if (start and end and filed and end <= filed <= now.date()
                        and QUARTER_DAYS[0] <= (end - start).days <= QUARTER_DAYS[1]
                        and abs((end - label).days) <= YAHOO_QUARTER_MATCH_DAYS
                        and abs((start - previous).days - 1) <= YAHOO_QUARTER_MATCH_DAYS):
                    candidates[fact["accn"], filed, start, end][field].add(fact["val"])
    # Optional operating income cannot make another accession an income anchor.
    anchors = [(key, facts) for key, facts in candidates.items() if any(field in facts for field in REQUIRED)]
    if len(anchors) != 1:
        return None
    (accession, filed, _, end), matches = anchors[0]
    if any(len(matches[k]) != 1 for k in REQUIRED):
        return None
    values = {k: next(iter(matches[k])) for k in REQUIRED}
    operating = next(iter(matches["operatingIncome"])) if len(matches["operatingIncome"]) == 1 else None
    if (values.pop("epsDiluted") != fields["epsDiluted"] or values["revenue"] <= 0
            or values["grossProfit"] > values["revenue"]):
        return None

    if retrofit:
        receipt = q["secIncomeFiling"][-1]
        if (operating is None or receipt.get("cik") != cik or receipt.get("accession") != accession
                or receipt.get("filed") != filed.isoformat() or receipt.get("form") != "10-Q"
                or (q.get("secEnd") or [None])[-1] != end.isoformat()
                or any(fields.get(k) != v for k, v in values.items())):
            return None
        result = deepcopy(document)
        result["quarterly"]["values"].setdefault("operatingIncome", [None] * n)[-1] = operating
        result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
        read_sections(result)
        return result
    if operating is not None:
        values["operatingIncome"] = operating

    result = deepcopy(document)
    quarter = result["quarterly"]
    for field, value in values.items():
        quarter["values"].setdefault(field, [None] * n)[-1] = value
    # The builder already protects SEC rows against subsequent Yahoo rewrites.
    # Preserve the Yahoo axis and mark the original per-share data independently.
    quarter.setdefault("src", ["yahoo"] * n)[-1] = "sec"
    quarter.setdefault("fieldSrc", [None] * n)[-1] = {k: "yahoo" for k in fields}
    quarter.setdefault("secEnd", [None] * n)[-1] = end.isoformat()
    quarter.setdefault("secIncomeFiling", [None] * n)[-1] = {
        "cik": cik, "accession": accession, "filed": filed.isoformat(), "form": "10-Q",
    }
    result["source"] = SOURCE_MIXED
    result["generatedAt"] = now.isoformat().replace("+00:00", "Z")
    read_sections(result)
    return result
