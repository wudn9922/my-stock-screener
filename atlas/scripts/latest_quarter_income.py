"""Same-filing 10-Q supplement for the latest Yahoo EPS-only quarter."""
from collections import defaultdict
from copy import deepcopy
import re

from build_financials import PER_SHARE_FIELDS, SOURCE_MIXED, finite_number, parse_day, read_sections
from sec_parse import QUARTER_DAYS, YAHOO_QUARTER_MATCH_DAYS
from sec_total_debt import Debts


# Direct, consolidated US GAAP facts only. No YTD subtraction, bank/segment
# proxies or combining different accession numbers.
TAGS = {
    "revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
    "grossProfit": ("GrossProfit",),
    "operatingIncome": ("OperatingIncomeLoss",),
    "pretaxIncome": (
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    ),
    "taxProvision": ("IncomeTaxExpenseBenefit",),
    "operatingCashFlow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
    "netIncome": ("NetIncomeLoss",),
    "epsDiluted": ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"),
}

REQUIRED = ("revenue", "grossProfit", "netIncome", "epsDiluted")
# Each tag's facts must be instantaneous at the confirmed SEC quarter end.
BALANCE_TAGS = {
    "equity": ("StockholdersEquity",),
    "totalAssets": ("Assets",),
    "cashBase": ("CashAndCashEquivalentsAtCarryingValue",),
    "cashInvestments": ("ShortTermInvestments", "MarketableSecuritiesCurrent"),
}
NEEDS_RECHECK = ("operatingIncome", "pretaxIncome", "taxProvision", "equity", "totalAssets")


def singleton(values):
    return next(iter(values)) if len(values) == 1 else None


def filing_facts(gaap, tags, unit, fy, fq):
    for tag in tags:
        for fact in gaap.get(tag, {}).get("units", {}).get(unit, []):
            if (fact.get("form") == "10-Q" and fact.get("segment") is None
                    and fact.get("fy") == fy and fact.get("fp") == f"Q{fq}"
                    and re.fullmatch(r"\d{10}-\d{2}-\d{6}", fact.get("accn") or "")
                    and finite_number(fact.get("val")) is not None):
                yield fact


def balance_values(gaap, fy, fq, accession, filed, end, cik=None):
    selected = {}
    for key, tags in BALANCE_TAGS.items():
        matched = {
            fact["val"] for fact in filing_facts(gaap, tags, "USD", fy, fq)
            if fact["accn"] == accession and parse_day(fact.get("filed")) == filed
            and parse_day(fact.get("end")) == end and "start" not in fact
        }
        selected[key] = singleton(matched)
    fields = {key: selected[key] for key in ("equity", "totalAssets") if selected[key] is not None}
    # Match the canonical definitions without guessing missing components or double counting.
    cash = (selected["cashBase"], selected["cashInvestments"])
    if all(value is not None and value >= 0 for value in cash):
        fields["cash"] = sum(cash)
    debt, _ = Debts({"cik": cik, "facts": {"us-gaap": gaap}}).select(
        end, ("quarterly",), today=filed.isoformat(), accession=accession)
    if debt is not None and debt.filing.filed == filed.isoformat():
        fields["totalDebt"] = debt.value
    if "totalAssets" in fields and fields["totalAssets"] <= 0:
        del fields["totalAssets"]
    return fields


def incomplete_receipted_quarter(document):
    q = document.get("quarterly") or {}
    n = len(q.get("end") or ())
    values = q.get("values") or {}
    filings = q.get("secIncomeFiling") or ()
    return bool(n >= 2 and len(filings) == n and isinstance(filings[-1], dict)
                and (q.get("src") or [None])[-1] == "sec"
                and any((values.get(key) or [None])[-1] is None for key in NEEDS_RECHECK))


def supplement(document, cik, facts, now):
    """Return a new document only for a uniquely corroborated quarter."""
    if (not isinstance(facts, dict) or str(facts.get("cik")).zfill(10) != cik
            or document.get("market") != "US" or document.get("currency") != "USD"
            or document.get("foreignReporter")):
        return None
    q = document["quarterly"]
    n = len(q["end"])
    retrofit = incomplete_receipted_quarter(document)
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
        for fact in filing_facts(gaap, tags, unit, fy, fq):
            start, end, filed = (parse_day(fact.get(name)) for name in ("start", "end", "filed"))
            if (start and end and filed and end <= filed <= now.date()
                    and QUARTER_DAYS[0] <= (end - start).days <= QUARTER_DAYS[1]
                    and abs((end - label).days) <= YAHOO_QUARTER_MATCH_DAYS
                    and abs((start - previous).days - 1) <= YAHOO_QUARTER_MATCH_DAYS):
                candidates[fact["accn"], filed, start, end][field].add(fact["val"])
    # Optional statement fields cannot make another accession an income anchor.
    anchors = [(key, facts) for key, facts in candidates.items() if any(field in facts for field in REQUIRED)]
    if len(anchors) != 1:
        return None
    (accession, filed, _, end), matches = anchors[0]
    if any(len(matches[k]) != 1 for k in REQUIRED):
        return None
    values = {k: next(iter(matches[k])) for k in REQUIRED}
    if (values.pop("epsDiluted") != fields["epsDiluted"] or values["revenue"] <= 0
            or values["grossProfit"] > values["revenue"]):
        return None
    if retrofit:
        receipt = q["secIncomeFiling"][-1]
        if (receipt.get("cik") != cik or receipt.get("accession") != accession
                or receipt.get("filed") != filed.isoformat() or receipt.get("form") != "10-Q"
                or (q.get("secEnd") or [None])[-1] != end.isoformat()
                or any(fields.get(k) != v for k, v in values.items())):
            return None

    optional = {key: singleton(matches[key]) for key in TAGS if key not in REQUIRED}
    # Payments are stored as positive outflows. Don't infer one from an unrelated expense.
    if optional.get("capex") is not None:
        optional["capex"] = abs(optional["capex"])
    optional.update(balance_values(gaap, fy, fq, accession, filed, end, cik))
    updates = values | optional
    updates = {k: v for k, v in updates.items() if k not in fields and v is not None}
    if not updates:
        return None
    result = deepcopy(document)
    quarter = result["quarterly"]
    for field, value in updates.items():
        quarter["values"].setdefault(field, [None] * n)[-1] = value
    if not retrofit:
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
