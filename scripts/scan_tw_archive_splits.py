"""Confirm sustained TW archive scale breaks without rewriting any archive files."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import kline_integrity as journal  # noqa: E402
from scripts import tw_archive_split_basis as basis  # noqa: E402

NOTICES = ROOT / "config/tw-archive-split-notices.json"
FIELDS = ["Date", "Open", "High", "Low", "Close", "Volume"]
PROVIDERS = {"TaiwanStockSplitPrice", "TaiwanStockParValueChange"}
FINMIND_SOURCE = "https://finmind.github.io/tutor/TaiwanMarket/Fundamental/"


def read_notices(path):
    source = json.loads(Path(path).read_text())
    if source.get("version") != 1 or not isinstance(source.get("notices"), list):
        raise ValueError("invalid TW split notice format")
    notices = defaultdict(list)
    for event in source["notices"]:
        url = urlsplit(event["source"])
        if (not basis.SYMBOL.fullmatch(event["symbol"]) or not basis.day(event["resume"])
                or not basis.day(event["suspendFrom"]) or not event["suspendFrom"] < event["resume"]
                or url.scheme != "https" or url.netloc not in ("www.twse.com.tw", "www.tpex.org.tw")
                or basis.factor_for(event["shareRatio"], 1) is None):
            raise ValueError("invalid official TW split notice")
        notices[event["symbol"]].append(event)
    return notices


def finmind_notices(path, symbol):
    try:
        source = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    block = source.get("twSplits") if isinstance(source, dict) and source.get("symbol") == symbol else None
    events = block.get("events") if isinstance(block, dict) else None
    return [{"symbol": symbol, "resume": row["date"], "shareRatio": row["ratio"], "source": FINMIND_SOURCE}
            for row in events if isinstance(row, dict) and row.get("applied") is True
            and row.get("dataset") in PROVIDERS and basis.day(row.get("date"))
            and basis.factor_for(row.get("ratio"), 1) is not None] if isinstance(events, list) else []


def decision(rows, idx, factor, notices):
    matches = [(record, value) for record in notices if (value := basis.proof(rows, idx, factor, record))]
    if not matches:
        return None, "no-aligned-official-event"
    chosen = matches[0]
    # An independently published notice on the same effective day may not
    # contradict the selected ratio, even when it has no suspension dates.
    for event in notices:
        if (event["resume"] == chosen[1]["effectiveDate"]
                and not basis.near(event["shareRatio"], chosen[0]["shareRatio"])):
            return None, "conflicting-official-ratio"
    if any(value != chosen[1] for _, value in matches[1:]):
        return None, "ambiguous-official-event"
    return chosen, None


def read_rows(directory, years):
    rows = []
    for year in sorted(years):
        path = directory / f"{year}.csv"
        if not path.is_file():
            continue
        with path.open(newline="") as stream:
            reader = csv.reader(stream)
            if next(reader, []) != FIELDS:
                raise ValueError("unexpected archive CSV header")
            rows.extend(reader)
    if (any(len(row) != len(FIELDS) or not basis.day(row[0]) for row in rows)
            # Compare adjacent dates; there is no next row after the last.
            or any(a[0] >= b[0] for a, b in zip(rows, rows[1:], strict=False))):
        raise ValueError("unordered or incomplete TW archive rows")
    return rows


def scan_archive(archive, report, years, *, notices=NOTICES, write=False, log=print):
    base = archive / "tw"
    if not base.is_dir():
        raise ValueError("Taiwan archive checkout unavailable")
    known = read_notices(notices)
    path = report / "kline-corrections.json"
    projected = basis.factors_of(journal.read_log(path))
    counts = Counter(splitCandidates=0, confirmedSplitCandidates=0, unverifiedSplitCandidates=0)
    pending = []
    for folder in sorted(base.iterdir()):
        symbol = folder.name
        if not folder.is_dir() or not basis.SYMBOL.fullmatch(symbol):
            continue
        rows = read_rows(folder, years)
        candidates = list(basis.scan(rows))
        if not candidates:
            continue
        authority = known.get(symbol, []) + finmind_notices(report / "financials" / f"{symbol}.json", symbol)
        for idx, factor in candidates:
            counts["splitCandidates"] += 1
            confirmed, reason = decision(rows, idx, factor, authority)
            if confirmed is None:
                counts["unverifiedSplitCandidates"] += 1
                if len(pending) < 12:
                    pending.append(f"{symbol} {rows[idx][0]} {reason}")
                continue
            counts["confirmedSplitCandidates"] += 1
            source, proof = confirmed
            old = [item for item in projected.get(symbol, ()) if item["effectiveDate"] == proof["effectiveDate"]]
            if write and (not old or old[0] != proof):
                journal.log_event(symbol, proof["effectiveDate"], basis.EVENT_STATUS, new=proof,
                                  source_url=source["source"], reason=basis.EVENT_REASON, log_path=path)
    log("TW archive split integrity: " + json.dumps(dict(counts), sort_keys=True))
    if pending:
        log(f"::warning::{counts['unverifiedSplitCandidates']} TW split candidates left unchanged: " + "; ".join(pending))
    if write:
        journal.flush_journal()
        # Compact projection for Atlas; do not bundle or download the full correction journal.
        compact = {"version": 1, "symbols": basis.factors_of(journal.read_log(path))}
        projection = report / "tw-split-factors.json"
        body = json.dumps(compact, sort_keys=True, separators=(",", ":")) + "\n"
        if not projection.is_file() or projection.read_text() != body:
            journal._atomic(projection, body)
    return dict(counts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, required=True, help="Read-only kline-archive checkout")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "docs/report")
    parser.add_argument("--write", action="store_true", help="Write only proven factors and the compact projection")
    parser.add_argument("--year", type=int, default=date.today().year, help="Final archive year; also scan the prior two years")
    args = parser.parse_args(argv)
    with journal.batched_journal():
        scan_archive(args.archive_dir, args.report_dir, range(args.year - 2, args.year + 1), write=args.write)


if __name__ == "__main__":
    main()
