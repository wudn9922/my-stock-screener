"""Read public IPO/extended quotes. Writes only new display snapshots; never K-lines/prices records.

No paid key. Nasdaq dates are estimates. Coverage is bounded and explicit; unchanged/failed
observations retain their actual timestamps. Raw response bodies are never published or logged.
"""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo
import requests

if __package__:
    from .output_guard import OutputRejected, require
else:
    from output_guard import OutputRejected, require

ROOT = Path(__file__).resolve().parents[1]
SYMBOL = re.compile(r"^[A-Z][A-Z0-9.-]{0,14}$")

def read(path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
    tmp.replace(path)

def fetch(url):
    r = requests.get(url, timeout=12, headers={'Accept': 'application/json', 'User-Agent': 'Atlas public-data research'})
    r.raise_for_status()
    return r.json()

def ipo_companies(payload, checked_at):
    label = f'US Nasdaq IPO {checked_at[:7]}'
    require(isinstance(payload, dict), label, 'calendar is not an object')
    data = payload.get('data')
    require(isinstance(data, dict), label, 'calendar data is not an object')
    output = {}
    for section, status in [('filed', '已申報，掛牌日待確認'), ('upcoming', '預計上市（日期可能變動）'), ('priced', '已定價，掛牌狀態請查官方公告')]:
        table = data.get(section)
        require(isinstance(table, dict), label, f'{section}: missing table')
        if section == 'upcoming':
            table = table.get('upcomingTable', table)
        # Nasdaq explicitly uses null for an empty table; an absent rows field is a schema failure.
        require(isinstance(table, dict) and 'rows' in table
                and (table['rows'] is None or isinstance(table['rows'], list)),
                label, f'{section}: missing or invalid rows (expected array or null)')
        rows = table['rows'] or []
        require(all(isinstance(row, dict) for row in rows), label, f'{section}: malformed rows ({len(rows)})')
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get('companyName')
            if not isinstance(name, str) or not name.strip():
                continue
            symbol = str(row.get('proposedTickerSymbol') or '')
            if (section == 'priced' and not symbol) or (symbol and not SYMBOL.fullmatch(symbol)):
                continue
            # Nasdaq expectedPriceDate is a pricing estimate, not a listing date.
            expected_pricing = row.get('expectedPriceDate') if section == 'upcoming' else None
            key = 'nasdaq-' + str(row.get('dealID') or symbol or name)
            output[key] = {'id': key, 'name': name[:250], 'symbol': symbol,
                'aliases': [], 'status': status, 'exchange': str(row.get('proposedExchange') or '')[:100],
                'filedDate': row.get('filedDate'), 'listingDate': row.get('listingDate'),
                'expectedPricingDate': expected_pricing, 'pricingDate': row.get('pricedDate') if section == 'priced' else None, 'price': row.get('proposedSharePrice'),
                'checkedAt': checked_at, 'sourceUrl': 'https://www.nasdaq.com/market-activity/ipos'}
    return list(output.values())

def extended_quote(payload, symbol, mode, now):
    page = f'https://www.nasdaq.com/market-activity/stocks/{symbol.lower()}/' + ('pre-market' if mode == 'pre' else 'after-hours')
    base = {'status': 'unavailable', 'price': None, 'asOf': None, 'sourceUrl': page, 'reason': '來源未提供此時段成交報價'}
    data = payload.get('data')
    if not isinstance(data, dict):
        return base
    trades = (data.get('tradeDetailTable') or {}).get('rows') or []
    update = ' '.join(data.get('lastUpdateInfo') or [])
    date = re.search(r'Data last updated ([A-Z][a-z]{2} \d{1,2}, \d{4})', update)
    if not trades or not date:
        return base
    row = trades[0]
    # Time is the last actual trade, not the page's refresh time or the regular close.
    try:
        stamp = datetime.strptime(date[1] + ' ' + row['time'], '%b %d, %Y %H:%M:%S').replace(tzinfo=ZoneInfo('America/New_York'))
        price_text = str(row['price']).replace('$', '').replace(',', '')
        if not re.fullmatch(r'\d+(?:\.\d+)?', price_text):
            return base
        price = float(price_text)
        minute = stamp.hour * 60 + stamp.minute
        window = (240 <= minute < 570) if mode == 'pre' else (960 <= minute <= 1200)
        if not math.isfinite(price) or price <= 0 or not window or stamp.timestamp() > now.timestamp() + 300:
            return base
    except (KeyError, TypeError, ValueError):
        return base
    return {**base, 'status': 'ok', 'price': price, 'asOf': stamp.astimezone(timezone.utc).isoformat(), 'reason': None}

CORE_QUOTES = ('AAPL', 'NVDA', 'MSFT', 'AMZN', 'GOOGL', 'META', 'TSLA')
MODES = ('pre', 'post')
FORMER_QUOTE_RETENTION_DAYS = 30

def last_attempt(snapshot, mode):
    # Neither a quote's trading time nor a legacy batch timestamp proves a request
    # was made for this slot. Missing metadata (including pre-upgrade) is due first.
    return (snapshot.get(mode) or {}).get('attemptedAt') or ''

def retention_anchor(snapshot, now):
    """Bootstrap legacy snapshots once; former-tier attempts must not extend eligibility."""
    if any(not isinstance(snapshot.get(mode, {}), dict) for mode in MODES):
        return None
    attempts = [snapshot[m]['attemptedAt'] for m in MODES if 'attemptedAt' in snapshot.get(m, {})]
    stamps = attempts or [snapshot.get('checkedAt')]
    if 'lastActiveAttemptAt' in snapshot:
        # Still validate the slot metadata used by oldest-first ordering.
        stamps = [snapshot['lastActiveAttemptAt'], *attempts]
    try:
        times = [datetime.fromisoformat(s.replace('Z', '+00:00')) for s in stamps if isinstance(s, str)]
        if len(times) != len(stamps) or any(t.tzinfo is None or t > now for t in times):
            return None
        anchor = times[0] if 'lastActiveAttemptAt' in snapshot else max(times)
        if now - anchor <= timedelta(days=FORMER_QUOTE_RETENTION_DAYS):
            return anchor.isoformat()
    except (ValueError, OverflowError):
        pass
    return None

def previously_quoted_listings(dest, current, now):
    """Retain public quote coverage for still-listed symbols after report membership rotates."""
    former = {p.stem: p for p in (dest / 'extended-quotes').glob('*.json')
              if SYMBOL.fullmatch(p.stem) and p.stem not in current}
    if not former:
        return {}
    universe = read(dest / 'universe.json', {})
    if not isinstance(universe, dict) or universe.get('version') != 1:
        return {}
    fields, markets = universe.get('fields'), universe.get('markets')
    if not isinstance(fields, list) or fields.count('symbol') != 1 or not isinstance(markets, dict):
        return {}
    market = markets.get('US')
    if not isinstance(market, dict) or not isinstance(market.get('rows'), list):
        return {}
    column = fields.index('symbol')
    listed = {row[column] for row in market['rows'] if isinstance(row, list) and len(row) > column
              and isinstance(row[column], str)}
    result = {}
    for symbol in sorted(former.keys() & listed):
        old = read(former[symbol], {})
        if not isinstance(old, dict) or old.get('version') != 1 or old.get('symbol') != symbol:
            continue
        if any(isinstance(old.get(mode), dict) and old[mode].get('price') and old[mode].get('asOf')
               for mode in MODES):
            anchor = retention_anchor(old, now)
            if anchor is not None:
                result[symbol] = (old, anchor)
    return result


def quote_queue(dest, candidates, limit, now):
    current = dict.fromkeys(s for s in [*CORE_QUOTES, *candidates] if isinstance(s, str) and SYMBOL.fullmatch(s))
    previous = {s: read(dest / 'extended-quotes' / f'{s}.json', {}) for s in current}
    def oldest(entry):
        return min(last_attempt(entry[1], mode) for mode in MODES)
    # A None anchor denotes a current symbol. Only an actual attempt can refresh its clock.
    core = [(s, previous[s], None) for s in CORE_QUOTES]
    active = sorted(((s, previous[s], None) for s in current if s not in CORE_QUOTES), key=oldest)
    queue = core + active
    if len(queue) < limit:
        retained = previously_quoted_listings(dest, current, now)
        queue.extend(sorted(((s, old, anchor) for s, (old, anchor) in retained.items()), key=oldest))
    return queue[:limit]

def collect(root=ROOT, getter=fetch, now=None, limit=240, budget=150):
    now = now or datetime.now(timezone.utc)
    checked = now.replace(microsecond=0).isoformat()
    dest = root / 'docs/report'
    # Curated verified records are a floor, never stamped fresh just because a run happened.
    seeds = read(root / 'config/ipo-watch.json', [])
    previous = read(dest / 'ipo-watch.json', {})
    companies = {}
    for item in previous.get('companies', []) + seeds:
        if item.get('checkedAt', '') >= companies.get(item['id'], {}).get('checkedAt', ''):
            companies[item['id']] = item
    try:
        calendar = getter(f'https://api.nasdaq.com/api/ipo/calendar?date={now:%Y-%m}')
        fresh = ipo_companies(calendar, checked)
        # Remove only this source's prior calendar entries; curated issuer filings are retained.
        companies = {k: v for k, v in companies.items() if not k.startswith('nasdaq-')}
        for item in fresh:
            curated = next((old for old in companies.values() if not old['id'].startswith('nasdaq-')
                and old['symbol'] == item['symbol'] and old['name'].casefold() in item['name'].casefold()), None)
            if curated:
                # Preserve issuer aliases/official link while enriching with actually published terms.
                merged = {**curated, **{k: v for k, v in item.items() if v not in (None, '', [])}}
                merged.update(id=curated['id'], name=curated['name'], aliases=curated['aliases'])
                companies[curated['id']] = merged
            else:
                companies[item['id']] = item
        for row in ((calendar.get('data') or {}).get('priced') or {}).get('rows') or []:
            for key, company in companies.items():
                if company['symbol'] and company['symbol'] == row.get('proposedTickerSymbol') and company['name'].casefold() in str(row.get('companyName', '')).casefold():
                    companies[key] = {**company, 'status': '已定價，掛牌狀態請查官方公告',
                        'price': row.get('proposedSharePrice') or company['price'], 'pricingDate': row.get('pricedDate'), 'checkedAt': checked,
                        'sourceUrl': 'https://www.nasdaq.com/market-activity/ipos'}
                    # pricedDate is pricing day, not listing day; never substitute one for the other.
        failure = None if fresh else '本月行事曆暫無資料'
    except (requests.RequestException, ValueError, TypeError, OutputRejected) as exc:
        # Failure reason goes to the job log; the previous file (including reason/generatedAt) stays byte-for-byte.
        reason = str(exc) if isinstance(exc, OutputRejected) else type(exc).__name__
        print(f"US Nasdaq IPO {now:%Y-%m}: {reason}; 保留前版 {len(previous.get('companies', []))} 筆", flush=True)
        ipo_failed = True
    else:
        ipo_failed = False
        write(dest / 'ipo-watch.json', {'version': 1, 'generatedAt': checked, 'reason': failure, 'companies': list(companies.values())[:1000]})
    trending = read(dest / 'trending-stocks.json', {}).get('symbols', [])
    report = read(dest / 'latest.json', {})
    symbols = trending + [s for g in report.get('groups', []) for s in [i.get('symbol', '') for i in g.get('items', [])]]
    # No personal watchlists/account data is read. Public report symbols only, with a transparent cap.
    queue = quote_queue(dest, symbols, limit, now)
    deadline = time.monotonic() + budget
    def one(symbol, old, retained_anchor):
        path = dest / 'extended-quotes' / f'{symbol}.json'
        output = {'version': 1, 'symbol': symbol, 'checkedAt': checked, 'source': 'Nasdaq 公開延長時段成交快照（非即時）'}
        attempted = 0
        for mode in sorted(MODES, key=lambda m: last_attempt(old, m)):
            if time.monotonic() >= deadline:
                output[mode] = {**old.get(mode, {}), 'status': 'stale', 'reason': '本次收集已達時間上限，保留上次報價時間'}
                continue
            attempted += 1
            try:
                incoming = extended_quote(getter(f'https://api.nasdaq.com/api/quote/{symbol}/extended-trading?assetclass=stocks&markettype={mode}'), symbol, mode, now)
                prior = old.get(mode) or {}
                if prior.get('price') and prior.get('asOf') and (not incoming.get('asOf') or incoming['asOf'] < prior['asOf']):
                    output[mode] = {**prior, 'status': 'stale', 'reason': '來源本次沒有較新的此時段成交，顯示上次可用報價'}
                else:
                    output[mode] = incoming
            except (requests.RequestException, ValueError, TypeError):
                output[mode] = {**old.get(mode, {}), 'status': 'stale', 'reason': '公開來源連線失敗，保留上次報價時間'}
            output[mode]['attemptedAt'] = checked
        # A skipped symbol wasn't checked. Preserve the old snapshot, including
        # checkedAt, byte-for-byte; do not create empty 'fresh' snapshots either.
        if attempted:
            output['lastActiveAttemptAt'] = retained_anchor or checked
            write(path, output)
        return attempted
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(one, *item) for item in queue]
        counts = [0, 0, 0]
        for future in as_completed(futures):
            counts[future.result()] += 1
        print(f'Market extras: {counts[2]} both sessions attempted, {counts[1]} partial, '
              f'{counts[0]} skipped by deadline; {len(queue)} symbols, {time.monotonic()-started:.1f}s', flush=True)

    return 1 if ipo_failed else 0

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=240)
    args = parser.parse_args()
    raise SystemExit(collect(limit=max(1, min(500, args.limit))))
