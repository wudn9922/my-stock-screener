"""Evidence-only first statements. No requests, ticker overrides, inferred EPS or synthetic quarters.

For a periodic report use the registrant's *own* current fiscal period (not a comparative).
Registration filings lack a reliable report date and often include financials of a predecessor:
require same-accession DEI registrant name AND non-shell declaration, no former name, no
business-combination report, and only paired undimensioned numeric facts. Missing proof is normal.
BDC figures use distinct field identifiers so ordinary sales/growth screens cannot consume them.
"""

from collections import defaultdict
import re

import build_financials as fin

# Contract revenue alone can be only a component; require an issuer-wide total.
REVENUE = ("Revenues", "Revenue")
INCOME = ("NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent")
# FASB investment-company implementation guide, example 2, L59: NetIncomeLoss is
# the parent-attributable change in net assets from operations, not InvestmentIncomeNet.
BDC = {
    "bdcInvestmentIncome": ("GrossInvestmentIncomeOperating",),
    "bdcNetAssetsFromOperations": ("NetIncomeLoss",),
}
ACC = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
ELECTION = re.compile(r"814-0*\d+")
REG = re.compile(r"(?:S-1|F-1|424B[1-8])")
PERIODIC = {"10-Q", "10-K", "20-F", "40-F", "6-K"}


def recordset(sub):
    recent = (sub.get("filings") or {}).get("recent") or {}

    def value(key, i):
        col = recent.get(key) or ()
        return str(col[i] or "") if i < len(col) else ""

    return {
        acc: {k: value(k, i) for k in ("form", "reportDate", "filingDate", "fileNumber", "items")}
        for i, acc in enumerate(recent.get("accessionNumber") or ())
        if isinstance(acc, str) and ACC.fullmatch(acc)
    }


def bdc(sub):
    reports = recordset(sub).values()
    elections = sorted((r["filingDate"], r["form"]) for r in reports if r["form"] in {"N-54A", "N-54C"})
    if elections and elections[-1][1] == "N-54C":
        return False
    return any(r["form"] in {"10-Q", "10-K"} and ELECTION.fullmatch(r["fileNumber"]) for r in reports)


def registration_proven(sub, facts, acc):
    if sub.get("formerNames") or any(
        "2.01" in {v.strip() for v in r["items"].split(",")} for r in recordset(sub).values()
    ):
        return False

    def values(tag):
        units = (facts.get("facts", {}).get("dei", {}).get(tag) or {}).get("units") or {}
        return {
            str(p.get("val")).strip().casefold()
            for ps in units.values()
            if isinstance(ps, list)
            for p in ps
            if isinstance(p, dict) and p.get("accn") == acc and not p.get("segment")
        }

    return values("EntityRegistrantName") == {str(sub.get("name") or "").strip().casefold()} and values(
        "EntityShellCompany"
    ) in ({"false"}, {"no"})


def build(key, cik, sub, cf, now, is_bdc=False):
    if not isinstance(cf, dict) or str(cf.get("cik")).zfill(10) != cik or str(sub.get("cik")).zfill(10) != cik:
        return None
    if key not in {fin.financials_key(s) for s in sub.get("tickers") or []}:
        return None
    docs = recordset(sub)
    roles = BDC if is_bdc else {"revenue": REVENUE, "netIncome": INCOME}
    pool = defaultdict(lambda: defaultdict(set))
    today = now.date()
    for namespace in ("us-gaap",) if is_bdc else ("us-gaap", "ifrs-full"):
        tags = (cf.get("facts") or {}).get(namespace) or {}
        for role, concepts in roles.items():
            for tag in concepts:
                for unit, points in (tags.get(tag, {}).get("units") or {}).items():
                    if not re.fullmatch(r"[A-Z]{3}", unit) or not isinstance(points, list):
                        continue
                    for p in points:
                        if not isinstance(p, dict):
                            continue
                        acc = p.get("accn")
                        doc = docs.get(acc)
                        if not doc or p.get("form") != doc["form"] or p.get("filed") != doc["filingDate"]:
                            continue
                        form = doc["form"].removesuffix("/A")
                        if is_bdc and (form not in {"10-Q", "10-K"} or not ELECTION.fullmatch(doc["fileNumber"])):
                            continue
                        start, end, filed = (fin.parse_day(p.get(k)) for k in ("start", "end", "filed"))
                        value = fin.finite_number(p.get("val"))
                        if (
                            not start
                            or not end
                            or not filed
                            or not start < end <= filed <= today
                            or value is None
                            or p.get("segment")
                            or p.get("dimensions")
                            or p.get("coreg")
                            or (today - end).days > 16 * 366
                        ):
                            continue
                        if REG.fullmatch(form):
                            if not registration_proven(sub, cf, acc):
                                continue
                        elif form not in PERIODIC or end.isoformat() != doc["reportDate"]:
                            continue
                        days = (end - start).days + 1
                        kind = "annual" if 350 <= days <= 380 else "quarterly" if 80 <= days <= 100 else None
                        if (
                            not kind
                            or (form in {"10-K", "20-F", "40-F"} and kind != "annual")
                            or (form == "10-Q" and kind != "quarterly")
                        ):
                            continue
                        pool[
                            (
                                kind,
                                end.isoformat(),
                                start.isoformat(),
                                unit,
                                acc,
                                namespace,
                            )
                        ][role].add(value)
    pairs = defaultdict(list)
    for (kind, end, start, unit, acc, ns), amounts in pool.items():
        if all(len(amounts.get(role, ())) == 1 for role in roles):
            pairs[kind, end].append((start, unit, tuple(next(iter(amounts[r])) for r in roles), acc, ns))
    annual, quarters, currencies = [], [], set()
    for (kind, end), choices in sorted(pairs.items()):
        if len({(s, u, v, ns) for s, u, v, _, ns in choices}) != 1:
            continue
        _, unit, v, acc, _ = max(choices, key=lambda c: (docs[c[3]]["filingDate"], c[3]))
        currencies.add(unit)
        row = fin.period(end, dict(zip(roles, v, strict=True)), "sec", {"filingAccession": acc})
        (annual if kind == "annual" else quarters).append(row)
    latest = max((r["end"] for r in annual + quarters), default=None)
    if len(currencies) != 1 or not latest or (today - fin.parse_day(latest)).days > 400:
        return None
    month = fin.fy_end_month([r["end"] for r in annual])
    if not month:
        fye = str(sub.get("fiscalYearEnd") or "")
        if len(fye) != 4 or not fye.isdigit() or not 1 <= int(fye[:2]) <= 12 or not 1 <= int(fye[2:]) <= 31:
            return None
        month = int(fye[:2])
    fin.assign_fiscal_labels(annual, quarters, fallback_end_month=month)
    currency = next(iter(currencies))
    result = {
        "version": 1,
        "symbol": key,
        "market": "US",
        "currency": currency,
        "fyEndMonth": month,
        "source": "SEC EDGAR",
        "generatedAt": now.isoformat().replace("+00:00", "Z"),
        "checkedAt": today.isoformat(),
        "annual": fin.write_section(annual, {}, False),
        "quarterly": fin.write_section(quarters, {}, True),
        "split": {"adjusted": False, "events": []},
        "quality": fin.quality(annual, quarters, set(), currency != "USD"),
    }
    if any(d["form"].removesuffix("/A") in {"20-F", "40-F", "6-K", "F-1"} for d in docs.values()) or currency != "USD":
        result["foreignReporter"] = True
    if is_bdc:
        result["statementBasis"] = "bdc-investment-operations"
    return result


def extends(old, new):
    """A shortened SEC response or a disagreement never overwrites a published period."""
    if old.get("statementBasis") != new.get("statementBasis") or old["currency"] != new["currency"]:
        return False
    for kind in ("annual", "quarterly"):
        for field, values in old[kind]["values"].items():
            lookup = dict(zip(new[kind]["end"], new[kind]["values"].get(field, ()), strict=False))
            if any(v is not None and lookup.get(d) != v for d, v in zip(old[kind]["end"], values, strict=True)):
                return False
    return True
