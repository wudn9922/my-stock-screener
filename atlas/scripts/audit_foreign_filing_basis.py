"""Offline, non-writing replay over every US-listed foreign issuer (one JSON line per issuer, including no SEC match)."""
import argparse
import json
from copy import deepcopy
from pathlib import Path
from zipfile import ZipFile

import foreign_filing_basis as rules
import foreign_statements


def replay(directory, archive, tickers, seen):
    with ZipFile(archive) as src:
        files = set(src.namelist())
        for path in sorted(directory.glob("*.json")):
            doc = json.loads(path.read_text())
            if not isinstance(doc, dict) or not rules.foreign_doc(doc):
                continue
            key = doc.get("symbol")
            cik = tickers.get(key)
            name = f"CIK{str(cik).zfill(10)}.json"
            basis = foreign_statements.basis_of(doc)
            changes = []
            if name not in files:
                state = "no-companyfacts"
            elif not basis:
                state = "reporting-basis-unknown"
            else:
                payload = json.loads(src.read(name))
                before = deepcopy(doc)
                changes = rules.apply(doc, payload, basis, cik, seen)
                state = "changed" if changes else "unchanged"
                once = deepcopy(doc)
                if rules.apply(doc, payload, basis, cik, seen) or doc != once:
                    raise ValueError(f"{key}: not idempotent")
                if not changes and before != doc:
                    raise ValueError(f"{key}: undocumented modification")
            yield {"symbol": key, "status": state, "changes": changes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--financials", required=True, type=Path)
    parser.add_argument("--companyfacts", required=True, type=Path)
    parser.add_argument("--tickers", required=True, type=Path, help="SEC company_tickers.json")
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    tickers = {r["ticker"]: r["cik_str"] for r in json.loads(args.tickers.read_text()).values()}
    for row in replay(args.financials, args.companyfacts, tickers, args.as_of):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
