"""Audit bounded TW archive gaps and insert only source-witnessed missing trade bars."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
import re

if __package__:
    from . import kline_archive as archive, repair_kline_archive as repair, tw_gap_receipts as receipts
    from .market_sessions import read_policy
    from .official_tw_quotes import OfficialClient
    from .scan_market_closures import completed_days
else:
    import kline_archive as archive
    import repair_kline_archive as repair
    import tw_gap_receipts as receipts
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


def coverage(root, sessions, start, end, *, volume_witnesses=None):
    root = Path(root)
    sessions = sorted(set(day for day in sessions if start <= day <= end))
    session_set = set(sessions) if volume_witnesses is not None else ()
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
                    if volume_witnesses is not None and row[0] in session_set and row[5] not in ('', '0'):
                        volume_witnesses[row[0]][receipts.exchange_of(symbol)].add(symbol)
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


def receipt_identity(root, symbol):
    path = Path(root) / f"index/{archive.instrument_url_path(symbol)}.json"
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        return None
    meta = archive.json_read(path, None)
    if not isinstance(meta, dict) or meta.get('symbol') != symbol or meta.get('version') != 1:
        return None
    return {'firstDate': meta.get('firstDate'), 'kind': meta.get('kind')}


def prune_receipts(root, stored, now, closures):
    active, grouped = {}, defaultdict(list)
    for key, row in stored.items():
        symbol, day, checked, expiry = receipts.parse_entry(key, row)
        if checked <= now < expiry and day not in closures:
            grouped[symbol].append((key, day, row))
    for symbol, items in grouped.items():
        identity = receipt_identity(root, symbol)
        if identity is None:
            continue
        folder = Path(root) / 'tw' / symbol
        years = {day[:4] for _, day, _ in items}
        if folder.is_symlink() or any((folder / f'{year}.csv').is_symlink() for year in years):
            continue
        observed = {row[0] for row in archive.symbol_rows(root, symbol, years)}
        for key, day, row in items:
            if day not in observed and row['identity'] == identity:
                active[key] = row
    return active


def invalidate_revised_receipts(active, client):
    invalidated = []
    for key, row in tuple(active.items()):
        symbol, day, _, _ = receipts.parse_entry(key, row)
        source = f'{receipts.exchange_of(symbol)}-{day}'
        if source in client.fresh and client.records[source]['sha256'] != row['sha256']:
            del active[key]
            invalidated.append((symbol, day))
    return invalidated


def plan(root, client, start, through, *, sessions=None, max_dates=MAX_DATES, coverage_ready=None,
         receipt_update=None, now=None):
    first, last = date.fromisoformat(start), date.fromisoformat(through)
    if not 0 <= (last-first).days < MAX_DAYS or not 1 <= max_dates <= MAX_DATES:
        raise ValueError('Gap planning must be within 366 days and 1–4 source dates')
    now = now or datetime.now(timezone.utc)
    closures = {}
    if sessions is None or receipt_update is not None:
        closures = read_policy(archive.ROOT / 'atlas/src/market-data/verified-market-closures.json').get('tw', {})
    if sessions is None:
        # A verified official session and positive trade data are independently
        # required before repair. This calendar is for candidates/denominators.
        end = min(now, datetime.combine(last, datetime.max.time(), timezone.utc))
        sessions = [day for day in completed_days('tw', start, end) if day not in closures]
    completed = set(sessions)
    witnesses = defaultdict(lambda: defaultdict(set)) if receipt_update is not None else None
    result, candidates = coverage(root, completed, start, through, volume_witnesses=witnesses)
    active, stored, state = {}, {}, 'absent'
    pending = candidates
    if receipt_update is not None:
        stored, state = receipts.read(root)
        active = prune_receipts(root, stored, now, closures)
        pending = {day: {symbol for symbol in symbols if f'tw/{symbol}/{day}' not in active}
                   for day, symbols in candidates.items()}
        result.update(confirmedNoBar=result['interiorMissingRows'] - sum(map(len, pending.values())),
                      unresolvedMissingRows=sum(map(len, pending.values())), noBarMetadata=state)
    if coverage_ready is not None:
        coverage_ready(result)
    targets = sorted((day for day in pending if pending[day]), key=lambda day: (-len(pending[day]), day))[:max_dates]

    failed_sources = defaultdict(set)
    if receipt_update is not None and not client.offline:
        # Do not let an expired receipt regenerate from disk cache; reuse only
        # responses fetched in this run, including days fetched for comparison.
        for day in targets:
            for exchange in sorted({receipts.exchange_of(s) for s in pending[day]}):
                if not client.refresh_receipt_source(exchange, day):
                    failed_sources[day].add(exchange)
        for symbol, day in invalidate_revised_receipts(active, client):
            if day in targets and symbol in candidates[day]:
                pending[day].add(symbol)  # Prioritize newly witnessed positive trades in this pass.
    # Freshness is required for a no-trade receipt, not for repairing a
    # positive bar. Keep the original provenance and neighbor-factor checks.
    # With no usable bars avoid additional network calls for an all-failed day.
    blocked = {day: set() for day in targets}
    for day, exchanges in failed_sources.items():
        for exchange in exchanges:
            cached, _ = client.cached_stock_quotes(exchange, day)
            blocked[day].update(s for s in pending[day] if receipts.exchange_of(s) == exchange and s not in cached)
    eligible = {day: pending[day] - blocked[day] for day in targets if pending[day] - blocked[day]}
    detail, operations = ({'days': []}, []) if not eligible else repair.plan_backfill(
        root, client, eligible, candidates_by_day=eligible)
    reports = {r['date']: r for r in detail['days']}
    for day, symbols in blocked.items():
        if not symbols:
            continue
        r = reports.setdefault(day, dict(date=day, addedSymbols=0, adjustedSymbols=0, existingSymbols=0,
            excludedOfficialSymbolsNotInArchive=None, comparisonSessions=[], additions=[], skipped=[], skippedByReason={}))
        r['skipped'].extend({'symbol': s, 'reason': 'source-unverified'} for s in sorted(symbols))
        r['skippedByReason']['source-unverified'] = len(symbols)
    detail['days'] = [reports[day] for day in sorted(reports)]
    if receipt_update is None:
        return result, detail, operations

    invalidate_revised_receipts(active, client)  # Include any new neighbor observations.
    confirmed = sum(f'tw/{symbol}/{day}' in active for day, symbols in candidates.items() for symbol in symbols)
    result.update(confirmedNoBar=confirmed, unresolvedMissingRows=result['interiorMissingRows'] - confirmed)
    proposed = []
    source_unverified = 0
    for report_day in detail['days']:
        day = report_day['date']
        for skipped in report_day['skipped']:
            symbol = skipped['symbol']
            exchange = receipts.exchange_of(symbol)
            key = f'{exchange}-{day}'
            proof = client.zero_reports.get(key)
            known = witnesses[day][exchange]
            # An independent same-market roster of securities that really
            # have bars that day guards against a partial or filtered table.
            if (day not in completed or day in closures
                    or exchange in failed_sources[day] or now < receipts.evidence_cutoff(day)
                    or not proof or len(known) < receipts.MIN_COMPLETE_QUOTE_ROWS
                    or not known <= proof['quoted']):
                source_unverified += 1
                continue
            if symbol not in proof['zero']:
                continue
            identity = receipt_identity(root, symbol)
            if not receipts.valid_identity(symbol, day, identity):
                continue
            row = receipts.build_row({**client.records[key], **proof}, identity, now)
            receipt_key = f'tw/{symbol}/{day}'
            receipts.parse_entry(receipt_key, row)
            active[receipt_key] = row
            proposed.append({'symbol': symbol, 'date': day, **row})

    # Newly repaired rows don't need a no-bar receipt; normally they were
    # pending already, but check explicitly before a metadata-only publish.
    for item in operations:
        active.pop(f"tw/{item['symbol']}/{item['date']}", None)
    changed = active != stored or state == 'invalid'
    if changed:
        receipt_update.update(version=receipts.VERSION, receipts=dict(sorted(active.items())))
    detail.update(noBarReceipts=dict(previous=len(stored), retainedOrAdded=len(active),
                                   added=len(proposed), proposed=proposed, sourceUnverified=source_unverified,
                                   changed=changed))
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
    receipt_update = {}
    try:
        health, detail, operations = plan(root, client, start, through, coverage_ready=save_coverage,
                                          receipt_update=receipt_update)
    except Exception:
        doc.update(status='stopped', officialSources=list(client.records.values()))
        repair.write_json(report, doc)
        raise
    doc.update(status='dry-run', coverage=health, repair=detail, officialSources=list(client.records.values()))
    repair.write_json(report, doc)
    print(f'Confirmed additions: {len(operations)}', flush=True)
    print('TW no-bar receipts:', {k: v for k, v in detail.get('noBarReceipts', {}).items()
                                 if k != 'proposed'}, flush=True)
    if apply and (operations or receipt_update):
        if repair.git(root, 'rev-parse', 'HEAD') != base or repair.git(root, 'status', '--porcelain'):
            raise ValueError('Archive changed while collecting official evidence; replan')
        archive.verify(root)
        if operations:
            repair.apply_backfill(root, operations, rebuild_manifest=False)
        if receipt_update:
            repair.write_json(root / receipts.NAME, receipt_update)
            receipts.read(root, strict=True)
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
