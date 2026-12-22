from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

import requests

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_market_extras as builder
from build_market_extras import CORE_QUOTES, NEW_YORK, YAHOO_QUOTE_SOURCE, QUOTE_SOURCE, collect, yahoo_observation

NOW = datetime(2026, 11, 4, 2, tzinfo=timezone.utc)  # 21:00 on Nov 3 in New York


def at(hour, minute, day=3):
    return int(datetime(2026, 11, day, hour, minute, tzinfo=NEW_YORK).timestamp())


def row(symbol, **fields):
    return {'symbol': symbol, 'exchangeTimezoneName': 'America/New_York',
            'postMarketPrice': 123.45, 'postMarketTime': at(19, 59), **fields}


def nasdaq_down(url):
    raise requests.ReadTimeout('no answer')


class YahooBackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.dest = self.root / 'docs/report'
        (self.dest / 'extended-quotes').mkdir(parents=True)
        (self.dest / 'ipo-watch.json').write_text('{"version":1,"generatedAt":"2026-11-01T00:00:00Z","companies":[]}')
        self.stocks = [f'ZZ{i:03d}' for i in range(500)]
        (self.dest / 'trending-stocks.json').write_text(json.dumps({'symbols': self.stocks}))

    def run_collect(self, getter=nasdaq_down, **options):
        out = StringIO()
        with redirect_stdout(out):
            result = collect(self.root, getter, NOW, modes=('post',), **options)
        return result, out.getvalue()

    def quote(self, symbol):
        return json.loads((self.dest / 'extended-quotes' / f'{symbol}.json').read_text())

    def test_one_run_covers_the_roster_when_nasdaq_does_not_answer(self):
        old = {'version': 1, 'symbol': 'AAPL', 'checkedAt': '2026-11-03T14:00:00+00:00', 'source': QUOTE_SOURCE,
               'pre': {'status': 'ok', 'price': 120, 'asOf': '2026-11-03T13:38:00+00:00',
                       'sourceUrl': 'https://www.nasdaq.com/market-activity/stocks/aapl/pre-market'}}
        (self.dest / 'extended-quotes/AAPL.json').write_text(json.dumps(old))
        asked, calls = [], []

        def getter(url):
            calls.append(url)
            nasdaq_down(url)

        def backup(symbols):
            asked.append(symbols)
            return {symbol: row(symbol) for symbol in symbols}

        result, log = self.run_collect(getter, backup=backup)
        self.assertEqual(result, builder.PARTIAL)  # The IPO calendar still has no new data.
        self.assertFalse([url for url in calls if '/ipo/' not in url])
        self.assertEqual(len(asked), 1)
        self.assertEqual(set(asked[0]), {*CORE_QUOTES, *self.stocks})
        self.assertIn('"source":"yahoo"', log)
        stock = self.quote('ZZ499')
        self.assertEqual((stock['source'], stock['post']['status'], stock['post']['price'], stock['post']['asOf']),
                         (YAHOO_QUOTE_SOURCE, 'ok', 123.45, '2026-11-04T00:59:00+00:00'))
        kept = self.quote('AAPL')
        self.assertEqual((kept['pre'], kept['source']), (old['pre'], 'Nasdaq／Yahoo 延長時段報價快照（非即時）'))
        status = json.loads((self.dest / 'extended-quotes-status.json').read_text())
        self.assertEqual((status['symbolsSkipped'], status['quotes']), (0, {'state': 'verified', 'verifiedSlots': 507}))
        self.assertEqual(status['ipo']['state'], 'retained')
        # The retained lane never asks for the calendar itself; it uses the check above.
        self.run_collect(cohort='retained', backup=backup)
        self.assertEqual(len(asked), 2)

    def test_backup_is_unused_while_nasdaq_answers_and_optional_when_it_fails(self):
        def answers(url):
            if '/ipo/' in url:
                return {'data': {'filed': {'rows': []}, 'upcoming': {'upcomingTable': {'rows': []}}, 'priced': {'rows': []}}}
            return {'data': {'lastUpdateInfo': ['Data last updated Nov 3, 2026'],
                             'tradeDetailTable': {'rows': [{'time': '19:58:00', 'price': '$9.5'}]}}}

        self.assertEqual(self.run_collect(answers, limit=8, backup=lambda _: self.fail('not needed'))[0], builder.COMPLETE)
        self.assertEqual((self.quote('AAPL')['source'], self.quote('AAPL')['post']['price']), (QUOTE_SOURCE, 9.5))

        calls = []

        def only_quotes(url):
            calls.append(url)
            return answers(url) if '/ipo/' not in url else nasdaq_down(url)

        def broken(_):
            raise RuntimeError('SECRET_CRUMB')

        result, log = self.run_collect(only_quotes, limit=8, backup=broken)
        self.assertEqual((result, len([url for url in calls if '/ipo/' not in url])), (builder.PARTIAL, 8))
        self.assertIn('Yahoo extended quotes unavailable: RuntimeError', log)
        self.assertNotIn('SECRET_CRUMB', log)

    def test_only_a_real_trade_of_the_session_is_accepted(self):
        read = lambda **fields: yahoo_observation(row('AAPL', **fields), 'AAPL', 'post', NOW)  # noqa: E731
        value, outcome = read()
        self.assertEqual((value['status'], outcome), ('ok', 'trade_observed'))
        self.assertEqual(value['sourceUrl'], 'https://finance.yahoo.com/quote/AAPL')
        for fields, reason in (({'postMarketPrice': None}, 'empty_trade_rows'), ({'postMarketPrice': 0}, 'invalid_fields'),
                               ({'postMarketPrice': True}, 'invalid_fields'), ({'postMarketPrice': float('nan')}, 'invalid_fields'),
                               ({'postMarketTime': '19:59'}, 'invalid_fields'), ({'postMarketTime': at(15, 59)}, 'wrong_session'),
                               ({'postMarketTime': at(10, 0, day=4)}, 'future_timestamp'),
                               ({'exchangeTimezoneName': 'Asia/Taipei'}, 'invalid_fields')):
            with self.subTest(fields=fields):
                value, outcome = read(**fields)
                self.assertEqual((value['status'], value['price'], outcome), ('unavailable', None, reason))
        self.assertEqual(yahoo_observation(None, 'AAPL', 'post', NOW)[1], 'invalid_fields')


if __name__ == '__main__':
    unittest.main()
