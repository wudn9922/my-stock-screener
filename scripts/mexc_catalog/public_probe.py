"""Read-only, geographically meaningful probes on the ordinary ubuntu PR runner."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from urllib.error import HTTPError

from lxml import html

from scripts import build_mexc_equity_catalog as c


def probe(entry):
    label, url, kind = entry
    try:
        raw = c.get(url)
        if kind in ('spot', 'futures'):
            doc = json.loads(raw)
            data = doc.get('symbols' if kind == 'spot' else 'data')
            names = {'BTCUSDT', 'ETHUSDT', 'AAPLONUSDT', 'ANTHROPIC_USDT', 'ALKSSTOCK_USDT', 'AAPLSTOCK_USDT'}
            keys = ('baseCoin', 'baseCoinName', 'symbol', 'baseAsset', 'status', 'state', 'futureType', 'id',
                    'preMarket', 'openingTime', 'displayNameEn', 'conceptPlate', 'contractAddress')
            sample = [{k: row[k] for k in keys if k in row} for row in data or []
                      if isinstance(row, dict) and row.get('symbol') in names]
            print(f'{label}: HTTP 200; rows={len(data or [])}; sample={json.dumps(sample, ensure_ascii=True)[:2500]}', flush=True)
            result = c.markets(doc, kind, datetime.now(timezone.utc))
            detail = f'{len(result[0])} active USDT pairs'
        elif kind == 'issuer':
            detail = f'{len(c.issuer_tokens(json.loads(raw)))} verified token addresses'
        elif kind == 'listings':
            detail = f'{len(c.listing_links(raw))} candidate links'
        elif kind == 'directory':
            listed = c.listed_us(raw, 'Symbol' if 'nasdaqlisted' in url else 'ACT Symbol')
            detail = f'{len(listed)} listed; ANT={listed.get("ANT", "-")}; ALKS={listed.get("ALKS", "-")}'
        else:
            doc = html.fromstring(raw)
            titles = [' '.join(el.text_content().split())[:50] for el in doc.xpath('//h1')][:3]
            detail = f'public product headings={titles!r}'
        return f'{label}: accepted; {detail}'
    except c.InvalidSource as exc:  # Only developer-authored structural messages.
        return f'{label}: rejected; {exc}'
    except HTTPError as exc:
        return f'{label}: unavailable; HTTP {int(exc.code)}'
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
        return f'{label}: unavailable; {type(exc).__name__}'


if __name__ == '__main__':
    items = [
        ('MEXC spot', c.SPOT, 'spot'), ('MEXC contract/detail/country', c.FUTURES + '/country', 'futures'),
        ('MEXC contract/detail', 'https://api.mexc.com/api/v1/contract/detail', 'futures'),
        ('MEXC announcements', c.LISTINGS, 'listings'), ('Ondo issuer', c.ONDO, 'issuer'),
        ('Nasdaq market', c.NYSE_NASDAQ + 'nasdaqlisted.txt', 'directory'),
        ('Nasdaq other exchanges', c.NYSE_NASDAQ + 'otherlisted.txt', 'directory'),
        ('MEXC public ANT product', c.ORIGIN + '/futures/ANTHROPIC_USDT', 'product'),
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for message in pool.map(probe, items):
            print(message, flush=True)
