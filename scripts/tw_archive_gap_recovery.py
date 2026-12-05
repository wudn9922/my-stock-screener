"""Audit bounded TW archive gaps and insert only source-witnessed missing trade bars."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
import re

if __package__:
    from . import kline_archive as archive, repair_kline_archive as repair
    from .market_sessions import read_policy
    from .official_tw_quotes import OfficialClient
    from .scan_market_closures import completed_days
else:
    import kline_archive as archive
    import repair_kline_archive as repair
    from market_sessions import read_policy
    from official_tw_quotes import OfficialClient
    from scan_market_closures import completed_days

STOCK = re.compile(r'[0-9A-Z]+\.TW(?:O)?')
MAX_DATES = 4
MAX_DAYS = 366
TARGET_YEAR = '2025'


def no_trade(row):
    # Canonical archive "" means unknown volume; never equals the observed
    # known zero with equal OHLC that we flag without removing stored rows.
    return row[5] == '0' and len(set(row[1:5])) == 1


def coverage(root, sessions, start, end):
    root = Path(root)
    sessions = sorted(set(day for day in sessions if start <= day <= end))
    gaps, no_trades = defaultdict(set), Counter()
    missing_files, missing_symbols, unknown_volumes = 0, 0, 0
    indexed = set()
    index_dir = root / 'index/tw'
    if any(p.is_symlink() for p in (root / 'index', index_dir, root / 'tw')):
        raise ValueError('Unsafe archive inventory directory')
    for path in sorted(index_dir.glob('*.json')):
        if path.is_symlink() or not path.is_file():
            raise ValueError('Unsafe archive index file')
        meta = archive.json_read(path, None)
        if not isinstance(meta, dict):
            raise ValueError('Invalid TW archive index')
        symbol = meta.get('symbol')
        if not isinstance(symbol, str) or not (symbol in {'^TWII', '^TWOII'} or STOCK.fullmatch(symbol)):
            continue
        if meta.get('version') != 1 or path.relative_to(root).as_posix() != f"index/{archive.instrument_url_path(symbol)}.json" or not isinstance(meta.get('years'), dict):
            raise ValueError('Invalid archive index identity')
        indexed.add(symbol)
        paths = []
        absent = False
        for year, detail in sorted(meta['years'].items()):
            if not re.fullmatch(r'\d{4}', year) or not isinstance(detail, dict):
                raise ValueError('Invalid archive year index')
            if not start[:4] <= year <= end[:4]:
                continue
            file = root / 'tw' / symbol / f'{year}.csv'
            if file.is_symlink() or file.parent.is_symlink():
                raise ValueError('Unsafe archive data file')
            if not file.is_file():
                missing_files += 1
                absent = True
                continue
            paths.append((file, detail))
        if absent and not paths:
            missing_symbols += 1  # Expected from index, but no per-year data in this window.
        observed = set()
        for file, detail in paths:
            rows = archive.read_rows(file, strict=True)
            if (any(row[0][:4] != file.stem for row in rows) or len(rows) != detail.get('rows')
                    or rows[0][0] != detail.get('firstDate') or rows[-1][0] != detail.get('lastDate')):
                raise ValueError('TW index differs from physical data')
            for row in rows:
                observed.add(row[0])  # include witnesses outside a narrow requested date range
                if start <= row[0] <= end and STOCK.fullmatch(symbol):
                    no_trades[symbol] += int(no_trade(row))
                    unknown_volumes += int(row[5] == '')
        # Interior gaps only: no historical listing or delisting assumption. Do
        # not count an inaccessible indexed file as known missing sessions.
        # Index series (^TWII/^TWOII) follow a different publication path;
        # only stock rows can become repair candidates.
        if len(observed) >= 2 and not absent and STOCK.fullmatch(symbol):
            first, last = min(observed), max(observed)
            for day in set(sessions[bisect_left(sessions, first):bisect_right(sessions, last)]) - observed:
                gaps[day].add(symbol)
    manifest = archive.json_read(root / 'manifest.json', {})
    markets = manifest.get('markets') if isinstance(manifest, dict) else None
    market = markets.get('tw') if isinstance(markets, dict) else None
    roster = market.get('symbols') if isinstance(market, dict) else None
    expected = None
    if (isinstance(market, dict) and isinstance(roster, list) and all(isinstance(s, str) for s in roster)
            and roster and len(set(roster)) == market.get('symbolCount') == len(roster)):
        expected = {s for s in roster if s in {'^TWII', '^TWOII'} or STOCK.fullmatch(s)}
    missing_indexes = len(expected - indexed) if expected is not None else None
    counts = {
        'status': 'unavailable' if not indexed or not sessions else
                  'partial' if missing_files or missing_indexes else
                  'unknown' if missing_indexes is None else 'ok',
        'start': start, 'through': end, 'indexedSymbols': len(indexed),
        'indexesMissingFromManifestRoster': missing_indexes,
        'expectedSymbolsFromManifest': len(expected) if expected is not None else None,
        'missingIndexedFiles': missing_files, 'symbolsMissingAllIndexedFilesInWindow': missing_symbols,
        'interiorMissingRows': sum(map(len, gaps.values())), 'symbolsWithGaps': len(set().union(*gaps.values())),
        'flatZeroRows': sum(no_trades.values()), 'symbolsWithFlatZeroRows': sum(n > 0 for n in no_trades.values()),
        'unknownVolumeRows': unknown_volumes,
        'topMissingDates': dict(sorted(((day, len(rows)) for day, rows in gaps.items()),
                                       key=lambda item: (-item[1], item[0]))[:30]),
        'topFlatZeroSymbols': dict(no_trades.most_common(15)),
    }
    return counts, gaps


def plan(root, client, start, through, *, sessions=None, max_dates=MAX_DATES, coverage_ready=None):
    first, last = date.fromisoformat(start), date.fromisoformat(through)
    if not 0 <= (last-first).days < MAX_DAYS or not 1 <= max_dates <= MAX_DATES:
        raise ValueError('Gap planning must be within 366 days and 1–4 source dates')
    if sessions is None:
        # A verified official session and positive trade data are independently
        # required before repair. This calendar is for candidates/denominators.
        end = min(datetime.now(timezone.utc), datetime.combine(last, datetime.max.time(), timezone.utc))
        verified = read_policy(archive.ROOT / 'atlas/src/market-data/verified-market-closures.json').get('tw', {})
        sessions = [day for day in completed_days('tw', start, end) if day not in verified]
    result, candidates = coverage(root, sessions, start, through)
    if coverage_ready is not None:
        coverage_ready(result)
    targets = sorted(candidates, key=lambda day: (-len(candidates[day]), day))[:max_dates]
    if not targets:
        return result, {'days': []}, []
    detail, operations = repair.plan_backfill(root, client, targets, candidates_by_day=candidates)
    return result, detail, operations


def run(root, report, source_cache, start, through, *, apply=False, offline=False):
    root = Path(root).resolve()
    report, source_cache = repair.outside(root, report), repair.outside(root, source_cache)
    if repair.git(root, 'status', '--porcelain'):
        raise ValueError('Gap repair requires a clean dedicated archive checkout')
    base = repair.git(root, 'rev-parse', 'HEAD')
    client = OfficialClient(source_cache, offline)
    doc = {'version': 1, 'archiveCommit': base, 'applied': False}
    def save_coverage(health):
        doc.update(coverage=health, status='collecting-official-witnesses')
        repair.write_json(report, doc)
        print('TW archive coverage:', health, flush=True)
    try:
        _, detail, operations = plan(root, client, start, through, coverage_ready=save_coverage)
    except Exception:
        doc.update(status='stopped', officialSources=list(client.records.values()))
        repair.write_json(report, doc)
        raise
    doc.update(status='dry-run', repair=detail, officialSources=list(client.records.values()))
    repair.write_json(report, doc)
    print(f'Confirmed additions: {len(operations)}', flush=True)
    if apply and operations:
        archive.verify(root)
        repair.apply_backfill(root, operations, rebuild_manifest=False)
        archive.verify(root, base=base, refresh_manifest=True)
        doc.update(applied=True, status='applied-locally')
        repair.write_json(report, doc)
    return doc


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--archive-dir', type=Path, required=True)
    cli.add_argument('--report', type=Path, required=True)
    cli.add_argument('--source-cache', type=Path, default=Path('.cache/tw-gap-sources'))
    cli.add_argument('--start', default=f'{TARGET_YEAR}-01-01')
    cli.add_argument('--through', default=f'{TARGET_YEAR}-12-31')
    cli.add_argument('--apply', action='store_true')
    cli.add_argument('--offline', action='store_true')
    args = cli.parse_args()
    run(args.archive_dir, args.report, args.source_cache, args.start, args.through,
        apply=args.apply, offline=args.offline)


if __name__ == '__main__':
    main()
