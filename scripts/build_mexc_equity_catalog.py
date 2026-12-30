#!/usr/bin/env python3
"""Publish public MEXC pair -> verified equity identities. No holdings, keys or quotes."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from lxml import etree, html

ORIGIN = 'https://www.mexc.com'
LISTINGS = ORIGIN + '/announcements/new-listings/stocks-52'
SPOT = 'https://api.mexc.com/api/v3/exchangeInfo'
FUTURES = 'https://api.mexc.com/api/v1/contract/detail'
TICKERS = 'https://api.mexc.com/api/v1/contract/ticker'
# The same source as Atlas's own US closes; up to 20 symbols a request.
QUOTES = 'https://query1.finance.yahoo.com/v7/finance/spark?range=1d&interval=1d&symbols='
ONDO = 'https://raw.githubusercontent.com/ondoprotocol/ondo-global-markets-token-list/main/tokenlist.json'
NYSE_NASDAQ = 'https://www.nasdaqtrader.com/dynamic/SymDir/'
# Listed Taiwan companies with their registered English short names: source label, URL, code and name fields, suffix.
TAIWAN = (
    ('twse-directory', 'https://openapi.twse.com.tw/v1/opendata/t187ap03_L', '公司代號', '英文簡稱', '.TW'),
    ('tpex-directory', 'https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O', 'SecuritiesCompanyCode', 'Symbol', '.TWO'),
)
PATH = Path('docs/report/mexc-equity-catalog.json')
CLIENT = Path(__file__).resolve().parents[1] / 'atlas/src/holdings'
ARTICLE = re.compile(r'/announcements/article/[a-z0-9-]{1,180}-[0-9]{8,20}')
TITLE = re.compile(r'(?:First in Market: )?MEXC to List ([A-Z]{1,8}) Stock Futures on [A-Za-z]{3} \d{1,2}')
# Group headlines rank the existing product checks; a marketing ticker is never proof.
GROUP_TITLE = re.compile(r'MEXC to List ([A-Z]{1,8}(?:(?:, and | and |, )[A-Z]{1,8}){1,5}) Stock Futures on [A-Za-z]{3} \d{1,2}')
ONDO_NOTICE = re.compile(r'MEXC to (?:Launch|List) .*Ondo.*Tokenized Stock.*Spot', re.I)
PAIR = re.compile(r'([A-Z0-9]{1,20})_USDT')
EVM = re.compile(r'0x[0-9a-fA-F]{40}')
US_TICKER = re.compile(r'[A-Z]{1,8}(?:-[A-Z]{1,2})?')
TW_TICKER = re.compile(r'[0-9]{4,6}[A-Z]?\.(?:TW|TWO)')
# Nasdaq ADSs and Euronext Brussels ordinary shares. The numbers differ by EUR/USD (USD 1,157 and EUR 1,088 on
# 2026-12-24), so only a price within the narrower limit settles which one the contract follows.
AMBIGUOUS_FUTURES = {'ARGXSTOCK_USDT'}
PRICE_LIMIT, AMBIGUOUS_PRICE_LIMIT = 0.05, 0.02
MAX_QUOTE_AGE = 5 * 86400  # The longest US market closure, plus the hours until this job.
US_STOCK = {'mc-trade-zone-Stock', 'mc-trade-zone-usstocks'}
US_FUND = {'mc-trade-zone-Stock', 'mc-trade-zone-ETF'}  # No country tag: only the dollar price tells whose fund it is.
TW_STOCK = {'mc-trade-zone-Stock', 'mc-trade-zone-twstocks'}
STOCK_LIKE = {'mc-trade-zone-Stock', 'mc-trade-zone-tradfi'}
CORE = {'spot': {'BTC/USDT', 'ETH/USDT', 'AAPLON/USDT'}, 'futures': {'BTC_USDT', 'ETH_USDT', 'AAPLSTOCK_USDT'}}
MAX_ROWS = 3000
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_NOTICES = 12
MAX_PRODUCTS = 12
MAX_QUOTES = 400
MAX_REPORT = 512_000


class InvalidSource(ValueError):
    """A developer-defined public-source verdict, never connector text or a response body."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get(url):
    agent = 'Atlas public MEXC mapping/1.0'
    if url.startswith(QUOTES):  # This host answers 429 to an agent without the usual prefix.
        agent = f'Mozilla/5.0 (compatible; {agent})'
    request = Request(url, headers={'User-Agent': agent})
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        if response.status != 200:
            raise InvalidSource('public source did not return 200')
        body = response.read(MAX_SOURCE_BYTES + 1)
        if len(body) > MAX_SOURCE_BYTES:
            raise InvalidSource('public source exceeded its size budget')
    return body.decode('utf-8')


def text(node):
    return ' '.join(node.text_content().split())


def exact_path(value, pattern):
    parsed = urlparse(value)
    if (parsed.scheme, parsed.netloc) not in {('', ''), ('https', 'www.mexc.com')} or not parsed.path.startswith('/'):
        return None
    return parsed.path if pattern.fullmatch(parsed.path) else None


def listing_links(raw):
    doc = html.fromstring(raw)
    all_articles = set()
    futures = {}
    for link in doc.xpath('//a[@href]'):
        path = exact_path(link.get('href', ''), ARTICLE)
        if path:
            all_articles.add(path)
            title = text(link)
            match = TITLE.search(title)
            if match:
                futures.setdefault(path, match[1])
            elif group := GROUP_TITLE.search(title):
                futures.setdefault(path, tuple(re.split(r', and | and |, ', group[1])))
            elif ONDO_NOTICE.search(title):
                futures.setdefault(path, None)
    if len(all_articles) < 4:  # block/error/template responses must not be mistaken for a listings page
        raise InvalidSource('incomplete stock announcements index')
    return list(futures.items())


def issuer_words(name):
    # Normalize only formatting/legal suffixes, not issuer or share class words.
    return [word for word in re.findall(r'[a-z0-9]+', name.casefold())
            if word not in {'inc', 'incorporated', 'corp', 'corporation', 'plc', 'limited', 'ltd', 'the'}]


def future_listing(raw, ticker, now, security_name):

    doc = html.fromstring(raw)
    titles = {text(node) for node in doc.xpath('//h1')}
    if not titles or not all((match := TITLE.fullmatch(title)) and match[1] == ticker for title in titles):
        return None
    headings = [node for node in doc.xpath('//h2|//h3') if text(node).rstrip('?') == f'What Is {ticker}']
    # The same article is rendered for desktop AND mobile. Every copy must name
    # the same listed issuer. The archive spelling "Common Stock New" is used by
    # NYSE WOLF; preferred/ADR names are not common-stock identities.
    company = issuer_class(security_name)
    if not company or not headings or re.search(r'\bClass [A-Z]\b', security_name, re.I):
        return None
    for heading in headings:
        description = heading.getnext()
        if description is None:
            return None
        raw_name = re.split(r',?\s+(?:is|engages|operates|provides|focuses|designs)\b',
                            text(description), maxsplit=1)[0]
        # Drop only a descriptive appositive ("Issuer, Inc., a business"),
        # not arbitrary comma-separated words that may identify another issuer.
        issuer = re.split(r',\s+(?:an?|the)\b', raw_name, maxsplit=1, flags=re.I)[0]
        if tuple(issuer_words(issuer)) != company:
            return None
    pairs = set()
    for table in doc.xpath('//table'):
        listing_date = None
        links = []
        for row in table.xpath('.//tr'):
            cells = row.xpath('./td|./th')
            if len(cells) != 2:
                continue
            label, detail = text(cells[0]).casefold(), cells[1]
            if label == 'listing time':
                try:
                    listing_date = datetime.strptime(text(detail), '%b %d, %Y, %H:%M (UTC)').replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
            if label == 'trading pair':
                links.extend(detail.xpath('.//a[@href]'))
        for link in links:
            if text(link) not in {ticker + 'USDT', ticker + '/USDT'}:
                continue
            path = exact_path(link.get('href', ''), re.compile(r'/futures/[A-Z0-9]{1,20}_USDT'))
            if not path or listing_date is None or listing_date > now:
                return None
            pairs.add(path.removeprefix('/futures/'))
    return next(iter(pairs)) if len(pairs) == 1 else None


def announced_spot(raw):
    """The exchange's explicit spot pair + ERC-20 contract, never strip a ticker suffix."""
    doc = html.fromstring(raw)
    if not any(ONDO_NOTICE.search(text(node)) for node in doc.xpath('//h1')):
        return
    for table in doc.xpath('//table'):
        rows = table.xpath('.//tr')
        header = [text(c).casefold() for c in rows[0].xpath('./th|./td')] if rows else []
        if not {'trading pair', 'smart contracts'} <= set(header):
            continue
        for row in rows[1:]:
            pairs, addresses = set(), set()
            for link in row.xpath('./td//a[@href]'):
                href = link.get('href', '')
                path = exact_path(href, re.compile(r'/exchange/[A-Z0-9]{1,20}_USDT'))
                if path:
                    pair = path.removeprefix('/exchange/').replace('_', '/')
                    if text(link) == pair:
                        pairs.add(pair)
                parsed = urlparse(href)
                parts = parsed.path.split('/')
                if (parsed.scheme == 'https' and parsed.netloc == 'etherscan.io' and len(parts) == 3
                        and parts[1] == 'token' and EVM.fullmatch(parts[2])):
                    addresses.add(parts[2].lower())
            if len(pairs) == len(addresses) == 1:
                yield next(iter(pairs)), next(iter(addresses))


def listed_us(raw, field):
    rows = csv.DictReader(io.StringIO(raw), delimiter='|')
    if not {field, 'ETF', 'Test Issue', 'Security Name'} <= set(rows.fieldnames or []):
        raise InvalidSource('unknown Nasdaq Trader directory')
    result = {}
    duplicate = set()
    for row in rows:
        symbol = (row.get(field) or '').replace('.', '-')
        name = row.get('Security Name') or ''
        if (US_TICKER.fullmatch(symbol) and row.get('Test Issue') == 'N' and row.get('ETF') in {'Y', 'N'}
                and name and not re.search(r'\b(?:warrants?|rights?|units?)(?:\b|$)', name, re.I)):
            if symbol in result and result[symbol] != name:
                duplicate.add(symbol)
            result[symbol] = name
    for symbol in duplicate:
        del result[symbol]
    if len(result) < 700 or 'File Creation Time:' not in raw:
        raise InvalidSource('partial Nasdaq Trader directory')
    return result


def markets(doc, market, now):
    if not isinstance(doc, dict):
        raise InvalidSource('unrecognized MEXC catalogue')
    if market == 'spot':
        rows = doc.get('symbols')
        when = doc.get('serverTime')
        if type(when) is not int or abs(now.timestamp() - when / 1000) > 3600:
            raise InvalidSource('spot catalogue timestamp unavailable or stale')
    else:
        rows = doc.get('data') if doc.get('success') is True and type(doc.get('code')) is int and doc['code'] == 0 else None
    if not isinstance(rows, list) or not 80 <= len(rows) <= 20_000:
        raise InvalidSource('incomplete MEXC catalogue')
    active, offline, ambiguous = {}, set(), set()
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidSource('invalid MEXC catalogue item')
        base, quote = ((row.get('baseAsset'), row.get('quoteAsset')) if market == 'spot'
                       else (row.get('baseCoin'), row.get('quoteCoin')))
        if quote != 'USDT' or not isinstance(base, str) or not re.fullmatch(r'[A-Z0-9]{1,20}', base) or base == 'USDT':
            continue
        if row.get('symbol') != base + ('USDT' if market == 'spot' else '_USDT'):
            continue
        pair = base + ('/USDT' if market == 'spot' else '_USDT')
        if pair in seen:
            ambiguous.add(pair)
            continue
        seen.add(pair)
        if market == 'spot':
            status = row.get('status')
            address = row.get('contractAddress')
            if str(status) == '1':
                # A plain crypto market is counted for coverage but never eligible without matching issuer contract.
                active[pair] = address.lower() if isinstance(address, str) and EVM.fullmatch(address) else ''
            elif str(status) == '3':
                offline.add(pair)
        elif type(row.get('state')) is int:
            if (row['state'] == 0 and row.get('futureType') == 1 and row.get('settleCoin') == 'USDT'
                    and row.get('preMarket') is not True and type(row.get('id')) is int and row['id'] > 0):
                opening = row.get('openingTime', 0)
                if type(opening) is int and opening <= now.timestamp() * 1000:
                    active[pair] = str(row['id'])
            elif row['state'] in {2, 3}:
                offline.add(pair)
    for pair in ambiguous:
        active.pop(pair, None)
        offline.discard(pair)
    if not CORE[market] <= active.keys():
        raise InvalidSource('MEXC catalogue omitted liquid baseline pairs')
    return active, offline, ambiguous


def fair_prices(doc):
    rows = doc.get('data') if isinstance(doc, dict) and doc.get('success') is True else None
    if not isinstance(rows, list) or not 80 <= len(rows) <= 20_000:
        raise InvalidSource('incomplete MEXC price list')
    result, repeated = {}, set()
    for row in rows:
        pair = row.get('symbol') if isinstance(row, dict) else None
        if not isinstance(pair, str) or not PAIR.fullmatch(pair):
            continue
        if pair in result:
            repeated.add(pair)
        result[pair] = positive(row.get('fairPrice'))
    return {pair: price for pair, price in result.items() if price and pair not in repeated}


def positive(value):
    try:
        number = float(value) if type(value) in (int, float, str) else 0
    except ValueError:
        return None
    return number if 0 < number < 1e12 else None


def last_quotes(doc, now, currency='USD', kinds=('EQUITY', 'ETF')):
    """Last trade of each symbol. Another currency, instrument type or an old trade is no evidence."""
    spark = doc.get('spark') if isinstance(doc, dict) else None
    rows = spark.get('result') if isinstance(spark, dict) else None
    if not isinstance(rows, list):
        raise InvalidSource('unrecognized stock price list')
    result = {}
    for row in rows:
        try:
            meta = row['response'][0]['meta']
            symbol, when = meta['symbol'], meta['regularMarketTime']
            if (symbol == row['symbol'] and meta['currency'] == currency and meta['instrumentType'] in kinds
                    and 0 <= now.timestamp() - when <= MAX_QUOTE_AGE and (price := positive(meta['regularMarketPrice']))):
                result[symbol] = price
        except (KeyError, IndexError, TypeError):
            continue
    return result


def listed_ticker(name, listed):
    """The listed ticker an exchange base name means; a share class may lack its separator (BRKB, BRK.B: BRK-B)."""
    if not isinstance(name, str):
        return None
    return next((ticker for ticker in (name, name.replace('.', '-'), f'{name[:-1]}-{name[-1:]}') if ticker in listed), None)


def base_ticker(row, listed):
    """The listed ticker a live contract names, by its base name or, when MEXC repeats the contract id there, by that id."""
    name = row.get('baseCoinName')
    if ticker := listed_ticker(name, listed):
        return ticker
    base = str(row.get('symbol')).removesuffix('_USDT')
    return listed_ticker(base.removesuffix('STOCK'), listed) if name == base and base.endswith('STOCK') else None


def english_key(name):
    return re.sub(r'[^a-z0-9]', '', name.casefold()) if isinstance(name, str) else ''


def taiwan_companies(raw, code_field, name_field, suffix):
    rows = json.loads(raw)
    result = {}
    for row in rows if isinstance(rows, list) else ():
        code, name = (row.get(code_field), row.get(name_field)) if isinstance(row, dict) else (None, None)
        if isinstance(code, str) and TW_TICKER.fullmatch(code.strip() + suffix) and english_key(name):
            result[code.strip() + suffix] = name.strip()[:250]
    if len(result) < 500:
        raise InvalidSource('partial Taiwan directory')
    return result


def client_links():
    """Contracts the page links from its own reviewed lists, so they are not reported as gaps."""
    try:
        stocks = (CLIENT / 'mexcEquities.ts').read_text().split('const FUTURES_UNDERLYINGS', 1)[1]
        others = (CLIENT / 'chartTarget.ts').read_text()
    except (OSError, IndexError):
        return set()
    return ({base + '_USDT' for base in re.findall(r"\['([A-Z0-9]+)', '[^']+'\]", stocks)}
            | set(re.findall(r"\['([A-Z0-9]+_USDT)', '[^'_]+'\]", others)))


def plates(row):
    tags = row.get('conceptPlate')
    return {tag for tag in tags if isinstance(tag, str)} if isinstance(tags, list) else set()


def unlinked_contracts(rows, active, linked):
    """Open stock-like contracts with no Atlas chart, so a gap shows in the published file before anyone clicks it."""
    result = []
    for row in rows:
        tags = plates(row)
        if row.get('symbol') in active and row['symbol'] not in linked and STOCK_LIKE & tags:
            name = row.get('baseCoinName')
            result.append({'pair': row['symbol'],
                           'name': name if isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9.&() -]{1,30}', name) else None,
                           'tags': sorted(tag for tag in tags if re.fullmatch(r'mc-trade-zone-[A-Za-z0-9_-]{1,40}', tag))[:10]})
    return sorted(result, key=lambda row: row['pair'])


def issuer_tokens(doc):
    rows = doc.get('tokens') if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not 25 <= len(rows) <= 20_000:
        raise InvalidSource('incomplete Ondo issuer list')
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidSource('invalid Ondo token row')
        symbol, address, name = row.get('symbol'), row.get('address'), row.get('name')
        if (not isinstance(symbol, str) or not re.fullmatch(r'[A-Za-z0-9-]{2,12}on', symbol)
                or not isinstance(address, str) or not EVM.fullmatch(address)
                or row.get('chainId') != 1 or not isinstance(name, str) or not name.endswith(' (Ondo Tokenized)')):
            continue
        result.setdefault(address.lower(), set()).add(symbol)
    if len(result) < 20:
        raise InvalidSource('insufficient verified Ethereum Ondo issuer entries')
    return result


def previous_rows(previous):
    if not isinstance(previous, dict) or previous.get('version') != 1 or not isinstance(previous.get('rows'), list):
        raise InvalidSource('invalid previous catalogue')
    # A retained verification receipt must never refresh a stale route with a future
    # or malformed timestamp. Older v1 catalogues predate per-row verifiedAt.
    def receipt_day(value, ceiling=None):
        if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return False
        try:
            return date.fromisoformat(value).isoformat() == value and (ceiling is None or value <= ceiling)
        except ValueError:
            return False

    previous_day = previous.get('asOf')
    if previous_day is not None and not receipt_day(previous_day):
        raise InvalidSource('invalid previous verification date')
    if previous['rows'] and previous_day is None:
        raise InvalidSource('invalid previous verification date')
    result = {}
    for row in previous['rows']:
        if not isinstance(row, dict):
            raise InvalidSource('invalid previous catalogue item')
        market, pair, stock, identity, security = (
            row.get(k) for k in ('market', 'pair', 'stock', 'identity', 'security'))
        pattern = r'[A-Z0-9]{1,20}/USDT' if market == 'spot' else PAIR
        if (market not in ('spot', 'futures') or not isinstance(pair, str) or not re.fullmatch(pattern, pair)
                or (market, pair) in result or not isinstance(stock, str)
                or not (US_TICKER.fullmatch(stock) or TW_TICKER.fullmatch(stock))
                or not isinstance(identity, str) or not re.fullmatch(r'\d{1,20}|0x[0-9a-f]{40}', identity)
                or not isinstance(security, str) or not 0 < len(security) <= 250):
            raise InvalidSource('invalid previous pair identity')
        if 'verifiedAt' in row and not receipt_day(row['verifiedAt'], previous_day):
            raise InvalidSource('invalid previous verification date')
        if ('symbol' not in row or row['symbol'] not in (None, stock)
                or ('exchangeOnly' in row and (type(row['exchangeOnly']) is not bool
                    or (row['exchangeOnly'] and row['symbol'] is not None)))):
            raise InvalidSource('invalid previous pair identity')
        result[market, pair] = row
    return result


def safe_reason(error):
    # Never put a transport exception message, URL/query, response body or raw HTML in logs.
    if isinstance(error, HTTPError):
        return f'HTTP {int(error.code)}'
    if isinstance(error, InvalidSource):
        return str(error) if str(error) in SAFE_VERDICTS else 'source validation failed'
    if isinstance(error, (json.JSONDecodeError, UnicodeError, etree.ParserError)):
        return 'invalid public document'
    return 'request timed out' if isinstance(error, TimeoutError) else 'public source unavailable'


SAFE_VERDICTS = frozenset({
    'public source did not return 200', 'public source exceeded its size budget', 'incomplete stock announcements index',
    'unknown Nasdaq Trader directory', 'partial Nasdaq Trader directory', 'unrecognized MEXC catalogue',
    'spot catalogue timestamp unavailable or stale', 'incomplete MEXC catalogue', 'invalid MEXC catalogue item',
    'MEXC catalogue omitted liquid baseline pairs', 'incomplete Ondo issuer list', 'invalid Ondo token row',
    'insufficient verified Ethereum Ondo issuer entries', 'invalid previous catalogue', 'invalid previous catalogue item',
    'invalid previous pair identity', 'no verified equity route evidence within the output budget',
    'incomplete MEXC price list', 'unrecognized stock price list', 'partial Taiwan directory',
    'catalogue date regressed', 'verified catalogue exceeded the output budget', 'invalid previous verification date',
})


def issuer_class(name):
    # nasdaqlisted uses "Issuer - Common Stock"; otherlisted uses e.g.
    # "AMREP Corporation Common Stock" with no dash. Require an explicit final
    # security class and reject the text of a preferred/depositary instrument
    # that merely says it represents common shares.
    suffix = r'(?:Class [A-Z] )?(?:common (?:stock(?: new)?|shares)|ordinary shares|ETF)'
    match = re.fullmatch(r'(.+?)(?:\s+[-–]\s+|\s+)(' + suffix + ')', name, re.I)
    if not match or re.search(r'\b(?:preferred|depositary|depository|warrants?|rights?|units?|notes?|debentures?)\b',
                              match[1], re.I):
        return None
    company = tuple(word for word in issuer_words(match[1]) if word != 'pbc')
    return company or None


def product_equity(raw, ticker, listed_company):
    # The actual trading-product H1 embeds ticker, perpetual designation and issuer.
    # Do not inspect links/marketing text about other companies.
    expected = issuer_class(listed_company)
    if not expected:
        return False
    headings = {text(node) for node in html.fromstring(raw).xpath('//h1')}
    if not headings:
        return False
    for title in headings:
        match = re.fullmatch(re.escape(ticker) + r'\s*USDT\s*Perpetual\s*(.+)', title, re.I)
        if not match or tuple(word for word in issuer_words(match[1]) if word != 'pbc') != expected:
            return False
    return True


def build(getter, now, previous):
    prior = previous_rows(previous)
    errors = {}

    def read(label, url, parse):
        try:
            return parse(getter(url))
        except (OSError, ValueError, etree.ParserError) as error:
            # Labels are constants; the message is from an explicit non-sensitive vocabulary.
            errors[label] = safe_reason(error)
            print(f'MEXC equity source {label}: {errors[label]}')
            return None

    spot_data = read('mexc-spot', SPOT, lambda raw: markets(json.loads(raw), 'spot', now))

    def contracts(raw):
        doc = json.loads(raw)
        return markets(doc, 'futures', now)[0], doc['data']

    fut_data = read('mexc-futures', FUTURES, contracts)
    token_names = {}

    def tokens(raw):
        doc = json.loads(raw)
        found = issuer_tokens(doc)
        token_names.update({row['address'].lower(): row['name'].removesuffix(' (Ondo Tokenized)') for row in doc['tokens']
                            if isinstance(row.get('address'), str) and row['address'].lower() in found
                            and row.get('chainId') == 1 and isinstance(row.get('name'), str)})
        return found

    issuer = read('ondo-ethereum', ONDO, tokens)
    nasdaq = read('nasdaq-directory', NYSE_NASDAQ + 'nasdaqlisted.txt', lambda raw: listed_us(raw, 'Symbol'))
    other = read('other-directory', NYSE_NASDAQ + 'otherlisted.txt', lambda raw: listed_us(raw, 'ACT Symbol'))
    spot, futures = (spot_data[0] if spot_data else {}), (fut_data[0] if fut_data else {})
    listed = {**(nasdaq or {}), **(other or {})}
    both_directories = nasdaq is not None and other is not None
    for symbol in (nasdaq or {}).keys() & (other or {}).keys():
        if nasdaq[symbol] != other[symbol]:
            del listed[symbol]
    reference = {ticker: ' '.join(issuer_words(name)) for ticker, name in listed.items()}
    candidates = {}
    # Links proved afresh today. An issuer that only changed its listed name keeps its chart; without this the
    # old name would tombstone the pair for good.
    proved = set()

    def add_spot(pair, address):
        source = (issuer or {}).get(address, set())
        if pair not in spot or spot[pair] not in ('', address) or len(source) != 1:
            return
        token = next(iter(source))
        # The publisher explicitly documents the on suffix; derive the stock only after
        # matching the actual MEXC/issuer contract address and the full published token.
        stock = token.removesuffix('on').upper()
        if pair == token.upper() + '/USDT' and stock in listed:
            candidates.setdefault(('spot', pair), set()).add((stock, address, reference[stock]))
            # The token issuer's own name for this address still names the company now listed under the ticker.
            words = issuer_words(token_names.get(address, ''))
            if words and set(words) <= set(reference[stock].split()):
                proved.add(('spot', pair))

    for pair, address in spot.items():
        add_spot(pair, address)
    seen_articles = set()
    recent_products = []
    categories = {'spot': 0, 'futures': 0}
    for i, page in enumerate((LISTINGS, LISTINGS + '?page=2'), 1):
        for article, ticker in read(f'announcements-{i}', page, listing_links) or ():
            market = 'spot' if ticker is None else 'futures'
            if isinstance(ticker, tuple):
                # Multi-stock announcements can lack separate issuer descriptions.
                # Prioritize each named stock in the independent live product check.
                recent_products.extend(t for t in ticker if t in listed and t not in recent_products)
                continue
            if (article in seen_articles or ticker is not None and ticker not in listed
                    or categories[market] >= MAX_NOTICES // 2):
                continue
            seen_articles.add(article)
            categories[market] += 1
            if ticker is None:
                for pair, address in read('spot-notice', ORIGIN + article, lambda raw: list(announced_spot(raw))) or ():
                    add_spot(pair, address)
                continue
            def parse_notice(raw, stock=ticker):
                return future_listing(raw, stock, now, listed[stock])
            pair = read('futures-notice', ORIGIN + article, parse_notice)
            if pair in futures and pair not in AMBIGUOUS_FUTURES:
                candidates.setdefault(('futures', pair), set()).add((ticker, futures[pair], reference[ticker]))
    # Accept non-standard identifiers (e.g. ANTHROPIC instead of ANTSTOCK) only when the exchange tags the live
    # contract as a US stock, names one listed ticker twice, and either trades at that ticker's price or, without
    # a price to compare, has a product page with that ticker's unique listed issuer.
    named, taiwan_named, eligible = [], [], []
    classes = {}
    for ticker, name in listed.items():
        if company := issuer_class(name):
            classes.setdefault(company, set()).add(ticker)
    for row in (fut_data[1] if fut_data else ()):
        pair, name = row.get('symbol'), row.get('baseCoinName')
        tags = plates(row)
        if pair not in futures or ('futures', pair) in candidates:
            continue
        if TW_STOCK <= tags:
            taiwan_named.append((pair, english_key(name)))
            continue
        ticker = base_ticker(row, listed)
        if ticker is None or not (US_STOCK <= tags or US_FUND <= tags):
            continue
        own_name = pair == re.sub(r'[.-]', '', ticker) + 'STOCK_USDT' and US_STOCK <= tags and pair not in AMBIGUOUS_FUTURES
        titled = (US_STOCK <= tags and listed_ticker(name, listed) == ticker
                  and row.get('displayNameEn') == f'{name}_USDT PERPETUAL')
        # The exchange itself names this US ticker four ways: contract id, base name, title and market tags.
        # The product page adds nothing, and its 12-a-day budget left most stocks (AT&T) on the crypto chart.
        if own_name and titled:
            candidates[('futures', pair)] = {(ticker, futures[pair], reference[ticker])}
            if ('futures', pair) not in prior:
                continue
        old = prior.get(('futures', pair), {})
        if (old.get('symbol'), old.get('identity'), old.get('security')) != (ticker, futures[pair], reference[ticker]):
            named.append((pair, ticker, own_name, titled))
    taiwan, taiwan_down = {}, False
    if taiwan_named or any(TW_TICKER.fullmatch(row['stock']) for row in prior.values()):
        for label, url, code_field, name_field, suffix in TAIWAN:
            found = read(label, url, lambda raw, f=(code_field, name_field, suffix): taiwan_companies(raw, *f))
            taiwan_down |= found is None
            taiwan.update(found or {})
    reference.update(taiwan)
    by_name = {}
    for symbol, name in taiwan.items():
        by_name.setdefault(english_key(name), []).append(symbol)
    # A contract named exactly like one listed Taiwan company; its price in Taiwan dollars must agree below.
    taiwan_named = [(pair, by_name[name][0]) for pair, name in taiwan_named if len(by_name.get(name, ())) == 1
                    and (prior.get(('futures', pair), {}).get('symbol'), prior.get(('futures', pair), {}).get('identity'))
                    != (by_name[name][0], futures[pair])]
    fair = (read('mexc-prices', TICKERS, lambda raw: fair_prices(json.loads(raw))) or {}) if named or taiwan_named else {}

    def prices(label, symbols, **kind):
        result, wanted = {}, sorted(symbols)[:MAX_QUOTES]
        for start in range(0, len(wanted), 20):
            batch = read(label, QUOTES + ','.join(wanted[start:start + 20]), lambda raw: last_quotes(json.loads(raw), now, **kind))
            if batch is None:
                break
            result.update(batch)
        return result

    if taiwan_named := [(pair, symbol) for pair, symbol in taiwan_named if pair in fair]:
        rate = prices('usd-twd', {'TWD=X'}, currency='TWD', kinds=('CURRENCY',)).get('TWD=X')
        local = prices('taiwan-prices', {symbol for _, symbol in taiwan_named}, currency='TWD') if rate else {}
        for pair, symbol in taiwan_named:
            if symbol in local and abs(fair[pair] * rate / local[symbol] - 1) <= PRICE_LIMIT:
                candidates[('futures', pair)] = {(symbol, futures[pair], reference[symbol])}
                proved.add(('futures', pair))
    quotes = prices('us-prices', {ticker for pair, ticker, *_ in named if pair in fair})
    for pair, ticker, own_name, titled in named:
        if pair in fair and ticker in quotes:
            # A different instrument with the same letters trades at a different price. After a sharp move or a
            # split the prices also differ: the contract stays unlinked until a later day agrees.
            limit = AMBIGUOUS_PRICE_LIMIT if pair in AMBIGUOUS_FUTURES else PRICE_LIMIT
            if abs(fair[pair] / quotes[ticker] - 1) <= limit:
                candidates[('futures', pair)] = {(ticker, futures[pair], reference[ticker])}
                proved.add(('futures', pair))
        elif own_name:  # No price to contradict MEXC's own US-stock tag and contract id (CATSTOCK, named CATSTOCK).
            candidates.setdefault(('futures', pair), {(ticker, futures[pair], reference[ticker])})
        elif (titled and pair not in AMBIGUOUS_FUTURES and ('futures', pair) not in candidates
                and prior.get(('futures', pair), {}).get('identity') != futures[pair]
                and classes.get(issuer_class(listed[ticker])) == {ticker}):
            eligible.append((pair, ticker))
    eligible.sort()
    if eligible:
        start = (now.date().toordinal() * (MAX_PRODUCTS - 1)) % len(eligible)
        ordered = eligible[start:] + eligible[:start]
        # Reserve at most half the unchanged product budget for recently named
        # multi-listing candidates; leave rotating slots for older/unknown listings.
        # The headline never overrides the active ID, market tags, issuer or class.
        by_ticker = {ticker: i for i, ticker in enumerate(recent_products)}
        priority = sorted((item for item in ordered if item[1] in by_ticker),
                          key=lambda item: by_ticker[item[1]])[:MAX_PRODUCTS // 2]
        ordered = priority + [item for item in ordered if item not in priority]
        # Explicitly requested nonstandard spec still uses the same proof as every pair.
        ordered.sort(key=lambda item: item[0] != 'ANTHROPIC_USDT')
        for pair, ticker in ordered[:MAX_PRODUCTS]:
            def parse_product(raw, stock=ticker):
                return product_equity(raw, stock, listed[stock])
            if read('futures-product', ORIGIN + '/futures/' + pair, parse_product):
                candidates.setdefault(('futures', pair), set()).add((ticker, futures[pair], reference[ticker]))
    # Revalidate a retained pair by its exact broker instrument identity and still-listed
    # stock. A renamed/recycled contract cannot inherit the previous pair's linkage.
    for key, row in prior.items():
        market, pair = key
        if (market, pair) in candidates:
            continue
        if (reference.get(row['stock']) == row['security'] and market == 'futures'
                and futures.get(pair) == row['identity']):
            candidates[key] = {(row['stock'], row['identity'], row['security'])}
        if market == 'spot' and pair in spot and spot[pair] in ('', row['identity']):
            add_spot(pair, row['identity'])

    def directory_answers(stock):
        """Whether the directory that would list this stock was read, so that its absence means something."""
        if TW_TICKER.fullmatch(stock):
            return stock in taiwan or not taiwan_down
        return stock in listed or both_directories

    result, updated, held_rows = [], set(), {'futures': [], 'spot': []}
    as_of = now.astimezone(ZoneInfo('Asia/Taipei')).date().isoformat()
    for key in sorted(candidates.keys() | prior.keys()):
        market, pair = key
        evidence, old = candidates.get(key, set()), prior.get(key)
        exchange = futures if market == 'futures' else spot
        def exchange_tombstone(row, instrument=pair, current=exchange):
            # Blocking an underlying (e.g. delisted equity) is distinct from an
            # offline/recycled exchange instrument. Only its identical positive
            # current MEXC contract ID/address authorizes the exchange chart.
            value = {**row, 'symbol': None, 'verifiedAt': as_of}
            value.pop('exchangeOnly', None)
            if current.get(instrument) == row['identity']:
                value['exchangeOnly'] = True
            return value
        if len(evidence) == 1:
            stock, identity, security = next(iter(evidence))
            if old and key not in proved and (stock, identity, security) != (old['stock'], old['identity'], old['security']):
                result.append(exchange_tombstone(old))
            else:
                result.append({'market': market, 'pair': pair, 'stock': stock, 'identity': identity,
                               'security': security, 'symbol': stock, 'verifiedAt': as_of})
            updated.add(market)
        elif old:
            # A healthy independent source may DISprove a route even while another is down.
            # Mere absence in an unavailable source cannot tombstone it or refresh its date.
            has_exchange = fut_data is not None if market == 'futures' else spot_data is not None
            contradicted = (len(evidence) > 1 or (has_exchange and (
                pair not in exchange or exchange[pair] not in (
                    (old['identity'],) if market == 'futures' else ('', old['identity']))))
                or directory_answers(old['stock']) and reference.get(old['stock']) != old['security']
                or market == 'spot' and issuer is not None and
                {s.removesuffix('on').upper() for s in issuer.get(old['identity'], ())} != {old['stock']})
            if contradicted:
                result.append(exchange_tombstone(old))
                updated.add(market)
            else:
                stamp = old.get('verifiedAt') or previous.get('asOf')
                result.append({**old, 'verifiedAt': stamp} if stamp else old)
                if old.get('symbol') and stamp:
                    held_rows[market].append(stamp)
    if not updated or not result or len(result) > MAX_ROWS:
        raise InvalidSource('no verified equity route evidence within the output budget')
    if isinstance(previous.get('asOf'), str) and as_of < previous['asOf']:
        raise InvalidSource('catalogue date regressed')
    previous_parts = previous.get('partitions', {})
    partitions = {}
    for market in ('spot', 'futures'):
        former = previous_parts.get(market, {}) if isinstance(previous_parts, dict) else {}
        stamp = former.get('asOf', previous.get('asOf')) if isinstance(former, dict) else previous.get('asOf')
        state = ('partial' if held_rows[market] else 'updated') if market in updated else 'held'
        partitions[market] = {'status': state, 'asOf': as_of if market in updated else stamp}
        if held_rows[market]:
            partitions[market]['oldestRetained'] = min(held_rows[market])
    report = {'version': 1, 'asOf': as_of, 'partitions': partitions, 'sourcesHeld': errors, 'rows': result}
    if sizes := contract_sizes(fut_data[1], futures) if fut_data else previous.get('contractSizes'):
        report['contractSizes'] = sizes
    # Without both directories a missing link says nothing about the contract.
    if fut_data and both_directories:
        linked = client_links() | {row['pair'] for row in result if row['symbol'] and row['market'] == 'futures'}
        report['unlinked'] = unlinked_contracts(fut_data[1], futures, linked)
    elif isinstance(previous.get('unlinked'), list):
        report['unlinked'] = previous['unlinked']
    return report


def contract_sizes(rows, active):
    """Coins per contract of every open USDT contract; the page needs it to turn contracts into a position size."""
    result = {}
    for row in rows:
        size = row.get('contractSize')
        if row.get('symbol') in active and type(size) in (int, float) and 0 < size < 1e12:
            text = format(Decimal(repr(size)), 'f')
            result[row['symbol']] = text.rstrip('0').rstrip('.') if '.' in text else text
    return dict(sorted(result.items()))



def refresh(path, getter=get, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        previous = json.loads(path.read_text()) if path.exists() else {'version': 1, 'rows': []}
        result = build(getter, now, previous)
        body = json.dumps(result, ensure_ascii=True, separators=(',', ':')) + '\n'
        if len(body) > MAX_REPORT:
            raise InvalidSource('verified catalogue exceeded the output budget')
    except (OSError, ValueError, etree.ParserError) as error:
        print(f'::warning::MEXC stock catalogue held ({safe_reason(error)}); last known routes are unchanged')
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(body)
    temp.replace(path)
    print(f'MEXC stock catalogue verified: {sum(row["symbol"] is not None for row in result["rows"])} active mappings')
    # Public contract names and category tags: what a reviewer needs to close a gap.
    print('Stock-like contracts without an Atlas chart:', '; '.join(
        f"{row['pair']} [{row['name']}] {','.join(tag.removeprefix('mc-trade-zone-') for tag in row['tags'])}"
        for row in result.get('unlinked', ())) or 'none')
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=PATH)
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args()
    ready = refresh(args.output)
    if args.github_output:
        with args.github_output.open('a') as saved:
            saved.write('ready=' + ('true' if ready else 'false') + '\n')


if __name__ == '__main__':
    main()
