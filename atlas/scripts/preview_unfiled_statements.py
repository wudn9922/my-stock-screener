"""Read-only audit. Supply local SEC bulk ZIPs + the official company ticker map for a first-file replay.

Without all three inputs, report prior checks only (never report missing inputs as missing filings).
Reads no websites and has no write or publish mode. Use --symbol to resume individual issuers.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from zipfile import ZipFile

import fill_us_sec_coverage as coverage
import sec_client


class Offline:
    def __init__(self, submissions, facts):
        self.sub, self.facts = submissions, facts

    def get_json(self, url, allow_404=False):
        prefix = coverage.market.SUBMISSIONS_URL.split("{")[0]
        if not url.startswith(prefix):
            raise ValueError("unexpected lookup")
        key = url.rsplit("/", 1)[-1]
        if key not in self.sub.NameToInfo:
            return None
        return json.loads(self.sub.read(key))

    def company_facts(self, cik):
        return self.facts.company_facts(cik)


def preview(report, now, keys, source=None, tickers=None):
    ix = json.loads((report / "financials/index.json").read_text())
    ledger = ix.get(coverage.STATE, {}).get("files", {})
    listings = coverage.listings(report, now.date())
    if not listings:
        raise ValueError("A current full US universe is required. Set --as-of to the snapshot date.")
    out = []
    for symbol, listing in sorted(listings.items()):
        if (keys and symbol not in keys) or (report / "financials" / (symbol + ".json")).is_file():
            continue
        last = ledger.get(symbol, {})
        entry = {"symbol": symbol, "prior": last.get("outcome", "pending"), "checkedOn": last.get("checkedOn")}
        receipt = last.get("receipt") or {}
        entry["storedRecentPairs"] = sum(
            1
            for kind in ("annual", "quarterly")
            for r in receipt.get(kind, ())
            if r.get("revenue") is not None
            and r.get("netIncome") is not None
            and (date := coverage.fin.parse_day(r.get("end")))
            and 0 <= (now.date() - date).days <= 400
        )
        if source is not None:
            cik = (tickers or {}).get(symbol)
            doc, outcome, _ = (
                coverage.check_listing(symbol, cik, listing, source, now, None) if cik else (None, "no-cik", None)
            )
            entry["replay"] = {
                "result": outcome,
                "cik": cik,
                **(
                    {
                        "annual": len(doc["annual"]["end"]),
                        "quarterly": len(doc["quarterly"]["end"]),
                        "basis": doc.get("statementBasis", "operating"),
                        "currency": doc["currency"],
                    }
                    if doc
                    else {}
                ),
            }
        out.append(entry)
    return {
        "missing": len(out),
        "priorCounts": dict(Counter(r["prior"] for r in out)),
        "withStoredRecentPairs": sum(r["storedRecentPairs"] > 0 for r in out),
        "rows": out,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--as-of", required=True)
    p.add_argument("--facts", type=Path)
    p.add_argument("--submissions", type=Path)
    p.add_argument("--tickers", type=Path)
    p.add_argument("--symbol", action="append", default=[])
    a = p.parse_args()
    local = (a.facts, a.submissions, a.tickers)
    if any(local) and not all(local):
        p.error("Provide all three local SEC inputs, or none.")
    now = datetime.fromisoformat(a.as_of).replace(tzinfo=timezone.utc)
    if all(local):
        facts = sec_client.FactsArchive(a.facts)
        try:
            with ZipFile(a.submissions) as sub:
                mapping = sec_client.parse_ticker_map(json.loads(a.tickers.read_text()))
                result = preview(a.report, now, a.symbol, Offline(sub, facts), mapping)
        finally:
            facts.members.close()
    else:
        result = preview(a.report, now, a.symbol)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
