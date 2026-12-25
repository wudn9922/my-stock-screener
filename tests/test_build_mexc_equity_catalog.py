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
        mexc.TICKERS: '{}',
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

    def test_two_responsive_copies_agree_and_new_nyse_stock_is_not_a_different_class(self):
        # 2026-12-17 ALKS and 12-18 WOLF announcements render the same article twice
        # (desktop/mobile). Nasdaq Trader's actual WOLF row ends in "Common Stock New".
        for ticker, name, issuer in [
                ('ALKS', 'Alkermes plc - Ordinary Shares', 'Alkermes plc'),
                ('WOLF', 'Wolfspeed, Inc. Common Stock New', 'Wolfspeed, Inc.')]:
            with self.subTest(ticker=ticker):
                href = '/futures/' + ticker + 'STOCK_USDT'
                single = futures_article(ticker, href).replace(
                    ('Alkermes plc' if ticker == 'ALKS' else ticker) + ', engages',
                    issuer + ', a company, engages')
                raw = single * 2
                self.assertEqual(mexc.future_listing(raw, ticker, NOW, name), href.rsplit('/', 1)[1])
                self.assertIsNone(mexc.future_listing(single + single.replace(issuer, 'Different company'),
                                                        ticker, NOW, name))
                self.assertIsNone(mexc.future_listing(single + single.replace(href, '/futures/OTHER_USDT'),
                                                        ticker, NOW, name))
                self.assertIsNone(mexc.future_listing(raw, ticker, NOW, 'Example Depositary Shares'))
                self.assertIsNone(mexc.future_listing(raw, ticker, NOW, issuer + ' Class A Common Stock'))

    def test_multi_stock_headline_prioritizes_verified_product_but_is_not_identity_evidence(self):
        # ATI/KRE (2026-12-14) has a multi-column table and no single-stock issuer heading.
        # A group headline alone must not route either instrument; test with 2 product slots.
        inputs = sources()
        group = '/announcements/article/first-in-market-17827791540341'
        for url in (mexc.LISTINGS, mexc.LISTINGS + '?page=2'):
            inputs[url] = inputs[url].replace('First in Market: MEXC to List ALKS Stock Futures on Dec 17',
                'First in Market: MEXC to List ATI and KRE Stock Futures on Dec 14').replace(ALKS, group)
        contracts = json.loads(inputs[mexc.FUTURES])
        for idx, (ticker, pair, issuer) in enumerate([
                ('ATI', 'ATISTOCK', 'ATI Inc.'), ('KRE', 'KRE', 'Wrong issuer'),
                ('ZZZ', 'ZZZSTOCK', 'Another issuer')]):
            contracts['data'].append({'symbol': pair+'_USDT', 'baseCoin': pair, 'baseCoinName': ticker,
                'displayNameEn': ticker+'_USDT PERPETUAL', 'state': 0, 'futureType': 1, 'id': 41230+idx,
                'quoteCoin': 'USDT', 'settleCoin': 'USDT', 'conceptPlate': ['mc-trade-zone-Stock','mc-trade-zone-usstocks']})
            inputs[mexc.ORIGIN+'/futures/'+pair+'_USDT'] = '<h1>'+ticker+'USDT Perpetual '+issuer+'</h1>'
        inputs[mexc.FUTURES] = json.dumps(contracts)
        inputs[mexc.NYSE_NASDAQ+'otherlisted.txt'] += '\nATI|ATI Inc. Common Stock|N|N\nKRE|State Street SPDR S&P Regional Banking ETF|Y|N\nZZZ|Unrelated Inc. Common Stock|N|N'
        selected = []
        def get(url):
            if '/futures/' in url:
                selected.append(url.rsplit('/', 1)[1])
            return inputs[url]
        with patch.object(mexc, 'MAX_PRODUCTS', 2):
            built = mexc.build(get, NOW, EMPTY)
        # ATISTOCK names its ticker in the live contract itself; only the bare KRE needs its product page.
        self.assertEqual(selected, ['KRE_USDT'])
        self.assertEqual({r['pair']:r['symbol'] for r in built['rows'] if r['market']=='futures'},
                         {'ATISTOCK_USDT':'ATI', 'ZZZSTOCK_USDT':'ZZZ'})

    def test_every_live_stock_contract_named_after_a_listed_ticker_is_linked_at_once(self):
        # TSTOCK_USDT (AT&T) opened the crypto chart for weeks: 12 product pages a day never reached it.
        inputs = sources()
        contracts = json.loads(inputs[mexc.FUTURES])
        tags = ['mc-trade-zone-Stock', 'mc-trade-zone-usstocks']
        def contract(pair, name, number, **change):
            return {'symbol': pair + '_USDT', 'baseCoin': pair, 'baseCoinName': name, 'displayNameEn': name + '_USDT PERPETUAL',
                    'state': 0, 'futureType': 1, 'id': number, 'quoteCoin': 'USDT', 'settleCoin': 'USDT',
                    'conceptPlate': tags, 'contractSize': 0.1, **change}
        contracts['data'] += [contract(f'S{chr(65 + i // 26)}{chr(65 + i % 26)}STOCK', f'S{chr(65 + i // 26)}{chr(65 + i % 26)}', 50000 + i)
                              for i in range(40)]
        contracts['data'] += [contract('TSTOCK', 'T', 60001, contractSize=1e-05), contract('NOTUSSTOCK', 'NOTUS', 60002),
                              contract('NEWSTOCK', 'NEW', 60003, conceptPlate=['mc-trade-zone-Meme']),
                              contract('OTHERSTOCK', 'NEW', 60004)]
        next(row for row in contracts['data'] if row['symbol'] == 'ARGXSTOCK_USDT').update(contract('ARGXSTOCK', 'ARGX', 128))
        inputs[mexc.FUTURES] = json.dumps(contracts)
        inputs[mexc.ORIGIN + '/futures/OTHERSTOCK_USDT'] = '<h1>NEWUSDT Perpetual Another company</h1>'
        inputs[mexc.NYSE_NASDAQ + 'otherlisted.txt'] += '\nT|AT&T Inc.|N|N' + ''.join(
            f'\nS{chr(65 + i // 26)}{chr(65 + i % 26)}|Issuer {i} Class A Common Stock|N|N' for i in range(40))
        built = mexc.build(lambda url: inputs[url], NOW, EMPTY)
        linked = {row['pair']: row['symbol'] for row in built['rows'] if row['market'] == 'futures'}
        self.assertEqual(linked['TSTOCK_USDT'], 'T')
        self.assertEqual(len(linked), 42)  # 40 + AT&T + the announced ALKS, all on the first day
        self.assertEqual(set(linked) & {'NOTUSSTOCK_USDT', 'NEWSTOCK_USDT', 'OTHERSTOCK_USDT', 'ARGXSTOCK_USDT'}, set())
        self.assertEqual((built['contractSizes']['TSTOCK_USDT'], built['contractSizes']['SAASTOCK_USDT']), ('0.00001', '0.1'))
        # A day without the contract list keeps the last sizes.
        inputs[mexc.FUTURES] = '{}'
        self.assertEqual(mexc.build(lambda url: inputs[url], NOW, built)['contractSizes'], built['contractSizes'])

    @staticmethod
    def priced(contracts, quotes, now=NOW):
        """Sources plus stock-tagged contracts {pair: (base name, fair price)} and US quotes {ticker: (price, overrides)}."""
        inputs = sources(now)
        doc = json.loads(inputs[mexc.FUTURES])
        doc['data'] = [row for row in doc['data'] if row['symbol'] not in contracts]
        for index, (pair, (name, _)) in enumerate(contracts.items()):
            doc['data'].append({
                'symbol': pair, 'baseCoin': pair[:-5], 'baseCoinName': name, 'displayNameEn': name + '_USDT PERPETUAL',
                'state': 0, 'futureType': 1, 'id': 70000 + index, 'quoteCoin': 'USDT', 'settleCoin': 'USDT',
                'conceptPlate': ['mc-trade-zone-Stock', 'mc-trade-zone-tradfi', 'mc-trade-zone-usstocks']})
        inputs[mexc.FUTURES] = json.dumps(doc)
        inputs[mexc.TICKERS] = json.dumps({'success': True, 'code': 0, 'data': [
            {'symbol': pair, 'fairPrice': price} for pair, (_, price) in contracts.items()
        ] + [{'symbol': f'COIN{i}_USDT', 'fairPrice': '0.05'} for i in range(100)]})
        inputs[mexc.NYSE_NASDAQ + 'otherlisted.txt'] += ''.join('\n' + row for row in (
            'BB|BlackBerry Limited Common Stock|N|N', 'BRK.B|Berkshire Hathaway Inc. New Common Stock|N|N',
            'KRE|State Street SPDR S&P Regional Banking ETF|Y|N', 'GLD|SPDR Gold Trust|Y|N'))
        # Reduced from a live response of 2026-12-25: one response per symbol, order not kept.
        spark = json.dumps({'spark': {'error': None, 'result': [{'symbol': ticker, 'response': [{'meta': {
            'symbol': ticker, 'currency': 'USD', 'instrumentType': 'ETF', 'regularMarketTime': int(now.timestamp()) - 12000,
            'regularMarketPrice': price, **change}}]} for ticker, (price, change) in reversed(quotes.items())]}})

        def get(url):
            if url.startswith(mexc.QUOTES):
                asked = url.removeprefix(mexc.QUOTES).split(',')
                assert len(asked) <= 20
                return spark
            return '<h1>No such product</h1>' if '/futures/' in url and url not in inputs else inputs[url]
        return inputs, get

    def futures_of(self, get, previous=EMPTY, now=NOW):
        with patch('sys.stdout', new_callable=StringIO):
            built = mexc.build(get, now, previous)
        return {row['pair']: row['symbol'] for row in built['rows'] if row['market'] == 'futures'}, built

    def test_bare_identifiers_link_on_the_first_day_by_price_and_a_coin_with_the_same_letters_never_does(self):
        contracts = {'KRE_USDT': ('KRE', '61.6'), 'GLD_USDT': ('GLD', 331), 'BB_USDT': ('BB', '0.05'),
                     'BLACKBERRY_USDT': ('BB', '13.1'), 'NEW_USDT': ('NEW', '8'), 'OTHER_USDT': ('OTHER', None)}
        quotes = {'KRE': (61.54, {}), 'GLD': (332.44, {}), 'BB': (13.06, {}), 'NEW': (8, {'currency': 'EUR'}), 'OTHER': (5, {})}
        inputs, get = self.priced(contracts, quotes)
        linked, built = self.futures_of(get)
        self.assertEqual(linked, {'ALKSSTOCK_USDT': 'ALKS', 'KRE_USDT': 'KRE', 'GLD_USDT': 'GLD', 'BLACKBERRY_USDT': 'BB'})
        # Gaps are published; pairs the page links from its own lists (none here) and coins are not.
        self.assertEqual([row['pair'] for row in built['unlinked']], ['BB_USDT', 'NEW_USDT', 'OTHER_USDT'])
        self.assertEqual(built['unlinked'][0]['name'], 'BB')
        # The same price without the exchange's stock tags is still a coin.
        doc = json.loads(inputs[mexc.FUTURES])
        for row in doc['data']:
            row.pop('conceptPlate', None)
        inputs[mexc.FUTURES] = json.dumps(doc)
        untagged, built = self.futures_of(get)
        self.assertEqual((untagged, built['unlinked']), ({'ALKSSTOCK_USDT': 'ALKS'}, []))

    def tagged(self, contracts, quotes, tags):
        """priced(), with each contract's own market tags and the Taiwan directories."""
        inputs, get = self.priced(contracts, quotes)
        doc = json.loads(inputs[mexc.FUTURES])
        for row in doc['data']:
            if row['symbol'] in tags:
                row['conceptPlate'] = ['mc-trade-zone-' + tag for tag in tags[row['symbol']].split()]
        inputs[mexc.FUTURES] = json.dumps(doc)
        for _, url, code, name, _ in mexc.TAIWAN:
            inputs[url] = json.dumps([{code: str(5000 + i), name: f'Company {i}'} for i in range(600)] + (
                [{code: '2454', name: 'MediaTek'}, {code: '2330', name: 'TSMC'}] if 'twse' in url else [{code: '6488', name: 'GWC'}]))
        return inputs, get

    def test_contracts_mexc_names_after_themselves_and_funds_without_a_country_tag_are_linked(self):
        # Live fields of 2026-12-25: CATSTOCK's base name is CATSTOCK, not CAT; ETFs carry no US tag.
        us, fund = 'Stock tradfi usstocks', 'ETF Stock stockindex tradfi'
        contracts = {'CATSTOCK_USDT': ('CATSTOCK', '588.59'), 'FSTOCK_USDT': ('FSTOCK', None), 'CSTOCK_USDT': ('CSTOCK', '5'),
                     'SOXL_USDT': ('SOXL', '38.17'), 'BOTSTOCK_USDT': ('BOT', '24.54'), 'EWT_USDT': ('EWT', None),
                     'HANMISTOCK_USDT': ('HANMI', '90')}
        quotes = {'CAT': (588.78, {}), 'C': (112.22, {}), 'SOXL': (38.77, {}), 'BOT': (24.67, {}), 'EWT': (90, {})}
        tags = dict.fromkeys(contracts, us) | dict.fromkeys(('SOXL_USDT', 'BOTSTOCK_USDT', 'EWT_USDT'), fund)
        inputs, get = self.tagged(contracts, quotes, tags)
        inputs[mexc.NYSE_NASDAQ + 'otherlisted.txt'] += ''.join(
            f'\n{ticker}|{ticker} Holdings Common Stock|N|N' for ticker in ('CAT', 'F', 'C', 'SOXL', 'BOT', 'EWT'))
        linked, built = self.futures_of(get)
        # Without a price only MEXC's own US-stock tag and contract id decide; a fund or a contrary price never links.
        self.assertEqual(linked, {'ALKSSTOCK_USDT': 'ALKS', 'CATSTOCK_USDT': 'CAT', 'FSTOCK_USDT': 'F',
                                  'SOXL_USDT': 'SOXL', 'BOTSTOCK_USDT': 'BOT'})
        self.assertEqual([row['pair'] for row in built['unlinked']], ['CSTOCK_USDT', 'EWT_USDT', 'HANMISTOCK_USDT'])
        # The next day needs no price at all.
        inputs[mexc.TICKERS] = '{}'
        self.assertEqual(self.futures_of(get, built)[0]['SOXL_USDT'], 'SOXL')

    def test_taiwan_contracts_link_by_registered_english_name_and_local_price(self):
        contracts = {'MTKSTOCK_USDT': ('MEDIATEK', '106.95'), 'GWCSTOCK_USDT': ('GWC', '12'), 'TWSTOCK_USDT': ('TSMC', '324')}
        local = {'currency': 'TWD', 'instrumentType': 'EQUITY'}
        quotes = {'2454.TW': (3515, local), '6488.TWO': (398, local), '2330.TW': (2120, local),
                  'TWD=X': (32.984, {'currency': 'TWD', 'instrumentType': 'CURRENCY'})}
        inputs, get = self.tagged(contracts, quotes, dict.fromkeys(contracts, 'Stock tradfi twstocks'))
        linked, built = self.futures_of(get)
        # 324 is the US ADR's price (five shares), not TSMC's Taiwan share.
        self.assertEqual(linked, {'ALKSSTOCK_USDT': 'ALKS', 'MTKSTOCK_USDT': '2454.TW', 'GWCSTOCK_USDT': '6488.TWO'})
        # A day without prices or without the Taiwan lists keeps the links.
        for gone in ((mexc.TICKERS,), tuple(source[1] for source in mexc.TAIWAN)):
            with self.subTest(gone=gone):
                later = self.futures_of(lambda url, down=gone: '{}' if url in down else get(url), built)
                self.assertEqual({pair: later[0][pair] for pair in ('MTKSTOCK_USDT', 'GWCSTOCK_USDT')},
                                 {'MTKSTOCK_USDT': '2454.TW', 'GWCSTOCK_USDT': '6488.TWO'})

    def test_old_quotes_wrong_types_and_outages_are_no_price_evidence(self):
        for change in ({'regularMarketTime': int(NOW.timestamp()) - 6 * 86400}, {'instrumentType': 'CRYPTOCURRENCY'},
                       {'symbol': 'GLD'}, {'regularMarketPrice': 'NaN'}, {'regularMarketPrice': 66}):
            with self.subTest(change=change):
                _, get = self.priced({'KRE_USDT': ('KRE', '61.6')}, {'KRE': (61.54, change)})
                self.assertNotIn('KRE_USDT', self.futures_of(get)[0])
        _, get = self.priced({'KRE_USDT': ('KRE', '61.6')}, {'KRE': (61.54, {})})
        def blocked(url):
            if url.startswith(mexc.QUOTES):
                raise TimeoutError('provider text should never be logged')
            return get(url)
        linked, built = self.futures_of(blocked)
        self.assertNotIn('KRE_USDT', linked)
        self.assertEqual(built['sourcesHeld']['us-prices'], 'request timed out')

    def test_argx_links_only_at_the_nasdaq_dollar_price_and_stays_linked(self):
        # 2026-12-24 closes: USD 1,157.28 on Nasdaq, EUR 1,088.50 in Brussels.
        for price, expected in (('1159', 'ARGX'), ('1088.5', None), (None, None)):
            with self.subTest(price=price):
                _, get = self.priced({'ARGXSTOCK_USDT': ('ARGX', price)}, {'ARGX': (1157.28, {})})
                linked, built = self.futures_of(get)
                self.assertEqual(linked.get('ARGXSTOCK_USDT'), expected)
                self.assertEqual([row['pair'] for row in built['unlinked']], [] if expected else ['ARGXSTOCK_USDT'])
                if expected:
                    _, later = self.priced({'ARGXSTOCK_USDT': ('ARGX', '900')}, {'ARGX': (1157.28, {})})
                    self.assertEqual(self.futures_of(later, built)[0]['ARGXSTOCK_USDT'], 'ARGX')

    def test_an_issuer_that_only_changes_its_listed_name_keeps_its_charts(self):
        # Without fresh proof the old name tombstoned the pair, and the exchange chart opened from then on.
        _, get = self.priced({'BRKBSTOCK_USDT': ('BRKB', '590')}, {'BRK-B': (587.84, {})})
        linked, built = self.futures_of(get)
        self.assertEqual(linked['BRKBSTOCK_USDT'], 'BRK-B')
        def renamed(url):
            raw = get(url)
            return raw.replace('Berkshire Hathaway Inc. New', 'Berkshire Hathaway Inc.').replace(
                'NEW|NEW - Ordinary Shares', 'NEW|New Holdings - Ordinary Shares') if mexc.NYSE_NASDAQ in url else raw
        again, rebuilt = self.futures_of(renamed, built)
        self.assertEqual(again['BRKBSTOCK_USDT'], 'BRK-B')
        self.assertEqual({row['pair']: row['symbol'] for row in rebuilt['rows'] if row['market'] == 'spot'}, {'NEWON/USDT': 'NEW'})
        # A different price means the ticker may now belong to another company.
        def reused(url):
            return renamed(url).replace('587.84', '12')
        self.assertIsNone(self.futures_of(reused, built)[0]['BRKBSTOCK_USDT'])
        self.assertEqual(self.futures_of(renamed, self.futures_of(reused, built)[1])[0]['BRKBSTOCK_USDT'], 'BRK-B')

    def test_gaps_leave_out_the_page_lists_and_survive_an_outage(self):
        known = mexc.client_links()
        self.assertTrue({'TESLA_USDT', 'KINSUSSTOCK_USDT', 'US30_USDT', 'XAU_USDT', 'BTC_USDT'} <= known)
        self.assertFalse({'ARGXSTOCK_USDT', 'BB_USDT', 'ETH_USDT', 'AAPLON_USDT'} & known)
        _, get = self.priced({'KINSUSSTOCK_USDT': ('KINSUS', '1'), 'XAU_USDT': ('XAU', '1'),
                              'BABAHKSTOCK_USDT': ('BABA<script>', '1')}, {})
        built = self.futures_of(get)[1]
        self.assertEqual(built['unlinked'], [{'pair': 'BABAHKSTOCK_USDT', 'name': None, 'tags': [
            'mc-trade-zone-Stock', 'mc-trade-zone-tradfi', 'mc-trade-zone-usstocks']}])
        for source in (mexc.FUTURES, mexc.NYSE_NASDAQ + 'otherlisted.txt'):
            held = self.futures_of(lambda url, down=source: '{}' if url == down else get(url), built)[1]
            self.assertEqual(held['unlinked'], built['unlinked'])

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
                self.assertNotIn('exchangeOnly', entry)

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
        alks = next(row for row in result['rows'] if row['pair'] == 'ALKSSTOCK_USDT')
        self.assertIs(alks['exchangeOnly'], True)  # same active ID, disproven underlying
        payload = json.loads(baseline[mexc.FUTURES])
        next(row for row in payload['data'] if row['symbol'] == 'ALKSSTOCK_USDT')['state'] = 3
        baseline[mexc.FUTURES] = json.dumps(payload)
        disabled = mexc.build(baseline.__getitem__, NOW, result)
        self.assertNotIn('exchangeOnly', next(row for row in disabled['rows'] if row['pair'] == alks['pair']))


    def test_all_sources_outage_preserves_previous_bytes_and_partial_valid_sources_can_publish(self):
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
                self.assertTrue(mexc.refresh(file, data.__getitem__, NOW))
                after = json.loads(file.read_text())
                self.assertEqual(after['rows'], json.loads(before)['rows'])
                self.assertEqual(after['partitions']['spot'], {'asOf': '2026-12-19', 'status': 'held', 'oldestRetained': '2026-12-19'})
                self.assertEqual(after['partitions']['futures']['status'], 'updated')
                self.assertEqual(after['sourcesHeld']['mexc-spot'], 'spot catalogue timestamp unavailable or stale')

    def test_runner_fixture_independent_product_address_and_positive_evidence(self):
        proof = json.loads((Path(__file__).parent / 'fixtures/mexc-equity/public-runner-2026-12-20.json').read_text())
        def make():
            data = sources()
            future = json.loads(data[mexc.FUTURES])
            future['data'].append(proof['contract'])
            data[mexc.FUTURES] = json.dumps(future)
            spot = json.loads(data[mexc.SPOT])
            next(row for row in spot['symbols'] if row['symbol'] == 'AAPLONUSDT')['contractAddress'] = proof['spotAddress']
            data[mexc.SPOT] = json.dumps(spot)
            issuer = json.loads(data[mexc.ONDO])
            issuer['tokens'].append(dict(chainId=1, symbol='AAPLon', address=proof['spotAddress'],
                                         name='Apple (Ondo Tokenized)'))
            data[mexc.ONDO] = json.dumps(issuer)
            data[mexc.NYSE_NASDAQ + 'nasdaqlisted.txt'] += '\nANT|' + proof['listed'] + '|N|N\nAAPL|Apple Inc. - Common Stock|N|N'
            data[mexc.ORIGIN + '/futures/ANTHROPIC_USDT'] = '<h1>' + proof['heading'] + '</h1>'
            return data
        for mode in ('all-ok', 'announcements-blocked', 'ondo-down', 'wrong-company', 'wrong-ticker', 'ambiguous-class'):
            with self.subTest(mode=mode):
                data = make()
                if mode == 'announcements-blocked':
                    for url in (mexc.LISTINGS, mexc.LISTINGS + '?page=2'):
                        data[url] = '<html><title>Just a moment...</title></html>'
                if mode == 'ondo-down':
                    data[mexc.ONDO] = 'untrusted error details'
                if mode == 'wrong-company':
                    data[mexc.ORIGIN + '/futures/ANTHROPIC_USDT'] = '<h1>ANTUSDTPerpetualAnt Group</h1>'
                if mode == 'wrong-ticker':
                    data[mexc.ORIGIN + '/futures/ANTHROPIC_USDT'] = '<h1>AAAUSDTPerpetualAnthropic</h1>'
                if mode == 'ambiguous-class':
                    data[mexc.NYSE_NASDAQ + 'nasdaqlisted.txt'] += '\nANTB|Anthropic, PBC - Class B Common Stock|N|N'
                built = mexc.build(data.__getitem__, NOW, EMPTY)
                pairs = {row['pair']: row['symbol'] for row in built['rows']}
                self.assertEqual(pairs.get('ANTHROPIC_USDT'), None if mode in (
                    'wrong-company', 'wrong-ticker', 'ambiguous-class') else 'ANT')
                self.assertEqual(pairs.get('AAPLON/USDT'), None if mode == 'ondo-down' else 'AAPL')
                if mode == 'announcements-blocked':
                    self.assertIn('incomplete stock announcements index', built['sourcesHeld'].values())
                self.assertNotIn('untrusted', str(built['sourcesHeld']))
        self.assertEqual(mexc.safe_reason(TimeoutError('secret in exception')), 'request timed out')

    def test_otherlisted_ordinary_share_product_survives_an_unavailable_news_index(self):
        # Real Nasdaq Trader otherlisted format. The feed's ticker alone must not
        # authorize either a different issuer or a depositary/preferred share.
        data = sources()
        for url in (mexc.LISTINGS, mexc.LISTINGS + '?page=2'):
            data[url] = '<html><title>Just a moment...</title></html>'
        row = json.loads(data[mexc.FUTURES])
        row['data'].append({'symbol': 'AXRSTOCK_USDT', 'baseCoin': 'AXRSTOCK', 'baseCoinName': 'AXR',
                            'displayNameEn': 'AXR_USDT PERPETUAL', 'state': 0, 'futureType': 1, 'id': 700002,
                            'quoteCoin': 'USDT', 'settleCoin': 'USDT', 'openingTime': 0,
                            'conceptPlate': ['mc-trade-zone-Stock', 'mc-trade-zone-usstocks']})
        data[mexc.FUTURES] = json.dumps(row)
        data[mexc.NYSE_NASDAQ + 'otherlisted.txt'] += '\nAXR|AMREP Corporation Common Stock|N|N'
        product = mexc.ORIGIN + '/futures/AXRSTOCK_USDT'
        data[product] = '<h1>AXRUSDTPerpetualAMREP Corporation</h1>'
        result = mexc.build(data.__getitem__, NOW, EMPTY)
        self.assertEqual([(r['pair'], r['symbol']) for r in result['rows']], [('AXRSTOCK_USDT', 'AXR')])
        self.assertTrue(result['sourcesHeld']['announcements-1'])
        self.assertFalse(mexc.product_equity('<h1>AXRUSDTPerpetualAMREP Corporation</h1>', 'AXR',
                                            'AMREP Depositary Shares representing two Common Shares'))
        self.assertFalse(mexc.product_equity('<h1>AXRUSDTPerpetualDifferent Company</h1>', 'AXR',
                                            'AMREP Corporation Common Stock'))

    def test_partial_directory_retains_verified_time_per_row_not_just_per_market(self):
        from datetime import timedelta
        old = mexc.build(sources().__getitem__, NOW, EMPTY)
        evidence = old['rows'][0]
        old['rows'].append({**evidence, 'stock': 'OTHER', 'symbol': 'OTHER', 'security': 'other ordinary shares',
                            'pair': 'BB_USDT', 'identity': '129'})
        later = NOW + timedelta(days=3)
        data = sources(later)
        data[mexc.NYSE_NASDAQ + 'nasdaqlisted.txt'] = data[mexc.NYSE_NASDAQ + 'nasdaqlisted.txt'].replace(
            'OTHER|OTHER - Ordinary Shares|N|N','')
        data[mexc.NYSE_NASDAQ + 'otherlisted.txt'] = 'unavailable'
        result = mexc.build(data.__getitem__, later, old)
        dates = {r['pair']: r['verifiedAt'] for r in result['rows']}
        self.assertEqual(dates['BB_USDT'], '2026-12-19')
        self.assertEqual(dates['ALKSSTOCK_USDT'], '2026-12-22')
        self.assertEqual(result['partitions']['futures'],
                         {'status': 'partial', 'asOf': '2026-12-22', 'oldestRetained': '2026-12-19'})

    def test_retention_rejects_invalid_row_verification_receipts_without_replacing_file(self):
        import copy
        baseline = mexc.build(sources().__getitem__, NOW, EMPTY)
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / 'routes.json'
            for field, value in [('verifiedAt', 42), ('verifiedAt', '2026-02-30'),
                                 ('verifiedAt', '2026-12-20'), ('symbol', 'DIFFERENT')]:
                with self.subTest(field=field, value=value):
                    invalid = copy.deepcopy(baseline)
                    invalid['rows'][0][field] = value
                    file.write_text(json.dumps(invalid))
                    before = file.read_bytes()
                    with patch('sys.stdout', new_callable=StringIO):
                        self.assertFalse(mexc.refresh(file, sources().__getitem__, NOW))
                    self.assertEqual(file.read_bytes(), before)

    def test_status_calendar_days_in_taipei_not_trading_days_or_invented_publication(self):
        from scripts import build_data_status as status
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            at = datetime(2026, 12, 21, 16, 1, tzinfo=timezone.utc)
            result = status.mexc_catalog_status(path, at)
            self.assertIn('已 2 天未更新', result['reason'])
            self.assertIsNone(result['dataDate'])
            built = mexc.build(sources().__getitem__, NOW, EMPTY)
            (path / 'mexc-equity-catalog.json').write_text(json.dumps(built))
            result = status.mexc_catalog_status(path, at)
            self.assertIn('已 3 天未更新', result['reason'])
            self.assertEqual(result['status'], 'stale')
            built.update(asOf='2026-12-22', unlinked=[{'pair': f'X{i}STOCK_USDT', 'name': None, 'tags': []} for i in range(6)])
            (path / 'mexc-equity-catalog.json').write_text(json.dumps(built))
            result = status.mexc_catalog_status(path, at)
            self.assertEqual(result['status'], 'ok')  # a gap is shown, never raised as a late publication
            self.assertIn('6 個股票或商品類合約還沒有本站圖表（X0STOCK_USDT、', result['reason'])
            built['partitions']['spot'] = {'status': 'held', 'asOf': '2026-12-19'}
            (path / 'mexc-equity-catalog.json').write_text(json.dumps(built))
            result = status.mexc_catalog_status(path, at)
            self.assertIn('現貨對照已 3 天未更新', result['reason'])
            self.assertEqual(result['status'], 'stale')

    def test_never_published_partition_does_not_borrow_the_other_partition_freshness(self):
        from scripts import build_data_status as status
        with TemporaryDirectory() as tmp:
            report = Path(tmp)
            now = datetime(2026, 12, 22, 4, tzinfo=timezone.utc)
            data = sources(now)
            data[mexc.SPOT] = '{}'
            built = mexc.build(data.__getitem__, now, EMPTY)
            self.assertIsNone(built['partitions']['spot']['asOf'])
            (report / 'mexc-equity-catalog.json').write_text(json.dumps(built))
            result = status.mexc_catalog_status(report, now)
            self.assertEqual((result['dataDate'], result['status']), ('2026-12-22', 'stale'))
            self.assertIn('現貨尚未發布（自首次排程已 2 天）', result['reason'])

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
