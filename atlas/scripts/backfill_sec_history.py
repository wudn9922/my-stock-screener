"""Check SEC Companyfacts against stored observations before filling historical nulls.

Run from the repository root with --cache DIR --as-of YYYY-MM-DD. The directory
contains unmodified SEC Companyfacts named <10-digit CIK>.json. No network calls.
Run without --apply first to review exact agreement and the proposed changes.
Only EPS outside the recent 10 years / 20 quarters can be written. Q4 EPS is
excluded. Nonoperating interest is a diagnostic control, never a substitute.
"""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
import json
import math
from pathlib import Path
import re

import refresh_sec_eps_gaps as gaps

INTEREST = "InterestExpense"
NONOP = "InterestExpenseNonoperating"
LP = gaps.sec_parse.LP_UNIT_EPS_CONCEPT
DILUTED = "EarningsPerShareDiluted"
BASIC = "EarningsPerShareBasic"
SHARES = "WeightedAverageNumberOfDilutedSharesOutstanding"
INCOME = "NetIncomeLoss"
FIELDS = {INTEREST: "interestExpense", NONOP: "interestExpense",
          BASIC: "epsBasic", DILUTED: "epsDiluted", LP: "epsBasic"}
UNITS = {tag: gaps.sec_parse.FIELD_UNITS[field] for tag, field in FIELDS.items()}
UNITS.update({SHARES: "shares", INCOME: "USD", "InterestExpenseOperating": "USD"})


def index_facts(facts, today):
    grouped = defaultdict(list)
    gaap = facts["facts"]["us-gaap"]
    for tag, unit in UNITS.items():
        for row in gaap.get(tag, {}).get("units", {}).get(unit, []):
            if row.get("form") not in {"10-Q", "10-Q/A", "10-K", "10-K/A"} or not row.get("start"):
                continue
            days = (date.fromisoformat(row["end"]) - date.fromisoformat(row["start"])).days + 1
            if 350 <= days <= 380 and row["form"].startswith("10-K"):
                kind = "annual"
            elif 80 <= days <= 100:
                kind = "quarterly"
            else:
                continue
            if date.fromisoformat(row["end"]) < date.fromisoformat(row["filed"]) <= today:
                grouped[kind, row["end"], tag].append(row)
    return grouped


def consistent(rows):
    return (rows and len({(r["start"], r["val"]) for r in rows}) == 1
            and all(isinstance(r["val"], (int, float)) and not isinstance(r["val"], bool)
                    and math.isfinite(r["val"]) for r in rows))


def receipt(rows, income_rows, share_rows, income, shares, eps):
    if not consistent(rows) or not consistent(income_rows) or income_rows[0]["val"] != income:
        return None
    def identity(row):
        return row["start"], row["accn"], row["filed"], row["form"]
    matching = {identity(r) for r in income_rows}
    if eps:
        if not consistent(share_rows) or not shares or shares <= 0 or not income:
            return None
        reported = share_rows[0]["val"]
        value = rows[0]["val"]
        if reported <= 0 or abs(reported - shares) > .03 * min(shares, reported):
            return None
        for count in (shares, reported):
            ratio = income / count
            if abs(value - ratio) > .03 * min(abs(value), abs(ratio)):
                return None
        matching &= {identity(r) for r in share_rows}
    return min((r for r in rows if identity(r) in matching
                and re.fullmatch(r"\d{10}-\d{2}-\d{6}", r["accn"])),
               key=lambda r: (r["filed"], r["accn"]), default=None)


def candidates(doc, facts, today):
    data = index_facts(facts, today)
    for kind in ("annual", "quarterly"):
        block = doc.get(kind) or {}
        n = len(block.get("end", []))
        values = block.get("values", {})
        blank = [None] * n
        for i, end in enumerate(block.get("end", [])):
            if block.get("src", blank)[i] != "sec" or (block.get("secEnd", blank)[i] or end) != end:
                continue
            if any(block.get(key, blank)[i] for key in ("secKeepAsReported", "secRestatementIssues")):
                continue
            income = values.get("netIncome", blank)[i]
            shares = values.get("dilutedShares", blank)[i]
            q4 = kind == "quarterly" and block["fq"][i] == 4
            for tag, field in FIELDS.items():
                eps = field in gaps.EPS
                if field not in values or (block.get("fieldSrc", blank)[i] or {}).get(field, "sec") != "sec":
                    continue
                if eps:
                    if q4:
                        continue
                    if any(day > end for day, _ in (doc.get("split") or {}).get("events", [])):
                        continue
                    if kind == "quarterly" and any(abs(gaps.fin.days_between(end, a)) <= 7
                                                  for a in (doc.get("annual") or {}).get("end", [])):
                        continue
                    if tag == LP and (data.get((kind, end, BASIC)) or data.get((kind, end, DILUTED))):
                        continue
                elif tag == NONOP and "InterestExpenseOperating" in facts["facts"]["us-gaap"]:
                    continue
                rows = data.get((kind, end, tag))
                if not rows or (not eps and rows[0]["val"] < 0):
                    continue
                row = receipt(rows, data.get((kind, end, INCOME)), data.get((kind, end, SHARES)), income, shares, eps)
                if not row or (kind == "quarterly" and not row["form"].startswith("10-K" if q4 else "10-Q")):
                    continue
                yield kind, i, tag, row


def scan(report, cache, today):
    mapping = json.loads((report / "fundamentals/us-market-progress.json").read_text())["tickerMap"]
    for path in sorted((report / "financials").glob("*.json")):
        cik = mapping.get(path.stem)
        if not cik or not (cache / f"{cik}.json").exists():
            continue
        doc = json.loads(path.read_text())
        if not gaps.eligible(doc, path.stem):
            continue
        facts = json.loads((cache / f"{cik}.json").read_text())
        if int(facts["cik"]) != int(cik):
            raise ValueError(path.stem)
        yield path, doc, cik, list(candidates(doc, facts, today))


def backtest(batch):
    counts = defaultdict(Counter)
    for _path, doc, _cik, hits in batch:
        for kind, i, tag, row in hits:
            stored = doc[kind]["values"][FIELDS[tag]][i]
            counts[tag]["null" if stored is None else "match" if stored == row["val"] else "different"] += 1
    return dict(counts)


def trusted(counts):
    """Require >=20 observed cells and 99.5% exact agreement across the supplied batch."""
    return {tag for tag, c in counts.items() if tag != NONOP and c["match"] >= 20
            and c["match"] >= .995 * (c["match"] + c["different"])}


def plan(path, doc, cik, hits, approved):
    """Require three issuer controls with no disagreements, in addition to the batch gate."""
    result = deepcopy(doc)
    local = backtest([(path, doc, cik, hits)])
    changes = []
    for kind, i, tag, row in hits:
        if tag == NONOP or tag not in approved or local[tag]["match"] < 3 or local[tag]["different"]:
            continue
        block = result[kind]
        original = doc[kind]
        field = FIELDS[tag]
        n = len(block["end"])
        blank = [None] * n
        if block["values"][field][i] is not None or original.get("secFillSources", blank)[i] is not None:
            continue
        if field in gaps.EPS:
            if block.get("epsFiling", blank)[i] and block["epsFiling"][i]["accession"] != row["accn"]:
                continue
            if i >= n - (10 if kind == "annual" else 20):
                continue
            if any(name not in original["values"] or original["values"][name][i] is not None for name in gaps.EPS):
                continue
            if any(original.get(key, blank)[i] is not None for key in
                   (*gaps.FILL_PROTECTED, "epsFiling", gaps.fin.EPS_BASIC_CONCEPT)):
                continue
            if kind == "quarterly" and block["fq"][i] not in (1, 2, 3):
                continue
            if row.get("fp") != ("FY" if kind == "annual" else f'Q{block["fq"][i]}'):
                continue
        acc = row["accn"]
        url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.html"
        filing = dict(accession=acc, filed=row["filed"], start=row["start"], end=row["end"],
                      form=row["form"], concept=tag)
        sources = block.setdefault("secFillSources", blank.copy())
        sources[i] = {**(sources[i] or {}), field: dict(filing, method="SEC Companyfacts", url=url,
                                                       filingDate=row["filed"], grade="A")}
        if field in gaps.EPS:
            quality = block.setdefault("epsQuality", blank.copy())
            quality[i] = {**(quality[i] or {}), field: "A", field + "Filed": row["filed"]}
            if field == "epsDiluted" or not block.get("epsFiling", blank)[i]:
                block.setdefault("epsFiling", blank.copy())[i] = filing
            if tag == LP:
                block.setdefault(gaps.fin.EPS_BASIC_CONCEPT, blank.copy())[i] = tag
        block["values"][field][i] = row["val"]
        changes.append((block["fy"][i], field, kind))
    return result, changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--report", type=Path, default=Path("docs/report"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    batch = list(scan(args.report, args.cache, args.as_of))
    counts = backtest(batch)
    print(len(batch), counts)
    totals = Counter()
    approved = trusted(counts)
    for path, doc, cik, hits in batch:
        result, changes = plan(path, doc, cik, hits, approved)
        if changes:
            print(path.stem, len(changes))
            totals.update(changes)
            if args.apply:
                if json.loads(path.read_text()) != doc:
                    raise ValueError(f"{path} changed during scan")
                gaps.write_atomic(str(path), result)
    print(sum(totals.values()), sorted(totals.items()))


if __name__ == "__main__":
    main()
