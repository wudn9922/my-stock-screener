from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import build_mexc_equity_catalog as mexc

NOW = datetime(2026, 12, 19, 0, 20, tzinfo=timezone.utc)
ALKS = '/announcements/article/first-in-market-17827791540424'
ONDO_NOTICE = '/announcements/article/ondo-listing-17827791539999'
ADDRESS = '0x' + 'a1' * 20


def directory(field, symbols):
    body = '\n'.join(f'{ticker}|{"Alkermes Plc" if ticker == "ALKS" else ticker} - Ordinary Shares|N|N' for ticker in symbols + [
        f'{a}{b}{c}' for a in 'ABCDEFGHIJ' for b in 'ABCDEFGHIJ' for c in 'ABCDEFGHIJ'
    ])
    return f'{field}|Security Name|ETF|Test Issue\n{body}\nFile Creation Time: 1219202600:00||||'


def markets(now=NOW):
    listings = ['BTC', 'ETH', 'AAPLSTOCK', 'ALKSSTOCK', 'KINSUSSTOCK', 'ARGXSTOCK', 'BB']
    spot_names = ['BTC', 'ETH', 'AAPLON', 'NEWON', 'RANDOMON']
    spot = {'serverTime': int(now.timestamp() * 1000), 'symbols': [
        {'symbol': name + 'USDT', 'status': '1', 'baseAsset': name, 'quoteAsset': 'USDT',
         'contractAddress': '' if name == 'NEWON' else ADDRESS if name == 'RANDOMON' else '-'}
        for name in spot_names + [f'S{i}' for i in range(100)]
    ]}
    futures = {'success': True, 'code': 0, 'data': [
        {'symbol': name + '_USDT', 'baseCoin': name, 'quoteCoin': 'USDT', 'settleCoin': 'USDT',
         'futureType': 1, 'state': 0, 'id': i + 123, 'openingTime': 0}
        for i, name in enumerate(listings + [f'COIN{i}' for i in range(100)])
    ]}
    return spot, futures


def futures_article(ticker='ALKS', href='/futures/ALKSSTOCK_USDT', when='Dec 17, 2026, 12:00 (UTC)'):
    return f'''<h1>First in Market: MEXC to List {ticker} Stock Futures on Dec 17</h1>
      <h2>Futures Trading Details</h2><table>
      <tr><td>Trading Pair</td><td><a href="{href}">{ticker}USDT</a></td></tr>
      <tr><td>Listing Time</td><td>{when}</td></tr></table><h2>What Is {ticker}</h2>
      <div>{'Alkermes plc' if ticker == 'ALKS' else ticker}, engages in the sector.</div>'''


def spot_article(address=ADDRESS):
    return f'''<h1>MEXC to Launch Ondo Tokenized Stock Trading Pairs on Spot Markets</h1>
      <table><thead><tr><th>Trading Pair</th><th>Smart Contracts</th></tr></thead><tbody>
      <tr><td><a href="/exchange/NEWON_USDT">NEWON/USDT</a></td>
      <td><a href="https://etherscan.io/token/{address}">ERC-20</a></td></tr>
      </tbody></table>'''


def sources(now=NOW):
    spot, futures = markets(now)
    tokens = {'tokens': [
        {'chainId': 1, 'symbol': 'NEWon', 'address': ADDRESS, 'name': 'New (Ondo Tokenized)'},
        *[{'chainId': 1, 'symbol': f'S{i}on', 'address': f'0x{i:040x}', 'name': 'Test (Ondo Tokenized)'}
          for i in range(30)],
    ]}
    index = f'''<a href="{ALKS}">First in Market: MEXC to List ALKS Stock Futures on Dec 17</a>
      <a href="{ONDO_NOTICE}">MEXC to Launch Ondo Tokenized Stock Trading Pairs on Spot Markets</a>
      <a href="https://invalid.example{ALKS}">MEXC to List MAL Stock Futures on Dec 17</a>
      <a href="/announcements/article/notice-only-17827791540001">Irrelevant product notice</a>
      <a href="/announcements/article/notice-only-17827791540002">Irrelevant product notice</a>'''
    return {
        mexc.SPOT: json.dumps(spot), mexc.FUTURES: json.dumps(futures), mexc.ONDO: json.dumps(tokens),
        mexc.NYSE_NASDAQ + 'nasdaqlisted.txt': directory('Symbol', ['ALKS', 'NEW', 'OTHER', 'ARGX']),
        mexc.NYSE_NASDAQ + 'otherlisted.txt': directory('ACT Symbol', []),
        mexc.LISTINGS: index, mexc.LISTINGS + '?page=2': index,
        mexc.ORIGIN + ALKS: futures_article(), mexc.ORIGIN + ONDO_NOTICE: spot_article(),
    }


EMPTY = {'version': 1, 'rows': []}


class MexcCatalogueTest(unittest.TestCase):
    def test_only_exact_live_futures_and_issuer_verified_spot(self):
        data = mexc.build(sources().__getitem__, NOW, EMPTY)
        self.assertEqual(data['asOf'], '2026-12-19')
        self.assertEqual([(row['market'], row['pair'], row['symbol']) for row in data['rows']],
                         [('futures', 'ALKSSTOCK_USDT', 'ALKS'), ('spot', 'NEWON/USDT', 'NEW')])

    def test_pair_must_be_the_actual_href_not_a_display_guess_or_unsafe_url(self):
        self.assertIsNone(mexc.future_listing(futures_article(href='https://untrusted.example/futures/ALKSSTOCK_USDT'),
                                             'ALKS', NOW, 'Alkermes Plc - Ordinary Shares'))
        self.assertIsNone(mexc.future_listing(futures_article(when='Dec 20, 2026, 12:00 (UTC)'), 'ALKS', NOW, 'Alkermes Plc - Ordinary Shares'))
        self.assertIsNone(mexc.future_listing(futures_article().replace('ALKSUSDT</a>', 'OTHERUSDT</a>'), 'ALKS', NOW, 'Alkermes Plc - Ordinary Shares'))
        self.assertEqual(mexc.future_listing(futures_article(), 'ALKS', NOW, 'Alkermes Plc - Ordinary Shares'), 'ALKSSTOCK_USDT')

    def test_listing_ticker_without_same_issuer_or_share_class_is_not_enough(self):
        self.assertIsNone(mexc.future_listing(futures_article(), 'ALKS', NOW, 'Different Inc. - Common Stock'))
        self.assertIsNone(mexc.future_listing(futures_article(), 'ALKS', NOW, 'Alkermes plc - Depositary Shares'))

    def test_explicit_ambiguous_share_class_cannot_be_linked(self):
        inputs = sources()
        inputs[mexc.LISTINGS] = inputs[mexc.LISTINGS].replace('ALKS Stock', 'ARGX Stock')
        inputs[mexc.LISTINGS + '?page=2'] = inputs[mexc.LISTINGS]
        inputs[mexc.ORIGIN + ALKS] = futures_article('ARGX', '/futures/ARGXSTOCK_USDT')
        output = mexc.build(inputs.__getitem__, NOW, EMPTY)
        self.assertEqual([row['pair'] for row in output['rows']], ['NEWON/USDT'])

    def test_same_pair_duplicate_offline_or_recycled_cannot_inherit_stock_identity(self):
        old = mexc.build(sources().__getitem__, NOW, EMPTY)
        for mode in ['duplicate', 'offline', 'recycled']:
            with self.subTest(mode=mode):
                data = sources()
                payload = json.loads(data[mexc.FUTURES])
                row = next(row for row in payload['data'] if row['symbol'] == 'ALKSSTOCK_USDT')
                if mode == 'duplicate': payload['data'].append({**row, 'id': 999})
                if mode == 'offline': row['state'] = 3
                if mode == 'recycled': row['id'] = 995
                data[mexc.FUTURES] = json.dumps(payload)
                built = mexc.build(data.__getitem__, NOW, old)
                entry = next(row for row in built['rows'] if row['pair'] == 'ALKSSTOCK_USDT')
                self.assertIsNone(entry['symbol'])

    def test_prior_verified_pair_stays_usable_after_notice_scrolls_out(self):
        old = mexc.build(sources().__getitem__, NOW, EMPTY)
        data = sources()
        data[mexc.LISTINGS] = data[mexc.LISTINGS].replace('MEXC to List ALKS Stock Futures', 'Old ALKS listing')
        data[mexc.LISTINGS] = data[mexc.LISTINGS].replace('MEXC to Launch Ondo Tokenized', 'Old Ondo Tokenized')
        data[mexc.LISTINGS + '?page=2'] = data[mexc.LISTINGS]
        self.assertEqual(mexc.build(data.__getitem__, NOW, old), old)

    def test_issuer_contract_duplicates_or_bad_contract_cannot_guess_spot(self):
        for conflicting in [False, True]:
            with self.subTest(conflicting=conflicting):
                data = sources()
                if conflicting:
                    issuer = json.loads(data[mexc.ONDO])
                    issuer['tokens'].append({'chainId': 1, 'symbol': 'OTHERon', 'address': ADDRESS,
                                             'name': 'Other (Ondo Tokenized)'})
                    data[mexc.ONDO] = json.dumps(issuer)
                else:
                    data[mexc.ORIGIN + ONDO_NOTICE] = spot_article('0x' + '56' * 20)
                result = mexc.build(data.__getitem__, NOW, EMPTY)
                self.assertEqual([row['pair'] for row in result['rows']], ['ALKSSTOCK_USDT'])

    def test_underlying_ticker_reuse_and_all_retired_publish_tombstones(self):
        baseline = sources()
        old = mexc.build(baseline.__getitem__, NOW, EMPTY)
        baseline[mexc.NYSE_NASDAQ + 'nasdaqlisted.txt'] = baseline[
            mexc.NYSE_NASDAQ + 'nasdaqlisted.txt'].replace('Alkermes Plc', 'New issuer with reused ticker')
        issuer = json.loads(baseline[mexc.ONDO])
        del issuer['tokens'][0]
        baseline[mexc.ONDO] = json.dumps(issuer)
        result = mexc.build(baseline.__getitem__, NOW, old)
        self.assertEqual(len(result['rows']), 2)
        self.assertTrue(all(row['symbol'] is None for row in result['rows']))

    def test_transport_or_partial_source_preserves_previous_bytes(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / 'routes.json'
            with patch('sys.stdout', new_callable=StringIO):
                self.assertTrue(mexc.refresh(file, sources().__getitem__, NOW))
                before = file.read_bytes()
                def timeout(_):
                    raise TimeoutError('provider text should never be logged')
                self.assertFalse(mexc.refresh(file, timeout, NOW))
                self.assertEqual(file.read_bytes(), before)
                data = sources()
                data[mexc.SPOT] = '{"symbols":[]}'
                self.assertFalse(mexc.refresh(file, data.__getitem__, NOW))
                self.assertEqual(file.read_bytes(), before)

    def test_workflow_ticks_once_daily_and_publishes_only_its_owner(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / '.github/workflows/market-calendar.yml').read_text()
        body = workflow.split('  mexc-equity-catalog:\n', 1)[1].split('  notify-system-failure:', 1)[0]
        self.assertIn("cron: '20 0 * * *'", workflow)
        self.assertIn("github.event_name == 'schedule'", body)
        self.assertIn('needs.delivery-slot.outputs.skip', body)
        self.assertIn("steps.mexc.outputs.ready == 'true'", body)
        self.assertIn('generated_branch.py publish mexcEquityCatalog', body)
        owners = json.loads((root / '.github/generated-paths.json').read_text())['owners']
        self.assertEqual(owners['mexcEquityCatalog'], [mexc.PATH.as_posix()])
        self.assertEqual(sum(mexc.PATH.as_posix() in paths for paths in owners.values()), 1)
