"""Prepare and validate evidence-backed US company overview batches, offline."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

SYMBOL = re.compile(r"[A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)?\Z")
SEC_PATH = re.compile(r"/Archives/edgar/data/([1-9][0-9]*)/([0-9]{18})/[^/%?#]+\.html?\Z")
EXCHANGES = {"nasdaq", "nyse", "nyse american", "nyse arca", "cboe"}


def issuer_batches(symbols, sec_index):
    """Exact listing lookup; conflicting CIKs stay unresolved, never guessed."""
    columns = sec_index["fields"]
    if len(columns) != len(set(columns)):
        raise ValueError("duplicate SEC columns")
    positions = [columns.index(key) for key in ("cik", "name", "ticker", "exchange")]
    matches = defaultdict(dict)
    roster = sorted(set(symbols))
    wanted = set(roster)
    for row in sec_index["data"]:
        cik, name, ticker, exchange = (row[pos] for pos in positions)
        if (
            isinstance(ticker, str) and ticker in wanted and SYMBOL.fullmatch(ticker)
            and type(cik) is int and 0 < cik < 10**10 and isinstance(name, str) and name.strip()
            and isinstance(exchange, str) and exchange.casefold() in EXCHANGES
        ):
            matches[ticker][cik] = name.strip()
    issuers = {}
    unresolved = {}
    for ticker in roster:
        candidates = matches[ticker]
        if len(candidates) != 1:
            unresolved[ticker] = "ambiguous" if candidates else "no-exact-issuer"
            continue
        cik, name = next(iter(candidates.items()))
        issuer = issuers.setdefault(str(cik), {"name": name, "symbols": []})
        issuer["symbols"].append(ticker)
    return {"issuers": issuers, "unresolved": unresolved}


def sec_source(cik, url):
    if not isinstance(url, str):
        return False
    try:
        site = urlsplit(url)
    except ValueError:
        return False
    match = SEC_PATH.fullmatch(site.path)
    return (
        site.scheme == "https" and site.netloc == "www.sec.gov" and not (site.query or site.fragment)
        and match is not None and match[1] == cik
    )


def merge_verified(manifest, approvals, previous):
    """Only source-matched editorial rows enter the catalog; no AI-only rows."""
    records = {}
    rejected = {}
    for cik, issuer in manifest["issuers"].items():
        approved = approvals.get(cik)
        prior = previous.get(cik)
        if (
            isinstance(approved, dict) and approved.get("issuerName") == issuer["name"]
            and sec_source(cik, approved.get("href"))
            and approved.get("form") in ("10-K", "20-F", "40-F")
            and all(isinstance(approved.get(k), str) and 0 < len(approved[k].strip()) <= n
                    and not any(ord(c) < 32 for c in approved[k])
                    for k, n in (("category", 60), ("summary", 180), ("section", 100)))
        ):
            records[cik] = {k: approved[k] for k in ("issuerName", "href", "form", "category", "summary", "section")}
        else:
            if approved is not None:
                rejected[cik] = "identity-or-evidence-mismatch"
            if isinstance(prior, dict) and prior.get("issuerName") == issuer["name"] and sec_source(cik, prior.get("href")):
                records[cik] = prior
    symbols = {
        symbol: cik for cik in records for symbol in manifest["issuers"][cik]["symbols"]
    }
    return {"version": 1, "issuers": records, "symbols": symbols, "rejected": rejected,
            "unresolved": manifest["unresolved"]}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", required=True, type=Path, help="JSON array of eligible Atlas US equity symbols")
    parser.add_argument("--sec-index", required=True, type=Path, help="SEC company_tickers_exchange.json snapshot")
    parser.add_argument("--approvals", type=Path, help="Reviewed evidence records keyed by SEC CIK")
    parser.add_argument("--previous", type=Path, help="Prior accepted catalog")
    arguments = parser.parse_args()
    manifest = issuer_batches(read(arguments.symbols), read(arguments.sec_index))
    result = (merge_verified(manifest, read(arguments.approvals),
                             read(arguments.previous)["issuers"] if arguments.previous else {})
              if arguments.approvals else manifest)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
