"""Research only: returns of insider-buy signals by entry time, from Alpaca SIP minute bars.

Prints derived returns and spreads per event, never the licensed bars themselves.
"""
import csv, os, sys, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import requests

NY = ZoneInfo('America/New_York'); BASE = 'https://data.alpaca.markets/v2/stocks/'
HEAD = {'APCA-API-KEY-ID': os.environ.get('ALPACA_API_KEY_ID', ''), 'APCA-API-SECRET-KEY': os.environ.get('ALPACA_API_SECRET_KEY', '')}
GAP = 0.42                      # about 140 requests a minute; the plan allows 200 and atlas jobs share the key
S = requests.Session(); last = 0.0

def get(path, **params):
    global last
    for k in range(6):
        time.sleep(max(0, GAP - (time.monotonic() - last))); last = time.monotonic()
        try:
            r = S.get(BASE + path, params=params, headers=HEAD, timeout=40)
        except requests.RequestException:
            time.sleep(3); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(5 * (k + 1)); continue
        return r.json() if r.ok else {'error': r.status_code}
    return {'error': 'retries'}

utc = lambda d: d.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
at = lambda day, h, m=0: datetime.fromisoformat(day).replace(hour=h, minute=m, tzinfo=NY)
ts = lambda x: datetime.fromisoformat(x['t'].replace('Z', '+00:00')).astimezone(NY)
rth = lambda t: 570 <= t.hour * 60 + t.minute < 960

def bars(sym, start, end, asof, tf='1Min'):
    out = []; token = None
    while True:
        p = dict(timeframe=tf, start=utc(start), end=utc(end), adjustment='split', feed='sip', limit=10000, asof=asof)
        if token: p['page_token'] = token
        j = get(f'{sym}/bars', **p)
        if 'error' in j: return j['error']
        out += j.get('bars') or []; token = j.get('next_page_token')
        if not token: return out

def leave(B, t0, price, tp, sl, d2):
    """From the minute after t0: +tp or -sl in regular hours, otherwise the last regular price of d2."""
    px = None
    for t, b in B:
        if t <= t0 or not rth(t): continue
        if t.date().isoformat() > d2: break
        if sl and b['l'] <= price * (1 - sl): return min(b['o'], price * (1 - sl)) / price - 1
        if tp and b['h'] >= price * (1 + tp): return max(b['o'], price * (1 + tp)) / price - 1
        px = b['c']
    return None if px is None else px / price - 1

def quote(sym, when, asof):
    j = get(f'{sym}/quotes', start=utc(when - timedelta(minutes=30)), end=utc(when), feed='sip', limit=1, sort='desc', asof=asof)
    q = (j.get('quotes') or [None])[0]
    return None if not q or not q['ap'] or not q['bp'] or q['ap'] <= q['bp'] else (q['ap'] / q['bp'] - 1, (q['ap'] + q['bp']) / 2, q['ap'])

f = lambda v: '' if v is None else f'{v:.5f}'
NAMES = ['acc1', 'acc5', 'acc30', 'pre8', 'pre925', 'open', 'o1', 'o5', 'o15', 'o30', 'o60']

def main():
    part, parts = int(sys.argv[1]), int(sys.argv[2])
    rows = [r for i, r in enumerate(csv.DictReader(open(os.path.join(os.path.dirname(__file__), 'events.csv')))) if i % parts == part]
    print('HEAD,eid,sym,src,liq,dv,' + ','.join(f'{n}_{k}' for n in NAMES for k in ('px', 'lag', 'vol', 'r', 'x')) + ',c0,pc,osp,sp_acc,mid_acc,sp925,mid925,ask925')
    for r in rows:
        acc = datetime.fromisoformat(r['acc']).replace(tzinfo=NY); d1, d2 = r['d1'], r['d2']
        raw = bars(r['sym'], min(acc, at(r['d0'], 9, 30)) - timedelta(minutes=5), at(d2, 20), d1)
        if not isinstance(raw, list) or not raw:
            print(f"MISS,{r['eid']},{r['sym']},{r['src']},{raw if not isinstance(raw, list) else 'empty'}"); continue
        B = [(ts(b), b) for b in raw]; o = [(t, b) for t, b in B if rth(t) and t.date().isoformat() == d1]
        if not o: print(f"MISS,{r['eid']},{r['sym']},{r['src']},no-session"); continue
        dv = float('nan')
        if r['liq'] == '-1':
            h = bars(r['sym'], at(d1, 0) - timedelta(days=32), at(r['d0'], 20), d1, '1Day')
            if isinstance(h, list) and h: dv = sum(b['c'] * b['v'] for b in h) / len(h)
        want = {'acc1': (acc + timedelta(minutes=1), 30), 'acc5': (acc + timedelta(minutes=5), 30), 'acc30': (acc + timedelta(minutes=30), 30),
                'pre8': (at(d1, 8), 30), 'pre925': (at(d1, 9, 25), 5), 'open': (at(d1, 9, 30), 15), 'o1': (at(d1, 9, 31), 15), 'o5': (at(d1, 9, 35), 15),
                'o15': (at(d1, 9, 45), 15), 'o30': (at(d1, 10), 15), 'o60': (at(d1, 10, 30), 15)}
        out = []
        for n in NAMES:
            t, wait = want[n]; t = t.replace(second=0) + (timedelta(minutes=1) if t.second else timedelta(0))
            hit = next(((u, b) for u, b in B if u >= t), None)
            if hit is None or hit[0] >= t + timedelta(minutes=wait): out += [''] * 5; continue
            u, b = hit; px = b['o'] if n == 'open' else b.get('vw') or b['c']
            # the opening print is known before the rest of its own minute
            s = u - timedelta(minutes=1) if n == 'open' else u
            out += [f'{px / o[0][1]["o"] - 1:.5f}', str(int((u - t).total_seconds() // 60)), str(int(b['v'] * px)), f(leave(B, s, px, .05, .10, d2)), f(leave(B, s, px, 0, .10, d2))]
        z = [b['c'] for t, b in B if rth(t) and t.date().isoformat() == r['d0']]; c0 = z[-1] / o[0][1]['o'] - 1 if z else None
        prior = [b for t, b in B if t <= acc]; pc = prior[-1]['c'] / o[0][1]['o'] - 1 if prior else None
        osp = float(r['b']) / o[0][1]['o'] - 1 if r['src'] == 'y' else None
        qa = quote(r['sym'], acc + timedelta(minutes=1), d1) if not rth(acc) or True else None; qb = quote(r['sym'], at(d1, 9, 25), d1); op = o[0][1]['o']
        print(','.join(['EV', r['eid'], r['sym'], r['src'], r['liq'], '' if dv != dv else str(int(dv))] + out + [f(c0), f(pc), f(osp), f(qa and qa[0]), f(qa and qa[1] / op - 1), f(qb and qb[0]), f(qb and qb[1] / op - 1), f(qb and qb[2] / op - 1)]))
main()
