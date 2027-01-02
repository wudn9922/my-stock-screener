"""Read-only per-issuer replay of the scheduled foreign half-year collector; no HTTP fallback."""

import argparse
import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import build_financials as fin
from foreign_half_years import apply
from foreign_statements import BASES
from sec_ifrs import _fact
from us_ttm_evidence import quarters, window_total
from sec_client import FactsArchive


def audit(report, archive, now):
    tickers = json.loads((report / "fundamentals/us-market-progress.json").read_text())[
        "tickerMap"
    ]
    ledger = report / "financials/index.json"
    former = (
        json.loads(ledger.read_text())
        .get(fin.FOREIGN_COVERAGE_KEY, {})
        .get("files", {})
        if ledger.exists()
        else {}
    )
    counts = Counter()
    facts_tags = {
        b.taxonomy: {
            tag
            for key in ("netIncome", "revenue", "epsDiluted", "operatingIncome")
            for tag, role in b.concepts[key]
            if role == "primary"
        }
        for b in BASES.values()
    }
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
        after = fresh or doc
        section = after.get("halfYear") or after.get("semiannual") or {}
        before = doc.get("halfYear") or doc.get("semiannual") or {}

        def cells(s):
            return sum(v is not None for vs in s.get("values", {}).values() for v in vs)

        added = cells(section) - cells(before)
        if fresh:
            if any(fresh.get(k) != doc.get(k) for k in ("annual", "adrRatio", "split")):
                raise ValueError(f"{symbol}: other reporting lane changed")
        if apply(after, cik, facts, now)[0] is not None:
            raise ValueError(f"{symbol}: second replay changed document")
        # The loose scan is deliberately separate from acceptance. It is useful
        # for comparing a candidate count with the actually proved subset.
        loose_last = None
        for tax, tagged in (facts or {}).get("facts", {}).items():
            for tag in facts_tags.get(tax, set()) & tagged.keys():
                for points in tagged[tag].get("units", {}).values():
                    for raw in points:
                        f = _fact(raw)
                        if (
                            f
                            and f.start
                            and f.end <= now.date()
                            and f.filed <= now.date().isoformat()
                            and 165 <= (f.end - f.start).days + 1 <= 200
                        ):
                            loose_last = max(f.end, loose_last or f.end)
        old_freq = former.get(symbol, {}).get("freq")
        category = after.get("reportingCadence", "unconfirmed")

        def economic(d):
            q = d["quarterly"]
            return {
                e: {k: v[i] for k, v in q["values"].items() if v[i] is not None}
                for i, e in enumerate(q["end"])
                if any(
                    v[i] is not None
                    for k, v in q["values"].items()
                    if k not in ("cash", "totalAssets", "equity", "totalDebt")
                )
            }

        if economic(doc) != economic(after):
            raise ValueError(f"{symbol}: original quarterly flow or EPS changed")

        def eps(d):
            return window_total(quarters(d, now.date())[-4:])

        if eps(doc) != eps(after):
            raise ValueError(f"{symbol}: valuation TTM EPS changed")
        counts["quarterlyOperatingOrEpsChanges"] += 0
        counts["ttmEpsChanges"] += 0
        if loose_last:
            counts["looseHalfCandidatesAll"] += 1
            if old_freq != "quarterly":
                counts["looseNonQuarterlyRoster"] += 1
                counts["looseNonQuarterlySince2025"] += int(loose_last.year >= 2025)
                counts["looseNonQuarterlyWithHalf"] += int(bool(section.get("end")))
        counts["changedCadenceYearsIssuers"] += int(
            len(set(after.get("reportingCadenceByYear", {}).values())) > 1
        )
        counts["cadence:" + category] += 1
        counts[why] += 1

        def size(d):
            return len(
                json.dumps(d, separators=(",", ":"), ensure_ascii=False).encode()
            )

        delta = size(after) - size(doc)
        counts["bytesBefore"] += size(doc)
        counts["bytesAfter"] += size(after)
        counts["issuersWithHalves"] += int(bool(section.get("end")))
        counts["halfPeriods"] += len(section.get("end", ()))
        counts["fileBytesDelta"] += delta
        counts["balanceRowsMoved"] += len(doc["quarterly"]["end"]) - len(
            after["quarterly"]["end"]
        )
        counts["secondReplays"] += 1
        counts["cellsAdded"] += added
        counts["changedIssuers"] += int(bool(fresh))
        yield {
            "symbol": symbol,
            "cik": cik,
            "reason": why,
            "previousCoverageFrequency": old_freq,
            "lastLooseHalfCandidate": loose_last and loose_last.isoformat(),
            "balanceRowsMoved": len(doc["quarterly"]["end"])
            - len(after["quarterly"]["end"]),
            "addedCells": added,
            "cadence": category,
            "byYear": after.get("reportingCadenceByYear", {}),
            "sizeDelta": delta,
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
