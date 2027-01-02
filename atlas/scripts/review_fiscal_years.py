"""Nightly full-universe check, reusing the existing local SEC archive. No network fallback."""
import argparse
from contextlib import ExitStack
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from zipfile import BadZipFile

from build_valuation_us import write_atomic
from fiscal_reconcile import gaps, reconcile
import filed_year_chain
import fiscal_editions
import sec_client
import sec_recast_q4

ROOT = Path(__file__).resolve().parents[2]


def run(directory, archive, mapping, today, *, apply=False, audit=None, q4_audit=None, edition_audit=None, editions_only=False, chain_audit=None):
    counts, reasons = Counter(files=0, changedCells=0, aligned=0), Counter()
    symbols, years = set(), set()
    for path in sorted(directory.glob("*.json")):
        if path.name == "index.json":
            continue
        counts["documents"] += 1
        doc = json.loads(path.read_bytes())
        screened = list(gaps(doc, screen=True))
        counts["before"] += len(screened)
        raw = sum(1 for _ in gaps(doc, screen=True, raw=True)) if "fiscalYearEnd" in doc.get("quarterly", {}) else len(screened)
        counts["rawBefore"] += raw
        if not screened and (editions_only or not any(gaps(doc)) and not any(sec_recast_q4.candidates(doc))):
            counts["rawAfter"] += raw
            continue
        symbol = path.stem
        cik = mapping.get(symbol) if symbol == doc.get("symbol") and doc.get("market") == "US" else None
        facts = archive.company_facts(cik) if cik else None
        if not isinstance(facts, dict) or str(facts.get("cik", "")).lstrip("0") != str(cik).lstrip("0"):
            facts = {}
        reviewed, decisions = (doc, []) if editions_only else sec_recast_q4.review(doc, facts, today)
        for decision in decisions:
            counts["q4ChangedCells"] += decision["new"] != decision["old"]
            if decision["oldAnnual"] != decision["newAnnual"]:
                counts["stagedAnnualChanges"] += 1
            if q4_audit is not None:
                q4_audit.write(json.dumps(dict(cik=cik, **decision), separators=(",", ":")) + "\n")
        strict, chain_rows, reserved = filed_year_chain.review(reviewed, facts, today)
        for row in chain_rows:
            reasons[row["reason"]] += 1
            if chain_audit is not None:
                chain_audit.write(json.dumps(dict(cik=cik, **row), separators=(",", ":")) + "\n")
        result, rows = (strict, []) if editions_only else reconcile(strict, facts, today, edition_review=True, reserved=reserved)
        if rows:
            symbols.add(symbol)
        for row in rows:
            years.add((symbol, row["fy"]))
            reasons[row["reason"]] += 1
            counts["gaps"] += 1
            if audit is not None:
                audit.write(json.dumps(dict(cik=cik, **row), separators=(",", ":")) + "\n")
        result, editions = fiscal_editions.review(result, facts, today, reserved=reserved)
        for row in editions:
            symbols.add(symbol)
            years.add((symbol, row["fy"]))
            counts["editionReviews"] += 1
            if row["reason"] in ("original", "comparative", "repeated"):
                counts["aligned"] += 1
            reasons[row["reason"]] += 1
            if edition_audit is not None:
                edition_audit.write(json.dumps(dict(cik=cik, **row), separators=(",", ":")) + "\n")
        counts["after"] += sum(1 for _ in gaps(result, screen=True))
        counts["rawAfter"] += sum(1 for _ in gaps(result, screen=True, raw=True))
        if result != doc:
            for kind in ("annual", "quarterly"):
                for field in ("revenue", "netIncome", "fy", "fq"):
                    left, right = (v[kind] if field in ("fy", "fq") else v[kind]["values"]
                                  for v in (doc, result))
                    counts[field + "Changes"] += sum(x != y for x, y in zip(
                        left.get(field, ()), right.get(field, ()), strict=True))
            if not editions_only and (sec_recast_q4.review(result, facts, today)[0] != result or
                                      reconcile(result, facts, today, edition_review=True, reserved=reserved)[0] != result):
                raise ValueError(f"{symbol}: repeated legacy changes")
            if fiscal_editions.review(result, facts, today, reserved=reserved)[0] != result:
                raise ValueError(f"{symbol}: repeated changes")
            counts["files"] += 1
            if apply:
                write_atomic(str(path), result)
    counts["changedCells"] = counts["revenueChanges"] + counts["netIncomeChanges"]
    return dict(counts, symbols=len(symbols), years=len(years), reasons=dict(reasons))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=ROOT / "docs/report/financials")
    parser.add_argument("--archive", type=Path, default=os.environ.get("SEC_FACTS_ARCHIVE"))
    parser.add_argument("--tickers", type=Path, default=os.environ.get("ATLAS_GROSS_TICKER_FILE"))
    parser.add_argument("--as-of", default=datetime.now(timezone.utc).date().isoformat())
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--q4-audit", type=Path)
    parser.add_argument("--edition-audit", type=Path)
    parser.add_argument("--chain-audit", type=Path, help="One decision per screened annual field, including held evidence")
    parser.add_argument("--editions-only", action="store_true", help="Only the post-2011 USD five-period review")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if not all(p and p.is_file() for p in (args.archive, args.tickers)):
        print("Local archive or ticker map unavailable. Nothing written.")
        return
    try:
        mapping = sec_client.parse_ticker_map(json.loads(args.tickers.read_bytes()))
        archive = sec_client.FactsArchive(args.archive)
    except (OSError, ValueError, BadZipFile):
        print("Unreadable local SEC inputs. Nothing written.")
        return
    with ExitStack() as stack:
        stack.callback(archive.members.close)

        def output(path):
            return stack.enter_context(path.open("w", encoding="utf-8")) if path else None

        print(json.dumps(run(args.dir, archive, mapping, args.as_of, apply=args.apply,
                             audit=output(args.audit), q4_audit=output(args.q4_audit),
                             edition_audit=output(args.edition_audit), editions_only=args.editions_only,
                             chain_audit=output(args.chain_audit)), sort_keys=True))


if __name__ == "__main__":
    main()
