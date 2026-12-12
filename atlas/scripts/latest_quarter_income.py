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
    "netIncome": ("NetIncomeLoss",),
    "epsDiluted": ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
}


def supplement(document, cik, facts, now):
    """Return a new document only for a uniquely corroborated quarter."""
    if (not isinstance(facts, dict) or str(facts.get("cik")).zfill(10) != cik
            or document.get("market") != "US" or document.get("currency") != "USD"
            or document.get("foreignReporter")):
        return None
    q = document["quarterly"]
    n = len(q["end"])
    if n < 2 or q.get("src", ["yahoo"])[-1] != "yahoo":
        return None
    fields = {k: v[-1] for k, v in q["values"].items() if v[-1] is not None}
    if "epsDiluted" not in fields or fields.keys() - set(PER_SHARE_FIELDS):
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
    if len(candidates) != 1:
        return None
    (accession, filed, _, end), matches = next(iter(candidates.items()))
    if any(len(matches[k]) != 1 for k in TAGS):
        return None
    values = {k: next(iter(matches[k])) for k in TAGS}
    if (values.pop("epsDiluted") != fields["epsDiluted"] or values["revenue"] <= 0
            or values["grossProfit"] > values["revenue"]):
        return None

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
