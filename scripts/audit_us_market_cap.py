"""Offline replay of the production us-shares cohort. No network, no checked-in output."""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import statement_crosscheck as checks
from scripts import us_market_cap_basis as basis


def replay(universe, financials, tickers, state):
    fields = universe["fields"]
    market = universe["markets"]["US"]
    securities = {}
    for row in market["rows"]:
        r = dict(zip(fields, row, strict=False))
        securities[r["symbol"]] = (r.get("close"), r.get("marketCap"), r.get("asOf") or market["asOf"])
    decisions = basis.reconcile(securities, state, tickers)
    counts = Counter(listed=len(securities))
    ledger, exceptions = {}, {}
    for s, (price, cap, day) in securities.items():
        key = checks.fin.financials_key(s)
        path = financials / (key + ".json") if key else None
        doc = json.loads(path.read_text()) if path and path.is_file() else {}
        d = decisions.get(s, {})
        new = d["marketCap"] if basis.confirmed(d, d.get("marketCap"), price, day) else cap
        if (not basis.number(cap) or not basis.number(price) or doc.get("market") != "US"
                or doc.get("currency") != "USD" or checks.fin.foreign_filer(doc)):
            continue
        denominator = checks.newest_shares(checks.Rows(doc, "quarterly"))
        if not denominator:
            continue
        counts["compared"] += 1
        old = cap / price / denominator * checks.ADS_SHARES.get(s, 1)
        flagged = abs(math.log(old)) > math.log(1.35)
        counts["linear"] += abs(old - 1) > .35
        if not flagged:
            if abs(new / cap - 1) > .02:
                exceptions[s] = {"oldCap": cap, "newCap": new, "reason": d.get("status"), "url": d.get("url")}
            continue
        found = bool(basis.confirmed(d, new, price, day))
        counts["before"] += 1
        counts["after"] += not found
        counts["billion"] += cap >= 10**9
        ledger[s] = {"priceDate": day, "close": price, "oldCap": cap, "newCap": new,
                     "weightedShares": denominator, "oldRatio": old, "cik": tickers.get(s),
                     "status": d.get("status", "unconfirmed"), "reason": d.get("reason") or (
                         "filed-cover" if found else "missing-or-unreadable-cover"),
                     "source": d.get("url"), "filedShares": d.get("shares", d.get("filedShares"))}
    return {"counts": counts, "items": ledger, "exceptions": exceptions}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--universe", type=Path, default=ROOT / "docs/report/universe.json")
    p.add_argument("--financials", type=Path, default=ROOT / "docs/report/financials")
    p.add_argument("--tickers", type=Path, default=ROOT / "docs/report/fundamentals/us-market-progress.json")
    p.add_argument("--state", type=Path, default=ROOT / basis.CACHED_FILE)
    a = p.parse_args()
    result = replay(json.loads(a.universe.read_text()), a.financials, json.loads(a.tickers.read_text())["tickerMap"],
                    json.loads(a.state.read_text()) if a.state.is_file() else {"issuers": {}})
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
