"""Read-only both-pass replay of the final gross discrepancy gate, with optional per-period CSV.

Run with the same SEC_FACTS_ARCHIVE, --tickers and generated MOPS cache as the scheduled
financial review. If an official input is absent the summary explicitly says so; it is
not a replay of the missing archive. No network calls, repository files or writes by default.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import json
import os
from pathlib import Path

import filing_gross_bridge as bridge
import review_gross_profit as gate
import sec_client


def replay(root, *, tickers=None, archive=None, day=None, csv_path=None):
    day = day or date.today().isoformat()
    ticker_data = gate.read(tickers) if tickers else {}
    cik = sec_client.parse_ticker_map(ticker_data) if ticker_data else {}
    frames = gate.read(root / "fundamentals/us-sec.json")
    cols = frames.get("fields", [])
    if {"cik", "symbol"} <= set(cols):
        for row in frames.get("rows", ()):
            cik.setdefault(row[cols.index("symbol")], row[cols.index("cik")])
    pages = gate.read(root / "fundamentals/tw-mops-backfill.json").get("pages", {})
    stats, issuers, reasons, rows = defaultdict(Counter), defaultdict(set), Counter(), []
    taiwan = {}
    for path in sorted((root / "financials").glob("*.json")):
        doc = gate.read(path)
        if not isinstance(doc, dict) or doc.get("symbol") != path.stem or doc.get("market") not in ("TW", "US"):
            continue
        market = "TW" if doc["market"] == "TW" else "foreign" if doc.get("foreignReporter") else "US"
        group = stats[market]
        group["files"] += 1
        flagged_rows = list(bridge.candidates(doc))
        flagged = len(flagged_rows)
        positive = sum(v[0] > 0 for _, _, _, _, v in flagged_rows)
        group["positiveRevenueBefore"] += positive
        group["negativeRevenueBefore"] += flagged - positive
        if positive:
            issuers[market, "positive"].add(path.stem)
        if not flagged and not any(r.get("grossBridge") for r in (doc.get("quality") or {}).get("revisions", ())):
            continue
        if flagged:
            issuers[market, "before"].add(path.stem)
        group["before"] += flagged
        events, touched = bridge.apply(doc, cik.get(path.stem), archive, pages, day, gate.official_mops)
        if touched:
            group["changedFiles"] += 1
        for event in events:
            reasons[market, event["reason"]] += 1
            if event["field"]:
                group["changedFields"] += len(event["field"].split("|"))
        if csv_path:
            rows.extend(events)
        remaining = sum(1 for _ in bridge.candidates(doc))
        if remaining:
            issuers[market, "after"].add(path.stem)
        group["after"] += remaining
        if market == "TW" and flagged:
            taiwan[path.stem] = {"before": flagged, "after": remaining,
                                 "reasons": dict(Counter(row["reason"] for row in events))}
        first = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
        _, again = bridge.apply(doc, cik.get(path.stem), archive, pages, day, gate.official_mops)
        if again or first != json.dumps(doc, ensure_ascii=False, separators=(",", ":")):
            raise AssertionError(f"{path.stem}: second gross-bridge pass changed the financial file")
    if csv_path and rows:
        with csv_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return {"secBulkAvailable": archive is not None, "mopsPages": sum(bool(x) for x in pages.values()),
            "taiwan": taiwan,
            "byMarket": {m: {**c, "beforeIssuers": len(issuers[m, "before"]), "afterIssuers": len(issuers[m, "after"]),
                             "positiveRevenueIssuers": len(issuers[m, "positive"]), "secondPassChanges": 0} for m, c in stats.items()},
            "reasons": {f"{m}/{k}": n for (m, k), n in sorted(reasons.items())}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=Path(__file__).resolve().parents[2] / "docs/report")
    parser.add_argument("--tickers", type=Path, help="existing SEC ticker directory")
    parser.add_argument("--csv", type=Path, help="optional output outside docs/report")
    args = parser.parse_args()
    archive = sec_client.facts_archive(os.environ)
    try:
        print(json.dumps(replay(args.report, tickers=args.tickers, archive=archive, csv_path=args.csv), ensure_ascii=False))
    finally:
        if archive:
            archive.members.close()


if __name__ == "__main__":
    main()
