"""Flag incompatible financial statement inputs without editing reported values."""
from collections import Counter
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path

COMMON_NUMERATOR = {
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "NetIncomeLossAvailableToCommonStockholdersDiluted",
}


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) else None


def at(series, key, i):
    column = series.get(key)
    return column[i] if isinstance(column, list) and i < len(column) else None


def common_receipt(series, i, name):
    field = at(series, "epsFiling", i)
    if not isinstance(field, dict):
        return False
    concepts = {
        "epsBasic": {"EarningsPerShareBasic", "EarningsPerShareBasicAndDiluted"},
        "epsDiluted": {"EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"},
    }
    return (field.get("basis") in COMMON_NUMERATOR and field.get("concept") in concepts[name]
            and field.get("end") in (at(series, "end", i), at(series, "secEnd", i))
            and bool(field.get("accession")))


def checks(series):
    values = (series.get("values") or {})
    for i, end in enumerate(series.get("end") or []):
        if not isinstance(end, str):
            continue
        revenue, income, shares = (number(at(values, name, i)) for name in ("revenue", "netIncome", "dilutedShares"))
        if revenue is not None and revenue < 0:
            yield i, end, "negativeRevenue", "revenue", revenue, None, True
        ratio = income / shares if income is not None and shares is not None and shares > 0 else None
        for column in ("epsDiluted", "epsBasic"):
            eps = number(at(values, column, i))
            if eps is None or income is None:
                continue
            supported = common_receipt(series, i, column)
            if eps and income and (eps < 0) != (income < 0):
                # The consolidated net income is not necessarily attributable
                # to common shares (pref dividends, partnerships, NCI).
                # Keep such EPS on the statement. Do not use an unverified
                # positive EPS on a consolidated loss for valuation comparisons.
                yield i, end, "signMismatch", column, eps, income, eps > 0 and not supported
            if column == "epsDiluted" and ratio and eps and not supported:
                if max(abs(eps), abs(ratio)) > 2 * min(abs(eps), abs(ratio)):
                    yield i, end, "epsRatioReview", column, eps, ratio, False


def comparison_section(section):
    if not isinstance(section, dict):
        return section
    blocked = [(i, field) for i, _, _, field, _, _, hold in checks(section) if hold]
    if not blocked:
        return section
    values = dict(section["values"])
    for column in {field for _, field in blocked}:
        values[column] = list(values[column])
    for i, field in blocked:
        values[field][i] = None
    return {**section, "values": values}


def diagnostics(records, now):
    counts = {"annual": Counter(), "quarterly": Counter()}
    review = []
    for key, doc in records:
        if doc.get("market") not in {"TW", "US"}:
            continue
        for kind in counts:
            period_counts = set()
            for i, end, code, field, value, basis, hold in checks(doc.get(kind) or {}):
                # Two EPS columns may flag the same annual statement. Count
                # one period per reason and preserve both fields for review.
                period_counts.add((i, code))
                if hold:
                    period_counts.add((i, "heldForComparison"))
                review.append([key, doc["market"], kind, end, code, field, value, basis, hold])
            counts[kind].update(code for _, code in period_counts)
    review.sort(key=lambda row: (row[1], row[0], row[2], row[3], row[4], row[5]))
    return {"version": 1, "checkedOn": now.date().isoformat(), "counts": counts,
            "fields": ["symbol", "market", "period", "end", "reason", "field", "value", "comparison", "held"],
            "review": review}


def update_index(out, now):
    # Imported lazily so the read-only comparison helper has no dependency cycle.
    from build_growth import read_documents
    from build_valuation_us import write_atomic
    from sec_merge import read_index

    state, index = read_index(out)
    if state != "ok":
        return None
    records, _ = read_documents(out)
    if not records:
        return None
    finding = diagnostics(records, now)
    index["financialBasisDiagnostics"] = finding
    write_atomic(str(Path(out) / "index.json"), index)
    return finding["counts"]


if __name__ == "__main__":
    path = Path(os.environ.get("ATLAS_FINANCIALS_DIR") or
                Path(os.environ.get("ATLAS_REPORT_DIR") or "../docs/report") / "financials")
    print("Financial basis diagnostics:", json.dumps(update_index(path, datetime.now(timezone.utc))))
