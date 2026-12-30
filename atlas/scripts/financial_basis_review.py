"""Flag incompatible financial statement inputs without editing reported values."""
from collections import Counter
from datetime import datetime, timezone
import json
import math
import os
import re
from pathlib import Path

COMMON_NUMERATOR = {
    "NetIncomeLossAvailableToCommonStockholdersBasic",
    "NetIncomeLossAvailableToCommonStockholdersDiluted",
}


FINANCIAL_LISTING = {"TW": ("industry", {"金融保險業", "證券業"}), "US": ("sector", {"finance"})}
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")


def financial_issuers(universe):
    """Identify issuers from existing full-market exchange / Nasdaq classifications, not tickers or names."""
    if not isinstance(universe, dict) or not isinstance(universe.get("markets"), dict):
        return set()
    fields = universe.get("fields")
    if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields) or fields.count("symbol") != 1:
        return set()
    symbol_ix = fields.index("symbol")
    result = set()
    for market, (field, labels) in FINANCIAL_LISTING.items():
        block = universe["markets"].get(market)
        if not isinstance(block, dict) or block.get("scope") != "full" or fields.count(field) != 1:
            continue
        rows = block.get("rows")
        if not isinstance(rows, list):
            continue
        class_ix = fields.index(field)
        eligible, seen, duplicates = set(), set(), set()
        for row in rows:
            if not isinstance(row, list) or len(row) <= symbol_ix or not isinstance(row[symbol_ix], str):
                continue
            symbol = row[symbol_ix]
            if not symbol or symbol.endswith((".TW", ".TWO")) != (market == "TW"):
                continue
            if symbol in seen:
                duplicates.add(symbol)
            seen.add(symbol)
            label = row[class_ix] if len(row) > class_ix else None
            if isinstance(label, str) and label.strip().casefold() in labels:
                eligible.add(symbol)
        result.update(eligible - duplicates)
    return result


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


def attributable_income(series, values, i, name, symbol):
    """Only trust a same-period, explicitly attributable numerator, never the mixed netIncome column."""
    sources = at(series, "fieldSrc", i)
    if isinstance(sources, dict):
        class_income = ("netIncomeAvailableToCommonStockholdersBasic" if name == "epsBasic"
                        else "netIncomeAvailableToCommonStockholdersDiluted")
        for field in (class_income, "netIncomeAvailableToCommonStockholders", "netIncomeAttributableToParent"):
            if sources.get(field) in ("sec", "mops") and (income := number(at(values, field, i))) is not None:
                return income

    # The reviewed historical statement writer matches two filed tables and reconciles EPS
    # against attributable income. A generic filing tag, a derived Q4, and a document-wide
    # secConcepts label do not establish that the stored netIncome is that numerator.
    filing = at(series, "epsFiling", i)
    if not isinstance(filing, dict):
        return None
    confirmed = filing.get("confirmedBy")
    accession = filing.get("accession")
    confirmation = confirmed.get("accession") if isinstance(confirmed, dict) else None
    earlier, later = filing.get("filingDate"), confirmed.get("filingDate") if isinstance(confirmed, dict) else None
    reported = filing.get("reported")
    actual_end = at(series, "secEnd", i) or at(series, "end", i)
    if (not symbol or filing.get("symbol") != symbol or filing.get("scope") != "historical-sec-statement"
            or filing.get("grade") != "A" or filing.get("method") not in ("10-K", "10-Q")
            or filing.get("market") != "US" or filing.get("currency") != "USD"
            or filing.get("reportedEnd") != actual_end or not isinstance(actual_end, str)
            or not isinstance(accession, str) or not ACCESSION.fullmatch(accession)
            or not isinstance(confirmation, str) or not ACCESSION.fullmatch(confirmation)
            or accession == confirmation or not isinstance(earlier, str) or not isinstance(later, str)
            or not actual_end < earlier < later or not isinstance(reported, dict)
            or number(reported.get(name)) is None):
        return None
    income = number(reported.get("netIncome"))
    return income if income == number(at(values, "netIncome", i)) else None


def opposite_sign(a, b):
    return bool(a and b and (a < 0) != (b < 0))


def checks(series, *, financial_issuer=False, symbol=None):
    values = (series.get("values") or {})
    for i, end in enumerate(series.get("end") or []):
        if not isinstance(end, str):
            continue
        revenue, income, shares = (number(at(values, name, i)) for name in ("revenue", "netIncome", "dilutedShares"))
        if revenue is not None and revenue < 0 and not financial_issuer:
            yield i, end, "negativeRevenue", "revenue", revenue, None, True
        ratio = income / shares if income is not None and shares is not None and shares > 0 else None
        for column in ("epsDiluted", "epsBasic"):
            eps = number(at(values, column, i))
            if eps is None:
                continue
            supported = common_receipt(series, i, column)
            parent_income = attributable_income(series, values, i, column, symbol)
            if opposite_sign(eps, parent_income) and not supported:
                yield i, end, "parentSignMismatch", column, eps, parent_income, True
            elif opposite_sign(eps, income):
                # Consolidated losses can differ legitimately (NCI, dividends) or be mis-signed.
                # An unproved numerator is a diagnostic only; it must not blank reported EPS.
                yield i, end, "signMismatch", column, eps, income, False
            if column == "epsDiluted" and ratio and eps and not supported:
                if max(abs(eps), abs(ratio)) > 2 * min(abs(eps), abs(ratio)):
                    yield i, end, "epsRatioReview", column, eps, ratio, False


def comparison_section(section, *, financial_issuer=False, symbol=None):
    if not isinstance(section, dict):
        return section
    blocked = [(i, field) for i, _, _, field, _, _, hold in
               checks(section, financial_issuer=financial_issuer, symbol=symbol) if hold]
    if not blocked:
        return section
    values = dict(section["values"])
    for column in {field for _, field in blocked}:
        values[column] = list(values[column])
    for i, field in blocked:
        values[field][i] = None
    return {**section, "values": values}


def diagnostics(records, now, financial_keys=()):
    counts = {"annual": Counter(), "quarterly": Counter()}
    review = []
    for key, doc in records:
        if doc.get("market") not in {"TW", "US"}:
            continue
        for kind in counts:
            period_counts = set()
            for i, end, code, field, value, basis, hold in checks(
                    doc.get(kind) or {}, financial_issuer=key in financial_keys, symbol=key):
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
    from build_valuation_us import read_json, write_atomic
    from sec_merge import read_index

    state, index = read_index(out)
    if state != "ok":
        return None
    records, bad = read_documents(out)
    if bad or set(index.get("items", {})) - {s for s,_ in records}:
        raise ValueError("Incomplete financial statement inputs; retain the previously published review")
    if not records:
        return None
    report_dir = Path(os.environ.get("ATLAS_REPORT_DIR") or Path(out).parent)
    finding = diagnostics(records, now, financial_issuers(read_json(report_dir / "universe.json")))
    from financial_basis_publication import publish
    finding["reconciliation"] = publish(report_dir, records, finding, now.date().isoformat())
    index["financialBasisDiagnostics"] = finding
    write_atomic(str(Path(out) / "index.json"), index)
    return finding["counts"]


if __name__ == "__main__":
    path = Path(os.environ.get("ATLAS_FINANCIALS_DIR") or
                Path(os.environ.get("ATLAS_REPORT_DIR") or "../docs/report") / "financials")
    print("Financial basis diagnostics:", json.dumps(update_index(path, datetime.now(timezone.utc))))
