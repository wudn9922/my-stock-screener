"""Append-only 2011/12 TW ROC GAAP sidecars. Never an input to IFRS series/valuation.

One public MOPS market-period per Taipei day (16 total). After the first sweep
of a venue, at most 40 anonymous FinMind calls/day (the roster takes weeks, not a year), even when one table is late.
Nothing here updates financials/*.json, growth.json or a valuation file.
"""
import argparse
import json
import math
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import build_fundamentals_tw as tw
from build_valuation_us import write_atomic
from finmind_client import request_url

MOPS = 'https://mopsov.twse.com.tw/mops/web/ajax_t51sb08'
DATASET = 'TaiwanStockFinancialStatements'
YEARS = (2011, 2012)
VENUES = {'sii': ('TW', '上市'), 'otc': ('TWO', '上櫃')}
# Annual facts first; later load the remaining issued quarterly YTD statements.
TABLES = [(m, y, q) for q in (4, 1, 2, 3) for y in YEARS for m in VENUES]
DAILY = {'mops': 1, 'finmind': 40}
QUERY_LIMIT = 5 * 1024 * 1024
TAIPEI = ZoneInfo('Asia/Taipei')
SYMBOL = re.compile(r'[1-9]\d{3}\.TW(?:O)?')
BASIS = 'ROC_GAAP'
PILOT = ['2330.TW', '2317.TW', '2882.TW', '1101.TW', '6505.TW']


def load(path):
    with path.open(encoding='utf-8') as f:
        return json.load(f)


def state_from(path, directory):
    if not path.exists():
        if directory.exists() and any(directory.glob('*.json')):
            raise ValueError('missing progress beside existing historical records')
        return {'version': 1, 'done': {}, 'attempts': {}, 'daily': {}}
    s = load(path)
    if s.get('version') != 1 or any(not isinstance(s.get(k), dict) for k in ('done', 'attempts', 'daily')):
        raise ValueError('invalid progress; nothing replaced')
    return s


def eligible_name(name):
    s = tw.normalise(name).upper()
    return bool(s) and not re.search(r'(?:^F[-－]|KY|[-－]DR|存託憑證)', s)


def roster(doc):
    f = doc['fields']
    sym, name = f.index('symbol'), f.index('name')
    return {r[sym]: tw.normalise(r[name]) for r in doc['markets']['TW']['rows']
            if isinstance(r, list) and len(r) > max(sym, name) and isinstance(r[sym], str)
            and SYMBOL.fullmatch(r[sym]) and isinstance(r[name], str) and eligible_name(r[name])}


def form(m, y, q):
    return {'encodeURIComponent': '1', 'step': '1', 'firstin': '1', 'off': '1',
            'TYPEK': m, 'year': str(y - 1911), 'season': f'{q:02}'}


def fm_url(sym):
    return request_url(DATASET, sym.split('.')[0], '2011-01-01', '2012-12-31')


def source(req):
    # No credentials and no redirect chains / implicit fallback requests.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    with urllib.request.build_opener(NoRedirect).open(req, timeout=25) as response:
        body = response.read(QUERY_LIMIT + 1)
        if len(body) > QUERY_LIMIT:
            raise ValueError('oversized response')
        return body


class FilingIdentity(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'input' and a.get('type', '').lower() == 'hidden' and a.get('name') in ('progName', 'Market', 'Q1V'):
            self.fields.setdefault(a['name'], set()).add(a.get('value'))


def mops_rows(body, market, year, quarter, names, minimum=200):
    text = tw.decode(body)
    # The same backend sometimes returns 200 and a blank/current period.
    # Check the visible title AND units, not a request echo or a script.
    identity = FilingIdentity()
    identity.feed(text)
    if identity.fields != {'progName': {'t51sb08'}, 'Market': {market}, 'Q1V': {f'{year - 1911}{quarter:02}'}}:
        raise ValueError('not the selected legacy filing')
    labels = tw.normalise(re.sub('<[^>]*>', '', text))
    title = f'{VENUES[market][1]}公司{year - 1911}年度第{"一二三四"[quarter - 1]}季資料'
    if title not in labels or '單位:新台幣仟元' not in labels.replace('：', ':'):
        raise ValueError('wrong market, year, quarter or unit')
    tables, _ = tw.mops_company_tables(text, minimum)
    result = {}
    for header, rows in tables:
        h = [tw.normalise(c) for c in header]
        if '公司名稱' not in h:
            raise ValueError('missing company identity')
        consolidated = '合併總損益歸屬予母公司股東' in h
        scope = 'consolidated-parent' if consolidated else 'individual'
        revenue = next((v for v in ('營業收入', '營業收入淨額', '淨收益', '收益') if v in h), None)
        income = ('合併總損益歸屬予母公司股東' if consolidated else
                  next((v for v in ('本期淨利(淨損)', '本期損益') if v in h), None))
        # Never silently label unqualified or after-tax EPS as *basic* EPS.
        eps = next((v for v in ('基本每股盈餘', '基本每股盈餘(元)') if v in h), None)
        if not (revenue or income or eps):
            continue
        for r in rows:
            code = tw.normalise(r[h.index('公司代號')])
            if not re.fullmatch(r'[1-9]\d{3}', code):
                continue  # includes repeated column headers
            if len(r) != len(h):
                raise ValueError('truncated issuer row')
            sym = code + '.' + VENUES[market][0]
            if sym not in names or tw.normalise(r[h.index('公司名稱')]) != names[sym]:
                continue  # never attach an ambiguous code/name to a current issuer
            def cell(label, factor=1, row=r, columns=h):
                if not label:
                    return None
                raw = row[columns.index(label)]
                v = tw.number(raw)
                if v is None and tw.normalise(raw) not in tw.MISSING_NUMBERS:
                    raise ValueError('invalid reported amount')
                return tw.compact(v * factor) if v is not None else None
            item = {'scope': scope, 'revenueLabel': revenue, 'incomeLabel': income,
                    'revenue': cell(revenue, 1000), 'netIncome': cell(income, 1000), 'epsBasic': cell(eps)}
            if sym in result and item != result[sym]:
                raise ValueError('conflicting issuer rows')
            if any(item[f] is not None for f in ('revenue', 'netIncome', 'epsBasic')):
                result[sym] = item
    if not result:
        raise ValueError('no verified issuer rows')
    return result


def matched_quarters(body, sym, filed):
    """Return provider's single-quarter rows, only when MOPS corroborates BOTH money fields.
    YTD differences verify money units/scope only. EPS is copied as-is, never calculated.
    """
    doc = json.loads(body)
    if doc.get('status') != 200 or str(doc.get('msg', '')).lower() != 'success' or not isinstance(doc.get('data'), list):
        raise ValueError('FinMind did not return a successful dataset')
    periods = {}
    for r in doc['data']:
        if r.get('stock_id') != sym.split('.')[0]:
            raise ValueError('wrong issuer')
        date = r['date']
        y, d = date[:4], date[5:]
        if y not in ('2011', '2012') or d not in ('03-31', '06-30', '09-30', '12-31'):
            raise ValueError('unexpected reporting period')
        k = f'{y}Q{("03-31", "06-30", "09-30", "12-31").index(d) + 1}'
        if k not in filed:
            continue
        m = filed[k]
        field = {('Revenue', m['revenueLabel']): 'revenue',
                 ('EPS', '基本每股盈餘'): 'epsBasic', ('EPS', '基本每股盈餘(元)'): 'epsBasic',
                 ('NetIncome', m['incomeLabel']) if m['scope'] == 'individual'
                 else ('TotalConsolidatedProfitForThePeriodBelongsParentCompany', m['incomeLabel']): 'netIncome'
                 }.get((r.get('type'), tw.normalise(r.get('origin_name'))))
        if not field:
            continue
        v = r.get('value')
        if type(v) not in (int, float) or not math.isfinite(v):
            raise ValueError('non-numeric provider value')
        row = periods.setdefault(k, {})
        if field in row:
            raise ValueError('duplicate provider metric')
        row[field] = tw.compact(v)
    out = {}
    for k, row in periods.items():
        m = filed[k]
        q = int(k[-1])
        prior = filed.get(k[:-1] + str(q - 1))
        fields = ('revenue', 'netIncome')
        if q > 1 and (not prior or any(m[f] != prior[f] for f in ('scope', 'revenueLabel', 'incomeLabel'))):
            continue
        if any(m[f] is None or (q > 1 and prior[f] is None) for f in fields):
            continue
        if not all(row.get(f) == m[f] - (prior[f] if q > 1 else 0) for f in fields):
            continue
        # Do not discard verified money because basic EPS is missing. When Q1
        # explicitly conflicts with the original, withhold the provider EPS.
        eps = row.get('epsBasic')
        out[k] = {**row, 'epsBasic': None if q == 1 and eps != m['epsBasic'] else eps}
    return out


def sidecar(path, sym, name):
    if not path.exists():
        return {'version': 1, 'symbol': sym, 'name': name, 'basis': BASIS, 'currency': 'TWD',
                'filedYtd': {}, 'providerQuarter': {}}
    d = load(path)
    if (d.get('version'), d.get('symbol'), d.get('basis'), d.get('currency'), d.get('name')) != (1, sym, BASIS, 'TWD', name):
        raise ValueError('historical identity mismatch')
    if not all(isinstance(d.get(f), dict) for f in ('filedYtd', 'providerQuarter')):
        raise ValueError('invalid historical envelope')
    return d


def append(directory, sym, name, field, values):
    path = directory / (sym + '.json')
    d = sidecar(path, sym, name)
    old = d[field]
    for key, item in values.items():
        if key in old and old[key] != item:
            raise ValueError('conflicting historical record; old value preserved')
    if any(k not in old for k in values):
        old.update(values)
        write_atomic(path, d)


def run(root, now=None, fetch=source, sleep=time.sleep):
    day = (now or datetime.now(TAIPEI)).astimezone(TAIPEI)
    if not 0 <= day.hour < 8:
        return  # MOPS off-peak only; no late delayed Actions.
    directory = root / 'docs/report/tw-legacy-income'
    path = root / '.cache/tw-legacy-income-progress.json'
    state = state_from(path, directory)
    names = roster(load(root / 'docs/report/universe.json'))
    if not names:
        raise ValueError('no eligible TW issuers')
    date = day.date().isoformat()
    if state['daily'].get('day') != date:
        state['daily'] = {'day': date, 'mops': 0, 'finmind': 0}
    def grant(provider, task):
        if state['daily'][provider] >= DAILY[provider]:
            return False
        state['daily'][provider] += 1
        state['attempts'][task] = state['attempts'].get(task, 0) + 1
        write_atomic(path, state)  # reserve before any HTTP, including failures
        return True
    def done(task, n):
        state['done'][task] = n
        write_atomic(path, state)
    def table_id(t):
        return '%s:%dQ%d' % t
    todo = [t for t in TABLES if table_id(t) not in state['done']]
    for m, y, q in sorted(todo, key=lambda t: state['attempts'].get(table_id(t), 0)):
        job = table_id((m, y, q))
        if not grant('mops', job):
            break
        try:
            req = urllib.request.Request(MOPS, data=urllib.parse.urlencode(form(m, y, q)).encode())
            result = mops_rows(fetch(req), m, y, q, names)
            for sym, v in result.items():
                append(directory, sym, names[sym], 'filedYtd', {f'{y}Q{q}': v})
            done(job, len(result))
        except (OSError, ValueError, tw.MopsTransportError) as exc:
            print(f'::warning::MOPS {job} retained ({type(exc).__name__}); progress saved')
        break
    # A single refused 2011 table must not strand already verified 2012 quarters.
    # Recheck once if another market-period becomes available; never refetch the
    # same completed symbol/coverage solely because another day has elapsed.
    coverage = {venue[0]: ','.join(table_id(t) for t in TABLES if t[0] == m and table_id(t) in state['done'])
                for m, venue in VENUES.items()
                if all(table_id(t) in state['attempts'] or table_id(t) in state['done'] for t in TABLES if t[0] == m)}
    candidates = [s for s in names if coverage.get(s.split('.')[-1])
                  and state['done'].get(s, {}).get('coverage') != coverage[s.split('.')[-1]]
                  and (directory / (s + '.json')).is_file()]
    for sym in sorted(candidates, key=lambda s: (state['attempts'].get(s, 0), PILOT.index(s) if s in PILOT else len(PILOT), s)):
        if not grant('finmind', sym):
            break
        try:
            sleep(8)  # anonymous single-issuer requests only, no retry within the run
            data = sidecar(directory / (sym + '.json'), sym, names[sym])
            items = matched_quarters(fetch(urllib.request.Request(fm_url(sym))), sym, data['filedYtd'])
            append(directory, sym, names[sym], 'providerQuarter', items)
            done(sym, {'quarters': len(items), 'coverage': coverage[sym.split('.')[-1]]})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f'::warning::FinMind {sym} retained ({type(exc).__name__}); no more requests today')
            state['daily']['finmind'] = DAILY['finmind']
            write_atomic(path, state)
            break


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[2])
    try:
        run(parser.parse_args().root)
    except (OSError, ValueError, KeyError, TypeError, tw.MopsTransportError) as exc:
        # This is an optional historical supplement. Expose the hold without
        # turning failure to read an old filing into a production LINE alert.
        print(f'::warning::Historical income backfill held ({type(exc).__name__}); inspect progress before resuming')
