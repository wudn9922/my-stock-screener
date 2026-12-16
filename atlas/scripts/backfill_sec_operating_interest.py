"""Offline replay of directly reported gross bank interest on a calendar basis.

Run at the repository root with --cache DIR --as-of YYYY-MM-DD. Each input
is an unmodified SEC Companyfacts <10-digit CIK>.json. Default is read-only.
Require both the interest margin and the expense breakdown to reconcile.
Annual controls can veto an issuer. Only Q1–Q3 10-Q nulls can be filled.
"""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import re

import backfill_sec_history as history
from build_valuation_us import write_atomic

GROSS = "InterestExpenseOperating"
NET = "InterestIncomeExpenseNet"
INCOME = ("InterestIncomeOperating", "InterestAndDividendIncomeOperating")
DEPOSITS = "InterestExpenseDeposits"
LONG = "InterestExpenseLongTermDebt"
SHORT = "InterestExpenseShortTermBorrowings"
EX_REPO = SHORT + "ExcludingFederalFundsAndSecuritiesSoldUnderAgreementsToRepurchase"
REPO = "InterestExpenseFederalFundsPurchasedAndSecuritiesSoldUnderAgreementsToRepurchase"
PARTS = {DEPOSITS, LONG, SHORT, EX_REPO, REPO, "InterestExpenseTradingLiabilities",
         "InterestExpenseBeneficialInterestsIssuedByConsolidatedVariableInterestEntities"}
FIELD = "interestExpense"
PERIODS = {"Q1": ("01-01", "03-31"), "Q2": ("04-01", "06-30"),
           "Q3": ("07-01", "09-30"), "FY": ("01-01", "12-31")}


def index(gaap, today):
    """Keep comparative and amended facts for the conflict check, never as fill sources."""
    groups = defaultdict(lambda: defaultdict(list))
    for tag, concept in gaap.items():
        if not tag.startswith("InterestExpense") and tag not in (*INCOME, NET, history.INCOME):
            continue
        for row in concept.get("units", {}).get("USD", []):
            if row.get("form") not in {"10-Q", "10-Q/A", "10-K", "10-K/A"} or not row.get("start"):
                continue
            start, end, filed = (date.fromisoformat(row[k]) for k in ("start", "end", "filed"))
            days = (end - start).days + 1
            if end < filed <= today and (80 <= days <= 100 or 350 <= days <= 380):
                groups[days > 100, row["end"]][tag].append(row)
    return groups


def evidence(group, fy, fp, profit):
    if not group or GROSS not in group or history.NONOP in group or history.INTEREST in group:
        return None
    components = {key for key in group if key.startswith("InterestExpense")} - {GROSS}
    if not {DEPOSITS, LONG} <= components <= PARTS or {SHORT, EX_REPO} <= components:
        return None
    incomes = set(INCOME).intersection(group)
    if len(incomes) != 1:
        return None
    income = incomes.pop()
    start, end = (f"{fy}-{day}" for day in PERIODS[fp])
    form = "10-K" if fp == "FY" else "10-Q"
    values = {}
    common = None
    for tag in (GROSS, NET, income, history.INCOME, *sorted(components)):
        rows = group.get(tag)
        if not history.consistent(rows) or rows[0]["start"] != start or rows[0]["end"] != end:
            return None
        values[tag] = rows[0]["val"]
        filings = {(r["accn"], r["filed"]) for r in rows
                   if r.get("fy") == fy and r.get("fp") == fp and r["form"] == form
                   and re.fullmatch(r"\d{10}-\d{2}-\d{6}", r.get("accn", ""))}
        common = filings if common is None else common & filings
    if (len(common) != 1 or values[history.INCOME] != profit or values[GROSS] <= 0
            or values[income] <= 0 or values[income] - values[GROSS] != values[NET]
            or any(values[k] < 0 for k in components)
            or sum(values[k] for k in components) != values[GROSS]):
        return None
    acc, filed = common.pop()
    return dict(accession=acc, filed=filed, filingDate=filed, form=form, start=start, end=end,
                concept=GROSS, method="SEC Companyfacts", grade="A", unit="USD", facts=values)


def candidates(doc, facts, today):
    gaap = facts.get("facts", {}).get("us-gaap", {})
    if GROSS not in gaap or history.NONOP in gaap or doc.get("fyEndMonth") != 12:
        return
    groups = index(gaap, today)
    for kind in ("annual", "quarterly"):
        block = doc.get(kind) or {}
        columns = block.get("values", {})
        if FIELD not in columns or "netIncome" not in columns:
            continue
        ends = block["end"]
        if ends != sorted(set(ends)):
            raise ValueError("duplicate or unordered periods")
        blank = [None] * len(ends)
        for i, end in enumerate(ends):
            fp = "FY" if kind == "annual" else f'Q{block["fq"][i]}'
            sources = block.get("fieldSrc", blank)[i] or {}
            if (fp not in PERIODS or block.get("src", blank)[i] != "sec"
                    or (block.get("secEnd", blank)[i] or end) != end
                    or any(sources.get(k, "sec") != "sec" for k in (FIELD, "netIncome"))
                    or any(block.get(k, blank)[i] is not None for k in
                           ("secKeepAsReported", "secRestatementIssues", "secFillSources"))):
                continue
            proof = evidence(groups.get((kind == "annual", end)), block["fy"][i], fp,
                             columns["netIncome"][i])
            if proof:
                yield kind, i, proof


def scan(report, cache, today):
    progress = json.loads((report / "fundamentals/us-market-progress.json").read_text())
    for symbol, entry in sorted(progress["symbols"].items()):
        cik = entry.get("cik")
        screen = entry.get("screeningEvidence") or {}
        # The SEC ticker map also contains preferred shares and notes. Require
        # a single listed common class and the exact SEC submissions ticker.
        if (not cik or progress["tickerMap"].get(symbol) != cik
                or progress["issuers"][cik]["symbols"] != [symbol]
                or entry.get("screeningStatus") != "operating_candidate"
                or screen.get("cik") != cik or symbol not in screen.get("submissionsTickers", [])):
            continue
        path = report / "financials" / f"{symbol}.json"
        src = cache / f"{cik}.json"
        if not src.is_file() or not path.is_file():
            continue
        doc = json.loads(path.read_text())
        if not history.gaps.eligible(doc, symbol):
            continue
        facts = json.loads(src.read_text())
        if int(facts["cik"]) != int(cik):
            raise ValueError(f"CIK mismatch for {symbol}")
        hits = list(candidates(doc, facts, today))
        if hits:
            yield path, doc, cik, hits


def controls(doc, hits):
    stats = Counter()
    for kind, i, proof in hits:
        stored = doc[kind]["values"][FIELD][i]
        if stored is None:
            stats[kind + "Null"] += 1
        elif stored != proof["facts"][GROSS]:
            stats["different"] += 1
        elif kind == "quarterly":
            stats["match"] += 1
        else:
            stats["annualMatch"] += 1
    return stats


def plan(batch):
    total = sum((controls(doc, hits) for _, doc, _, hits in batch), Counter())
    print("Controls (match counts quarters only)", dict(total))
    if GROSS not in history.trusted({GROSS: total}):
        return
    for path, doc, cik, hits in batch:
        local = controls(doc, hits)
        if local["match"] < 3 or local["different"]:
            continue
        result = deepcopy(doc)
        q = result["quarterly"]
        changes = []
        for kind, i, proof in hits:
            if kind != "quarterly" or q["values"][FIELD][i] is not None:
                continue
            acc = proof["accession"]
            url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.html"
            q.setdefault("secFillSources", [None] * len(q["end"]))[i] = {FIELD: dict(proof, url=url)}
            q["values"][FIELD][i] = proof["facts"][GROSS]
            changes.append((proof["end"], proof["facts"][GROSS], acc))
        if changes:
            yield path, doc, result, changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--report", type=Path, default=Path("docs/report"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    batch = list(scan(args.report, args.cache, args.as_of))
    for path, original, result, changes in plan(batch):
        print(path.stem, changes)
        if args.apply:
            if json.loads(path.read_text()) != original:
                raise ValueError(f"{path} changed during scan")
            write_atomic(str(path), result)


if __name__ == "__main__":
    main()
