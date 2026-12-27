"""Compare actual Taiwan monthly sales with statements; never use months as GAAP sales."""
import argparse
from collections import Counter
from contextlib import suppress
from datetime import date
import json
from pathlib import Path
import re

import build_financials as fin
import build_fundamentals_tw as tw

KIND = "tw-filed-revenue-quarter"
REVIEW = "twQuarterlyRevenueReview"
TRIO = ("revenue", "costOfRevenue", "grossProfit")
RELATED = ("operatingIncome", "pretaxIncome", "taxProvision", "nonOperating", "netIncome")
SYMBOL = re.compile(r"[0-9]{4,6}[A-Z]?\.TW(?:O)?")
RECEIPTS = Path(__file__).with_name("tw_quarterly_revenue_evidence.json")


def number(value):
    return fin.finite_number(value) is not None and type(value) in (int, float)


def month_rows(monthly, symbol):
    publishes = monthly.get("items", {}).get(symbol, {}).get("rows", [])
    rows = {}
    for row in publishes:
        month = row["month"]
        # Duplicate months and comparison-only backfills cannot prove three actual months.
        rows[month] = row["revenue"] if month not in rows and row.get("reported") is True else None
    return rows


def months_of(year, quarter):
    return [f"{year}-{m:02}" for m in range(quarter * 3 - 2, quarter * 3 + 1)]


def as_row(section, i):
    return {key: values[i] for key, values in section.get("values", {}).items()}


def candidates(document, rows):
    """A positive 3-month denominator; require both strict materiality tests."""
    section = document.get("quarterly") or {}
    ends = section.get("end", [])
    if document.get("market") != "TW" or document.get("currency") != "TWD" or document.get("fyEndMonth", 12) != 12:
        return
    for i, end in enumerate(ends):
        day = date.fromisoformat(end)
        year, quarter = day.year, day.month // 3
        if not quarter or day != tw.quarter_end(year, quarter) or ends.count(end) != 1:
            continue
        revenue = as_row(section, i).get("revenue")
        amounts = [rows.get(m) for m in months_of(year, quarter)]
        if not number(revenue) or not all(type(v) is int for v in amounts):
            continue
        monthly = sum(amounts)
        if monthly > 0:
            yield i, year, quarter, revenue, amounts


def material(revenue, months):
    delta, monthly = abs(revenue - sum(months)), sum(months)
    return 5 * delta > monthly and delta > 50_000_000


def xbrl_url(symbol, year, quarter, report_id="C"):
    return ("https://mopsov.twse.com.tw/server-java/t164sb01?step=1"
            f"&CO_ID={symbol.split('.')[0]}&SYEAR={year}&SSEASON={quarter}&REPORT_ID={report_id}")


def direct_filing(read, symbol, year, quarter):
    """Extract same-column explicitly printed quarter and YTD; never difference old filings."""
    rows = read(symbol.split(".")[0], year, quarter, detailed=True)
    y = tw.roc_year(year)
    end = tw.quarter_end(year, quarter)
    single = rows.get(f"{y}年第{quarter}季")
    ytd = rows.get(f"{y}年01月01日至{y}年{end.month:02}月{end.day:02}日")
    if quarter == 1:
        single = single or ytd
    scope = (single or {}).get("reportId", "C")
    return {"single": single, "ytd": ytd, "filing": xbrl_url(symbol, year, quarter, scope)}


def correction(document, i, year, quarter, proof):
    """Prove the old cell by replaying the error: current YTD minus older-basis quarters."""
    section = document["quarterly"]
    current, ytd = proof.get("single"), proof.get("ytd")
    if quarter not in (2, 3) or not current or not ytd:
        return {}
    old = as_row(section, i)
    ends = section["end"]
    prior_ends = [tw.quarter_end(year, q).isoformat() for q in range(1, quarter)]
    if any(ends.count(e) != 1 for e in prior_ends):
        return {}
    prior = [as_row(section, ends.index(e)) for e in prior_ends]
    # Do not rewrite a closed year's basis or fix a differently scoped statement with only one column.
    if f"{year}-12-31" in (document.get("annual") or {}).get("end", ()):
        return {}
    if (not number(old.get("epsBasic")) or not number(current.get("epsBasic"))
            or abs(old["epsBasic"] - current["epsBasic"]) > 0.010001):
        return {}
    fields = (section.get("fieldSrc") or [None] * len(ends))[i] or {}
    source = section["src"][i]
    def contaminated(field):
        if fields.get(field, source) not in ("finmind", "mops"):
            return False
        values = [old.get(field), current.get(field), ytd.get(field), *(row.get(field) for row in prior)]
        if not all(number(v) for v in values):
            return False
        before, after, total, *older = values
        # An already-correct line in the trio may be retained alongside the repairs.
        return before == after or before == total - sum(older)

    ni = old.get("netIncome"), current.get("netIncome")
    if not all(number(v) for v in ni) or (abs(ni[0] - ni[1]) > 1000 and not contaminated("netIncome")):
        return {}
    if (not all(contaminated(field) for field in TRIO) or old["revenue"] == current["revenue"]
            or current["revenue"] < 0 or current["revenue"] - current["costOfRevenue"] != current["grossProfit"]):
        return {}
    return {f: int(current[f]) for f in TRIO + RELATED if contaminated(f) and old[f] != current[f]
            and (f != "netIncome" or abs(ni[0] - ni[1]) > 1000)}


def amendment(document, year, proof):
    """Update a reviewed restatement as one coherent four-quarter bundle, or not at all."""
    earlier = proof.get("amendedQuarterPairs")
    if not earlier or len(earlier) != 3:
        return {}
    quarterly, annual = (document.get(k) or {} for k in ("quarterly", "annual"))
    dates = [tw.quarter_end(year, q).isoformat() for q in range(1, 5)]
    if any(quarterly.get("end", []).count(d) != 1 for d in dates) or annual.get("end", []).count(dates[-1]) != 1:
        return {}
    indices = [quarterly["end"].index(d) for d in dates]
    totals = as_row(annual, annual["end"].index(dates[-1]))
    fields = TRIO[:2]
    if any(totals.get(f) != proof["ytd"][f] for f in fields):
        return {}
    # The signed corrected Q1–Q3 statements and the audited year use the same filing basis.
    pairs = [*earlier, [[proof["ytd"][f] - sum(row[version][n] for row in earlier)
                        for n, f in enumerate(fields)] for version in (0, 1)]]
    planned = {}
    for idx, (before, after) in zip(indices, pairs, strict=True):
        row = as_row(quarterly, idx)
        if (any(row.get(f) not in (old, new) for f, old, new in zip(fields, before, after, strict=True))
                or row.get("grossProfit") != before[0] - before[1] or row["grossProfit"] != after[0] - after[1]):
            return {}
        changes = {f: new for f, new in zip(fields, after, strict=True) if row[f] != new}
        if changes:
            planned[idx] = changes
    return planned


def apply(document, i, changes, proof, now, reason="cross-vintage-ytd-subtraction"):
    section = document["quarterly"]
    quality = document.setdefault("quality", {})
    revisions = quality.setdefault("revisions", [])
    sources = section.get("fieldSrc")
    if not isinstance(sources, list) or len(sources) != len(section["end"]):
        sources = section["fieldSrc"] = [None] * len(section["end"])
    source = sources[i] or {}
    for field, new in changes.items():
        column = section["values"][field]
        revision = fin.revision(KIND, "quarterly", section["end"][i], field, column[i], new, now)
        revision.update(reason=reason, source=proof["filing"])
        if proof.get("amendmentNotice"):
            revision["amendmentNotice"] = proof["amendmentNotice"]
        revisions.append(revision)
        column[i] = new
        source[field] = "mops"
    sources[i] = source


def review(documents, monthly, receipts, now, *, read=None):
    changed, counts, audit = set(), Counter(), []
    if not monthly or monthly.get("version") != 1 or monthly.get("unit") != "TWD":
        return changed, counts, audit
    for code, (symbol, document) in sorted(documents.items()):
        section = document.get("quarterly") or {}
        prior = (document.get("quality") or {}).get(REVIEW) or {}
        reviews = dict(prior)
        for i, year, quarter, _, amounts in sorted(candidates(document, month_rows(monthly, symbol)), reverse=True):
            old = section["values"]["revenue"][i]
            counts["compared"] += 1
            end = section["end"][i]
            known = receipts.get(symbol, {}).get(end, {})
            previous = prior.get(end, {})
            reviews.pop(end, None)
            if not material(old, amounts):
                continue
            counts["flagged"] += 1
            record = {"reportedQuarter": old, "reportedMonths": amounts, "monthlyTotal": sum(amounts)}
            if known:
                proof = known if known.get("reportedMonths") == amounts else {
                    k: v for k, v in known.items() if k not in ("reason", "monthlyEvidence")}
            elif previous.get("reportedQuarter") == old and previous.get("reportedMonths") == amounts:
                proof = previous
            else:
                proof = {}
            if proof.get("single") is None and read and quarter != 4 and proof.get("reason") in (None, "unconfirmed"):
                with suppress(OSError, ValueError, TypeError, KeyError, IndexError):
                    proof = direct_filing(read, symbol, year, quarter)
            fixed = correction(document, i, year, quarter, proof)
            planned = ({i: fixed} if fixed else
                       amendment(document, year, proof) if quarter == 4 else {})
            for idx, changes in planned.items():
                reason = "cross-vintage-ytd-subtraction" if fixed else "issuer-amended-basis"
                apply(document, idx, changes, proof, now, reason)
                counts["quartersFixed"] += 1
                counts["cellsFixed"] += len(changes)
                changed.add(code)
            if planned:
                record["reportedQuarter"] = section["values"]["revenue"][i]
            record.update({k: proof[k] for k in ("single", "ytd", "filing", "monthlyEvidence", "basisEvidence") if proof.get(k) is not None})
            if record["reportedQuarter"] == (proof.get("single") or {}).get("revenue"):
                verified_reason = proof.get("reason")
                record["reason"] = (verified_reason if verified_reason not in (None, "unconfirmed")
                                    else "official-quarter-month-differ")
            else:
                record["reason"] = "unconfirmed"
            if material(record["reportedQuarter"], amounts):
                reviews[end] = record
            audit.append({"symbol": symbol, "end": end, "before": old, "after": record["reportedQuarter"],
                          "fixedFields": planned.get(i, {}), **record})
        if reviews != prior:
            quality = document.setdefault("quality", {})
            if reviews:
                quality[REVIEW] = reviews
            else:
                quality.pop(REVIEW, None)
            changed.add(code)
    return changed, counts, audit


def load_receipts():
    return json.loads(RECEIPTS.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--financial-dir", type=Path, required=True)
    parser.add_argument("--monthly", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--apply", action="store_true", help="write only to the specified replay data directory")
    args = parser.parse_args()
    documents, files = {}, {}
    for path in sorted(args.financial_dir.glob("*.json")):
        if SYMBOL.fullmatch(path.stem):
            documents[path.stem] = path.stem, json.loads(path.read_bytes())
            files[path.stem] = path
    changed, counts, audit = review(documents, json.loads(args.monthly.read_bytes()), load_receipts(), args.as_of.isoformat())
    for row in audit:
        print(json.dumps(row, ensure_ascii=False))
    print(json.dumps({"files": len(files), "changed": len(changed), **counts}))
    if args.apply:
        for key in changed:
            path = files[key]
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(documents[key][1], separators=(",", ":"), ensure_ascii=False) + "\n",
                            encoding="utf-8")
            temp.replace(path)


if __name__ == "__main__":
    main()
