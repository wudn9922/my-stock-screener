"""Replay domestic SEC unit/sign conflicts, offline only. Default is dry-run."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from build_valuation_us import write_atomic
from domestic_conflicts import eligible, protect, review
from sec_client import FactsArchive, parse_ticker_map


def run(directory, *, archive=None, mapping=None, apply=False, audit=None, day=None):
    day = day or datetime.now(timezone.utc).date().isoformat()
    totals = Counter()
    for path in sorted(directory.glob("*.json")):
        if path.stem == "index":
            continue
        doc = json.loads(path.read_bytes())
        if not eligible(doc) or doc.get("symbol") != path.stem:
            continue
        totals["companies"] += 1
        cik = (mapping or {}).get(path.stem)
        raw = archive.company_facts(cik) if archive is not None and cik else None
        if raw is not None:
            totals["bulkMembers"] += 1
        # Only restore individual refuted cells, not the whole row.
        changed = bool(protect(doc))
        results = review(doc, raw, cik, day)
        changed |= any(r["new"] != r["old"] for r in results)
        for r in results:
            totals[f"{r['category']}-{'changed' if r['new'] != r['old'] else 'held'}"] += 1
            if "reason" in r:
                totals[r["reason"]] += 1
            if audit is not None:
                audit.write(json.dumps(dict(symbol=path.stem, **r), ensure_ascii=False) + "\n")
        if changed:
            totals["changedFiles"] += 1
            if apply:
                write_atomic(str(path), doc)
    return dict(totals)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("docs/report/financials"))
    parser.add_argument("--archive", type=Path, default=os.getenv("SEC_FACTS_ARCHIVE"))
    parser.add_argument("--tickers", type=Path, default=os.getenv("ATLAS_GROSS_TICKER_FILE"))
    parser.add_argument("--audit", type=argparse.FileType("w", encoding="utf-8"))
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    mapping = parse_ticker_map(json.loads(args.tickers.read_bytes())) if args.tickers and args.tickers.is_file() else {}
    archive = FactsArchive(args.archive) if args.archive and args.archive.is_file() else None
    if not mapping or archive is None:
        print("No SEC bulk evidence: A/B candidates will be retained; no requests will be made.")
    try:
        print("Domestic filed conflicts:", run(args.directory, archive=archive, mapping=mapping, apply=args.apply, audit=args.audit))
    finally:
        if archive is not None:
            archive.members.close()


if __name__ == "__main__":
    main()
