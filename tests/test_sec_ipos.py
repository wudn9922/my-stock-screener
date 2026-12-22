from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import requests

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_market_extras as builder
from sec_ipos import Edgar, SecIpoError, sec_ipos

NOW = datetime(2026, 12, 22, 13, tzinfo=timezone.utc)
FOLDER = 'edgar/daily-index/2026/QTR4/'
HEAD = 'Form Type   Company Name    CIK   Date Filed  File Name\n' + '-' * 60 + '\n'
# Cover sentences as filed in December 2026.
APPLIED = 'We have applied to list our common stock on the Nasdaq Global Market under the symbol “DIAG” and this offering is contingent upon such listing.'
UNITS = 'Our units have been approved for listing on the New York Stock Exchange (“NYSE”), under the symbol “KACQ U.”'
LISTED = 'Our common stock is listed on the Nasdaq Capital Market under the symbol “XYZ.” We have applied to list the warrants on Nasdaq under the symbol “XYZW.”'


def line(form, name, cik, day, number=1):
    return f'{form:<12}{name:<40}  {cik}     {day}    edgar/data/{cik}/0001234567-26-{number:06d}.txt         \n'


def filing(form, name, cover):
    return (f'CONFORMED SUBMISSION TYPE:\t{form}\nCOMPANY CONFORMED NAME:\t\t\t{name}\n<DOCUMENT>\n<FILENAME>cover.htm\n'
            f'<TEXT><html><style>.a{{}}</style><p>{cover}</p></html>')


class Archive:
    """Answers by path; anything else is a 404."""

    def __init__(self, pages):
        self.pages, self.asked, self.status = pages, [], 200

    def get(self, url, headers, timeout, allow_redirects):
        path = url.removeprefix('https://www.sec.gov/Archives/')
        self.asked.append((path, headers.get('Range')))
        body = self.pages.get(path)
        return SimpleNamespace(status_code=self.status if body is not None else 404, headers={}, content=(body or '').encode())

    def edgar(self, **options):
        return Edgar('Test contact@example.invalid', get=self.get, sleep=lambda _: None, **options)


def archive(days):
    pages = {FOLDER + 'index.json': json.dumps({'directory': {'item': [{'name': f'form.{day}.idx'} for day in days]}})}
    for day, entries in days.items():
        pages[f'{FOLDER}form.{day}.idx'] = HEAD + ''.join(line(form, name, cik, day, n) for n, (form, name, cik, _) in enumerate(entries))
        for n, (form, name, cik, cover) in enumerate(entries):
            pages[f'edgar/data/{cik}/0001234567-26-{n:06d}.txt'] = filing(form, name, cover)
    return Archive(pages)


class SecIpoTests(unittest.TestCase):
    def test_only_first_us_listings_become_rows(self):
        source = archive({'20261218': [
            ('S-1', 'Diagonal Therapeutics, Inc.', 2153984, APPLIED),
            ('S-1/A', 'Ranged Corp /DE/', 2, 'The initial public offering price is expected to be between $10.50 and $11.50 per share. ' + APPLIED),
            ('S-1', 'Neksai Inc.', 3, 'We intend to apply to list our common stock on the Nasdaq Global Market under the symbol “[●]”.'),
            ('F-1', 'Foreign Ltd', 4, 'We have applied to list the ADSs on the Nasdaq Capital Market (“Nasdaq”) under the symbol “BLSR.” '
                                      'Our ordinary shares are listed on the Australian Securities Exchange under the symbol “BLG.”'),
            ('S-1', 'Resale Inc.', 5, LISTED),
            ('S-1', 'Coin Trust', 6, 'We intend to apply to list the shares on NYSE Arca under the symbol “COIN.”'),
            ('S-1', 'Shell Inc.', 7, 'There is currently no market for our securities.'),
            ('10-K', 'Other Inc.', 8, APPLIED)],
            '20261221': [('424B4', 'Kartoon Studios Acquisition Corp', 2160422, UNITS + ' The units are offered at $10.00 per unit.')]})
        rows, withdrawn, through = sec_ipos('2026-12-17', NOW, edgar=source.edgar())
        self.assertEqual([(row['name'], row['symbol'], row['exchange'], row['price'], row['status'][:3]) for row in rows], [
            ('Diagonal Therapeutics, Inc.', 'DIAG', 'Nasdaq Global Market', None, '已申報'),
            ('Ranged Corp', 'DIAG', 'Nasdaq Global Market', '10.50-11.50', '已申報'),
            ('Neksai Inc.', '', 'Nasdaq Global Market', None, '已申報'),
            ('Foreign Ltd', 'BLSR', 'Nasdaq Capital Market', None, '已申報'),
            ('Kartoon Studios Acquisition Corp', 'KACQU', 'NYSE', '10.00', '已定價')])
        self.assertEqual((through, withdrawn), ('2026-12-21', set()))
        self.assertEqual(rows[0]['sourceUrl'], 'https://www.sec.gov/Archives/edgar/data/2153984/000123456726000000/cover.htm')
        self.assertTrue(all(span for path, span in source.asked if path.startswith('edgar/data/')))
        self.assertFalse([path for path, _ in source.asked if path.startswith('edgar/data/8/')])

    def test_each_day_is_read_once_and_an_unfinished_day_is_retried(self):
        source = archive({'20261218': [('S-1', 'A Inc.', 11, APPLIED)], '20261221': [('S-1', 'B Inc.', 12, APPLIED)]})
        self.assertEqual(sec_ipos('2026-12-21', NOW, edgar=source.edgar()), ([], set(), '2026-12-21'))
        self.assertEqual(source.asked, [])
        edgar = source.edgar()
        edgar.out_of_time = lambda: any('edgar/data/11/' in path for path, _ in source.asked)
        rows, _, through = sec_ipos(None, NOW, edgar=edgar)
        self.assertEqual(([row['id'] for row in rows], through), (['sec-11'], '2026-12-18'))
        self.assertEqual(sec_ipos(through, NOW, edgar=source.edgar())[0][0]['id'], 'sec-12')

    def test_failures_stop_without_leaking_the_contact(self):
        source = archive({'20261221': [('S-1', 'A Inc.', 11, APPLIED)]})
        source.status = 403
        recorded = []
        throttle = SimpleNamespace(active=lambda: bool(recorded), record=recorded.append)
        edgar = source.edgar(throttle=throttle)
        for reason in ('HTTP 403', 'cooldown'):
            with self.assertRaisesRegex(SecIpoError, reason) as caught:
                sec_ipos(None, NOW, edgar=edgar)
            self.assertNotIn('contact', str(caught.exception))
        self.assertEqual((len(source.asked), len(recorded)), (1, 1))
        for unusable in ('', None, 'Test', 'Test contact@example.invalid\nX-Other: 1'):
            with self.assertRaises(ValueError):
                Edgar(unusable)
        # The repository secret ends with a newline (2026-12-22: every run failed with ValueError).
        self.assertEqual(Edgar(' Test contact@example.invalid\n').agent, 'Test contact@example.invalid')

    def collect(self, root, backup, now=NOW):
        def nasdaq(url):
            if '/ipo/' in url:
                raise requests.ReadTimeout('no answer')
            return {'data': {'tradeDetailTable': {'rows': []}}}
        with redirect_stdout(StringIO()) as log:
            result = builder.collect(root, nasdaq, now, limit=7, modes=('pre',), ipo_backup=backup)
        return result, log.getvalue(), json.loads((root / 'docs/report/ipo-watch.json').read_text())

    def test_outage_updates_the_calendar_from_filings(self):
        def company(id_, name, symbol, **fields):
            return {'id': id_, 'name': name, 'symbol': symbol, 'aliases': [], 'status': '已申報，掛牌日待確認', 'exchange': '',
                    'filedDate': '2026-12-15', 'listingDate': None, 'expectedPricingDate': None, 'pricingDate': None, 'price': None,
                    'checkedAt': '2026-12-17T13:00:00+00:00', 'sourceUrl': 'https://www.nasdaq.com/market-activity/ipos', **fields}

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'docs/report/ipo-watch.json'
            path.parent.mkdir(parents=True)
            old = {'version': 1, 'generatedAt': '2026-12-17T13:00:00+00:00', 'companies': [
                company('nasdaq-1', 'Kartoon Studios Acquisition Corp', 'KACQU'), company('sec-3', 'Neksai Inc.', ''),
                company('sec-9', 'Gone Inc.', 'GONE', sourceUrl='https://www.sec.gov/Archives/edgar/data/9/1/a.htm')]}
            path.write_text(json.dumps(old))
            before = path.read_bytes()

            def broken(*_):
                raise SecIpoError('EDGAR HTTP 403')
            result, log, _ = self.collect(root, broken)
            self.assertIn('SEC IPO filings unavailable: SecIpoError', log)
            self.assertEqual(path.read_bytes(), before)

            source = archive({'20261221': [('424B4', 'Kartoon Studios Acquisition Corp', 2160422, UNITS + ' $10.00 per unit.'),
                                           ('S-1/A', 'Neksai Inc.', 3, APPLIED.replace('DIAG', 'NEKS')), ('RW', 'Gone Inc.', 9, '')]})
            result, log, saved = self.collect(root, lambda through, now: sec_ipos(through, now, edgar=source.edgar()))
            self.assertEqual(result, builder.COMPLETE)
            self.assertEqual((saved['secThrough'], saved['reason']), ('2026-12-21', None))
            self.assertEqual([(row['id'], row['symbol'], row['status'][:3], row['price']) for row in saved['companies']],
                             [('nasdaq-1', 'KACQU', '已定價', '10.00'), ('sec-3', 'NEKS', '已申報', None)])
            status = json.loads((root / 'docs/report/extended-quotes-status.json').read_text())
            self.assertEqual((status['ipo']['state'], status['ipo']['source'], status['delivery']), ('updated', 'sec', 'complete'))


if __name__ == '__main__':
    unittest.main()
