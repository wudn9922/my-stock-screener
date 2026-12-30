"""Offline interestExpense publication gate after both markets' imports."""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from build_valuation_us import write_atomic
import interest_expense as interest
import sec_client


def run(directory, archive, mapping, *, apply=False, audit=None, today=None, market=None):
    today = today or datetime.now(timezone.utc).date().isoformat()
    counts = Counter()
    for path in sorted(directory.glob("*.json")):
        if path.stem == "index":
            continue
        doc = json.loads(path.read_bytes())
        if (doc.get("version") != 1 or doc.get("market") not in ("TW", "US")
                or doc.get("symbol") != path.stem or (market and doc["market"] != market)):
            continue
        counts["files"] += 1
        history = interest.revisions(doc)
        if not history and not any(c["old"] < 0 for c in interest.cells(doc)):
            continue
        before = deepcopy(doc)
        interest.protect(doc)
        payload = None
        cik = mapping.get(path.stem)
        if doc["market"] == "US" and archive and cik:
            raw = archive.company_facts(cik)
            if raw and str(raw.get("cik")).isdigit() and int(raw["cik"]) == int(cik):
                payload = raw
        for event in interest.review(doc, payload, today):
            if event["old"] != event["new"]:
                counts[event["reason"]] += 1
            if audit is not None:
                audit.write(json.dumps(dict(symbol=path.stem, market=doc["market"], cik=cik, **event),
                                       ensure_ascii=False, sort_keys=True) + "\n")
        if doc != before:
            counts["changed"] += 1
            if apply:
                write_atomic(str(path), doc)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("docs/report/financials"))
    parser.add_argument("--tickers", type=Path, default=os.getenv("ATLAS_GROSS_TICKER_FILE"))
    parser.add_argument("--audit", type=argparse.FileType("w", encoding="utf-8"))
    parser.add_argument("--market", choices=("US", "TW"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    mapping = {}
    if args.market != "TW" and args.tickers and args.tickers.is_file():
        mapping = sec_client.parse_ticker_map(json.loads(args.tickers.read_bytes()))
    archive = sec_client.facts_archive(os.environ) if args.market != "TW" else None
    try:
        if args.market != "TW" and (not mapping or not archive):
            print("::warning::Interest review lacks SEC inputs. Unverified negatives will wait for bulk evidence.")
        counts = run(args.directory, archive, mapping, apply=args.apply, audit=args.audit, market=args.market)
        print("Interest review", dict(counts))
    finally:
        if archive:
            archive.members.close()


if __name__ == "__main__":
    main()
