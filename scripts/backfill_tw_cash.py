"""One-off, offline TPEx 11633 import. Run from the repository root:

python -m scripts.backfill_tw_cash --results snapshots --archive .cache/kline-archive --out staging/cash-decision

Supply the original 11633 CSV or tpex_exright_daily JSON files in snapshots.
An optional --publications JSON maps filenames to documented ISO publication
timestamps with offsets. Never use a filename, ex-date or file mtime as a
receipt. No downloads, archive writes, alerts or changes to the live tape.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from breakout_alert.cash_dividend_basis import SessionBook
from scripts.collect_tw_cash_evidence import COLS, prior_trades, public_receipt
from scripts.market_sessions import exchange_sessions, verified_closures
from scripts.tw_cash_decision import (
    ID, TPEX_REFERENCE, TZ, csv_rows, flat, session_date, tpex_row,
)

SOURCE = "data.gov.tw:11633"
OAS = "https://www.tpex.org.tw/openapi/v1/tpex_exright_daily"
# Spelling in the official OpenAPI schema (including Diviend / Divdend).
FIELDS = {
    "Date": "除權息日期", "SecuritiesCompanyCode": "代號", "CompanyName": "名稱",
    "ClosePriceBeforeExRightsDiviend": "除權息前收盤價", "ExRightsDiviendQuote": "除權息參考價",
    "StockDividend": "權值", "CashDividend": "息值", "StockDividendPlusCashDividend": "權值加息值",
    "ExRightsDiviend": "權或息", "OpeningReferencePrice": "開始交易基準價",
    "DividendDeductedQuote": "減除股利參考價", "CashDivdend": "現金股利",
    "StockDivdendThousandShares": "每仟股無償配股", "CashCapitalIncreaseShares": "現金增資股數",
    "SubscriptionPricePerShare": "現金增資認購價", "AllocatedForPublicUnderwriting": "公開承銷股數",
    "SubscribedByEmployees": "員工認購股數", "SubscribedByExistingShareholders": "原股東認購股數",
    "SubscribedProRataThousandShares": "按持股比例仟股認購",
}


def read_rows(path):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        if path.suffix.lower() != ".csv":
            raise
        text = path.read_text(encoding="cp950")
    if path.suffix.lower() == ".csv":
        return csv_rows(text, COLS[TPEX_REFERENCE])
    records = json.loads(text)
    if not isinstance(records, list) or not records:
        raise ValueError("not a 11633 result list")
    return [{column: flat(record[key]) for key, column in FIELDS.items()} for record in records]


def calendar(start, end):
    closed = verified_closures("tw")
    return sorted(date.fromisoformat(s) for s in exchange_sessions("tw", start, end)
                  if start <= s <= end and s not in closed)


def store(path, receipt):
    if path.exists():
        old = json.loads(path.read_bytes())
        if (datetime.fromisoformat(old["knownAt"]).utcoffset() is None
                or {**old, "knownAt": receipt["knownAt"]} != receipt):
            raise ValueError(f"conflicting historical result: {path.name}; original retained")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        json.dump(receipt, stream, ensure_ascii=False, separators=(",", ":"))
    Path(stream.name).replace(path)
    return True


def backfill(results, archive, out, publications=None, *, clock=lambda: datetime.now(timezone.utc)):
    if out.resolve().is_relative_to(archive.resolve()):
        raise ValueError("output must be outside the K-line archive")
    market = json.loads((archive / "manifest.json").read_bytes())["markets"]["tw"]
    sessions = calendar(max("2017-01-01", market["firstDate"]), market["lastDate"])
    previous = dict(zip(sessions[1:], sessions[:-1], strict=True))
    files = sorted(p for p in results.iterdir() if p.suffix.lower() in (".csv", ".json"))
    if not files:
        raise ValueError("no 11633 snapshots")
    groups = defaultdict(dict)
    counts = Counter(sessions=len(sessions), files=len(files))
    for path in files:
        stamp = (publications or {}).get(path.name)
        released = datetime.fromisoformat(stamp) if stamp else None
        for row in read_rows(path):
            code = flat(row["代號"])
            if not ID.fullmatch(code):
                counts["noIssuer"] += 1
                continue
            day = session_date(row["除權息日期"])
            if day not in previous:
                counts["outsideArchiveOrNoPrior"] += 1
                continue
            if released and (released.utcoffset() is None or released < datetime.combine(previous[day], time(13, 30), TZ)):
                raise ValueError("publication before the prior close or missing timezone")
            key = code + ".TWO"
            resource = OAS if path.suffix.lower() == ".json" else TPEX_REFERENCE
            proof = ({k: flat(row.get(k)) for k in FIELDS.values()}, stamp, resource)
            if groups[day].setdefault(key, proof) != proof:
                raise ValueError(f"conflicting 11633 rows for {key} on {day}")
    acquired = clock()
    if acquired.utcoffset() is None:
        raise ValueError("missing receipt timezone")
    counts["resultSessions"] = len(groups)
    for day, items in sorted(groups.items()):
        if datetime.combine(day, time(13, 30), TZ) > acquired:
            raise ValueError("historical importer requires a closed session")
        prev = previous[day]
        prior = prior_trades(archive, items, prev)
        trades = prior_trades(archive, items, day)
        actions = []
        for symbol, (row, stamp, _) in sorted(items.items()):
            if stamp and datetime.fromisoformat(stamp) > acquired:
                raise ValueError("future publication")
            # The archive can already be in post-split/share-dividend units.
            # Use it only for independent evidence of two traded sessions.
            # Both prices in the ratio must come from the original 11633 row.
            traded = symbol in prior and symbol in trades
            event = tpex_row(row, prev if traded else None, origin=SOURCE)
            actions.append(event)
            counts[event.kind] += 1
        receipt = public_receipt(SessionBook("TPEX", day, acquired, False, tuple(actions)), [])
        receipt.update(version=1, source=SOURCE, attribution="金融監督管理委員會證券期貨局（櫃買中心）上櫃股票除權除息計算結果表")
        for item in receipt["events"]:
            row, stamp, url = items[item["symbol"]]
            item.update(result=row, publishedAt=stamp, resource=url)
        counts["written"] += store(out / "tw" / f"tpex-{day}.json", receipt)
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("results", "archive", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--publications", type=Path)
    args = parser.parse_args()
    stamps = json.loads(args.publications.read_bytes()) if args.publications else {}
    print(json.dumps(backfill(args.results, args.archive, args.out, stamps), sort_keys=True))


if __name__ == "__main__":
    main()
