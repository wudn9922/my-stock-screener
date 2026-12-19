"""Public archive-only instrument scope; never reads account/watchlist secrets or prices."""
from __future__ import annotations
import csv
from datetime import date, time, timedelta
from functools import lru_cache
import io
import json
from pathlib import Path
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'config/kline-archive-instruments.json'
US_SYMBOL = re.compile(r'^[A-Z][A-Z0-9.-]{0,14}$')
TW_SYMBOL = re.compile(r'^[0-9]{4,6}[A-Z]?\.(TW|TWO)$')
INSTRUMENTS_STATE = 'state/instruments.json'
SHANGHAI_INDEX = '000001.SS'
SYDNEY_INDEX = '^AXJO'
REPORT_FILES = ('latest.json', 'themes.json', 'themes-tw.json', 'trending-stocks.json')
PUBLIC_CATALOG_URL = 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/generated/docs/atlas/symbols/taiwan.json'
NASDAQ_LISTS = ('https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt', 'https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt')

def configuration(root=ROOT):
    return json.loads((Path(root) / 'config/kline-archive-instruments.json').read_text())

INDEX_METADATA = {r['symbol']: r for r in configuration()['indices']}

def bucket(symbol):
    if symbol in INDEX_METADATA:
        return INDEX_METADATA[symbol]['bucket']
    return 'tw' if symbol.endswith(('.TW', '.TWO')) else 'us'

def url_path(symbol):
    return f'{bucket(symbol)}/{quote(symbol, safe="")}'


def is_index(symbol):
    # Preserve the existing Yahoo caret convention and admit exactly the
    # configured Shanghai cash index, not arbitrary Shanghai/Shenzhen equities.
    return symbol.startswith('^') or symbol == SHANGHAI_INDEX and symbol in INDEX_METADATA


def session_market(symbol):
    if symbol == SHANGHAI_INDEX and symbol in INDEX_METADATA:
        return 'CN'
    if symbol == SYDNEY_INDEX:
        return 'AU'
    return 'TW' if bucket(symbol) == 'tw' else 'US'


@lru_cache(maxsize=12)
def sydney_calendar(year):
    import exchange_calendars

    return exchange_calendars.get_calendar('XASX', start=date(year, 1, 1), end=date(year, 12, 31))


def sydney_session_done(day, now):
    """Only a known cash-market session after the ASX closing-auction margin."""
    if now.tzinfo is None:
        return False
    try:
        local_day = date.fromisoformat(day)
        calendar = sydney_calendar(local_day.year)
        if calendar.name != 'XASX' or str(calendar.tz) != INDEX_METADATA[SYDNEY_INDEX]['timezone']:
            return False
        if not calendar.is_session(day):
            return False
        # XASX exposes regular close. Normal ASX cash closes with an auction after
        # 16:10; preserve the archive integrity layer's existing 30-minute buffer.
        return now >= calendar.session_close(day) + timedelta(minutes=30)
    except (ImportError, KeyError, OSError, OverflowError, TypeError, ValueError):
        return False


def shanghai_local_time(now):
    if now.tzinfo is None:
        raise ValueError('Shanghai session validation requires a timezone-aware clock')
    return now.astimezone(ZoneInfo(INDEX_METADATA[SHANGHAI_INDEX]['timezone']))


def shanghai_session_done(day, now):
    # Cash index closing auction ends 15:00; keep a 30-minute data-lag buffer.
    # Shanghai does not trade on weekends, even on national makeup workdays.
    local = shanghai_local_time(now)
    day = date.fromisoformat(str(day)[:10])
    return day.weekday() < 5 and (day < local.date() or day == local.date() and local.time() >= time(15, 30))


def has_shanghai_seed_history(days, now):
    """A new index can't be marked complete from an upstream partial range."""
    today = shanghai_local_time(now).date()
    dates = sorted({date.fromisoformat(str(day)[:10]) for day in days})
    if len(dates) < 200:
        return False
    first, latest = dates[0], dates[-1]
    previous_december = date(latest.year - 1, 12, 1)
    return (0 <= (today - latest).days <= 14
            and first <= latest - timedelta(days=366)
            and any(previous_december <= day < date(latest.year, 1, 1) for day in dates))

def nasdaq_etfs(text):
    """Use the exchange ETF flag, never name heuristics or guesses about a ticker."""
    result = {}
    for row in csv.DictReader(io.StringIO(text), delimiter='|'):
        symbol = (row.get('Symbol') or row.get('ACT Symbol') or '').strip().upper()
        if row.get('ETF') == 'Y' and row.get('Test Issue') != 'Y' and US_SYMBOL.fullmatch(symbol):
            result[symbol] = (row.get('Security Name') or symbol)[:250]
    return result

def public_symbols(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ('symbol', 'ticker', 'etf', 'benchmark') and isinstance(child, str):
                yield child
            elif key in ('symbols', 'tickers') and isinstance(child, list):
                yield from (s for s in child if isinstance(s, str))
                yield from public_symbols(child)
            else:
                yield from public_symbols(child)
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, list) and len(child) >= 2 and isinstance(child[0], str):
                yield child[0]  # the public symbol directory's compact tuples
            yield from public_symbols(child)

def read(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default

def get_text(url):
    import requests
    response = requests.get(url, timeout=20, headers={'User-Agent': 'Atlas public archive scope/1.0'})
    response.raise_for_status()
    return response.text

def scope(root=ROOT, reports=None, previous=None, getter=get_text):
    root = Path(root)
    config = configuration(root)
    result = {}
    warnings = []
    for symbol, item in (previous or {}).items():
        if item.get('kind') in ('etf', 'index'):
            result[symbol] = dict(item)  # previously public ETFs remain monitored after leaving a list
    catalog = read(Path(reports or root / 'docs/report') / 'symbol-catalog.json', {}) or read(root / 'docs/atlas/symbols/taiwan.json', {})
    if not catalog:
        catalog = read(root / 'atlas/public/symbols/taiwan.json', {})
        warnings.append('Deployed SymbolCatalog unavailable; using the tracked catalog')
    for row in catalog.get('entries', []):
        if row.get('kind') == 'etf' and TW_SYMBOL.fullmatch(row.get('symbol', '')):
            result[row['symbol']] = {'kind': 'etf', 'name': row.get('name', row['symbol']), 'currency': 'TWD', 'timezone': 'Asia/Taipei', 'source': 'website SymbolCatalog kind=etf'}
    references = set(config['majorUsEtfs'])
    for file in [root / 'atlas/public/symbols/directory.json', root / 'atlas/scripts/market-symbols.json']:
        value = read(file, {})
        references.update(public_symbols(value))
        if isinstance(value, list): references.update(s for s in value if isinstance(s, str))
    for file in REPORT_FILES:
        path = Path(reports or root / 'docs/report') / file
        value = read(path, {})
        if not value: warnings.append('Public reference unavailable: ' + file)
        references.update(public_symbols(value))
    classified = {}
    for url in NASDAQ_LISTS:
        try:
            classified.update(nasdaq_etfs(getter(url)))
        except (OSError, ValueError):
            warnings.append('Nasdaq ETF flag list unavailable; keep configured and previously known ETFs')
    for symbol in sorted(references):
        if US_SYMBOL.fullmatch(symbol) and (symbol in classified or symbol in config['majorUsEtfs']):
            result[symbol] = {'kind': 'etf', 'name': classified.get(symbol, symbol), 'currency': 'USD', 'timezone': 'America/New_York', 'source': 'major ETF configuration' if symbol in config['majorUsEtfs'] else 'public website reference + Nasdaq ETF=Y'}
    for row in config['indices']:
        result[row['symbol']] = {**{k: v for k, v in row.items() if k not in ('symbol', 'bucket')}, 'kind': 'index', 'source': 'website index configuration'}
        if row['symbol'] == '^TWOII':
            result[row['symbol']]['source'] = 'TPEx official cash-index OHLC; read-only existing CSV; unavailable volume stays unknown'
    return dict(sorted(result.items())), warnings

def restore_public_reports(destination, getter=get_text):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    failures = []
    urls = {file: 'https://raw.githubusercontent.com/wudn9922/my-stock-screener/generated/docs/report/' + file for file in REPORT_FILES}
    urls['symbol-catalog.json'] = PUBLIC_CATALOG_URL
    for file, url in urls.items():
        try:
            body = getter(url)
            json.loads(body)
            (destination / file).write_text(body)
        except (OSError, ValueError):
            failures.append(file)
    return failures
