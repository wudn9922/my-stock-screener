"""Offline post-rotation pass. Reuses the nightly SEC archive AND ticker file; never fetches a substitute."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from zipfile import BadZipFile

from build_financials import PROVEN_KINDS
from build_valuation_us import write_atomic
from refresh_sec_eps_gaps import eligible
from sec_client import FactsArchive, parse_ticker_map
import sec_legacy_total_sales as sales
import sec_revenue_scope as scope

ROOT = Path(__file__).resolve().parents[2]


def run(directory, archive, mapping, apply=False, audit=None):
    today = datetime.now(timezone.utc).date().isoformat()
    changes, reasons, issuers, symbols = Counter(), Counter(), set(), set()
    for path in sorted(directory.glob("*.json")):
        symbol = path.stem
        if symbol == "index":
            continue
        doc = json.loads(path.read_bytes())
        if not eligible(doc, symbol):
            continue
        targets = list(sales.positions(doc))
        if not targets and not scope.candidate(doc):
            continue
        cik = mapping.get(symbol)
        data = archive.company_facts(cik) if cik else None
        if data and str(data.get("cik", "")).lstrip("0") == str(cik).lstrip("0"):
            results = sales.fill(doc, cik, data, targets, PROVEN_KINDS) if targets else []
            results.extend(scope.repair(doc, data, today))
        else:
            results = [(k, end, None, "issuer-not-available") for k, _, _, end in targets]
        for kind, end, proof, reason in results:
            if proof:
                changes[proof["method"] + "/" + kind] += 1
                issuers.add(cik)
                symbols.add(symbol)
            else:
                reasons[reason] += 1
            if audit is not None:
                audit.write(
                    json.dumps(
                        {"symbol": symbol, "period": kind, "end": end, "proof": proof, "held": reason},
                        separators=(",", ":"),
                    )
                    + "\n"
                )
        if apply and any(p for _, _, p, _ in results):
            write_atomic(str(path), doc)
    return {
        "changedCompanies": len(issuers),
        "changedSymbols": len(symbols),
        "cells": dict(changes),
        "blankReasons": dict(reasons),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, default=os.environ.get("SEC_FACTS_ARCHIVE"))
    p.add_argument("--tickers", type=Path, default=os.environ.get("ATLAS_GROSS_TICKER_FILE"))
    p.add_argument("--dir", type=Path, default=ROOT / "docs/report/financials")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--audit", type=Path, help="optional offline proof/refusal JSONL; not published")
    opts = p.parse_args()
    if not all(f and f.is_file() for f in (opts.archive, opts.tickers)):
        print("略過歷史營收：本輪沒有 SEC 離線整包檔或代號表；不補抓。")
        return
    try:
        bulk = FactsArchive(opts.archive)
    except (OSError, BadZipFile):
        print("略過歷史營收：本輪 SEC 整包檔不可讀；不補抓。")
        return
    out = opts.audit.open("w", encoding="utf-8") if opts.audit else None
    try:
        result = run(opts.dir, bulk, parse_ticker_map(json.loads(opts.tickers.read_bytes())), opts.apply, out)
    finally:
        bulk.members.close()
        if out:
            out.close()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
