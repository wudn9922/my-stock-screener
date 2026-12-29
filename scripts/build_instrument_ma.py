#!/usr/bin/env python3
"""Recommended MAs for indices and commodities, written beside the stock files (`^TWII.json`, `GC=F.json`).

Same rules as the stocks, run by the pinned ma-selector checkout. Bars come from ma-selector's `data.fetch`
(Atlas' own daily archive first, Yahoo as the fallback), so they match the Atlas charts. The rules were tuned on
stocks and are not validated here; the Atlas card says so. These files stay out of index.json, which counts stocks.
A symbol that cannot be read keeps its previous file and only raises a warning.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import time


def build(work, tickers, previous, out):
    """-> (updated, kept, failed). `work(ticker)` returns ma-selector's (ticker, result, error, bars)."""
    out.mkdir(parents=True, exist_ok=True)
    updated, kept, failed = [], [], []
    for ticker in tickers:
        _, result, error, bars = work(ticker)
        if result:
            (out / f"{ticker}.json").write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            updated.append(ticker)
            continue
        old = previous / f"{ticker}.json"
        reason = error or f"日 K 只有 {bars} 根"
        if old.is_file():
            shutil.copyfile(old, out / old.name)
            kept.append(ticker)
        else:
            failed.append(ticker)
        print(f"::warning::{ticker} 建議均線未更新（{reason}）：{'沿用舊檔' if old.is_file() else '沒有舊檔'}")
    return updated, kept, failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selector", type=Path, required=True, help="ma-selector checkout")
    parser.add_argument("--previous", type=Path, required=True, help="published files (kept when a symbol fails)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.selector.resolve()), str(args.selector.resolve() / "scripts")]
    import build_recommendations as batch
    from core import data, market

    def bars(ticker):
        for attempt in range(3):
            try:
                return data.fetch(ticker)
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2 * 2 ** attempt)

    batch._init(None, args.previous)
    batch._bars = bars
    updated, kept, failed = build(batch.work, sorted(market.INSTRUMENTS), args.previous, args.out)
    print(f"指數／商品建議均線：更新 {len(updated)}、沿用舊檔 {len(kept)}、沒有資料 {len(failed)}")


if __name__ == "__main__":
    main()
