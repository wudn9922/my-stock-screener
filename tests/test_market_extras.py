from contextlib import redirect_stdout
from io import StringIO
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import sys
import threading
import unittest
from unittest.mock import Mock, patch
import requests
import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_market_extras as builder
from scheduled_workflow_guard import POLICIES, parse_timestamp
from build_market_extras import CORE_QUOTES, active_index_roster, collect, quote_queue, extended_quote, ipo_companies, ipo_watch_rows, merge_ipos

NOW = datetime(2026, 11, 4, 2, tzinfo=timezone.utc)
def payload(mode='post'):
    return {'data': {'lastUpdateInfo': ['Data last updated Nov 3, 2026 08:00 PM ET.'], 'tradeDetailTable': {'rows': [{'time': '19:59:53' if mode == 'post' else '09:20:00', 'price': '$123.45'}]}}}
def calendar(**sections):
    return {'data': {'filed': {'rows': []}, 'upcoming': {'upcomingTable': {'rows': []}}, 'priced': {'rows': []}, **sections}}

class MarketExtrasTests(unittest.TestCase):
    @staticmethod
    def quote_diagnostic(output):
        prefix = 'Market extras quote diagnostic: '
        records = [line[len(prefix):] for line in output.getvalue().splitlines() if line.startswith(prefix)]
        if len(records) != 1:
            raise AssertionError(f'expected one bounded diagnostic, got {len(records)}')
        return json.loads(records[0])

    def test_failed_premarket_counts_actual_failures_separately_from_deadline_skips_only_in_log(self):
        now = datetime(2026, 12, 18, 12, 47, tzinfo=timezone.utc)
        recent = ['ZZPRIVATEBATCHA', 'ZZPRIVATEBATCHB']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            dest.mkdir(parents=True)
            (dest / 'trending-stocks.json').write_text(json.dumps({'symbols': recent}))
            old_ipo = b'{"version":1,"companies":[]}\n'
            old_status = b'{"version":1,"generatedAt":"kept"}\n'
            (dest / 'ipo-watch.json').write_bytes(old_ipo)
            (dest / 'extended-quotes-status.json').write_bytes(old_status)
            called = []

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout('PROVIDER_BODY_DO_NOT_LOG')
                symbol = url.split('/quote/')[1].split('/')[0]
                called.append(symbol)
                if symbol == 'AAPL':
                    raise requests.ReadTimeout('PROVIDER_BODY_DO_NOT_LOG')
                if symbol in {'NVDA', 'MSFT', recent[0]}:
                    response = requests.Response()
                    response.status_code = {'NVDA': 429, 'MSFT': 503, recent[0]: 403}[symbol]
                    raise requests.HTTPError('PROVIDER_BODY_DO_NOT_LOG', response=response)
                if symbol == 'AMZN':
                    return {'data': {'tradeDetailTable': {'rows': []}}}
                day = 17 if symbol == 'META' else 18
                time_of_trade = '16:15:00' if symbol == 'GOOGL' else '07:22:00'
                return {'data': {'lastUpdateInfo': [f'Data last updated Dec {day}, 2026'], 'tradeDetailTable': {
                    'rows': [{'time': time_of_trade, 'price': 'PRIVATE_PAYLOAD' if symbol == 'TSLA' else '$100.25'}]}}}

            out = StringIO()
            with (redirect_stdout(out),
                  patch.object(builder, 'QUOTE_WORKERS', 1),
                  patch.object(builder.time, 'monotonic', side_effect=lambda: 151 if len(called) > len(CORE_QUOTES) else 0)):
                self.assertEqual(collect(root, fetch, now, limit=len(CORE_QUOTES) + len(recent), modes=('pre',)), builder.FAILED)
            self.assertEqual(called, [*CORE_QUOTES, recent[0]])
            data = self.quote_diagnostic(out)
            self.assertEqual((data['plannedSlots'], data['attemptedSlots'], data['deadlineSkippedSlots'],
                              data['qualifiedCurrentSlots']), (9, 8, 1, 0))
            expected = {
                'AAPL': 'transport_timeout', 'NVDA': 'http_429', 'MSFT': 'http_5xx', 'AMZN': 'empty_trade_rows',
                'GOOGL': 'wrong_session', 'META': 'wrong_trading_date', 'TSLA': 'invalid_fields',
            }
            self.assertEqual(data['byMode'], {'pre': {'http_4xx': 1, **{outcome: 1 for outcome in expected.values()}}})
            self.assertEqual(data['core'], {symbol: {'pre': outcome} for symbol, outcome in expected.items()})
            for hidden in (*recent, 'PROVIDER_BODY_DO_NOT_LOG', 'PRIVATE_PAYLOAD', 'api.nasdaq.com'):
                self.assertNotIn(hidden, out.getvalue())
            self.assertEqual((dest / 'ipo-watch.json').read_bytes(), old_ipo)
            self.assertEqual((dest / 'extended-quotes-status.json').read_bytes(), old_status)
            self.assertFalse((dest / 'extended-quotes').exists())

    def test_diagnostic_log_never_contains_url_or_response_content(self):
        # Errors and provider bodies may embed request URLs and raw content;
        # the diagnostic must stay classification + counts + at most 7 core examples.
        secret_url = 'https://api.nasdaq.com/api/quote/AAPL/extended-trading?token=DO_NOT_LOG'
        body_text = 'RAW_RESPONSE_BODY_DO_NOT_LOG'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            dest.mkdir(parents=True)
            (dest / 'ipo-watch.json').write_bytes(b'{"version":1,"companies":[]}\n')

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout(f'{secret_url} {body_text}')
                symbol = url.split('/quote/')[1].split('/')[0]
                if symbol == 'AAPL':
                    raise requests.ReadTimeout(f'failed {secret_url}: {body_text}')
                return {'data': None, 'status': {'rCode': 429, 'bCodeMessage': f'{body_text} {secret_url}'},
                        'echo': secret_url}

            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(collect(root, fetch, NOW, limit=len(CORE_QUOTES), modes=('post',)), builder.FAILED)
            log = out.getvalue()
            for hidden in (secret_url, 'api.nasdaq.com', 'token=DO_NOT_LOG', body_text, 'http://', 'https://'):
                self.assertNotIn(hidden, log)
            diag = self.quote_diagnostic(out)
            self.assertLessEqual(len(diag['core']), 7)
            self.assertEqual(set(diag['core']), set(CORE_QUOTES))

    def test_http_success_body_distinguishes_empty_rows_malformed_data_and_provider_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            quotes = dest / 'extended-quotes'
            quotes.mkdir(parents=True)
            before = {
                dest / 'ipo-watch.json': b'{"version":1,"companies":[]}\n',
                dest / 'extended-quotes-status.json': b'{"version":1,"generatedAt":"kept"}\n',
                quotes / 'NVDA.json': (
                    b'{"version":1,"symbol":"NVDA","post":{"status":"ok","price":23.5,'
                    b'"asOf":"2026-11-03T00:59:53+00:00"}}\n'
                ),
            }
            for path, content in before.items():
                path.write_bytes(content)
            responses = {
                'AAPL': ({'data': {'tradeDetailTable': {'rows': []}}}, 'empty_trade_rows'),
                'NVDA': ({'data': None, 'status': {'rCode': '429'}}, 'invalid_fields'),
                'MSFT': ({'data': {}}, 'invalid_fields'),
                'AMZN': ({'data': {'tradeDetailTable': {'rows': 7}}}, 'invalid_fields'),
                'GOOGL': ({'data': None, 'status': {'rCode': 429, 'bCodeMessage': 'PRIVATE_BODY'}}, 'provider_429'),
                'META': ({'data': {'tradeDetailTable': {}}, 'status': {'rCode': 403}}, 'provider_4xx'),
                'TSLA': ({'status': {'rCode': 503}}, 'provider_5xx'),
            }
            called = []

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout('RAW_PRIVATE_ERROR')
                symbol = url.split('/quote/')[1].split('/')[0]
                called.append(symbol)
                return responses[symbol][0]  # HTTP 200; code is only in the provider JSON.

            out = StringIO()
            with (redirect_stdout(out), patch.object(builder, 'QUOTE_WORKERS', 1)):
                self.assertEqual(collect(root, fetch, NOW, limit=len(CORE_QUOTES), modes=('post',)), builder.FAILED)
            self.assertEqual(called, list(CORE_QUOTES))
            diag = self.quote_diagnostic(out)
            self.assertEqual(diag['core'], {sym: {'post': v[1]} for sym, v in responses.items()})
            self.assertEqual(diag['byMode'], {'post': {'empty_trade_rows': 1, 'invalid_fields': 3,
                                                     'provider_429': 1, 'provider_4xx': 1, 'provider_5xx': 1}})
            self.assertEqual((diag['attemptedSlots'], diag['deadlineSkippedSlots'], diag['qualifiedCurrentSlots']),
                             (len(CORE_QUOTES), 0, 0))
            self.assertNotIn('PRIVATE_BODY', out.getvalue())
            self.assertNotIn('RAW_PRIVATE_ERROR', out.getvalue())
            self.assertEqual({p: p.read_bytes() for p in dest.rglob('*.json')}, before)

    def test_diagnostic_provider_code_does_not_change_verified_trade_or_publication_bytes(self):
        def produce(root, status):
            dest = root / 'docs/report'
            dest.mkdir(parents=True)
            (dest / 'ipo-watch.json').write_bytes(b'{"version":1,"companies":[]}\n')
            raw = dict(payload(), status=status)

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout()
                return raw

            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(collect(root, fetch, NOW, limit=1, modes=('post',)), builder.PARTIAL)
            self.assertEqual(self.quote_diagnostic(out)['byMode'], {'post': {'trade_observed': 1}})
            return {p.relative_to(dest): p.read_bytes() for p in dest.rglob('*.json')}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            normal = produce(root / 'normal', {'rCode': 200})
            mixed = produce(root / 'mixed', {'rCode': 429})
            self.assertEqual(normal, mixed)
            self.assertIn(Path('extended-quotes/AAPL.json'), mixed)

    def test_non_new_current_trade_is_observed_without_changing_partial_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            quotes = dest / 'extended-quotes'
            quotes.mkdir(parents=True)
            ipo = dest / 'ipo-watch.json'
            ipo_before = b'{"version":1,"companies":[]}\n'
            ipo.write_bytes(ipo_before)
            quote = quotes / 'AAPL.json'
            old_time = '2026-11-04T00:59:53+00:00'
            quote.write_text(json.dumps({'version': 1, 'symbol': 'AAPL',
                                          'post': {'status': 'ok', 'price': 123.45, 'asOf': old_time}}))

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout()
                return payload()

            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(collect(root, fetch, NOW, limit=1, modes=('post',)), builder.PARTIAL)
            summary = self.quote_diagnostic(out)
            self.assertEqual(summary['byMode'], {'post': {'non_new_trade': 1}})
            self.assertEqual(summary['qualifiedCurrentSlots'], 1)
            status = json.loads((dest / 'extended-quotes-status.json').read_text())
            self.assertEqual(status['quotes'], {'state': 'verified', 'verifiedSlots': 1})
            self.assertEqual(status['delivery'], 'partial')
            self.assertEqual(ipo.read_bytes(), ipo_before)
            self.assertEqual(json.loads(quote.read_text())['post']['asOf'], old_time)

    def test_failed_ipo_publishes_only_current_quotes_and_does_not_advance_201_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            quotes = dest / 'extended-quotes'
            quotes.mkdir(parents=True)
            ipo = dest / 'ipo-watch.json'
            ipo_before = b'{ "version": 1, "companies": [], "generatedAt": "2026-11-01T00:00:00Z" }\n'
            ipo.write_bytes(ipo_before)
            stocks = [f'ZZ{i:03d}' for i in range(240 - len(CORE_QUOTES))]
            (dest / 'trending-stocks.json').write_text(json.dumps({'symbols': stocks}))
            skipped = quotes / f'{stocks[-1]}.json'
            old = (json.dumps({'version': 1, 'symbol': stocks[-1], 'checkedAt': '2026-11-03T01:00:00+00:00',
                               'post': {'price': 100, 'status': 'ok'}}) + '\n').encode()
            skipped.write_bytes(old)
            requests_made = []

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout()
                requests_made.append(url)
                return payload('pre' if url.endswith('=pre') else 'post')

            with (patch.object(builder, 'QUOTE_WORKERS', 1),
                  patch.object(builder.time, 'monotonic', side_effect=lambda: 151 if len(requests_made) >= 78 else 0)):
                self.assertEqual(collect(root, fetch, NOW), builder.PARTIAL)
            self.assertEqual(len(requests_made), 78)
            self.assertEqual(ipo.read_bytes(), ipo_before)
            self.assertEqual(skipped.read_bytes(), old)
            self.assertEqual(len(list(quotes.glob('*.json'))), 40)
            aapl = json.loads((quotes / 'AAPL.json').read_text())
            self.assertEqual(aapl['checkedAt'], NOW.isoformat())
            self.assertEqual(aapl['post']['asOf'], '2026-11-04T00:59:53+00:00')
            status = json.loads((dest / 'extended-quotes-status.json').read_text())
            self.assertEqual(status['ipo'], {'state': 'retained', 'checkedAt': NOW.isoformat(), 'failureType': 'ReadTimeout'})
            self.assertEqual(status['delivery'], 'partial')
            self.assertEqual(status['quotes'], {'state': 'verified', 'verifiedSlots': 78})
            self.assertEqual((status['symbolsSkipped'], status['slotsAttempted']), (201, 78))
            next_queue = quote_queue(dest, stocks, len(CORE_QUOTES) + 1, NOW + timedelta(hours=1))
            self.assertEqual(next_queue[-1][0], stocks[39 - len(CORE_QUOTES)])

    def test_partial_ipo_outage_retries_never_attempted_before_observed_timeout_or_stale(self):
        for error in ('timeout', 'stale'):
            with self.subTest(error=error), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                dest = root / 'docs/report'
                quotes = dest / 'extended-quotes'
                quotes.mkdir(parents=True)
                candidates = ['AAA', 'BBB', 'CCC']  # Same LINE priority, no stored post attempt.
                (dest / 'trending-stocks.json').write_text(json.dumps({'symbols': candidates}))
                ipo = dest / 'ipo-watch.json'
                previous_ipo = b'{ "version":1, "companies":[] }\n'
                ipo.write_bytes(previous_ipo)
                original = {}
                for symbol in candidates:
                    old = {'version': 1, 'symbol': symbol, 'checkedAt': '2026-11-03T01:00:00+00:00',
                           'post': {'status': 'ok', 'price': 100, 'asOf': '2026-11-03T00:40:00+00:00'}}
                    original[symbol] = (json.dumps(old) + '\n').encode()
                    (quotes / f'{symbol}.json').write_bytes(original[symbol])
                requested = []

                def fetch(url, error=error, requested=requested):
                    if '/ipo/' in url:
                        raise requests.ReadTimeout()
                    symbol = url.split('/quote/')[1].split('/')[0]
                    requested.append(symbol)
                    if symbol in CORE_QUOTES:
                        return {'data': None}
                    if symbol == 'AAA':
                        if error == 'timeout':
                            raise requests.ReadTimeout()
                        data = payload()
                        data['data']['lastUpdateInfo'] = ['Data last updated Nov 2, 2026 08:00 PM ET.']
                        data['data']['tradeDetailTable']['rows'][0]['time'] = '19:20:00'
                        return data
                    return payload()

                def run(when, extra, requested=requested, root=root, fetch=fetch):
                    requested.clear()
                    with (patch.object(builder, 'QUOTE_WORKERS', 1),
                          patch.object(builder.time, 'monotonic',
                                       side_effect=lambda: 151 if len(requested) >= len(CORE_QUOTES) + extra else 0)):
                        return collect(root, fetch, when, limit=len(CORE_QUOTES) + 3, modes=('post',))

                self.assertEqual(run(NOW, 2), builder.PARTIAL)
                self.assertEqual(requested, [*CORE_QUOTES, 'AAA', 'BBB'])
                self.assertEqual((quotes / 'AAA.json').read_bytes(), original['AAA'])
                self.assertEqual((quotes / 'CCC.json').read_bytes(), original['CCC'])
                self.assertNotEqual((quotes / 'BBB.json').read_bytes(), original['BBB'])
                self.assertEqual(ipo.read_bytes(), previous_ipo)

                status = json.loads((dest / 'extended-quotes-status.json').read_text())
                self.assertEqual(status['rotationAttemptAt']['post']['AAA'], NOW.isoformat())
                self.assertNotIn('BBB', status['rotationAttemptAt']['post'])  # Its quote stores the receipt.
                self.assertNotIn('CCC', status['rotationAttemptAt']['post'])  # Never sent.
                self.assertEqual(status['rotationAttemptAt']['pre'], {})

                no_requests = Mock(side_effect=AssertionError('no retained symbols or IPO requests expected'))
                interim = collect(root, no_requests, NOW + timedelta(minutes=5), cohort='retained')
                self.assertEqual(interim, builder.COMPLETE)
                no_requests.assert_not_called()
                retained_status = json.loads((dest / 'extended-quotes-status.json').read_text())
                self.assertEqual(retained_status['rotationAttemptAt'], status['rotationAttemptAt'])

                second = run(NOW + timedelta(minutes=10), 1)
                self.assertEqual(requested, [*CORE_QUOTES, 'CCC'])
                self.assertEqual(second, builder.PARTIAL)
                self.assertEqual((quotes / 'AAA.json').read_bytes(), original['AAA'])
                self.assertNotEqual((quotes / 'CCC.json').read_bytes(), original['CCC'])
                self.assertEqual(ipo.read_bytes(), previous_ipo)

    def test_rotation_cursor_is_bounded_independent_by_mode_and_expires(self):
        before = NOW - timedelta(hours=1)
        status = {'version': 1, 'rotationAttemptAt': {
            'post': {'AAA': NOW.isoformat(), 'BBB': before.isoformat(), 'CCC': (NOW - timedelta(days=8)).isoformat(),
                     'FUTURE': (NOW + timedelta(seconds=1)).isoformat(), 'BAD/ID': NOW.isoformat(),
                     'BROKEN': 'not a time'},
            'pre': {'AAA': before.isoformat(), 'DDD': '2026-11-03T18:00:00'},
            'regular': {'BBB': NOW.isoformat()},
        }}
        self.assertEqual(builder.read_rotation_cursor(status, NOW),
                         {('AAA', 'post'): NOW, ('BBB', 'post'): before, ('AAA', 'pre'): before})
        with patch.object(builder, 'ROTATION_CURSOR_MAX_SLOTS', 1):
            self.assertEqual(builder.read_rotation_cursor(status, NOW), {('AAA', 'post'): NOW})
        self.assertEqual(builder.read_rotation_cursor(status, NOW + timedelta(days=8)), {})
        self.assertEqual(builder.read_rotation_cursor({'rotationAttemptAt': status['rotationAttemptAt']}, NOW), {})

    def test_failed_ipo_does_not_create_placeholder_and_needs_verified_session_to_publish(self):
        for case in ('timeout', 'malformed', 'old-session', 'deadline', 'qualified'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                dest = root / 'docs/report'
                old_status = b'{"version":1,"generatedAt":"prior"}\n'
                dest.mkdir(parents=True)
                path = dest / 'extended-quotes-status.json'
                path.write_bytes(old_status)

                def fetch(url, case=case):
                    if '/ipo/' in url or case == 'timeout':
                        raise requests.ReadTimeout()
                    if case == 'malformed':
                        return {'data': {}}
                    value = payload()
                    if case == 'old-session':
                        value['data']['lastUpdateInfo'] = ['Data last updated Nov 2, 2026 08:00 PM ET.']
                    return value

                result = collect(root, fetch, NOW, limit=1, modes=('post',), budget=0 if case == 'deadline' else 150)
                self.assertFalse((dest / 'ipo-watch.json').exists())
                if case == 'qualified':
                    self.assertEqual(result, builder.PARTIAL)
                    status = json.loads(path.read_text())
                    self.assertEqual(status['ipo']['state'], 'missing')
                    self.assertEqual(status['quotes']['verifiedSlots'], 1)
                else:
                    self.assertEqual(result, builder.FAILED)
                    self.assertEqual(path.read_bytes(), old_status)
                    self.assertFalse((dest / 'extended-quotes').exists())

    def test_github_output_and_guard_do_not_treat_partial_publish_as_complete_receipt(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/market-extras.yml').read_text()
        self.assertIn('publish marketExtras --exclude-path docs/report/ipo-watch.json', workflow)
        receipt = workflow.split('      - name: "Scheduled delivery receipt', 1)[1].splitlines()[1]
        self.assertIn("steps.publish_quotes.outcome == 'success'", receipt)
        self.assertIn("steps.collect_quotes.outputs.delivery == 'complete'", receipt)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'output'
            for outcome, value in ((builder.COMPLETE, 'complete'), (builder.PARTIAL, 'partial'), (builder.FAILED, None)):
                output.unlink(missing_ok=True)
                with (patch.object(sys, 'argv', ['build_market_extras', '--github-output', str(output)]),
                      patch.dict(sys.modules, ticker_lists=Mock()),
                      patch.object(builder, 'collect', return_value=outcome)):
                    self.assertEqual(builder.main(), 0 if value else 1)
                if value:
                    self.assertEqual(output.read_text(), f'delivery={value}\n')
                else:
                    self.assertFalse(output.exists())

        step = dict(status='completed', conclusion='success', completed_at='2026-11-04T02:00:00+00:00')
        slot = parse_timestamp('2026-11-04T01:41:00+00:00')
        published = POLICIES['market-extras.yml']
        steps = [dict(step, name='External scheduled delivery opt-in'),
                 dict(step, name='Publish only new display snapshots'),
                 dict(step, name=f'Scheduled delivery receipt {slot.isoformat()}', conclusion='skipped')]
        jobs = [dict(name='refresh', status='completed', conclusion='success', steps=steps)]
        for external in (False, True):
            self.assertFalse(published.present(jobs, slot, receipt_slots={slot}, external=external))
        steps[-1]['conclusion'] = 'success'
        for external in (False, True):
            self.assertTrue(published.present(jobs, slot, receipt_slots={slot}, external=external))

    def test_sp500_source_requires_full_roster_and_keeps_verified_recent_membership(self):
        members = [f'SP{i:03d}' for i in range(500)]
        self.assertEqual(active_index_roster({}, NOW, lambda: members), (members, NOW.isoformat()))
        legacy = {'sp500Roster': members, 'sp500CheckedAt': (NOW - timedelta(days=2)).isoformat()}
        self.assertEqual(active_index_roster(legacy, NOW, lambda: ['AAPL', 'MSFT', 'NVDA']),
                         (members, legacy['sp500CheckedAt']))
        invalid = dict(legacy, sp500CheckedAt=(NOW - timedelta(days=8)).isoformat())
        self.assertEqual(active_index_roster(invalid, NOW, lambda: ['AAPL']), ([], None))

    def test_retained_slot_only_collects_eligible_former_no_active_or_ipo_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            quotes = dest / 'extended-quotes'
            quotes.mkdir(parents=True)
            stamp = (NOW - timedelta(days=2)).isoformat()
            (dest / 'trending-stocks.json').write_text(json.dumps({'symbols': ['ANT']}))
            (dest / 'universe.json').write_text(json.dumps({
                'version': 1, 'fields': ['symbol'], 'markets': {'US': {'rows': [['CEG'], ['GOOG']]}}
            }))
            for symbol in ['CEG', 'GOOG', 'DELISTED']:
                (quotes / f'{symbol}.json').write_text(json.dumps({
                    'version': 1, 'symbol': symbol, 'checkedAt': stamp,
                    'lastActiveAttemptAt': stamp,
                    'pre': {'attemptedAt': stamp}, 'post': {'price': 123, 'asOf': stamp, 'attemptedAt': stamp}
                }))
            attempted = []

            def get(url):
                self.assertNotIn('/ipo/', url)
                attempted.append(url.split('/quote/')[1].split('/')[0])
                return payload('pre' if url.endswith('=pre') else 'post')

            def run(when, budget=150):
                attempted.clear()
                self.assertEqual(collect(root, get, when, limit=1, budget=budget, cohort='retained'), 0)
                return list(attempted)

            self.assertEqual(run(NOW, budget=0), [])
            self.assertEqual(run(NOW), ['CEG', 'CEG'])
            self.assertEqual(run(NOW + timedelta(hours=1)), ['GOOG', 'GOOG'])
            self.assertEqual(json.loads((quotes / 'CEG.json').read_text())['lastActiveAttemptAt'], stamp)
            status = json.loads((dest / 'extended-quotes-status.json').read_text())
            self.assertEqual((status['cohort'], status['slotsAttempted'], status['maxUnattemptedHours']), ('retained', 2, 48))

    def test_native_early_batch_fills_unused_capacity_without_displacing_former_or_changing_post(self):
        now = datetime(2026, 12, 24, 9, 37, tzinfo=timezone.utc)
        old = now - timedelta(days=1)
        def row(time):
            return {'exchangeTimezoneName': 'America/New_York', 'preMarketTime': int(time.timestamp()), 'preMarketPrice': 142.13}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report'
            quotes = dest / 'extended-quotes'
            quotes.mkdir(parents=True)
            prev = {'status': 'ok', 'price': 139.5, 'asOf': '2026-12-24T00:59:58+00:00'}
            (dest / 'universe.json').write_text(json.dumps({'version': 1, 'fields': ['symbol'],
                                                             'markets': {'US': {'rows': [['FORMER'], ['AAPL']]}}}))
            for symbol in ('FORMER', 'AAPL'):
                (quotes / f'{symbol}.json').write_text(json.dumps({
                    'version': 1, 'symbol': symbol, 'checkedAt': old.isoformat(), 'lastActiveAttemptAt': old.isoformat(), 'post': prev,
                }))
            backup = Mock(return_value={'AAPL': row(now - timedelta(minutes=1)), 'NVDA': row(old),
                                        'MSFT': row(now + timedelta(minutes=1))})
            getter = Mock(side_effect=AssertionError('must not call IPO, SEC or fan out'))
            diagnostic = StringIO()
            with redirect_stdout(diagnostic):
                self.assertEqual(collect(root, getter, now, cohort='retained', warm_premarket=True, limit=4, backup=backup), 0)
            self.assertEqual(self.quote_diagnostic(diagnostic)['premarketBatch'],
                             {'additionalSymbolsRequested': 3, 'verifiedNewObservations': 1})
            self.assertEqual(backup.call_args.args, (['FORMER', 'AAPL', 'NVDA', 'MSFT'],))
            updated = json.loads((quotes / 'AAPL.json').read_text())
            self.assertEqual(updated['pre']['price'], 142.13)
            self.assertEqual(updated['pre']['asOf'], (now - timedelta(minutes=1)).isoformat())
            self.assertEqual(updated['post'], prev)
            self.assertFalse((quotes / 'NVDA.json').exists())  # yesterday's pre isn't today's
            self.assertFalse((quotes / 'MSFT.json').exists())  # future is not observed
            self.assertTrue((quotes / 'FORMER.json').exists())
            getter.assert_not_called()

            backup.side_effect = TimeoutError('public batch unavailable')
            single = Mock(return_value=payload('post'))
            collect(root, single, now + timedelta(minutes=2), cohort='retained', warm_premarket=True, limit=4, backup=backup)
            self.assertEqual({call.args[0].split('/quote/')[1].split('/')[0] for call in single.call_args_list}, {'FORMER'})
            self.assertEqual(json.loads((quotes / 'AAPL.json').read_text()), updated)

    def test_post_only_recipe_never_warms_premarket_even_if_enabled(self):
        now = datetime(2026, 12, 24, 9, 37, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'docs/report').mkdir(parents=True)
            backup = Mock(return_value={})
            self.assertEqual(collect(root, Mock(), now, cohort='retained', modes=('post',),
                                     warm_premarket=True, limit=4, backup=backup), 0)
            backup.assert_not_called()
            self.assertFalse((root / 'docs/report/extended-quotes/AAPL.json').exists())

    def test_scheduled_post_slot_does_not_request_pre_or_downgrade_last_pre_trade(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / 'docs/report/extended-quotes'
            dest.mkdir(parents=True)
            path = dest / 'AAPL.json'
            pre = {'status': 'ok', 'price': 105, 'asOf': '2026-11-03T14:10:00+00:00',
                   'attemptedAt': '2026-11-03T14:20:00+00:00'}
            path.write_text(json.dumps({'version': 1, 'symbol': 'AAPL', 'pre': pre, 'post': {'status': 'unavailable'}}))

            def get(url):
                if '/ipo/' in url:
                    return calendar()
                self.assertTrue(url.endswith('markettype=post'))
                return payload()

            self.assertEqual(collect(root, get, NOW, limit=1, modes=('post',)), 0)
            doc = json.loads(path.read_text())
            self.assertEqual(doc['pre'], pre)
            self.assertEqual(doc['post']['price'], 123.45)

    def test_high_use_roster_is_not_displaced_by_an_unattempted_sp500_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = [s for s, *_ in quote_queue(Path(tmp), ['AA', 'AB', 'ANT'], 9, NOW, priority=['ANT'])]
            self.assertEqual(names, [*CORE_QUOTES, 'ANT', 'AA'])

    def test_december_12_calendar_disclosures_and_retirement(self):
        # Deal IDs, listing fields and dates from the 2026-12-12 01:47 UTC snapshot.
        rows = [
            dict(id='nasdaq-1413432-120192', symbol='JUDYU', exchange='', filedDate='12/09/2026'),
            dict(id='nasdaq-1412515-120127', symbol='FFM', exchange='', filedDate='12/02/2026'),
            dict(id='nasdaq-1401430-119311', symbol='FBLLU', exchange='NASDAQ Global', pricingDate='12/04/2026'),
        ]
        now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
        previous = [dict(r, listingDate=None, checkedAt='2026-12-12T01:47:11+00:00') for r in rows]
        merged = merge_ipos(previous, [], [], now)
        judy, ffm, football = ipo_watch_rows(merged.values(), set(), now)
        self.assertEqual((judy['exchange'], ffm['exchange']), ('Nasdaq Global Market', 'Nasdaq Capital Market'))
        self.assertIsNone(judy['listingDate'])
        self.assertEqual((football['listingDate'], football['status']), ('2026-12-04', '已上市'))
        self.assertEqual(list(ipo_watch_rows(merged.values(), set(), now + timedelta(days=6))), [judy, ffm])
        reuse = dict(rows[2], id='nasdaq-different-deal')
        self.assertEqual(list(ipo_watch_rows([reuse], set(), now)), [reuse])
        self.assertEqual(list(ipo_watch_rows([football], {'FBLLU'}, now)), [])

    def test_core_first_then_least_recently_attempted_even_beyond_original_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); dest = root / 'docs/report'
            dest.mkdir(parents=True)
            (dest / 'trending-stocks.json').write_text(json.dumps({'symbols': ['AAA', 'BBB', 'CCC', 'TSLA', 'AAPL']}))
            queried = []
            def get(url):
                if '/ipo/' in url:
                    return calendar()
                queried.append(url.split('/quote/')[1].split('/')[0])
                # No trade / source problem still counts as an attempt for fairness.
                if '/BBB/' in url:
                    raise requests.ConnectionError()
                return {'data': None}
            for i, expected in enumerate(['AAA', 'BBB', 'CCC', 'AAA']):
                queried.clear()
                collect(root, get, NOW.replace(hour=2+i), limit=len(CORE_QUOTES) + 1)
                self.assertCountEqual(queried, list(CORE_QUOTES)*2 + [expected]*2)
            self.assertIsNone(json.loads((dest / 'extended-quotes/AAA.json').read_text())['pre']['price'])

    def test_previously_published_listed_symbol_stays_in_rotation_after_leaving_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / 'docs/report'
            quotes = report / 'extended-quotes'
            quotes.mkdir(parents=True)
            before = '2026-10-30T22:15:00+00:00'
            for file, symbol in [('AMD', 'AMD'), ('DELISTED', 'DELISTED'), ('MISBOUND', 'OTHER')]:
                (quotes / f'{file}.json').write_text(json.dumps({
                    'version': 1, 'symbol': symbol, 'checkedAt': before,
                    'pre': {}, 'post': {'status': 'ok', 'price': 123, 'asOf': before},
                }))
            (report / 'latest.json').write_text(json.dumps({'groups': [{'items': [{'symbol': 'ACTIVE'}]}]}))
            (report / 'universe.json').write_text(json.dumps({
                'version': 1, 'fields': ['name', 'symbol'], 'markets': {
                    'US': {'rows': [['AMD', 'AMD'], ['Mismatch', 'MISBOUND'], ['New', 'NEW']]},
                    'TW': {'rows': [['Delisted', 'DELISTED']]},
                },
            }))
            attempted = []
            def get(url):
                if '/ipo/' in url:
                    return calendar()
                attempted.append(url.split('/quote/')[1].split('/')[0])
                return payload('pre' if url.endswith('=pre') else 'post')
            collect(root, get, NOW, limit=len(CORE_QUOTES) + 2)
            self.assertCountEqual(attempted, list(CORE_QUOTES)*2 + ['ACTIVE', 'AMD']*2)
            self.assertEqual(json.loads((quotes / 'AMD.json').read_text())['post']['asOf'],
                             '2026-11-04T00:59:53+00:00')
            self.assertEqual(json.loads((quotes / 'DELISTED.json').read_text())['checkedAt'], before)
            self.assertFalse((quotes / 'NEW.json').exists())

    def test_current_tier_never_loses_slots_to_a_large_older_listed_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = root / 'docs/report'; quotes = report / 'extended-quotes'
            quotes.mkdir(parents=True)
            current = ['NEWEST', 'OLDER', 'TIED']
            former = [f'OLD{i:03d}' for i in range(250)]
            (report / 'latest.json').write_text(json.dumps({'groups': [{'items': [{'symbol': s} for s in current]}]}))
            (report / 'universe.json').write_text(json.dumps({
                'version': 1, 'fields': ['symbol'], 'markets': {'US': {'rows': [[s] for s in former]}}}))
            for symbol in current + former:
                # Within each tier the *older slot* decides; tie order stays stable.
                days = (1 if symbol == 'NEWEST' else 2) if symbol in current else (12 if symbol == former[-1] else 10)
                stamp = (NOW - timedelta(days=days)).isoformat()
                (quotes / f'{symbol}.json').write_text(json.dumps({
                    'version': 1, 'symbol': symbol, 'checkedAt': NOW.isoformat(),
                    'pre': {'attemptedAt': stamp}, 'post': {'price': 5, 'asOf': stamp, 'attemptedAt': NOW.isoformat()}}))
            def run(limit, when):
                attempted = []
                def get(url):
                    if '/ipo/' in url:
                        return calendar()
                    attempted.append(url.split('/quote/')[1].split('/')[0])
                    return {'data': None}
                collect(root, get, when, limit=len(CORE_QUOTES) + limit)
                return attempted
            self.assertCountEqual(run(2, NOW), list(CORE_QUOTES) * 2 + ['OLDER', 'TIED'] * 2)
            self.assertCountEqual(run(4, NOW + timedelta(hours=1)), list(CORE_QUOTES) * 2 + (current + [former[-1]]) * 2)

    def test_former_expiry_does_not_slide_and_active_reentry_requires_an_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = root / 'docs/report'; quotes = report / 'extended-quotes'
            quotes.mkdir(parents=True)
            path = quotes / 'EX.json'
            anchor = NOW - timedelta(days=30)
            path.write_text(json.dumps({'version': 1, 'symbol': 'EX', 'checkedAt': NOW.isoformat(),
                'pre': {'attemptedAt': (anchor - timedelta(days=1)).isoformat()},
                'post': {'price': 4, 'asOf': anchor.isoformat(), 'attemptedAt': anchor.isoformat()}}))
            (report / 'universe.json').write_text(json.dumps({
                'version': 1, 'fields': ['symbol'], 'markets': {'US': {'rows': [['EX']]}}}))
            def run(when, current=False, budget=150):
                (report / 'trending-stocks.json').write_text(json.dumps({'symbols': ['EX'] if current else []}))
                requested = []
                def get(url):
                    if '/ipo/' in url:
                        return calendar()
                    if '/EX/' in url:
                        requested.append(url.split('=')[-1])
                    return {'data': None}
                collect(root, get, when, limit=len(CORE_QUOTES) + 1, budget=budget)
                return sorted(requested)
            self.assertEqual(run(NOW - timedelta(days=1)), ['post', 'pre'])
            self.assertEqual(run(NOW), ['post', 'pre'])  # Exactly 30 days still eligible.
            retained = path.read_bytes()
            after = NOW + timedelta(seconds=1)
            self.assertEqual(run(after), [])
            self.assertEqual(path.read_bytes(), retained)
            self.assertEqual(run(after, current=True, budget=0), [])
            self.assertEqual(run(after), [])
            self.assertEqual(path.read_bytes(), retained)
            self.assertEqual(run(after, current=True), ['post', 'pre'])
            self.assertEqual(run(after + timedelta(days=30)), ['post', 'pre'])
            self.assertEqual(run(after + timedelta(days=30, seconds=1)), [])

    def test_unusable_former_anchor_never_uses_trade_time_or_file_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = root / 'docs/report'; quotes = report / 'extended-quotes'
            quotes.mkdir(parents=True)
            expires = (NOW - timedelta(days=31)).isoformat()
            cases = {
                'MISSING': {}, 'BROKEN': {'checkedAt': 'n/a'},
                'NAIVE': {'checkedAt': '2026-11-01T12:00:00'},
                'FUTURE': {'checkedAt': (NOW + timedelta(hours=2)).isoformat()},
                'EXPIRED': {'checkedAt': expires},
                'BADMODE': {'pre': 'bad', 'checkedAt': NOW.isoformat()},
                'BADATTEMPT': {'pre': {'attemptedAt': 'bad'}, 'checkedAt': NOW.isoformat()},
                'BADCLOCK': {'lastActiveAttemptAt': 'bad', 'checkedAt': NOW.isoformat()},
                'DIRTYSLOT': {'pre': {'attemptedAt': 12}, 'lastActiveAttemptAt': NOW.isoformat()},
                'FROZEN': {'lastActiveAttemptAt': expires, 'checkedAt': NOW.isoformat()},
            }
            before = {}
            for symbol, extra in cases.items():
                path = quotes / f'{symbol}.json'
                path.write_text(json.dumps({'version': 1, 'symbol': symbol,
                    'post': {'price': 1, 'asOf': NOW.isoformat()}, **extra}))
                before[path] = path.read_bytes()
            (report / 'universe.json').write_text(json.dumps({'version': 1, 'fields': ['symbol'],
                'markets': {'US': {'rows': [[s] for s in cases]}}}))
            attempted = []
            def get(url):
                if '/ipo/' in url:
                    return calendar()
                attempted.append(url.split('/quote/')[1].split('/')[0])
                return {'data': None}
            collect(root, get, NOW)
            self.assertCountEqual(attempted, list(CORE_QUOTES) * 2)
            self.assertTrue(all(p.read_bytes() == content for p, content in before.items()))

    def test_cutoff_preserves_checked_and_trade_times_and_requeues_unattempted_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); dest = root / 'docs/report'
            calls = []
            def get(url):
                if '/ipo/' in url:
                    return calendar()
                mode = url.split('=')[-1]
                calls.append(mode)
                return payload(mode)
            collect(root, get, NOW, limit=1)
            path = dest / 'extended-quotes/AAPL.json'; before = path.read_bytes()
            calls.clear()
            collect(root, get, NOW.replace(hour=3), limit=2, budget=0)
            self.assertEqual(calls, [])
            self.assertEqual(path.read_bytes(), before)
            self.assertFalse((dest / 'extended-quotes/NVDA.json').exists())
            def partial(hour):
                # First slot starts before the deadline; the other slot does not.
                calls.clear()
                with (patch('build_market_extras.QUOTE_WORKERS', 1),
                      patch('build_market_extras.time.monotonic', side_effect=[0, 0, 10, 11])):
                    collect(root, get, NOW.replace(hour=hour), limit=1, budget=5)
                return calls.copy(), json.loads(path.read_text())
            modes, after = partial(4)
            self.assertEqual(modes, ['pre'])
            self.assertEqual(after['post']['asOf'], json.loads(before)['post']['asOf'])
            self.assertEqual(after['post']['attemptedAt'], NOW.isoformat())
            self.assertEqual(after['pre']['attemptedAt'], NOW.replace(hour=4).isoformat())
            self.assertEqual(partial(5)[0], ['post'])

    def test_slots_share_the_worker_pool_and_coverage_uses_attempt_not_trade_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); dest = root / 'docs/report'
            dest.mkdir(parents=True)
            (dest / 'latest.json').write_text(json.dumps({'version': 1, 'groups': [], 'generatedAt': NOW.isoformat()}))
            (dest / 'trending-stocks.json').write_text(json.dumps({
                'version': 1, 'symbols': ['NEVER'], 'fetchedAt': NOW.isoformat()}))
            # With serialized pre/post for a symbol these two requests cannot
            # both reach the barrier. Both share the existing bounded pool.
            ready = threading.Barrier(2)
            def get(url):
                if '/ipo/' in url:
                    return calendar()
                ready.wait(timeout=2)
                return payload(url.split('=')[-1])
            self.assertEqual(collect(root, get, NOW, limit=1), 0)
            status = json.loads((dest / 'extended-quotes-status.json').read_text())
            self.assertEqual(status['counts'], {'stale': 0, 'missing': 7})
            old_file = dest / 'extended-quotes/AAPL.json'
            snapshot = json.loads(old_file.read_text())
            self.assertNotEqual(snapshot['post']['attemptedAt'], snapshot['post']['asOf'])
            collect(root, lambda url: calendar(), NOW + timedelta(hours=49), limit=1, budget=0)
            status = json.loads((dest / 'extended-quotes-status.json').read_text())
            self.assertEqual(status['counts'], {'stale': 1, 'missing': 7})
            self.assertEqual(json.loads(old_file.read_text()), snapshot)

    def test_cleanup_is_scoped_and_requires_two_recent_complete_rosters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); dest = root / 'docs/report'; folder = dest / 'extended-quotes'
            folder.mkdir(parents=True)
            past = (NOW - timedelta(days=31)).isoformat()
            for symbol in ('EXPIRED', 'LIVE', 'MISMATCH', 'BORDER', 'LEGACY'):
                row = {'version': 1, 'symbol': symbol, 'checkedAt': past}
                if symbol != 'LEGACY':
                    row['lastActiveAttemptAt'] = past
                if symbol == 'MISMATCH':
                    row['symbol'] = 'OTHER'
                if symbol == 'BORDER':
                    row['lastActiveAttemptAt'] = (NOW - timedelta(days=30)).isoformat()
                (folder / f'{symbol}.json').write_text(json.dumps(row))
            outside = dest / 'EXPIRED.json'
            outside.write_text('outside owner')
            (folder / 'LINKED.json').symlink_to(outside)
            valid = {'version': 1, 'groups': [{'items': [{'symbol': 'LIVE'}]}], 'generatedAt': NOW.isoformat()}
            (dest / 'latest.json').write_text(json.dumps(valid))
            def run():
                return collect(root, lambda url: calendar(), NOW, limit=1, budget=0)
            run()
            self.assertTrue((folder / 'EXPIRED.json').exists())
            (dest / 'trending-stocks.json').write_text(json.dumps({
                'version': 1, 'symbols': [], 'fetchedAt': (NOW - timedelta(days=8)).isoformat()}))
            run()
            self.assertTrue((folder / 'EXPIRED.json').exists())
            (dest / 'trending-stocks.json').write_text(json.dumps({'version': 1, 'symbols': [], 'fetchedAt': NOW.isoformat()}))
            run()
            self.assertEqual({p.stem for p in folder.iterdir()}, {'LIVE', 'MISMATCH', 'BORDER', 'LEGACY', 'LINKED'})
            self.assertEqual(outside.read_text(), 'outside owner')
            self.assertEqual(json.loads((dest / 'extended-quotes-status.json').read_text())['expiredRemoved'], 1)
            run()
            self.assertEqual(json.loads((dest / 'extended-quotes-status.json').read_text())['expiredRemoved'], 0)

    def test_legacy_retirement_clock_starts_when_absence_is_verified_and_resets_on_return(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); dest = root / 'docs/report'; folder = dest / 'extended-quotes'
            folder.mkdir(parents=True)
            path = folder / 'EX.json'
            observed = NOW
            old = (NOW - timedelta(days=42)).isoformat()
            base = {'version': 1, 'symbol': 'EX', 'checkedAt': old,
                    'post': {'price': 12, 'asOf': old, 'attemptedAt': old}}
            path.write_text(json.dumps(base))
            absent = folder / 'ABSENT.json'
            absent.write_text(json.dumps({**base, 'symbol': 'ABSENT'}))
            def run(when, members=(), *, valid=True):
                (dest / 'latest.json').write_text(json.dumps({
                    'version': 1, 'groups': [] if valid else None, 'generatedAt': when.isoformat()}))
                (dest / 'trending-stocks.json').write_text(json.dumps({
                    'version': 1, 'fetchedAt': when.isoformat(), 'symbols': list(members)}))
                collect(root, lambda _: calendar(), when, limit=1, budget=0)
            run(observed, valid=False)
            self.assertEqual(json.loads(path.read_text()), base)
            run(observed)
            self.assertEqual(json.loads(path.read_text()), {**base, 'absenceObservedAt': observed.isoformat()})
            run(observed + timedelta(days=30))
            self.assertTrue(path.exists())
            self.assertTrue(absent.exists())
            returned = observed + timedelta(days=31)
            run(returned, ('EX',))
            self.assertFalse(absent.exists())
            self.assertEqual(json.loads(path.read_text()), {**base, 'lastObservedActiveAt': returned.isoformat()})
            run(returned + timedelta(days=1))
            self.assertTrue(path.exists())
            run(returned + timedelta(days=32), valid=False)
            self.assertTrue(path.exists())
            run(returned + timedelta(days=32))
            self.assertFalse(path.exists())

    def test_validated_membership_renews_unquoted_symbols_and_bad_rows_do_not_hide_the_roster(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); dest = root / 'docs/report'; folder = dest / 'extended-quotes'
            folder.mkdir(parents=True)
            path = folder / 'LIVE.json'
            path.write_text(json.dumps({'version': 1, 'symbol': 'LIVE', 'checkedAt': NOW.isoformat(),
                                        'lastActiveAttemptAt': (NOW - timedelta(days=25)).isoformat()}))
            def run(when, items):
                (dest / 'latest.json').write_text(json.dumps({
                    'version': 1, 'groups': [{'items': items}], 'generatedAt': when.isoformat()}))
                (dest / 'trending-stocks.json').write_text(json.dumps({
                    'version': 1, 'fetchedAt': when.isoformat(), 'symbols': []}))
                collect(root, lambda _: calendar(), when, limit=1, budget=0)
                return json.loads((dest / 'extended-quotes-status.json').read_text())
            run(NOW, [{'symbol': 'LIVE'}])
            self.assertEqual(json.loads(path.read_text())['lastObservedActiveAt'], NOW.isoformat())
            self.assertTrue(run(NOW + timedelta(days=6), [])['rosterValidated'])
            self.assertTrue(path.exists())  # left the roster 6 days ago, not 31
            status = run(NOW + timedelta(days=7), [{'symbol': ''}, {'symbol': 'LIVE'}])
            self.assertFalse(status['rosterValidated'])
            self.assertEqual(status['activeSymbols'], 8)  # 7 core + LIVE despite one malformed row

    def test_actual_calendar_shape_includes_new_priced_issuers(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/market-extras/nasdaq-calendar-shape.json').read_text())
        companies = ipo_companies(fixture, NOW.isoformat())
        self.assertEqual({c['symbol'] for c in companies}, {'FAKEF', 'FAKEU', 'FAKEP'})
        priced = next(c for c in companies if c['symbol'] == 'FAKEP')
        self.assertEqual(priced['pricingDate'], '2026-11-02')
        self.assertIsNone(priced['listingDate'])
        self.assertEqual(priced['price'], '10.00')
        self.assertIn('已定價', priced['status'])
        upcoming = next(c for c in companies if c['symbol'] == 'FAKEU')
        self.assertEqual(upcoming['expectedPricingDate'], '2026-11-12')
    def test_empty_current_month_calendar_has_explicit_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            collect(root, lambda url: {'data': {'filed': {'rows': None}, 'upcoming': {'upcomingTable': {'rows': None}}, 'priced': {'rows': None}}} if '/ipo/' in url else {'data': None}, NOW, limit=1)
            value = json.loads((root / 'docs/report/ipo-watch.json').read_text())
            self.assertEqual(value['reason'], '本月行事曆暫無資料')
            self.assertEqual(value['companies'], [])
    def test_actual_trade_time_not_collection_or_regular_close(self):
        value = extended_quote(payload(), 'AAPL', 'post', NOW)
        self.assertEqual(value['price'], 123.45)
        self.assertEqual(value['asOf'], '2026-11-04T00:59:53+00:00')
        self.assertEqual(extended_quote(payload('pre'), 'AAPL', 'post', NOW)['status'], 'unavailable')
    def test_early_close_accepts_actual_post_and_keeps_new_york_date_after_utc_midnight(self):
        now = datetime(2026, 11, 28, 1, 5, tzinfo=timezone.utc)
        early = {'version': 1, 'validFrom': '2026-11-25', 'validTo': '2026-11-28', 'markets': {
            'US': {'timezone': 'America/New_York', 'sessions': {'2026-11-27': {
                'open': int(datetime(2026, 11, 27, 14, 30, tzinfo=timezone.utc).timestamp()),
                'close': int(datetime(2026, 11, 27, 18, tzinfo=timezone.utc).timestamp()), 'earlyClose': True,
            }}},
        }}
        raw = payload('post')
        for clock, expected in [('12:59:00', 'unavailable'), ('13:00:00', 'ok'), ('16:59:00', 'ok'), ('17:00:00', 'unavailable')]:
            with self.subTest(clock=clock):
                raw['data']['lastUpdateInfo'] = ['Data last updated Nov 27, 2026 05:00 PM ET.']
                raw['data']['tradeDetailTable']['rows'][0]['time'] = clock
                val = extended_quote(raw, 'ANT', 'post', now, early)
                self.assertEqual(val['status'], expected)
                if expected == 'ok':
                    self.assertTrue(val['asOf'].startswith('2026-11-27'))
        raw['data']['lastUpdateInfo'] = ['Data last updated Nov 26, 2026 08:00 PM ET.']
        raw['data']['tradeDetailTable']['rows'][0]['time'] = '19:30:00'
        self.assertEqual(extended_quote(raw, 'ANT', 'post', now, early)['status'], 'unavailable')

    def test_ipo_extended_windows_exclude_regular_open_and_after_hours_end(self):
        for mode, time, expected in [('pre', '04:00:00', 'ok'), ('pre', '09:30:00', 'unavailable'),
                                     ('post', '16:00:00', 'ok'), ('post', '20:00:00', 'unavailable')]:
            with self.subTest(mode=mode, time=time):
                raw = payload(mode)
                raw['data']['tradeDetailTable']['rows'][0]['time'] = time
                self.assertEqual(extended_quote(raw, 'ANT', mode, NOW)['status'], expected)

    def test_empty_invalid_and_future_quotes_never_fabricate(self):
        for raw in [{'data': None}, {'data': {}}, {'data': {'previousInfo': 'Market Close: $100'}}]:
            self.assertIsNone(extended_quote(raw, 'AAPL', 'pre', NOW)['price'])
        value = extended_quote(payload(), 'AAPL', 'post', datetime(2026, 11, 1, tzinfo=timezone.utc))
        self.assertIsNone(value['price'])
    def test_calendar_mapping_excludes_priced_and_missing_company(self):
        rows = ipo_companies(calendar(upcoming={'upcomingTable': {'rows': [{'companyName': 'Example', 'proposedTickerSymbol': 'EX', 'expectedPriceDate': '11/12/2026', 'proposedExchange': 'NASDAQ'}]}}, priced={'rows': [{'companyName': 'Already listed'}]}), NOW.isoformat())
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['price'])
        self.assertIsNone(rows[0]['listingDate'])
        self.assertEqual(rows[0]['expectedPricingDate'], '2026-11-12')
    def test_bounded_collection_writes_only_new_snapshots_and_preserves_failed_quote_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); report = root / 'docs/report'; report.mkdir(parents=True)
            permanent = root / 'data/AAPL.csv'; permanent.parent.mkdir(); permanent.write_text('do not change')
            (report / 'latest.json').write_text(json.dumps({'groups': [{'items': [{'symbol': 'AAPL'}, {'symbol': '2330.TW'}]}]}))
            def get(url):
                return calendar() if '/ipo/' in url else payload('pre' if url.endswith('=pre') else 'post')
            collect(root, get, NOW, limit=1)
            path = report / 'extended-quotes/AAPL.json'; before = json.loads(path.read_text())
            def fail(url):
                if '/ipo/' in url:
                    return calendar()
                raise requests.ConnectionError('sensitive raw response')
            self.assertEqual(collect(root, fail, NOW, limit=1), builder.COMPLETE)
            after = json.loads(path.read_text())
            self.assertEqual(collect(root, lambda url: {'data': {}}, NOW, limit=1), builder.FAILED)
            self.assertEqual(json.loads(path.read_text()), after)
            empty = json.loads(path.read_text())
            self.assertEqual(empty['post']['asOf'], before['post']['asOf'])
            self.assertEqual(empty['post']['status'], 'stale')
            self.assertEqual(before['post']['asOf'], after['post']['asOf'])
            self.assertEqual(after['post']['status'], 'stale')
            self.assertNotIn('sensitive', path.read_text())
            self.assertEqual(len(list((report / 'extended-quotes').glob('*.json'))), 1)
            self.assertEqual(permanent.read_text(), 'do not change')
    def test_only_exact_listed_us_tickers_leave_merged_ipo_watch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / 'docs/report'
            (root / 'config').mkdir()
            report.mkdir(parents=True)
            def seed(ticker, name):
                return {'id': name, 'name': name, 'symbol': ticker, 'aliases': ['alias-' + name],
                        'checkedAt': '2026-11-01T00:00:00Z', 'price': None}
            (root / 'config/ipo-watch.json').write_text(json.dumps([
                seed('ANT', 'Anthropic'), seed('ANTX', 'Pending'), seed('', 'Noticker')]))
            (report / 'universe.json').write_text(json.dumps({'version': 1, 'fields': ['name', 'symbol'],
                'markets': {'US': {'rows': [['Listed', 'ANT'], ['Another', 'XYZ'], ['Malformed', '']]},
                           'TW': {'rows': [['Not evidence', 'ANTX']]}}}))
            offering = calendar(priced={'rows': [
                {'companyName': 'Anthropic PBC', 'proposedTickerSymbol': 'ANT'},
                {'companyName': 'Second Listed', 'proposedTickerSymbol': 'XYZ'},
                {'companyName': 'Pending Inc', 'proposedTickerSymbol': 'ANTX'},
                {'companyName': 'No listing yet', 'proposedTickerSymbol': 'QNEW'}]})
            collect(root, lambda url: offering if '/ipo/' in url else payload(), NOW, limit=1)
            actual = json.loads((report / 'ipo-watch.json').read_text())['companies']
            self.assertEqual([item['symbol'] for item in actual], ['ANTX', '', 'QNEW'])
            self.assertEqual(actual[0]['aliases'], ['alias-Pending'])

    def test_priced_issuer_keeps_pricing_and_listing_dates_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'config').mkdir()
            seed = {'id': 'example', 'name': 'Example', 'symbol': 'EX', 'aliases': ['Brand'], 'status': '申請上市', 'price': None, 'listingDate': None, 'checkedAt': '2026-11-01T00:00:00Z'}
            (root / 'config/ipo-watch.json').write_text(json.dumps([seed]))
            def get(url):
                if '/ipo/' in url:
                    return calendar(priced={'rows': [{'companyName': 'Example Inc', 'proposedTickerSymbol': 'EX', 'pricedDate': '11/03/2026', 'proposedSharePrice': '20.00'}]})
                return {'data': None}
            collect(root, get, NOW, limit=1)
            company = json.loads((root / 'docs/report/ipo-watch.json').read_text())['companies'][0]
            self.assertIn('已定價', company['status'])
            self.assertEqual(company['price'], '20.00')
            self.assertIsNone(company['listingDate'])
            self.assertEqual(company['pricingDate'], '2026-11-03')
            self.assertEqual(company['aliases'], ['Brand'])
    def test_schema_rejection_preserves_bytes_and_explicit_zero_expires_only_old_filings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'docs/report/ipo-watch.json'
            fixture = json.loads((Path(__file__).parent / 'fixtures/market-extras/nasdaq-calendar-shape.json').read_text())
            self.assertEqual(collect(root, lambda url: fixture if '/ipo/' in url else payload(), NOW, limit=1), 0)
            before = path.read_bytes()
            for bad in ({}, [], None, {'data': {}}, calendar(filed={}), calendar(priced={'rows': 0}), calendar(upcoming={'rows': 'bad'}), calendar(filed=None), calendar(priced=[]), calendar(upcoming={'upcomingTable': {}}), {'data': {'filed': {'rows': []}, 'priced': {'rows': []}}}):
                with self.subTest(bad=bad):
                    self.assertEqual(collect(root, lambda url, bad=bad: bad if '/ipo/' in url else payload(), NOW, limit=1),
                                     builder.PARTIAL)
                    self.assertEqual(path.read_bytes(), before)
                    self.assertEqual(collect(root, lambda url, bad=bad: bad if '/ipo/' in url else {}, NOW, limit=1),
                                     builder.FAILED)
                    self.assertEqual(path.read_bytes(), before)
            self.assertEqual(collect(root, lambda url: calendar() if '/ipo/' in url else payload(), NOW, limit=1), 0)
            self.assertEqual(json.loads(path.read_text())['companies'], json.loads(before)['companies'])
            self.assertEqual(collect(root, lambda url: calendar() if '/ipo/' in url else payload(),
                                     NOW + timedelta(days=91), limit=1), 0)
            self.assertEqual(json.loads(path.read_text())['companies'], [])
            self.assertNotEqual(path.read_bytes(), before)

    def test_null_calendar_preserves_recent_nasdaq_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'docs/report/ipo-watch.json'
            fixture = json.loads((Path(__file__).parent / 'fixtures/market-extras/nasdaq-calendar-shape.json').read_text())
            self.assertEqual(collect(root, lambda url: fixture if '/ipo/' in url else payload(), NOW, limit=1), 0)
            before = path.read_bytes()
            null_calendar = calendar(filed={'rows': None}, upcoming={'upcomingTable': {'rows': None}}, priced={'rows': None})
            self.assertEqual(collect(root, lambda url: null_calendar if '/ipo/' in url else payload(), NOW, limit=1), 0)
            value = json.loads(path.read_text())
            self.assertEqual(value['reason'], '本月行事曆暫無資料')
            self.assertEqual(value['companies'], json.loads(before)['companies'])
            self.assertNotEqual(path.read_bytes(), before)

    def test_rollover_deduplicates_and_normalizes_real_nasdaq_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'docs/report/ipo-watch.json'
            calls = []
            def getter(url):
                if '/ipo/' not in url:
                    return payload()
                month = url.split('=')[-1]
                calls.append(month)
                common = {'companyName': 'Alpha Inc', 'proposedTickerSymbol': 'ALP', 'dealID': month}
                if month == '2026-12':
                    return calendar(filed={'rows': [{**common, 'filedDate': '12/29/2026', 'listingDate': '13/31/26'}]})
                if month == '2027-01':
                    return calendar(upcoming={'rows': [{**common, 'expectedPriceDate': '01/09/2027'}]})
                return calendar()
            collect(root, getter, datetime(2026, 12, 31, tzinfo=timezone.utc), limit=1)
            self.assertEqual(calls, ['2026-12', '2027-01'])
            calls.clear()
            for day in (2, 10):
                collect(root, getter, datetime(2027, 1, day, tzinfo=timezone.utc), limit=1)
                company, = json.loads(path.read_text())['companies']
                self.assertEqual(company['filedDate'], '2026-12-29')
                self.assertEqual(company['expectedPricingDate'], '2027-01-09')
                self.assertIsNone(company['listingDate'])
            self.assertEqual(calls, ['2027-01', '2027-02', '2026-12', '2027-01', '2027-02'])

class MarketExtrasZeroOutputRotationTests(unittest.TestCase):
    def test_two_failed_slots_cover_new_symbols_without_saving_attempts(self):
        now = datetime(2026, 12, 19, 0, 54, tzinfo=timezone.utc)
        candidates = [f'ZZ{i:03d}' for i in range(233)]

        class VirtualPool:
            def __init__(self, max_workers):
                if max_workers != 6:
                    raise AssertionError(f'Unexpected worker cap: {max_workers}')

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def submit(self, fn, *args):
                return Mock(result=lambda: fn(*args))

        def attempts(when, run_number, modes=('post',)):
            clock = 0
            sent = []

            def waves(futures):
                nonlocal clock
                for i, future in enumerate(futures):
                    clock = (i // 6) * 12
                    yield future

            def fetch(url):
                if '/ipo/' in url:
                    raise requests.ReadTimeout()
                sent.append((url.split('/quote/')[1].split('/')[0], url.rsplit('=', 1)[1]))
                raise requests.ReadTimeout()

            def read(path, default=None):
                return {} if path.name in {'trending-stocks.json', 'latest.json'} else default

            with (patch.object(builder, 'read', side_effect=read),
                  patch.object(builder, 'roster', side_effect=lambda *_: candidates.copy()),
                  patch.object(builder, 'previously_quoted_listings', return_value={}),
                  patch.object(builder.time, 'monotonic', side_effect=lambda: clock),
                  patch.object(builder, 'ThreadPoolExecutor', VirtualPool),
                  patch.object(builder, 'as_completed', side_effect=waves),
                  patch.object(builder, 'write') as write):
                result = collect(Path('/in-memory'), fetch, when, modes=modes, quote_run_number=run_number)
                write.assert_not_called()
            self.assertEqual(result, builder.FAILED)
            self.assertEqual(len(sent), 78)
            self.assertEqual(len(set(sent)), 78)
            self.assertEqual([s for s, _ in sent[:7]], list(CORE_QUOTES))
            self.assertTrue(all(mode == modes[0] for _, mode in sent))
            return sent

        self.assertEqual(attempts(now, None), attempts(now + timedelta(hours=1), None))
        first = attempts(now, 201)
        second = attempts(now + timedelta(hours=1), 202)
        self.assertEqual(len(set(first + second)), 149)
        self.assertEqual(first, attempts(now + timedelta(hours=6), 201))  # Retry after NY midnight.
        pre = attempts(now, 201, ('pre',))
        self.assertNotEqual([s for s, _ in pre[7:]], [s for s, _ in first[7:]])

    def test_github_reruns_share_run_key_and_bad_environment_keeps_previous_order(self):
        for attempt in ('1', '7'):
            with self.subTest(attempt=attempt), patch.dict(builder.os.environ, {
                    'GITHUB_ACTIONS': 'true', 'GITHUB_RUN_NUMBER': '201', 'GITHUB_RUN_ATTEMPT': attempt},
                    clear=True):
                self.assertEqual(builder.github_quote_run_number(), 201)
        for value in ('', '0', '1.0', ' -2 ', '２０２', '9' * 13):
            with self.subTest(value=value), patch.dict(builder.os.environ, {
                    'GITHUB_ACTIONS': 'true', 'GITHUB_RUN_NUMBER': value}, clear=True):
                self.assertIsNone(builder.github_quote_run_number())
        with patch.dict(builder.os.environ, {'GITHUB_RUN_NUMBER': '201'}, clear=True):
            self.assertIsNone(builder.github_quote_run_number())

    def test_rotation_never_crosses_roster_or_attempt_priorities(self):
        prior = NOW - timedelta(hours=1)
        older = NOW - timedelta(hours=2)
        cursor = {('AA', 'post'): prior, ('BB', 'post'): older, ('CC', 'pre'): prior}
        retained = {'RET': ({}, older)}
        with (patch.object(builder, 'read', return_value={}),
              patch.object(builder, 'previously_quoted_listings', return_value=retained)):
            for mode in ('pre', 'post'):
                queue = quote_queue(Path('/in-memory'), ['AA', 'BB', 'CC', 'DD', 'HOT'], 20, NOW,
                                    priority=['HOT'], run_number=3, modes=(mode,), cursor=cursor)
                symbols = [s for s, _, _ in queue]
                self.assertEqual(symbols[:8], [*CORE_QUOTES, 'HOT'])
                self.assertEqual(symbols[-1], 'RET')
                self.assertEqual(len(set(symbols)), len(symbols))
                if mode == 'post':
                    self.assertEqual(set(symbols[8:10]), {'CC', 'DD'})
                    self.assertEqual(symbols[10:12], ['BB', 'AA'])
                else:
                    self.assertEqual(symbols[-2], 'CC')

    def test_real_pool_keeps_six_inflight_and_never_submits_duplicate_symbol_mode(self):
        rendezvous = threading.Barrier(6, timeout=10)
        lock = threading.Lock()
        active = peak = 0
        sent = []

        def fetch(url):
            nonlocal active, peak
            if '/ipo/' in url:
                raise requests.ReadTimeout()
            with lock:
                sent.append(url)
                early = len(sent) <= 6
                active += 1
                peak = max(peak, active)
            try:
                if early:
                    rendezvous.wait()
                raise requests.ReadTimeout()
            finally:
                with lock:
                    active -= 1

        with (patch.object(builder, 'read', return_value={}),
              patch.object(builder, 'roster', return_value=['AA', 'BB', 'CC']),
              patch.object(builder, 'previously_quoted_listings', return_value={}),
              patch.object(builder, 'write') as write):
            result = collect(Path('/in-memory'), fetch, NOW, limit=10, quote_run_number=201)
            write.assert_not_called()
        self.assertEqual(result, builder.FAILED)
        self.assertEqual(peak, 6)
        self.assertEqual(len(sent), 20)
        self.assertEqual(len(set(sent)), 20)


if __name__ == '__main__': unittest.main()
