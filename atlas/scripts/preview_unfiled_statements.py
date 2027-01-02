"""Read-only audit. Supply local SEC bulk ZIPs + the official company ticker map for a first-file replay.

Without all three inputs, report prior checks only (never report missing inputs as missing filings).
Reads no websites and has no write or publish mode. Use --symbol to resume individual issuers.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import re
from pathlib import Path
from zipfile import ZipFile

import fill_us_sec_coverage as coverage
import sec_client


class Offline:
    def __init__(self, submissions, facts, instances=None):
        self.sub, self.facts, self.instances = submissions, facts, instances

    def read_original(self, filing):
        if self.instances is None:
            return None
        path = (
            self.instances / filing.accession / filing.url(xml=True).rsplit("/", 1)[-1]
        )
        return (
            path.read_bytes()
            if path.is_file() and 0 < path.stat().st_size <= 25_000_000
            else None
        )

    def get_json(self, url, allow_404=False):
        prefix = coverage.market.SUBMISSIONS_URL.split("{")[0]
        if not url.startswith(prefix):
            raise ValueError("unexpected lookup")
        key = url.rsplit("/", 1)[-1]
        if key not in self.sub.NameToInfo:
            return None
        sub = json.loads(self.sub.read(key))
        if not isinstance(sub, dict) or not re.fullmatch(r"CIK[0-9]{10}\.json", key):
            return sub
        filings = sub.get("filings") or {}
        recent = filings.get("recent") or {}
        # Older filings are separate members of the same SEC bulk ZIP. Accept
        # only SEC's own descriptors under the identical CIK. No network fallback.
        for page in filings.get("files") or []:
            name = page.get("name") if isinstance(page, dict) else None
            if not isinstance(name, str) or not re.fullmatch(
                re.escape(key[:-5]) + r"-submissions-[0-9]+\.json", name
            ):
                continue
            if name not in self.sub.NameToInfo:
                continue
            extra = json.loads(self.sub.read(name))
            n = len(recent.get("accessionNumber") or [])
            m = len(extra.get("accessionNumber") or [])
            for field in tuple(recent.keys() | extra.keys()):
                old, new = recent.get(field, [""] * n), extra.get(field, [""] * m)
                if (
                    isinstance(old, list)
                    and len(old) == n
                    and isinstance(new, list)
                    and len(new) == m
                ):
                    recent[field] = old + new
                elif field in recent:
                    recent[field] = [""] * (n + m)
        return sub

    def company_facts(self, cik):
        return self.facts.company_facts(cik)


def preview(report, now, keys, source=None, tickers=None):
    ix = json.loads((report / "financials/index.json").read_text())
    ledger = ix.get(coverage.STATE, {}).get("files", {})
    listings = coverage.listings(report, now.date())
    if not listings:
        raise ValueError(
            "A current full US universe is required. Set --as-of to the snapshot date."
        )
    out = []
    for symbol, listing in sorted(listings.items()):
        if (keys and symbol not in keys) or (
            report / "financials" / (symbol + ".json")
        ).is_file():
            continue
        last = ledger.get(symbol, {})
        entry = {
            "symbol": symbol,
            "prior": last.get("outcome", "pending"),
            "checkedOn": last.get("checkedOn"),
        }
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
                coverage.check_listing(
                    symbol, cik, listing, source, now, None, source.read_original
                )
                if cik
                else (None, coverage.directory.bank_reason(symbol, listing.get("name")) or "no-cik", None)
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
    p.add_argument(
        "--instances",
        type=Path,
        help="Optional local <accession>/<primary>_htm.xml directories",
    )
    p.add_argument("--symbol", action="append", default=[])
    a = p.parse_args()
    local = (a.facts, a.submissions, a.tickers)
    if (any(local) or a.instances) and not all(local):
        p.error("Provide all three local SEC inputs, or none.")
    now = datetime.fromisoformat(a.as_of).replace(tzinfo=timezone.utc)
    if all(local):
        facts = sec_client.FactsArchive(a.facts)
        try:
            with ZipFile(a.submissions) as sub:
                mapping = coverage.directory.same_run_map(a.tickers) or sec_client.parse_ticker_map(json.loads(a.tickers.read_text()))
                result = preview(
                    a.report, now, a.symbol, Offline(sub, facts, a.instances), mapping
                )
        finally:
            facts.members.close()
    else:
        result = preview(a.report, now, a.symbol)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
