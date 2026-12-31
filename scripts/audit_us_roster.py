"""Read-only: classify every US archive instrument not in the published full universe.

python -m scripts.audit_us_roster --archive /path/to/read-only/kline-archive \
  --report /path/to/generated/docs/report/universe.json --nasdaq nasdaqlisted.txt \
  --other otherlisted.txt --day YYYY-MM-DD [--lists-cache /path/to/us-listed-classes.json]

Inputs stay untouched; latest directory candidates without SEC proof stay unconfirmed.
"""
import argparse
from collections import Counter
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import sys
from urllib.parse import quote

from scripts import market_sessions
from scripts import universe_sources as src
from scripts.universe_eligibility_policy import STALE_TRADING_DAYS
from scripts import us_listed_equity as eq


def classify(archive, document, nasdaq, other, today, state=None, issuer_screen=None):
    current = {row[document["fields"].index("symbol")] for row in document["markets"]["US"]["rows"]}
    if document["markets"]["US"].get("scope") != "full" or not all(
            src._current_directory(raw, today) for raw in (nasdaq, other)):
        raise ValueError("need a full universe and both current date-stamped directories")
    blank = src.sec_blank_check_issuers(issuer_screen or {})
    published_day = document["markets"]["US"].get("asOf")
    cutoff = None
    if published_day:
        day = date.fromisoformat(published_day)
        closed = sorted(d for d in market_sessions.exchange_sessions("us", (day - timedelta(days=30)).isoformat(), published_day)
                        if d <= published_day)
        if len(closed) >= STALE_TRADING_DAYS:
            cutoff = closed[-STALE_TRADING_DAYS]
    names = {}
    for n, raw in ((True, nasdaq), (False, other)):
        for r in src.parse_pipe_table(raw):
            symbol = src.normalize_us_symbol(r.get("Symbol") if n else r.get("ACT Symbol") or r.get("CQS Symbol"))
            if symbol:
                names[symbol] = r
    cands = src.listed_class_candidates(nasdaq, other, today)
    proofs = eq.resolve(cands, today, state or {}, None)
    rows = []
    for sym in sorted(set(json.loads((archive / "manifest.json").read_text())["markets"]["us"]["symbols"]) - current):
        info = archive / "index" / "us" / (quote(sym, safe="") + ".json")
        entry = json.loads(info.read_text()) if info.is_file() else {}
        row = names.get(sym, {})
        name = row.get("Security Name", "")
        reason = src.us_exclusion_reason(name)
        if entry.get("kind") == "index":
            kind = "index-not-stock"
        elif row.get("ETF") == "Y" or entry.get("kind") == "etf":
            kind = "exchange-or-archive-etf"
        elif not row:
            kind = "not-in-current-directory"
        elif row.get("Test Issue") == "Y":
            kind = "test"
        elif sym in proofs:
            kind = "restore-" + cands[sym][2]
        elif sym in cands:
            kind = "needs-SEC-" + cands[sym][2]
        elif "ETN" in name.upper().split() or "ETNS" in name.upper().split():
            kind = "exclude-exchange-traded-note"
        elif reason:
            kind = "exclude-" + reason
        elif sym in blank and src._issuer_key(blank[sym]["name"]) == src._issuer_key(name):
            kind = "SEC-blank-check-current-screener-unconfirmed"
        elif cutoff and entry.get("lastDate") and entry["lastDate"] < cutoff:
            kind = "name-screen-passes;archive-older-than-publish-window"
        else:
            kind = "directory-passes-name-screen;check-row-coverage-and-issuer-screen"
        rows.append((sym, kind, name, entry.get("lastDate", ""), proofs.get(sym, {}).get("accession", "")))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("archive", "report", "nasdaq", "other"):
        parser.add_argument("--" + k, type=Path, required=True)
    parser.add_argument("--lists-cache", type=Path)
    parser.add_argument("--issuer-screen", type=Path)
    parser.add_argument("--day", required=True)
    a = parser.parse_args()
    data = json.loads(a.lists_cache.read_text()) if a.lists_cache else {}
    state = data.get("SECListedClasses", data)  # accept raw receipts and historical nested replay bundles
    screen = json.loads(a.issuer_screen.read_text()) if a.issuer_screen else None
    rows = classify(a.archive, json.loads(a.report.read_text()), a.nasdaq.read_text(), a.other.read_text(), a.day, state, screen)
    out = csv.writer(sys.stdout, delimiter="\t")
    out.writerow(("symbol", "reason", "exchangeSecurityName", "archiveLastDate", "accession"))
    out.writerows(rows)
    print(json.dumps(Counter(r[1] for r in rows), sort_keys=True), file=sys.stderr)


if __name__ == "__main__":
    main()
