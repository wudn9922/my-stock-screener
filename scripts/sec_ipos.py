"""US IPO rows from official EDGAR filings, used while the Nasdaq calendar does not answer.

Reads each published daily index once. A registration (S-1/F-1) or final prospectus (424B4) counts
only when its own cover says the issuer applied, or was approved, to list on Nasdaq or NYSE and does not say
that its shares already trade in the US. Nothing is inferred: an unreadable field stays empty.
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import partial
from urllib.error import HTTPError
import html
import json
from pathlib import Path
import re
import sys
import time
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'atlas/scripts'))
from sec_edgar_throttle import REQUEST_GAP_SECONDS, ArchivesThrottle, configured_agent, identified_agent  # noqa: E402

ARCHIVES = 'https://www.sec.gov/Archives/'
LOOKBACK_DAYS = 14
TIME_BUDGET_SECONDS = 120
# The cover comes first; exhibits and financial statements can take tens of megabytes.
COVER_BYTES = 900_000
COVER_CHARACTERS = 60_000
PRICED = '424B4'
WITHDRAWN = 'RW'
# Works for both the form-sorted and the company-sorted daily index.
ROW = re.compile(r'(?:^|\s{2,})(S-1/A|S-1|F-1/A|F-1|424B4|RW)\s+(?:\S.*?\s)?(\d{1,10})\s+\d{8}\s+(edgar/data/\d+/[\d-]+\.txt)\s*$')
LISTING = re.compile(r'\b(?:appl(?:y|ied)|approved)\b([^.]{0,220}?(?:Nasdaq|New York Stock Exchange|NYSE)[^.]{0,160}?)'
                     r'\bsymbols?\b[\s,:]{0,3}[“"]\s*([^”"]{1,14}?)[\s.,]*[”"]', re.I)
TRADING = re.compile(r'\b(?:is|are) (?:currently |presently |also )?(?:listed|traded|quoted|trading)\b[^.]{0,60}?'
                     r'(?:Nasdaq|New York Stock Exchange|NYSE|OTC)', re.I)
MARKETS = ('Nasdaq Global Select Market', 'Nasdaq Global Market', 'Nasdaq Capital Market', 'NYSE American')
SYMBOL = re.compile(r'[A-Z]{1,5}(?:[ .-]?U)?')
MONEY = r'\$\s?(\d{1,4}(?:\.\d{1,3})?)'
PRICE = re.compile(rf'offering price\b[^$.]{{0,120}}{MONEY}|{MONEY} per (?:share|unit|ADS|American depositary share)\b', re.I)
PRICE_RANGE = re.compile(rf'offering price\b[^$]{{0,160}}\bbetween {MONEY} and {MONEY}', re.I)


class SecIpoError(RuntimeError):
    """The report stays as it was; the message never contains the declared contact."""


def text_of(raw):
    body = raw[raw.find('<TEXT>') + 6:]
    body = re.sub(r'(?is)<(script|style|ix:header)\b.*?</\1>', ' ', body)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', body))).strip()


def money(value):
    return f'{float(value):.2f}'


def ipo_row(raw, form, cik, path, day, checked):
    """One calendar row, or None when the filing is not a first US listing."""
    cover = text_of(raw)[:COVER_CHARACTERS]
    listing = LISTING.search(cover)
    name = re.search(r'COMPANY CONFORMED NAME:[ \t]*(\S.*)', raw)
    if not listing or not name or TRADING.search(cover) or re.search(r'NYSE Arca|Cboe', listing[1], re.I):
        return None
    symbol = listing[2].strip()
    symbol = re.sub(r'[ .-]', '', symbol) if SYMBOL.fullmatch(symbol) else ''  # e.g. "[●]" before a ticker is reserved
    venue = 'NYSE' if re.search(r'New York Stock Exchange|NYSE', listing[1], re.I) else 'Nasdaq'
    exchange = next((market for market in MARKETS if market.casefold() in listing[1].casefold()), venue)
    priced, price = form == PRICED, None
    if priced and (found := PRICE.search(cover)):
        price = money(found[1] or found[2])
    elif not priced and (found := PRICE_RANGE.search(cover)):
        price = f'{money(found[1])}-{money(found[2])}'
    folder = path.removesuffix('.txt').replace('-', '')
    document = re.search(r'<FILENAME>([\w.-]+)', raw)
    return {'id': f'sec-{int(cik)}', 'name': re.sub(r'\s*/\s*[A-Z]{2,3}\s*/?$', '', name[1].strip())[:250], 'symbol': symbol, 'aliases': [],
            'status': '已定價，掛牌狀態請查官方公告' if priced else '已申報，掛牌日待確認', 'exchange': exchange,
            'filedDate': day.isoformat(), 'listingDate': None, 'expectedPricingDate': None,
            'pricingDate': None, 'price': price, 'checkedAt': checked,
            'sourceUrl': ARCHIVES + (f'{folder}/{document[1]}' if document else path)}


class Edgar:
    def __init__(self, agent, *, get=None, sleep=time.sleep, clock=time.monotonic, throttle=None):
        self.agent = identified_agent(agent)
        self.throttle = throttle or (ArchivesThrottle.network() if get is None else ArchivesThrottle())
        self.live = get is None
        self.get = get or partial(self.throttle.requests_get, requests.Session().get)
        self.sleep, self.clock = sleep, clock
        self.deadline = clock() + TIME_BUDGET_SECONDS
        self.last = float('-inf')

    def out_of_time(self):
        return self.clock() >= self.deadline

    def read(self, path, *, limit=None):
        if self.throttle.active():
            raise SecIpoError('shared EDGAR cooldown active')
        self.sleep(max(0, REQUEST_GAP_SECONDS - (self.clock() - self.last)))
        self.last = self.clock()
        headers = {'User-Agent': self.agent, **({'Range': f'bytes=0-{limit}'} if limit else {})}
        try:
            response = self.get(ARCHIVES + path, headers=headers, timeout=20, allow_redirects=False)
        except HTTPError as exc:
            raise SecIpoError(f'EDGAR HTTP {exc.code}; source requested a wait') from None
        except (requests.RequestException, OSError, ValueError) as exc:
            raise SecIpoError(f'EDGAR {type(exc).__name__}') from None
        try:
            if response.status_code in (403, 429):
                self.throttle.record(response.headers)
            if response.status_code not in (200, 206):
                raise SecIpoError(f'EDGAR HTTP {response.status_code}')
            return response.content.decode('utf-8', 'replace')
        finally:
            if self.live:
                response.close()


def index_paths(edgar, first, last):
    """Published daily indexes in the window. The directory tells a holiday from a missing file."""
    found = {}
    quarters = {(day.year, (day.month - 1) // 3 + 1) for day in (first + timedelta(days=i) for i in range((last - first).days + 1))}
    for year, quarter in sorted(quarters):
        folder = f'edgar/daily-index/{year}/QTR{quarter}/'
        try:
            names = [item['name'] for item in json.loads(edgar.read(folder + 'index.json'))['directory']['item']]
        except (ValueError, KeyError, TypeError):
            raise SecIpoError('EDGAR index directory is unreadable') from None
        for name in names:
            match = re.fullmatch(r'(form|company)\.(\d{8})\.idx', name)
            if match and first <= (day := date.fromisoformat(match[2])) <= last and (day not in found or match[1] == 'form'):
                found[day] = folder + name
    return sorted(found.items())


def sec_ipos(through, now, *, edgar=None):
    """New rows and the CIKs of withdrawn registrations since `through`, and the last day read completely."""
    edgar = edgar or Edgar(configured_agent())
    last = now.astimezone(ZoneInfo('America/New_York')).date() - timedelta(days=1)
    first = last - timedelta(days=LOOKBACK_DAYS - 1)
    try:
        first = max(first, date.fromisoformat(through) + timedelta(days=1))
    except (TypeError, ValueError):
        through = None
    checked = now.replace(microsecond=0).isoformat()
    rows, withdrawn = [], set()
    if first > last:
        return rows, withdrawn, through
    for day, path in index_paths(edgar, first, last):
        entries = {match[3]: match for line in edgar.read(path).splitlines() if (match := ROW.search(line))}
        found, gone = [], set()
        for match in entries.values():
            form, cik, filing = match.groups()
            if form == WITHDRAWN:
                gone.add(str(int(cik)))
                continue
            if edgar.out_of_time():
                return rows, withdrawn, through  # The unfinished day is read again next time.
            row = ipo_row(edgar.read(filing, limit=COVER_BYTES), form, cik, filing, day, checked)
            if row:
                found.append(row)
        rows.extend(found)
        withdrawn |= gone
        through = day.isoformat()
    return rows, withdrawn, through
