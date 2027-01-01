"""Read-only per-issuer replay of the scheduled foreign half-year collector; no HTTP fallback."""

import argparse
import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import build_financials as fin
from foreign_half_years import apply
from sec_client import FactsArchive


def audit(report, archive, now):
    tickers = json.loads((report / "fundamentals/us-market-progress.json").read_text())["tickerMap"]
    counts = Counter()
    for path in sorted((report / "financials").glob("*.json")):
        if path.stem == "index":
            continue
        doc = json.loads(path.read_text())
        if doc.get("market") != "US" or not fin.foreign_filer(doc):
            continue
        symbol = doc["symbol"]
        cik = tickers.get(symbol)
        facts = archive.company_facts(cik) if cik else None
        fresh, why = apply(doc, cik, facts, now)
        section = (fresh or doc).get("semiannual") or {}
        before = doc.get("semiannual") or {}

        def cells(s):
            return sum(v is not None for vs in s.get("values", {}).values() for v in vs)

        added = cells(section) - cells(before)
        if fresh:
            if any(fresh.get(k) != doc.get(k) for k in ("annual", "quarterly", "adrRatio", "split")):
                raise ValueError(f"{symbol}: other reporting lane changed")
            if apply(fresh, cik, facts, now)[0] is not None:
                raise ValueError(f"{symbol}: second replay changed document")
        counts[why] += 1
        counts["cellsAdded"] += added
        counts["changedIssuers"] += int(bool(fresh))
        yield {
            "symbol": symbol,
            "cik": cik,
            "reason": why,
            "addedCells": added,
            "halfEnds": section.get("end", []),
            "evidence": section.get("secPeriodReceipt", []),
        }
    yield {"summary": dict(counts), "secondPassChanges": 0}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, default=Path("docs/report"))
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(UTC).date())
    args = p.parse_args()
    archive = FactsArchive(args.archive)
    try:
        for row in audit(
            args.report,
            archive,
            datetime.combine(args.as_of, datetime.min.time(), UTC),
        ):
            print(json.dumps(row, ensure_ascii=False))
    finally:
        archive.members.close()


if __name__ == "__main__":
    main()
