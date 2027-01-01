"""Annotate already-built valuation files using only already-filed local statements.

These are explanations, never adjustments to EPS, price, screening cutoffs or the financial files.
"""
import json
import math
from datetime import date
from itertools import pairwise
from pathlib import Path

FILING_SOURCES = {"sec", "issuer", "finmind", "mops"}


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def cell(table, key, i, default=None):
    values = table.get(key, [])
    return values[i] if isinstance(values, list) and 0 <= i < len(values) else default


def stated(table, i, fields):
    """A row is usable only when all fields are present on the same filed basis."""
    sources = cell(table, "fieldSrc", i) or {}
    basis = cell(table, "yearBasis", i) or {}
    if not isinstance(sources, dict) or not isinstance(basis, dict):
        return None
    if any(basis.get(k) for k in fields):
        return None
    src = {sources.get(k, cell(table, "src", i)) for k in fields}
    values = [cell(table.get("values", {}), k, i) for k in fields]
    return values if len(src) == 1 and src <= FILING_SOURCES and all(map(number, values)) else None


def profit_quality(doc, day):
    if "financial-sector-format" in doc.get("quality", {}).get("issues", []):
        return None
    q, a = doc["quarterly"], doc["annual"]
    ends = q["end"][-4:]
    if len(ends) != 4:
        return None
    idx = list(range(len(q["end"]) - 4, len(q["end"])))
    fiscal = [(cell(q, "fy", i), cell(q, "fq", i)) for i in idx]
    if any(type(y) is not int or type(n) is not int or not 1 <= n <= 4 for y, n in fiscal):
        return None
    periods = [y * 4 + n for y, n in fiscal]
    if periods != list(range(periods[0], periods[0] + 4)):
        return None
    days = [date.fromisoformat(end) for end in ends]
    if not 0 <= (date.fromisoformat(day) - days[-1]).days <= 185 or any(
        not 70 <= (d2 - d1).days <= 112 for d1, d2 in pairwise(days)
    ):
        return None
    # Exclude firms whose normal earnings model consistently comes mainly from non-operating items.
    pairs = [stated(a, j, ("pretaxIncome", "operatingIncome")) for j, e in enumerate(a["end"]) if e <= ends[-1]]
    positive = [pair for pair in pairs[-5:] if pair and pair[0] > 0]
    if len(positive) >= 4 and all(op < pre / 2 for pre, op in positive):
        return None
    rows = [stated(q, i, ("pretaxIncome", "operatingIncome", "netIncome", "revenue")) for i in idx]
    if not all(rows):
        return None
    pretax = sum(row[0] for row in rows)
    if pretax <= 0 or sum(row[2] for row in rows) <= 0:
        return None
    nonop = [r[0] - r[1] for r in rows]
    ratio = sum(nonop) / pretax
    j = max(range(4), key=nonop.__getitem__)
    result = {}
    if ratio > .4:
        result["nonOp"] = {"percent": round(100 * ratio, 2), "period": f"{fiscal[j][0]}Q{fiscal[j][1]}"}
    # Compare each quarter to ITS preceding complete fiscal year; never compare against a
    # year that includes that quarter. A jump in margin is a clue, not proof of a one-off.
    for j in range(3, -1, -1):
        y, n = fiscal[j]
        years = [i for i, fy in enumerate(a["fy"]) if fy == y - 1 and a["end"][i] < ends[j]]
        prior = stated(a, years[0], ("netIncome", "revenue")) if len(years) == 1 else None
        if not prior or min(prior) <= 0 or rows[j][3] <= 0:
            continue
        margin, base = rows[j][2] / rows[j][3], prior[0] / prior[1]
        if margin >= 3 * base:
            result["margin"] = {"period": f"{y}Q{n}", "percent": round(100 * margin, 2),
                                "baseYear": y - 1, "basePercent": round(100 * base, 2)}
            break
    return result or None


def matches_denominator(doc, record):
    # A market quote may still refer to an older window. A verified Taiwan EPS already
    # uses this history; otherwise corroborate the four disclosed per-share amounts.
    if doc["market"] == "TW" and number(record.get("epsTtmCalculated")):
        return True
    q = doc["quarterly"]
    n = len(q["end"])
    if n < 4:
        return False
    for key in ("epsDiluted", "epsBasic"):
        eps = [stated(q, i, (key,)) for i in range(n - 4, n)]
        if all(eps) and abs(sum(x[0] for x in eps) - record["epsTtm"]) <= 0.025:
            return True
    return False


def annotate(path, financials):
    if not path.is_file():
        return 0
    data = json.loads(path.read_text())
    changed = 0
    for symbol, quote in data["items"].items():
        flag = None
        # Never use tomorrow's accounts for a retained quote. Unknown periods aren't evidence.
        if not isinstance(symbol, str) or Path(symbol).name != symbol or not isinstance(quote, dict):
            continue
        expected_eps = quote.get("epsTtmCalculated", quote.get("epsTtm"))
        if number(expected_eps) and expected_eps > 0:
            try:
                doc = json.loads((financials / f"{symbol}.json").read_text())
                if doc.get("symbol") == symbol and doc.get("market") == data["market"] and matches_denominator(doc, quote) and (
                    (data["market"] == "TW" and doc.get("currency") == "TWD") or
                    (data["market"] == "US" and doc.get("currency") == "USD" and not doc.get("foreignReporter"))
                ):
                    flag = profit_quality(doc, quote["asOf"])
            except (FileNotFoundError, ValueError, KeyError, TypeError, IndexError):
                pass
        if flag != quote.get("profitQuality"):
            changed += 1
            if flag:
                quote["profitQuality"] = flag
            else:
                quote.pop("profitQuality", None)
    if changed:
        temp = path.with_suffix(".profit-quality.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
        temp.replace(path)
    return changed


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--valuation", type=Path, default=Path("atlas/public/valuation"))
    parser.add_argument("--financials", type=Path, default=Path("docs/report/financials"))
    args = parser.parse_args()
    for name in ("tw", "us"):
        print(f"{name}: {annotate(args.valuation / (name + '.json'), args.financials)} 筆本益比說明更新")
