"""Read public IPO/extended quotes. Writes only new display snapshots; never K-lines/prices records.

No paid key. Yahoo supplies the quotes and SEC filings the IPO rows while Nasdaq does not answer.
Nasdaq dates are estimates. Coverage is bounded and explicit; unchanged/failed observations retain their actual timestamps. Raw response bodies are never published or logged.
"""
from __future__ import annotations
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import json
import math
import os
from itertools import groupby
from pathlib import Path
import re
import sys
import time
import threading
import traceback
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

IPO_RETENTION = timedelta(days=90)
CALENDAR_IDS = ('nasdaq-', 'sec-')
IPO_DATES = ('filedDate', 'listingDate', 'expectedPricingDate', 'pricingDate')


# Verified per deal AND symbol: never transfer an exchange or actual first trade
# to a reused ticker. S-1 proposals are not confirmation of listing.
IPO_DISCLOSURES = {
    ("nasdaq-1413432-120192", "JUDYU"): (
        "Nasdaq Global Market", None, "2163649/000118518526005904/judyss1110526.htm"),
    ("nasdaq-1412515-120127", "FFM"): (
        "Nasdaq Capital Market", None, "2160342/000110465926133855/tmb-20261201xs1.htm"),
    # Underwriter confirms the first trade (not inferred from pricing):
    # https://www.newswire.com/newsroom/en/banking-and-financial-services/d.-boral-capital-acted-as-sole-bookrunner-to-football-manager-spac-inc.-na-1550509
    ("nasdaq-1401430-119311", "FBLLU"): (
        "Nasdaq Global Market", "2026-12-04", "2133939/000110465926135248/tm2631365d1_8k.htm"),
}


def ipo_watch_rows(companies, listed, now):
    day = now.astimezone(ZoneInfo("America/New_York")).date()
    for item in companies:
        if item.get("symbol") in listed:
            continue  # retain the existing directory precedence
        proof = IPO_DISCLOSURES.get((item["id"], item.get("symbol")))
        if proof:
            exchange, first_trade, path = proof
            if not item.get("exchange"):
                item = dict(item, exchange=exchange, sourceUrl="https://www.sec.gov/Archives/edgar/data/" + path)
            if first_trade and day.isoformat() >= first_trade:
                # Directory excludes SPAC units; don't keep rediscovering a priced deal.
                if (day - datetime.fromisoformat(first_trade).date()).days >= 14:
                    continue
                item = dict(item, listingDate=first_trade, status="已上市",
                            sourceUrl="https://www.sec.gov/Archives/edgar/data/" + path)
        yield item


def ipo_date(raw):
    if isinstance(raw, str):
        for fmt in ('%m/%d/%Y', '%Y-%m-%d'):
            try:
                return datetime.strptime(raw.strip(), fmt).date().isoformat()
            except ValueError:
                continue
    return None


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
            item = {'id': key, 'name': name[:250], 'symbol': symbol,
                'aliases': [], 'status': status, 'exchange': str(row.get('proposedExchange') or row.get('exchange') or '').strip()[:100],
                'filedDate': row.get('filedDate'), 'listingDate': row.get('listingDate'),
                'expectedPricingDate': expected_pricing, 'pricingDate': row.get('pricedDate') if section == 'priced' else None, 'price': row.get('proposedSharePrice'),
                'checkedAt': checked_at, 'sourceUrl': 'https://www.nasdaq.com/market-activity/ipos'}
            for field in IPO_DATES:
                item[field] = ipo_date(item[field]) or output.get(key, {}).get(field)
            output[key] = item
    return list(output.values())


def fetch_ipo(url, *, request=None, sleep=None):
    """Only idempotent IPO requests retry. Never multiply the extended-quote request budget."""
    get, pause = request or fetch, sleep or time.sleep
    for wait in (1, 3, None):
        try:
            return get(url)
        except requests.RequestException as exc:
            transient = (isinstance(exc, (requests.Timeout, requests.ConnectionError))
                         or isinstance(exc, requests.HTTPError) and exc.response is not None
                         and 500 <= exc.response.status_code < 600)
            if not transient or wait is None:
                raise
            pause(wait)


def prior_ipo_ok(doc, now):
    return (isinstance(doc, dict) and doc.get('version') == 1 and instant(doc.get('generatedAt'), now) is not None
            and isinstance(doc.get('companies'), list)
            and all(isinstance(row, dict) and isinstance(row.get('id'), str)
                    and isinstance(row.get('name'), str) for row in doc['companies']))


def ipo_window(getter, now, checked):
    month = now.replace(day=1)
    months = [month, month + timedelta(days=32)]
    if now.day <= 7:
        months.append(month - timedelta(days=1))
    fresh = []
    for date in months:
        try:
            calendar = getter(f'https://api.nasdaq.com/api/ipo/calendar?date={date:%Y-%m}')
            fresh.extend(ipo_companies(calendar, checked))
        except (requests.RequestException, ValueError, TypeError, OutputRejected) as exc:
            if date == month:
                raise  # current month still protects the complete previous snapshot
            print(f'::warning::Nasdaq IPO {date:%Y-%m}: {type(exc).__name__}; keeping prior entries')
    return fresh


def merge_ipos(previous, seeds, fresh, now):
    # Never refresh checkedAt just for carrying a filing across a calendar boundary.
    companies = {}
    for item in previous + seeds + fresh:
        if item['id'].startswith(CALENDAR_IDS):
            stamp = instant(item.get('checkedAt'), now)
            if not stamp or now - stamp > IPO_RETENTION:
                continue
        item = {**item, **{field: ipo_date(item.get(field)) for field in IPO_DATES}}
        key = item['symbol'] or item['id']
        # A later SEC filing can add the ticker that an earlier one left open.
        renamed = next((k for k, row in companies.items() if k != key and row['id'] == item['id']
                        and item['id'].startswith('sec-')), None)
        unnamed = companies.pop(renamed, None)
        old = companies.get(key) or unnamed
        if not old:
            companies[key] = item
            continue
        curated = not old['id'].startswith(CALENDAR_IDS)
        if curated and item['id'].startswith(CALENDAR_IDS) and old['name'].casefold() not in item['name'].casefold():
            continue  # don't mix a curated issuer with an unrelated ticker reuse
        # A neighbouring month's filing must not replace actual pricing terms.
        def priority(row):
            return (bool(row['pricingDate']) or str(row.get('status')).startswith('已定價'), bool(row['expectedPricingDate']), row['checkedAt'])
        best, other = sorted((old, item), key=priority, reverse=True)
        merged = {**other, **{k: v for k, v in best.items() if v not in (None, '', [])}}
        if curated:
            merged.update(id=old['id'], name=old['name'], aliases=old['aliases'])
        elif best['id'].startswith('sec-'):
            merged['id'] = other['id']  # Verified listing disclosures are recorded against the Nasdaq deal id.
        companies[key] = merged
    return companies


NEW_YORK = ZoneInfo('America/New_York')


def source_extended_window(stamp, mode, calendar):
    """Apply the same New York day and four-hour early-close window as the UI."""
    day = stamp.date().isoformat()
    minute = stamp.hour * 60 + stamp.minute
    opened, closed = 9 * 60 + 30, 16 * 60
    if not isinstance(calendar, dict):
        calendar = {}
    valid_from, valid_to = calendar.get('validFrom'), calendar.get('validTo')
    markets = calendar.get('markets')
    us = markets.get('US') if isinstance(markets, dict) else None
    sessions = us.get('sessions') if isinstance(us, dict) and us.get('timezone') == NEW_YORK.key else None
    if (calendar.get('version') == 1 and isinstance(valid_from, str) and isinstance(valid_to, str)
            and valid_from <= day <= valid_to and isinstance(sessions, dict) and sessions):
        row = sessions.get(day)
        if not isinstance(row, dict):
            return False  # Known exchange holiday or weekend.
        times = [datetime.fromtimestamp(row[key], NEW_YORK) for key in ('open', 'close')]
        if any(value.date() != stamp.date() for value in times) or times[0] >= times[1]:
            return False
        opened, closed = [value.hour * 60 + value.minute for value in times]
    if stamp.weekday() >= 5:
        return False
    return 240 <= minute < opened if mode == 'pre' else closed <= minute < min(1200, closed + 240)


def quote_observation(payload, symbol, mode, now, calendar=None):
    """Return the existing public snapshot and a bounded, log-only reason for this attempt."""
    page = f'https://www.nasdaq.com/market-activity/stocks/{symbol.lower()}/' + ('pre-market' if mode == 'pre' else 'after-hours')
    base = {'status': 'unavailable', 'price': None, 'asOf': None, 'sourceUrl': page, 'reason': '來源未提供此時段成交報價'}
    data = payload.get('data')
    if not isinstance(data, dict):
        return base, 'invalid_fields'
    rows = (data.get('tradeDetailTable') or {}).get('rows')
    trades = rows or []
    update = ' '.join(data.get('lastUpdateInfo') or [])
    date = re.search(r'Data last updated ([A-Z][a-z]{2} \d{1,2}, \d{4})', update)
    if not trades:
        # Only an explicit empty trade array is evidence of an empty response, not a blank/missing table.
        return base, 'empty_trade_rows' if isinstance(rows, list) else 'invalid_fields'
    if not date:
        return base, 'invalid_fields'
    row = trades[0]
    # Time is the last actual trade, not the page's refresh time or the regular close.
    try:
        stamp = datetime.strptime(date[1] + ' ' + row['time'], '%b %d, %Y %H:%M:%S').replace(tzinfo=NEW_YORK)
        price_text = str(row['price']).replace('$', '').replace(',', '')
        if not re.fullmatch(r'\d+(?:\.\d+)?', price_text):
            return base, 'invalid_fields'
        price = float(price_text)
        window = source_extended_window(stamp, mode, calendar)
        if not math.isfinite(price) or price <= 0:
            return base, 'invalid_fields'
        if not window:
            return base, 'wrong_session'
        if stamp.timestamp() > now.timestamp() + 300:
            return base, 'future_timestamp'
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return base, 'invalid_fields'
    return ({**base, 'status': 'ok', 'price': price, 'asOf': stamp.astimezone(timezone.utc).isoformat(), 'reason': None},
            'trade_observed')


def extended_quote(payload, symbol, mode, now, calendar=None):
    # Preserve the standalone snapshot parser, including diagnostics being absent from its return value.
    return quote_observation(payload, symbol, mode, now, calendar)[0]


def yahoo_observation(row, symbol, mode, now, calendar=None):
    """The same slot and log-only reason as quote_observation, from one Yahoo quote row."""
    base = {'status': 'unavailable', 'price': None, 'asOf': None,
            'sourceUrl': f'https://finance.yahoo.com/quote/{symbol}', 'reason': '來源未提供此時段成交報價'}
    if not isinstance(row, dict) or row.get('exchangeTimezoneName') != NEW_YORK.key:
        return base, 'invalid_fields'
    price, traded = row.get(f'{mode}MarketPrice'), row.get(f'{mode}MarketTime')
    if price is None or traded is None:
        return base, 'empty_trade_rows'
    if type(price) not in (int, float) or type(traded) is not int or not math.isfinite(price) or price <= 0:
        return base, 'invalid_fields'
    if traded > now.timestamp() + 300:
        return base, 'future_timestamp'
    stamp = datetime.fromtimestamp(traded, NEW_YORK)
    if not source_extended_window(stamp, mode, calendar):
        return base, 'wrong_session'
    return ({**base, 'status': 'ok', 'price': price, 'asOf': stamp.astimezone(timezone.utc).isoformat(), 'reason': None},
            'trade_observed')


def yahoo_quotes(symbols):
    """Batched rows by symbol, through the Yahoo client the valuation build already uses."""
    sys.path.insert(0, str(ROOT / 'atlas/scripts'))
    from build_valuation_us import QUOTE_BATCH, QUOTE_URL, Yahoo

    client, rows = Yahoo(), {}
    fields = ','.join(['symbol', 'exchangeTimezoneName', *(f'{mode}Market{part}' for mode in MODES for part in ('Price', 'Time'))])
    for start in range(0, len(symbols), QUOTE_BATCH):
        payload = client.get_json(QUOTE_URL, {'symbols': ','.join(symbols[start:start + QUOTE_BATCH]), 'fields': fields})
        rows.update((row['symbol'], row) for row in payload['quoteResponse']['result'])
    return rows


def quote_code_outcome(code, prefix):
    if isinstance(code, int):
        if code == 429:
            return f'{prefix}_429'
        if 400 <= code < 500:
            return f'{prefix}_4xx'
        if 500 <= code < 600:
            return f'{prefix}_5xx'
    return None


def quote_provider_code_outcome(payload):
    # An application-level error inside an HTTP 200 body is distinct from an HTTP failure;
    # only the typed response field is evidence. Neither the code itself nor raw prose is logged.
    status = payload.get('status') if isinstance(payload, dict) else None
    return quote_code_outcome(status.get('rCode'), 'provider') if isinstance(status, dict) else None


def quote_transport_outcome(error):
    """Do not serialize exceptions: even a message or response URL can contain sensitive details."""
    if isinstance(error, requests.Timeout):
        return 'transport_timeout'
    if isinstance(error, requests.HTTPError) and error.response is not None:
        return quote_code_outcome(error.response.status_code, 'http') or 'transport_error'
    return 'transport_error'


CORE_QUOTES = ('AAPL', 'NVDA', 'MSFT', 'AMZN', 'GOOGL', 'META', 'TSLA')
MODES = ('pre', 'post')
FORMER_QUOTE_RETENTION_DAYS = 30
# A current symbol not quoted for this long gets a fresh membership receipt, so a
# later absence is measured from its last validated roster appearance.
ACTIVE_RECEIPT_REFRESH = timedelta(days=3)
# A request with less time left than this is skipped by the deadline.
MIN_REQUEST_SECONDS = 2
QUOTE_WORKERS = 6
# Rotate by roughly one slow-run non-core window; not a request or time limit.
QUOTE_TIE_SHIFT = 71
SERIES_CHECK_MAX_AGE = timedelta(hours=48)
RETAINED_CHECK_MAX_AGE = timedelta(days=7)
# The attempt-only cursor is not a quote or a listing receipt. Keep a bounded
# working set across the largest rotation window, including weekends.
ROTATION_CURSOR_MAX_AGE = RETAINED_CHECK_MAX_AGE
ROTATION_CURSOR_MAX_SLOTS = 2000
NO_ATTEMPT = datetime.min.replace(tzinfo=timezone.utc)
INDEX_ROSTER_MAX_AGE = timedelta(days=7)
ROSTER_MAX_AGE = timedelta(days=7)
QUOTE_SOURCE = 'Nasdaq 公開延長時段成交快照（非即時）'
YAHOO_QUOTE_SOURCE = 'Yahoo 延長時段報價快照（非即時）'
# Yahoo answers hundreds of symbols per request, so one run can cover the whole roster.
BACKUP_LIMIT = 1000
COMPLETE, FAILED, PARTIAL = 0, 1, 2


def instant(value, now):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if stamp.tzinfo is not None and stamp <= now:
            return stamp
    except (AttributeError, OverflowError, TypeError, ValueError):
        pass
    return None


def roster(trending, report):
    """An explicit, valid empty roster is different from a missing or malformed one."""
    if not isinstance(trending, dict) or not isinstance(report, dict):
        return None
    symbols, groups = trending.get('symbols'), report.get('groups')
    if not isinstance(symbols, list) or not all(isinstance(s, str) and s for s in symbols):
        return None
    if not isinstance(groups, list):
        return None
    result = list(symbols)
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get('items'), list):
            return None
        for row in group['items']:
            if not isinstance(row, dict) or not isinstance(row.get('symbol'), str) or not row['symbol']:
                return None
            result.append(row['symbol'])
    return result


def readable_symbols(trending, report):
    """Collection fallback: every well-formed symbol, skipping malformed rows."""
    result = []
    if isinstance(trending, dict) and isinstance(trending.get('symbols'), list):
        result += [s for s in trending['symbols'] if isinstance(s, str) and s]
    groups = report.get('groups') if isinstance(report, dict) else None
    for group in groups if isinstance(groups, list) else []:
        items = group.get('items') if isinstance(group, dict) else None
        for row in items if isinstance(items, list) else []:
            if isinstance(row, dict) and isinstance(row.get('symbol'), str) and row['symbol']:
                result.append(row['symbol'])
    return result


def remove_expired_quotes(dest, current, now):
    """Only call after both recent public rosters and prior file identity are validated."""
    folder = dest / 'extended-quotes'
    if folder.is_symlink():
        raise OutputRejected('Extended quotes: refusing a symlinked snapshot directory')
    expired = []
    for path in folder.glob('*.json'):
        if path.is_symlink() or not path.is_file() or not SYMBOL.fullmatch(path.stem):
            continue
        row = read(path)
        if not isinstance(row, dict) or row.get('version') != 1 or row.get('symbol') != path.stem:
            continue
        if path.stem in current:
            recent = [stamp for field in ('lastActiveAttemptAt', 'lastObservedActiveAt')
                      if (stamp := instant(row.get(field), now)) is not None]
            if 'absenceObservedAt' in row or not recent or now - max(recent) > ACTIVE_RECEIPT_REFRESH:
                # Being on a validated roster is itself a membership receipt, even if
                # this run's time budget did not allow an actual quote check.
                row.pop('absenceObservedAt', None)
                row['lastObservedActiveAt'] = now.isoformat()
                write(path, row)
            continue
        anchors = [
            stamp for field in ('lastActiveAttemptAt', 'lastObservedActiveAt', 'absenceObservedAt')
            if (stamp := instant(row.get(field), now)) is not None
        ]
        if not anchors:
            # An old checkedAt or trade asOf does not establish the date a legacy
            # symbol left the roster. Start the clock at a verified observation.
            row['absenceObservedAt'] = now.isoformat()
            write(path, row)
        elif now - max(anchors) > timedelta(days=FORMER_QUOTE_RETENTION_DAYS):
            expired.append(path)
    for path in sorted(expired):
        path.unlink()
    return len(expired)


def quote_coverage(dest, current, now, max_age=SERIES_CHECK_MAX_AGE):
    stale = missing = 0
    for symbol in current:
        old = read(dest / 'extended-quotes' / f'{symbol}.json')
        if not isinstance(old, dict) or old.get('version') != 1 or old.get('symbol') != symbol:
            missing += 1
            continue
        if any(not (stamp := instant(last_attempt(old, mode), now)) or now - stamp > max_age
               for mode in MODES):
            stale += 1
    return {'stale': stale, 'missing': missing}


def last_attempt(snapshot, mode):
    # Neither a quote's trading time nor a legacy batch timestamp proves a request
    # was made for this slot. Missing metadata (including pre-upgrade) is due first.
    slot = snapshot.get(mode)
    return slot.get('attemptedAt') if isinstance(slot, dict) and isinstance(slot.get('attemptedAt'), str) else ''

def trim_rotation_cursor(cursor, now):
    recent = ((stamp, symbol, mode) for (symbol, mode), stamp in cursor.items()
              if timedelta(0) <= now - stamp <= ROTATION_CURSOR_MAX_AGE)
    return {(symbol, mode): stamp for stamp, symbol, mode in sorted(recent, reverse=True)[:ROTATION_CURSOR_MAX_SLOTS]}


def read_rotation_cursor(status, now):
    saved = status.get('rotationAttemptAt')
    if status.get('version') != 1 or not isinstance(saved, dict):
        return {}
    cursor = {}
    for mode in MODES:
        rows = saved.get(mode)
        if isinstance(rows, dict):
            cursor.update({(symbol, mode): stamp for symbol, value in rows.items()
                           if isinstance(symbol, str) and SYMBOL.fullmatch(symbol)
                           and (stamp := instant(value, now)) is not None})
    return trim_rotation_cursor(cursor, now)


def rotation_attempt(cursor, symbol, snapshot, mode, now):
    return max(cursor.get((symbol, mode), NO_ATTEMPT), instant(last_attempt(snapshot, mode), now) or NO_ATTEMPT)


def retention_anchor(snapshot, now):
    """Bootstrap legacy snapshots once; former-tier attempts must not extend eligibility."""
    if any(not isinstance(snapshot.get(mode, {}), dict) for mode in MODES):
        return None
    attempts = [snapshot[m]['attemptedAt'] for m in MODES if 'attemptedAt' in snapshot.get(m, {})]
    stamps = attempts or [snapshot.get('checkedAt')]
    receipt_fields = ('lastActiveAttemptAt', 'lastObservedActiveAt', 'absenceObservedAt')
    receipts = [snapshot[field] for field in receipt_fields if field in snapshot]
    if not receipts and 'legacyRetentionAnchor' in snapshot:
        # This frozen legacy fallback is valid for request ordering only.
        # Deletion never trusts it as an active or absence observation.
        receipts = [snapshot['legacyRetentionAnchor']]
    if receipts:
        # Validate both the lifecycle receipts and the slot metadata without
        # allowing a former-tier fetch to move the retention deadline.
        stamps = [*receipts, *attempts]
    try:
        times = [datetime.fromisoformat(s.replace('Z', '+00:00')) for s in stamps if isinstance(s, str)]
        if len(times) != len(stamps) or any(t.tzinfo is None or t > now for t in times):
            return None
        anchor = max(times[:len(receipts)] if receipts else times)
        if now - anchor <= timedelta(days=FORMER_QUOTE_RETENTION_DAYS):
            return anchor.isoformat()
    except (ValueError, OverflowError):
        pass
    return None

def listed_us_symbols(universe):
    """Only exact US symbols in the published universe count as listing evidence."""
    if not isinstance(universe, dict) or universe.get('version') != 1:
        return set()
    fields, markets = universe.get('fields'), universe.get('markets')
    if not isinstance(fields, list) or fields.count('symbol') != 1 or not isinstance(markets, dict):
        return set()
    market = markets.get('US')
    if not isinstance(market, dict) or not isinstance(market.get('rows'), list):
        return set()
    column = fields.index('symbol')
    return {row[column] for row in market['rows'] if isinstance(row, list) and len(row) > column
              and isinstance(row[column], str) and SYMBOL.fullmatch(row[column])}

def previously_quoted_listings(dest, current, now):
    """Retain public quote coverage for still-listed symbols after report membership rotates."""
    former = {p.stem: p for p in (dest / 'extended-quotes').glob('*.json')
              if SYMBOL.fullmatch(p.stem) and p.stem not in current}
    if not former:
        return {}
    listed = listed_us_symbols(read(dest / 'universe.json', {}))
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


def safe_us_symbols(symbols):
    return dict.fromkeys(s for s in symbols if isinstance(s, str) and SYMBOL.fullmatch(s))


def active_index_roster(prior, now, loader):
    """Validate the index roster before using it to alter retention membership."""
    def validated(raw):
        if not isinstance(raw, (list, tuple)):
            return []
        symbols = list(safe_us_symbols(raw))
        return sorted(symbols) if len(symbols) == len(raw) and 450 <= len(symbols) <= 530 else []

    checked = instant(prior.get('sp500CheckedAt'), now)
    saved = validated(prior.get('sp500Roster'))
    if not checked or now - checked > INDEX_ROSTER_MAX_AGE:
        saved = []
    if loader is None or (saved and checked and now - checked < timedelta(hours=24)):
        return saved, checked.isoformat() if saved and checked else None
    try:
        fresh = validated(loader())
    except (requests.RequestException, OSError, ValueError, AttributeError, TypeError):
        fresh = []
    if fresh:
        return fresh, now.isoformat()
    print('::warning::S&P 500 roster unavailable; using only validated recent membership', flush=True)
    return saved, checked.isoformat() if saved and checked else None


def github_quote_run_number():
    """The run number, unlike wall time and run attempt, survives GitHub retries."""
    value = os.environ.get('GITHUB_RUN_NUMBER', '')
    if os.environ.get('GITHUB_ACTIONS') != 'true' or not re.fullmatch(r'[1-9][0-9]{0,11}', value):
        return None
    return int(value)


def quote_source(slots):
    """Name every source whose price the file still holds; the two sessions can differ."""
    yahoo = {'finance.yahoo.com' in (slot.get('sourceUrl') or '') for slot in slots if slot.get('price')}
    if yahoo == {True}:
        return YAHOO_QUOTE_SOURCE
    return 'Nasdaq／Yahoo 延長時段報價快照（非即時）' if True in yahoo else QUOTE_SOURCE


def quote_queue(dest, candidates, limit, now, *, priority=(), retained_only=False, modes=MODES, cursor=None,
                run_number=None):
    cursor = cursor or {}
    current = safe_us_symbols([*CORE_QUOTES, *priority, *candidates])
    previous = {}
    for s in current:
        saved = read(dest / 'extended-quotes' / f'{s}.json')
        previous[s] = saved if isinstance(saved, dict) and saved.get('version') == 1 and saved.get('symbol') == s else {}

    def oldest(entry):
        symbol, old, _ = entry
        return (min(rotation_attempt(cursor, symbol, old, mode, now) for mode in modes),
                instant(old.get('checkedAt'), now) or NO_ATTEMPT)

    def oldest_first(entries):
        ordered = sorted(entries, key=oldest)
        if run_number is None:
            return ordered
        phase = 0 if modes == ('pre',) else 1 if modes == ('post',) else 2
        rotated = []
        for _, tied in groupby(ordered, key=oldest):
            bucket = sorted(tied, key=lambda entry: entry[0])
            size = len(bucket)
            # Equivalent ages only; a coprime step avoids a short rotation cycle.
            stride = min(QUOTE_TIE_SHIFT, max(1, size // 2))
            while math.gcd(stride, size) != 1:
                stride -= 1
            start = ((run_number - 1) * stride + phase * max(1, size // 3)) % size
            rotated.extend(bucket[start:] + bucket[:start])
        return rotated

    # Keep core, hot, active and retained priorities independent. Only an actual
    # request updates the cursor. Tie rotation also works when no proof was saved.
    core = [(s, previous[s], None) for s in CORE_QUOTES]
    hot = oldest_first((s, previous[s], None) for s in safe_us_symbols(priority) if s not in CORE_QUOTES)
    hot_set = {s for s, _, _ in hot}
    active = oldest_first((s, previous[s], None) for s in current if s not in CORE_QUOTES and s not in hot_set)
    queue = [] if retained_only else core + hot + active
    if len(queue) < limit:
        retained = previously_quoted_listings(dest, current, now)
        queue.extend(oldest_first((s, old, anchor) for s, (old, anchor) in retained.items()))
    return queue[:limit]


def collect(root=ROOT, getter=fetch, now=None, limit=240, budget=150, *, cohort='active', sp500_loader=None, modes=MODES,
            quote_run_number=None, record_missing=None, backup=None, ipo_backup=None, warm_premarket=False):
    live_clock = now is None
    now = now or datetime.now(timezone.utc)
    checked = now.replace(microsecond=0).isoformat()
    dest = root / 'docs/report'
    allow_ipo_retention = False
    verified_prior_ipo = False
    ipo_error_type = None
    transport_outage = False
    ipo_status = {'state': 'not-requested'}
    if cohort == 'active':
        # Curated verified records are a floor, never stamped fresh just because a run happened.
        seeds = read(root / 'config/ipo-watch.json', [])
        ipo_path = dest / 'ipo-watch.json'
        previous = read(ipo_path, {})
        if not isinstance(previous, dict):
            previous = {}
        verified_prior_ipo = prior_ipo_ok(previous, now)
        sec_through, ipo_source = previous.get('secThrough'), {}
        try:
            try:
                fresh = ipo_window(fetch_ipo if getter is fetch else getter, now, checked)
                failure = None if fresh else '本月行事曆暫無資料'
            except requests.RequestException as exc:
                if ipo_backup is None or isinstance(exc, requests.JSONDecodeError):
                    raise
                transport_outage = True
                try:
                    fresh, withdrawn, sec_through = ipo_backup(sec_through, now)
                except Exception as fault:  # noqa: BLE001 - any SEC fault keeps the existing outage handling
                    # The place, not the message: this log is public and the request carries a contact.
                    frame = traceback.extract_tb(fault.__traceback__)[-1]
                    print(f'::warning::SEC IPO filings unavailable: {type(fault).__name__} in {frame.name}:{frame.lineno}', flush=True)
                    raise exc from None
                previous = {**previous, 'companies': [
                    row for row in previous.get('companies', [])
                    if not any(f'/edgar/data/{cik}/' in row.get('sourceUrl', '') for cik in withdrawn)]}
                failure, ipo_source = None, {'source': 'sec'}
                print(f'US IPO calendar from SEC filings: {len(fresh)} new, read through {sec_through}', flush=True)
            companies = merge_ipos(previous.get('companies', []), seeds, fresh, now)
        except (requests.RequestException, ValueError, TypeError, OutputRejected) as exc:
            # Failure reason goes to the job log; the previous file (including reason/generatedAt) stays byte-for-byte.
            reason = str(exc) if isinstance(exc, OutputRejected) else type(exc).__name__
            print(f"US Nasdaq IPO {now:%Y-%m}: {reason}; 保留前版 {len(previous.get('companies', []))} 筆", flush=True)
            transport_outage = isinstance(exc, requests.RequestException) and not isinstance(exc, requests.JSONDecodeError)
            allow_ipo_retention = verified_prior_ipo and transport_outage
            ipo_error_type = type(exc).__name__
            ipo_status = {'state': 'retained' if verified_prior_ipo else 'missing',
                          'checkedAt': checked, 'failureType': ipo_error_type}
        else:
            listed = listed_us_symbols(read(dest / 'universe.json', {}))
            pending = list(ipo_watch_rows(companies.values(), listed, now))
            write(ipo_path, {'version': 1, 'generatedAt': checked, 'reason': failure, 'companies': pending[:1000],
                             **({'secThrough': sec_through} if sec_through else {})})
            ipo_status = {'state': 'updated', 'checkedAt': checked, **ipo_source}
    trending = read(dest / 'trending-stocks.json')
    report = read(dest / 'latest.json')
    validated = roster(trending, report)
    # Collection may use either readable roster, but only BOTH recent, valid
    # sources authorize deletion. A getter/rate failure is not a missing listing.
    symbols = validated
    if symbols is None:
        symbols = readable_symbols(trending, report)
    prior_status = read(dest / 'extended-quotes-status.json', {})
    if not isinstance(prior_status, dict):
        prior_status = {}
    if cohort == 'retained' and isinstance(prior_status.get('ipo'), dict):
        ipo_status = prior_status['ipo']  # This lane did not recheck or repair the IPO feed.
    sp500, sp500_checked = active_index_roster(prior_status, now, sp500_loader if cohort == 'active' else None)
    symbols.extend(sp500)
    hot = readable_symbols(trending, None)
    current = set(safe_us_symbols([*CORE_QUOTES, *symbols, *hot]))
    roster_fresh = validated is not None and all(
        data.get("version") == 1 and (stamp := instant(data.get(field), now)) is not None and now - stamp <= ROSTER_MAX_AGE
        for data, field in ((trending, 'fetchedAt'), (report, 'generatedAt'))
    ) and (sp500_loader is None or bool(sp500))
    cursor = read_rotation_cursor(prior_status, now)
    # The IPO calendar and the quotes share one host. When it did not answer, each quote would only
    # wait for its own timeout. The retained lane relies on the active lane's last recorded check.
    nasdaq_down = transport_outage or (cohort == 'retained' and (
        ipo_status.get('state') in {'retained', 'missing'} or ipo_status.get('source') == 'sec'))
    calendar = read(dest / 'market-calendar.json')
    early = (warm_premarket and cohort == 'retained' and 'pre' in modes
             and source_extended_window(now.astimezone(NEW_YORK), 'pre', calendar))
    use_backup = backup is not None and (nasdaq_down or early)
    queue = quote_queue(dest, symbols, BACKUP_LIMIT if use_backup and nasdaq_down else limit, now, priority=hot,
                        retained_only=cohort == 'retained', modes=modes, cursor=cursor, run_number=quote_run_number)
    backup_rows = None
    warm_requested = 0
    warm_symbols = set()
    if use_backup:
        try:
            # Keep every retained symbol. Optional current names fit within the lane's
            # normal limit, and only inside a single existing batch (or its first batch
            # if there are no former names). Never fan these names out to Nasdaq.
            extras = []
            if early and len(queue) < limit:
                sys.path.insert(0, str(ROOT / 'atlas/scripts'))
                from build_valuation_us import QUOTE_BATCH
                slots = min(limit - len(queue), (-len(queue)) % QUOTE_BATCH if queue else QUOTE_BATCH)
                if slots:
                    extras = [entry for entry in quote_queue(dest, symbols, slots, now, priority=hot,
                              modes=('pre',), cursor=cursor, run_number=quote_run_number) if entry[0] in current]
            warm_requested = len(extras)
            backup_rows = backup([symbol for symbol, _, _ in (*queue, *extras)])
            verified = []
            for entry in extras:
                symbol, old, _ = entry
                row, outcome = yahoo_observation(backup_rows.get(symbol), symbol, 'pre', now, calendar)
                if outcome != 'trade_observed':
                    continue
                traded = datetime.fromisoformat(row['asOf'])
                previous = instant((old.get('pre') or {}).get('asOf'), now)
                if (traded <= now and traded.astimezone(NEW_YORK).date() == now.astimezone(NEW_YORK).date()
                        and (not previous or traded > previous)):
                    verified.append(entry)
            warm_symbols = {entry[0] for entry in verified}
            queue += verified
        except Exception as exc:  # noqa: BLE001 - client, schema and rate-limit faults all mean "no backup"
            print(f'::warning::Yahoo extended quotes unavailable: {type(exc).__name__}; trying Nasdaq', flush=True)
            backup_rows = None
            queue = queue[:limit]
    started = time.monotonic()
    deadline = started + budget
    local = threading.local()
    sessions = []

    def session_get(url, remaining):
        # The public trade-history endpoint is per symbol/session. Batch work
        # across up to six reusable HTTP connections, not a new TLS connection per slot.
        if not hasattr(local, 'session'):
            local.session = requests.Session()
            sessions.append(local.session)
        r = local.session.get(url, timeout=min(12, remaining),
                              headers={'Accept': 'application/json', 'User-Agent': 'Atlas public-data research'})
        r.raise_for_status()
        return r.json()

    def one(symbol, mode, old):
        remaining = deadline - time.monotonic()
        if remaining < MIN_REQUEST_SECONDS:
            return None  # Deadline skip, not a source failure.
        at = datetime.now(timezone.utc) if live_clock else now
        attempted_at = at.replace(microsecond=0).isoformat()
        prior = old.get(mode) if isinstance(old.get(mode), dict) else {}
        url = f'https://api.nasdaq.com/api/quote/{symbol}/extended-trading?assetclass=stocks&markettype={mode}'
        raw = None
        try:
            if backup_rows is not None:
                incoming, outcome = yahoo_observation(backup_rows.get(symbol), symbol, mode, at, calendar)
            else:
                raw = session_get(url, remaining) if getter is fetch else getter(url)
                incoming, outcome = quote_observation(raw, symbol, mode, at, calendar)
            if backup_rows is None and outcome in {'empty_trade_rows', 'invalid_fields'}:
                outcome = quote_provider_code_outcome(raw) or outcome
            if outcome == 'trade_observed':
                observed = datetime.fromisoformat(incoming['asOf']).astimezone(NEW_YORK).date()
                if observed != at.astimezone(NEW_YORK).date():
                    outcome = 'wrong_trading_date'
                elif isinstance(prior.get('asOf'), str) and incoming['asOf'] <= prior['asOf']:
                    # Identical trades can still qualify for existing same-session delivery;
                    # this measures progress only and must not influence publication.
                    outcome = 'non_new_trade'
            if prior.get('price') and prior.get('asOf') and (not incoming.get('asOf') or incoming['asOf'] < prior['asOf']):
                value = {**prior, 'status': 'stale', 'reason': '來源本次沒有較新的此時段成交，顯示上次可用報價'}
            else:
                value = incoming
        except (requests.RequestException, AttributeError, ValueError, TypeError) as error:
            outcome = (quote_transport_outcome(error) if isinstance(error, requests.RequestException)
                       else quote_provider_code_outcome(raw) or 'invalid_fields')
            value = {**prior, 'status': 'stale', 'reason': '公開來源連線失敗，保留上次報價時間'}
        return {**value, 'attemptedAt': attempted_at}, outcome

    attempts = {symbol: {} for symbol, _, _ in queue}
    outcomes = {mode: Counter() for mode in modes}
    core_outcomes = {}
    try:
        with ThreadPoolExecutor(max_workers=QUOTE_WORKERS) as pool:
            futures = {
                pool.submit(one, symbol, mode, old): (symbol, mode)
                for symbol, old, _ in queue for mode in sorted(
                    ('pre',) if symbol in warm_symbols else modes, key=lambda m: rotation_attempt(cursor, symbol, old, m, now))
            }
            for future in as_completed(futures):
                result = future.result()
                if result is not None:
                    symbol, mode = futures[future]
                    value, outcome = result
                    attempts[symbol][mode] = value
                    outcomes[mode][outcome] += 1
                    # At most the seven built-in tickers; never log user-held/list-derived identifiers.
                    if symbol in CORE_QUOTES:
                        core_outcomes.setdefault(symbol, {})[mode] = outcome
    finally:
        for session in sessions:
            session.close()
    counts = [0, 0, 0]
    for fresh in attempts.values():
        counts[len(fresh)] += 1
    # A stale/invalid response or a deadline skip cannot attest to independent
    # quote delivery. Compare the source trade's exchange date, not the UTC day.
    qualified = {symbol: {mode: row for mode, row in fresh.items()
                          if row.get('status') == 'ok'
                          and datetime.fromisoformat(row['asOf']).astimezone(NEW_YORK).date()
                          == datetime.fromisoformat(row['attemptedAt']).astimezone(NEW_YORK).date()}
                 for symbol, fresh in attempts.items()}
    current_trade_slots = sum(map(len, qualified.values()))
    # Include failures where nothing can be published and no status file will be written.
    # Skips are execution-budget outcomes, never provider failures or fresh observations.
    attempted_slots = sum(sum(by_mode.values()) for by_mode in outcomes.values())
    planned_slots = (len(queue) - len(warm_symbols)) * len(modes) + len(warm_symbols)
    summary = {'cohort': cohort, 'source': 'nasdaq' if backup_rows is None else 'yahoo', 'plannedSlots': planned_slots, 'attemptedSlots': attempted_slots,
               'deadlineSkippedSlots': planned_slots - attempted_slots, 'qualifiedCurrentSlots': current_trade_slots,
               'byMode': outcomes, 'core': core_outcomes}
    if early:
        # Distinguish free capacity actually requested from verified new observations;
        # neither a stale response nor an empty result is a published current price.
        summary['premarketBatch'] = {'additionalSymbolsRequested': warm_requested,
                                     'verifiedNewObservations': len(warm_symbols)}
    print('Market extras quote diagnostic: ' + json.dumps(summary, sort_keys=True, separators=(',', ':')), flush=True)
    if ipo_error_type and not current_trade_slots and not allow_ipo_retention:
        if record_missing is not None and not verified_prior_ipo and transport_outage:
            record_missing(dest, prior_status, ipo_status)
        print(f'Market extras failed: IPO {ipo_error_type}; no verified current-session quotes; '
              f'{counts[0]} symbols skipped by deadline; previous snapshots retained', flush=True)
        return FAILED

    for symbol, old, anchor in queue:
        attempted = attempts[symbol]
        fresh = qualified[symbol] if ipo_error_type else attempted
        for mode, row in attempted.items():
            if mode in fresh:
                cursor.pop((symbol, mode), None)  # This actual attempt is in the quote snapshot.
            else:
                # A partial publish cannot change a stale quote file. Still
                # retain that an attempt happened, so an untried symbol goes first.
                stamp = datetime.fromisoformat(row['attemptedAt'])
                cursor[(symbol, mode)] = max(stamp, cursor.get((symbol, mode), NO_ATTEMPT))
        if not fresh:
            continue
        last = max(row['attemptedAt'] for row in fresh.values())
        output = {'version': 1, 'symbol': symbol, 'checkedAt': last, 'source': QUOTE_SOURCE,
                  'lastActiveAttemptAt': anchor or last}
        if anchor is not None:
            if 'lastActiveAttemptAt' in old:
                output['lastActiveAttemptAt'] = old['lastActiveAttemptAt']
            else:
                del output['lastActiveAttemptAt']  # Legacy quote age is not proven active membership.
                if 'lastObservedActiveAt' not in old and 'absenceObservedAt' not in old:
                    output['legacyRetentionAnchor'] = old.get('legacyRetentionAnchor', anchor)
        for field in ('lastObservedActiveAt', 'absenceObservedAt'):
            if field in old:
                output[field] = old[field]
        for mode in MODES:
            prior = old.get(mode) if isinstance(old.get(mode), dict) else {}
            if mode in fresh:
                output[mode] = fresh[mode]
            elif ipo_error_type or mode not in modes or symbol in warm_symbols:
                output[mode] = prior if prior.get('status') in {'ok', 'stale', 'unavailable'} else {'status': 'unavailable'}
            else:
                output[mode] = {**prior, 'status': 'stale', 'reason': '本次收集已達時間上限，保留上次報價時間'}
        output['source'] = quote_source([output[mode] for mode in MODES])
        write(dest / 'extended-quotes' / f'{symbol}.json', output)

    deleted = remove_expired_quotes(dest, current, now) if roster_fresh and cohort == 'active' and not ipo_error_type else 0
    finished = datetime.now(timezone.utc) if live_clock else now
    counts_by_age = quote_coverage(dest, current, finished)
    retained = {p.stem for p in (dest / 'extended-quotes').glob('*.json')
                if p.stem not in current and SYMBOL.fullmatch(p.stem) and p.is_file() and not p.is_symlink()}
    coverage = {'version': 1, 'generatedAt': finished.isoformat(), 'counts': counts_by_age,
                'activeSymbols': len(current), 'formerSymbols': len(retained),
                'formerStale': quote_coverage(dest, retained, finished)['stale'],
                'formerOverCadence': quote_coverage(dest, retained, finished, RETAINED_CHECK_MAX_AGE)['stale'],
                'formerCadenceHours': RETAINED_CHECK_MAX_AGE.total_seconds() / 3600,
                'cohort': cohort, 'sp500Roster': sp500, 'sp500CheckedAt': sp500_checked,
                'slotsAttempted': 2 * counts[2] + counts[1], 'symbolsSkipped': counts[0], 'attemptModes': list(modes),
                'maxUnattemptedHours': SERIES_CHECK_MAX_AGE.total_seconds() / 3600,
                'rosterValidated': roster_fresh, 'expiredRemoved': deleted,
                'delivery': 'partial' if ipo_error_type else 'complete', 'ipo': ipo_status,
                'quotes': {'state': 'verified' if current_trade_slots else 'no-verified-current-trade',
                           'verifiedSlots': current_trade_slots}}
    cursor = trim_rotation_cursor(cursor, finished)
    if cursor:
        coverage['rotationAttemptAt'] = {
            mode: {symbol: stamp.isoformat() for (symbol, slot), stamp in cursor.items() if slot == mode}
            for mode in MODES
        }
    write(dest / 'extended-quotes-status.json', coverage)
    completed = sum(len(fresh) == (1 if symbol in warm_symbols else len(modes)) for symbol, fresh in attempts.items())
    print(f'Market extras ({cohort}, {"/".join(modes)}): {completed} planned slots complete, {len(queue) - completed - counts[0]} partial, '
          f'{counts[0]} skipped by deadline; {len(queue)} symbols, {time.monotonic()-started:.1f}s; '
          f'coverage stale={counts_by_age["stale"]}, missing={counts_by_age["missing"]}, expired removed={deleted}', flush=True)

    if ipo_error_type:
        old = prior_status.get('ipo') or {}
        transition = '::warning::' if (old.get('state'), old.get('failureType')) != (ipo_status['state'], ipo_error_type) else ''
        print(f'{transition}Market extras partial: IPO {ipo_error_type} ({ipo_status["state"]}); '
              f'{current_trade_slots} verified current-session quote slots', flush=True)
        return PARTIAL
    if cohort == 'active' and (prior_status.get('ipo') or {}).get('state') in {'retained', 'missing'}:
        print('::notice::IPO calendar resumed; verified new snapshot published when the publish step succeeds')
    return COMPLETE


def record_missing_outage(dest, previous, ipo):
    """Publish only operational evidence, never IPO/quote rows or a fresh data timestamp."""
    old = previous.get("ipo") or {}
    first = (old.get("state"), old.get("failureType")) != ("missing", ipo["failureType"])
    status = {**previous, "version": 1, "delivery": "unavailable", "ipo": ipo}
    write(dest / "extended-quotes-status.json", status)
    return first


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--limit', type=int, default=240)
    parser.add_argument('--cohort', choices=('active', 'retained'), default='active')
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--warm-premarket', action='store_true')
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from ticker_lists import get_us_tickers
    from sec_ipos import sec_ipos
    missing = []
    def mark(dest, previous, ipo):
        missing.append(record_missing_outage(dest, previous, ipo))
    outcome = collect(limit=max(1, min(500, args.limit)), cohort=args.cohort, sp500_loader=get_us_tickers,
                      modes=(args.mode,) if args.mode else MODES, quote_run_number=github_quote_run_number(),
                      record_missing=mark if args.github_output else None, backup=yahoo_quotes, ipo_backup=sec_ipos,
                      warm_premarket=args.warm_premarket)
    if args.github_output and missing:
        with args.github_output.open('a', encoding='utf-8') as output:
            output.write(f'delivery=unavailable\nfirst_ipo_outage={str(missing[0]).lower()}\n')
        return COMPLETE  # The workflow persists the transition BEFORE notifying the first hard outage.
    if args.github_output and outcome in (COMPLETE, PARTIAL):
        with args.github_output.open('a', encoding='utf-8') as output:
            output.write(f'delivery={"partial" if outcome == PARTIAL else "complete"}\n')
        return COMPLETE  # Partial can publish only the explicitly allowed subset in Actions.
    return outcome


if __name__ == '__main__':
    raise SystemExit(main())
