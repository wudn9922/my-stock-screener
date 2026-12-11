"""Mock official gap recovery; all archive paths are temporary and local."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import yaml

from scripts import official_tw_quotes as official, tw_archive_gap_recovery as gap
from scripts import kline_archive_git

DAY = '2025-08-01'
NEIGHBORS = ['2025-07-30', '2025-07-31', '2025-08-04', '2025-08-05']
DAYS = sorted([*NEIGHBORS, DAY])


def index(root, symbol, rows, absent=False):
    f = root / f'tw/{symbol}/2025.csv'
    f.parent.mkdir(parents=True)
    if not absent:
        f.write_text(gap.archive.csv_text(rows))
    target = root / f'index/{gap.archive.instrument_url_path(symbol)}.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        'version': 1, 'symbol': symbol, 'kind': 'stock', 'firstDate': rows[0][0], 'years': {
            '2025': {'rows': len(rows), 'firstDate': rows[0][0], 'lastDate': rows[-1][0]},
        },
    }))


def row(day, close=100, volume=30):
    return gap.archive.normalize([day, *(close,)*4, volume])


class TwGapTests(unittest.TestCase):
    def test_gap_and_zero_and_missing_file_are_separate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            index(root, '7710.TW', [row(d) for d in NEIGHBORS])
            index(root, '7889.TWO', [row(d, volume=(0 if d == DAY else None if d == NEIGHBORS[0] else 25)) for d in DAYS])
            index(root, '6236.TWO', [row(d) for d in DAYS], absent=True)
            index(root, '^TWII', [row(d, volume=0) for d in DAYS])
            (root / 'manifest.json').write_text(json.dumps({'markets': {'tw': {
                'symbols': ['7710.TW', '7889.TWO', '6236.TWO', '^TWII', '7621.TW'], 'symbolCount': 5,
            }}}))
            coverage, candidates = gap.coverage(root, DAYS, DAYS[0], DAYS[-1])
            self.assertEqual(candidates, {DAY: {'7710.TW'}})
            self.assertEqual(coverage['flatZeroRows'], 1)
            self.assertEqual(coverage['unknownVolumeRows'], 1)
            self.assertEqual(coverage['missingIndexedFiles'], 1)
            self.assertEqual(coverage['symbolsMissingAllIndexedFilesInWindow'], 1)
            self.assertEqual(coverage['indexedSymbols'], 4)
            self.assertEqual(coverage['indexesMissingFromManifestRoster'], 1)
            self.assertEqual(coverage['status'], 'partial')
            self.assertEqual(coverage['interiorMissingRows'], 1)
            self.assertEqual(gap.coverage(root, [DAY], DAY, DAY)[1], {DAY: {'7710.TW'}})

    def test_index_series_and_unknown_roster_are_not_repair_targets(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            index(root, '^TWII', [row(d) for d in NEIGHBORS])
            index(root, '7710.TW', [row(d) for d in DAYS])
            coverage, candidates = gap.coverage(root, DAYS, DAYS[0], DAYS[-1])
            self.assertEqual(candidates, {})  # A missing index bar is not a stock repair target.
            self.assertIsNone(coverage['indexesMissingFromManifestRoster'])
            self.assertEqual(coverage['status'], 'unknown')

    def test_repair_patches_include_newly_created_files(self):
        for name in ('kline-archive-tw-gaps.yml', 'kline-archive-official-repair.yml'):
            text = (Path(__file__).resolve().parents[1] / '.github/workflows' / name).read_text()
            self.assertIn('git -C .cache/kline-archive add -A\n', text, name)
            self.assertIn('diff --cached --binary', text, name)
            self.assertNotIn('kline-archive diff --binary', text, name)

    def test_official_required_and_no_observation_never_invents_bar(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for s in ('7710.TW', '7889.TWO', '6236.TWO'):
                index(root, s, [row(d) for d in NEIGHBORS])
            client = Mock()
            client.neighbors.return_value = NEIGHBORS
            client.records = {f'twse-{DAY}': {'url': 'https://www.twse.com.tw/verified-fixture'}}
            def observations(day):
                if day == DAY:
                    return {'7710.TW': (DAY, 100, 100, 100, 100, 25)}, {
                        '7889.TWO': 'official-no-trade-or-missing-ohlc',
                    }
                return ({s: (day, 100, 100, 100, 100, 50) for s in ('7710.TW', '7889.TWO', '6236.TWO')}, {})
            client.observations.side_effect = observations
            health, detail, ops = gap.plan(root, client, DAYS[0], DAYS[-1], sessions=DAYS)
            self.assertEqual(health['interiorMissingRows'], 3)
            self.assertEqual([(op['symbol'], op['date'], op['row'][5]) for op in ops], [('7710.TW', DAY, '25')])
            self.assertEqual({r['reason'] for r in detail['days'][0]['skipped']},
                             {'no-official-observation', 'official-no-trade-or-missing-ohlc'})
            self.assertEqual(client.neighbors.call_count, 1)
            self.assertNotIn(DAY, {r[0] for r in gap.archive.symbol_rows(root, '7710.TW')})
            client.observations.side_effect = ValueError('Source unavailable')
            with self.assertRaisesRegex(ValueError, 'Source unavailable'):
                gap.plan(root, client, DAYS[0], DAYS[-1], sessions=DAYS)

    def test_missing_inventory_and_limits_do_not_look_like_health(self):
        with TemporaryDirectory() as tmp:
            root, client = Path(tmp), Mock()
            health, _, none = gap.plan(root, client, DAYS[0], DAYS[-1], sessions=DAYS)
            self.assertEqual(health['status'], 'unavailable')
            self.assertEqual(none, [])
            client.neighbors.assert_not_called()
            for args in (('2024-01-01', '2025-01-02', 1), (DAYS[0], DAYS[-1], 5)):
                with self.assertRaisesRegex(ValueError, '1–4'):
                    gap.plan(root, client, *args[:2], sessions=DAYS, max_dates=args[2])

    def test_workflow_remains_manual_read_only_by_default_and_verifies_exact_tip(self):
        root = Path(__file__).resolve().parents[1]
        workflow = yaml.load((root / '.github/workflows/kline-archive-tw-gaps.yml').read_text(),
                             Loader=yaml.BaseLoader)
        before = yaml.load((root / '.github/workflows/kline-archive-official-repair.yml').read_text(),
                           Loader=yaml.BaseLoader)
        self.assertEqual(workflow['concurrency'], before['concurrency'])
        self.assertEqual(set(workflow['on']), {'workflow_dispatch'})
        self.assertEqual(workflow['on']['workflow_dispatch']['inputs']['apply']['default'], 'false')
        self.assertEqual(workflow['permissions']['contents'], 'read')
        self.assertNotIn('permissions', workflow['jobs']['prepare'])
        publisher = workflow['jobs']['publish']
        self.assertIn("github.ref == 'refs/heads/main' && inputs.apply", publisher['if'])
        steps = '\n'.join(str(step.get('run', '')) for step in publisher['steps'])
        self.assertIn('$(git -C "$archive_dir" rev-parse HEAD)', steps)
        self.assertIn('apply --check', steps)
        self.assertLess(steps.index('scripts/kline_archive.py verify'), steps.index('push origin'))
        self.assertNotIn('--force', steps)


NOW = datetime(2025, 8, 6, tzinfo=timezone.utc)


def report_payload(market, day=DAY):
    fields = official.QUOTE_FIELDS[market]
    if market == 'twse':
        rows = [
            ['1111', '10', '10', '10', '10', '55'],
            ['1112', '10', '10', '10', '10', '55'],
            ['7710', '--', '--', '--', '--', '0'],
            ['7711', '100', '100', '100', '100', '55'],
            ['7712', '--', '--', '--', '--', '55'],
            ['7713', '10', '10', '10', '10', '--'],
        ]
    else:
        rows = [['6488', '100', '100', '100', '100', '30']]
    table = dict(fields=fields, data=rows, total=len(rows))
    if market == 'tpex':
        table['date'] = '114/08/01'
    return dict(stat='OK', date=day.replace('-', ''), tables=[table])


def remote_response(payload=None, status=200):
    response = Mock()
    response.status_code = status
    raw = json.dumps(payload).encode() if payload is not None else b'{"tables":['
    response.iter_content.return_value = [raw]
    manager = Mock()
    manager.__enter__ = Mock(return_value=response)
    manager.__exit__ = Mock(return_value=False)
    return manager


class VerifiedNoBarTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'archive'
        self.cache = Path(temp.name) / 'cache'
        self.cache.mkdir()
        self.path = self.root / gap.receipts.NAME
        for symbol in ('1111.TW', '1112.TW'):
            index(self.root, symbol, [row(d, close=10) for d in DAYS])
        for symbol in ('7710.TW', '7711.TW', '7712.TW', '7713.TW', '7714.TW'):
            index(self.root, symbol, [row(d) for d in NEIGHBORS])
        for day in NEIGHBORS:
            quotes = report_payload('twse', day)
            quotes['tables'][0]['data'][2] = ['7710', *(['100'] * 4), '55']
            (self.cache / f'twse-{day}.json').write_text(json.dumps(quotes))
            tpex = dict(stat='ok', date=day.replace('-', ''), tables=[
                dict(fields=official.QUOTE_FIELDS['tpex'], data=[])])
            (self.cache / f'tpex-{day}.json').write_text(json.dumps(tpex))
            (self.cache / f'twii-{day[:8]}01.json').write_text(json.dumps(dict(
                stat='OK', date=day[:8].replace('-', '')+'01',
                fields=['日期', '開盤指數', '最高指數', '最低指數', '收盤指數'], data=[])))
        (self.cache / f'tpex-{DAY}.json').write_text(json.dumps(report_payload('tpex')))
        for target in (official, gap.receipts):
            guard = patch.object(target, 'MIN_COMPLETE_QUOTE_ROWS', 2)
            guard.start()
            self.addCleanup(guard.stop)
        self.client = official.OfficialClient(self.cache)
        self.client.neighbors = Mock(return_value=NEIGHBORS)
        self.payload = report_payload('twse')
        self.key = f'tw/7710.TW/{DAY}'

    def plan(self, now=NOW, *, reject=None):
        result = {}
        responses = [remote_response(self.payload)] if reject is None else [
            remote_response(status=reject), remote_response(status=reject)]
        with patch('requests.get', side_effect=responses) as fetch, patch.object(official.time, 'sleep'):
            args = dict(sessions=DAYS, now=now, receipt_update=result)
            health, detail, operations = gap.plan(self.root, self.client, DAYS[0], DAYS[-1], **args)
        return health, detail, operations, result, fetch.call_count

    def test_only_explicit_zero_on_full_report_suppresses_one_gap(self):
        health, detail, ops, update, calls = self.plan()
        self.assertEqual(calls, 1)
        self.assertEqual(health['interiorMissingRows'], 5)
        self.assertEqual(health['confirmedNoBar'], 0)
        self.assertEqual(set(update['receipts']), {self.key})
        self.assertEqual([(item['symbol'], item['row'][5]) for item in ops], [('7711.TW', '55')])
        self.assertIsNotNone(detail['days'][0]['skipped'])
        self.assertNotIn(DAY, {r[0] for r in gap.archive.symbol_rows(self.root, '7710.TW')})
        gap.repair.write_json(self.path, update)
        health, _, _, update, _ = self.plan(NOW + timedelta(days=1))
        self.assertEqual(health['interiorMissingRows'], 5)
        self.assertEqual(health['confirmedNoBar'], 1)
        self.assertEqual(health['unresolvedMissingRows'], 4)
        self.assertEqual(update, {})  # Re-reading during the TTL does not extend it.

    def test_declared_count_or_independent_roster_disagreement_keeps_no_bar_unknown(self):
        for reason in ('declared-count', 'witness-roster', 'before-close'):
            with self.subTest(reason=reason):
                self.client.fresh.clear()
                self.payload = report_payload('twse')
                now = NOW
                table = self.payload['tables'][0]
                if reason != 'before-close':
                    table['data'] = table['data'][1:]  # well-formed JSON, missing a known trading security
                    if reason == 'witness-roster':
                        table['total'] = len(table['data'])  # valid count does not prove full-market coverage
                else:
                    now = datetime(2025, 8, 1, 5, 29, 59, tzinfo=timezone.utc)
                _, detail, _, update, _ = self.plan(now)
                self.assertEqual(update, {})
                self.assertGreater(detail['noBarReceipts']['sourceUnverified'], 0)

    def test_exact_expiry_disregards_disk_cache_and_revalidates_online(self):
        _, _, _, update, _ = self.plan()
        gap.repair.write_json(self.path, update)
        self.client = official.OfficialClient(self.cache)  # Fresh process; old cache would claim zero.
        self.client.neighbors = Mock(return_value=NEIGHBORS)
        self.payload = report_payload('twse')
        self.payload['tables'][0]['data'][2] = ['7710', *(['100'] * 4), '55']
        health, _, ops, update, calls = self.plan(NOW + gap.receipts.TTL)
        self.assertEqual(calls, 1)
        self.assertEqual(health['confirmedNoBar'], 0)
        self.assertNotIn(self.key, update['receipts'])
        self.assertIn('7710.TW', [item['symbol'] for item in ops])

    def test_future_invalid_superseded_and_filled_receipts_are_not_reused(self):
        _, _, _, update, _ = self.plan()
        gap.repair.write_json(self.path, update)
        self.assertEqual(gap.prune_receipts(self.root, update['receipts'], NOW-timedelta(seconds=1), {}), {})
        self.assertEqual(gap.prune_receipts(self.root, update['receipts'], NOW, {DAY: {}}), {})
        # A newly filled CSV row wins even if the prior receipt is within its 30 days.
        file = self.root / 'tw/7710.TW/2025.csv'
        file.write_text(gap.archive.csv_text([row(d) for d in DAYS]))
        self.assertEqual(gap.prune_receipts(self.root, update['receipts'], NOW, {}), {})
        for invalid in ('{', '{"version":2,"receipts":{}}'):
            self.path.write_text(invalid, encoding='utf-8')
            self.assertEqual(gap.receipts.read(self.root), ({}, 'invalid'))
            with self.assertRaisesRegex(ValueError, 'Invalid TW zero-volume receipt'):
                gap.receipts.read(self.root, strict=True)

    def test_http_error_and_truncated_json_do_not_create_evidence(self):
        _, detail, ops, update, calls = self.plan(reject=403)
        self.assertEqual(calls, 2)  # Only the two existing official URL alternatives.
        self.assertFalse(ops or update)
        self.assertEqual(detail['days'][0]['skippedByReason'], {'source-unverified': 5})
        self.assertEqual(detail['noBarReceipts']['sourceUnverified'], 5)
        with patch('requests.get', side_effect=[remote_response(), remote_response()]), patch.object(official.time, 'sleep'):
            with self.assertRaisesRegex(ValueError, 'No valid official JSON'):
                self.client.get('twse', DAY, fresh=True)
        self.assertFalse(self.path.exists())

    def test_fresh_http_500_repairs_cached_positive_bar_but_cannot_prove_no_trade(self):
        path = self.cache / f'twse-{DAY}.json'
        raw = json.dumps(self.payload).encode()
        path.write_bytes(raw)
        _, detail, ops, update, calls = self.plan(reject=500)
        self.assertEqual(calls, 1)  # Do not retry a failed proof through the repair path.
        self.assertEqual([(op['symbol'], op['row'], op['factor']) for op in ops],
                         [('7711.TW', list(row(DAY, volume=55)), '1')])
        gap.repair.apply_backfill(self.root, ops, rebuild_manifest=False)
        self.assertIn(row(DAY, volume=55), gap.archive.symbol_rows(self.root, '7711.TW'))
        skipped = {entry['symbol']: entry['reason'] for entry in detail['days'][0]['skipped']}
        self.assertEqual(skipped['7710.TW'], 'source-unverified')  # Cache explicitly reported zero.
        self.assertEqual(detail['noBarReceipts']['sourceUnverified'], 4)
        self.assertEqual(detail['noBarReceipts']['proposed'], [])
        self.assertFalse(update or self.path.exists())
        self.assertEqual(path.read_bytes(), raw)

    def test_truncated_http_200_keeps_cache_and_repairs_positive_row_without_receipt(self):
        path = self.cache / f'twse-{DAY}.json'
        raw = json.dumps(self.payload).encode()
        path.write_bytes(raw)
        stamp = '2025-08-02T00:01:00+00:00'
        meta = path.with_suffix('.source.json')
        source = json.dumps({'url': official.urls(DAY)['twse'], 'sha256': sha256(raw).hexdigest(),
                             'fetchedAt': stamp}).encode()
        meta.write_bytes(source)
        table = self.payload['tables'][0]
        table['totalCount'] = table.pop('total')
        table['data'] = [r for r in table['data'] if r[0] != '7711']
        # Still a parseable dated HTTP 200 with two positive traded securities.
        self.assertEqual(len(official.daily_quotes(self.payload, 'twse', DAY)[0]), 2)
        _, detail, ops, update, calls = self.plan()
        self.assertEqual(calls, 1)
        self.assertEqual([(op['symbol'], op['row']) for op in ops], [('7711.TW', list(row(DAY, volume=55)))])
        self.assertEqual((path.read_bytes(), meta.read_bytes()), (raw, source))
        self.assertEqual(self.client.collection_times[f'twse-{DAY}'], stamp)
        skipped = {r['symbol']: r['reason'] for r in detail['days'][0]['skipped']}
        self.assertEqual(skipped['7710.TW'], 'source-unverified')
        self.assertFalse(update or self.path.exists())

    def test_valid_partial_or_unscoped_totals_do_not_block_positive_quotes(self):
        for shape in ('no-count', 'unknown-count', 'page', 'multi-table-summary', 'matching'):
            with self.subTest(shape=shape):
                payload = report_payload('twse')
                table = payload['tables'][0]
                del table['total']
                if shape == 'page':
                    payload.update(pagination={'page': 1, 'pageSize': len(table['data'])})
                    table['totalCount'] = 100
                elif shape == 'multi-table-summary':
                    payload['tables'].append({'fields': ['指數'], 'data': [['收盤']]})
                    payload['totalCount'] = len(table['data']) + 1
                elif shape == 'unknown-count':
                    table['totalCount'] = '未提供'
                elif shape == 'matching':
                    payload['totalCount'] = str(len(table['data']))
                client = official.OfficialClient(self.cache)
                with patch('requests.get', return_value=remote_response(payload)), patch.object(official.time, 'sleep'):
                    self.assertTrue(client.refresh_receipt_source('twse', DAY))
                self.assertIn('7711.TW', client.get('twse', DAY)[0])
                if shape in ('page', 'multi-table-summary', 'unknown-count'):
                    self.assertIsNone(client.zero_reports[f'twse-{DAY}'])

    def test_failed_fresh_report_never_overwrites_good_cached_bytes_or_provenance(self):
        key = 'twse-' + DAY
        raw = json.dumps(self.payload).encode()
        path = self.cache / (key + '.json')
        path.write_bytes(raw)
        meta = path.with_suffix('.source.json')
        stamp = '2025-08-02T00:01:00+00:00'
        metadata = json.dumps({'sha256': sha256(raw).hexdigest(), 'url': official.urls(DAY)['twse'],
                               'fetchedAt': stamp}).encode()
        meta.write_bytes(metadata)
        good = self.client.get('twse', DAY)
        for bad in (dict(stat=official.NO_DATA), dict(stat='OK', date='20250801', tables=[None]),
                    dict(stat='OK', date='20250801', tables=[dict(fields=official.QUOTE_FIELDS['twse'], data=[])])):
            with self.subTest(bad=bad), patch('requests.get', return_value=remote_response(bad)), patch.object(official.time, 'sleep'):
                self.assertFalse(self.client.refresh_receipt_source('twse', DAY))
                self.assertNotIn(key, self.client.fresh)
                self.assertEqual(self.client.records[key]['sha256'], sha256(raw).hexdigest())
                self.assertEqual(self.client.get('twse', DAY), good)
                self.assertEqual(self.client.collection_times[key], stamp)
                self.assertEqual((path.read_bytes(), meta.read_bytes()), (raw, metadata))

    def test_one_failed_market_day_keeps_peer_market_and_other_dates_repairable(self):
        # day1 TWSE proof fails without any disk cache; same-day TPEx and a
        # separate TWSE day still have enough independent cached anchors.
        day2 = NEIGHBORS[2]
        for symbol in ('6488.TWO', '7700.TW'):
            missing = DAY if symbol.endswith('.TWO') else day2
            index(self.root, symbol, [row(d) for d in DAYS if d != missing])
        for d in NEIGHBORS:
            path = self.cache / f'tpex-{d}.json'
            quoted = report_payload('tpex', d)
            yy, mm, dd = d.split('-')
            quoted['tables'][0]['date'] = f'{int(yy)-1911}/{mm}/{dd}'
            path.write_text(json.dumps(quoted))
            path = self.cache / f'twse-{d}.json'
            quoted = json.loads(path.read_text())
            quoted['tables'][0]['data'].append(['7700', *(['100']*4), '55'])
            quoted['tables'][0]['total'] += 1
            path.write_text(json.dumps(quoted))
        # Day2 has two earlier anchors and one later, all available in the cache.
        self.client.neighbors.side_effect = lambda d: NEIGHBORS if d == DAY else [NEIGHBORS[0], NEIGHBORS[1], DAY, NEIGHBORS[3]]
        responses = [remote_response(report_payload('tpex')), remote_response(dict(stat=official.NO_DATA)),
                     remote_response(json.loads((self.cache / f'twse-{day2}.json').read_text()))]
        with patch('requests.get', side_effect=responses) as fetch, patch.object(official.time, 'sleep'):
            _, detail, ops = gap.plan(self.root, self.client, DAYS[0], DAYS[-1], sessions=DAYS,
                                      now=NOW, receipt_update={})
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual({(o['symbol'], o['date']) for o in ops}, {('6488.TWO', DAY), ('7700.TW', day2)})
        self.assertEqual(detail['days'][0]['skippedByReason']['source-unverified'], 5)
        self.assertEqual(detail['noBarReceipts']['sourceUnverified'], 5)

    def test_midnight_taipei_is_first_valid_time_for_zero_volume(self):
        cutoff = datetime(2025, 8, 1, 16, 0, tzinfo=timezone.utc)
        _, _, _, early, _ = self.plan(cutoff - timedelta(seconds=1))
        self.assertFalse(early)
        # New run at midnight, not reliance on a preliminary intraday report.
        self.client = official.OfficialClient(self.cache)
        self.client.neighbors = Mock(return_value=NEIGHBORS)
        _, _, _, valid, _ = self.plan(cutoff)
        self.assertIn(self.key, valid['receipts'])
        bad = valid['receipts'][self.key].copy()
        bad.update(checkedAt=(cutoff - timedelta(seconds=1)).isoformat(),
                   expiresAt=(cutoff - timedelta(seconds=1) + gap.receipts.TTL).isoformat())
        with self.assertRaisesRegex(ValueError, 'Invalid official TW'):
            gap.receipts.parse_entry(self.key, bad)

    def test_offline_cache_cannot_create_new_evidence(self):
        _, _, _, _, _ = self.plan()
        self.client = official.OfficialClient(self.cache, offline=True)
        self.client.neighbors = Mock(return_value=NEIGHBORS)
        _, _, _, update, calls = self.plan(NOW + gap.receipts.TTL)
        self.assertEqual(calls, 0)
        self.assertFalse(update)

    def test_metadata_only_dry_run_and_exact_base_guard(self):
        _, _, _, payload, _ = self.plan()
        archive_root = self.root.parent / 'transaction'
        archive_root.mkdir()
        git = gap.repair.git
        git(archive_root, 'init', '--initial-branch=kline-archive')
        gap.archive.initialize(archive_root)
        git(archive_root, 'add', '-A')
        git(archive_root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
            'commit', '-m', 'fixture initial archive')
        base = git(archive_root, 'rev-parse', 'HEAD')
        path = self.root.parent / 'report.json'
        def plan_metadata(*args, receipt_update, **kwargs):
            receipt_update.update(payload)
            return {}, {'days': []}, []
        with patch.object(gap, 'plan', side_effect=plan_metadata):
            report = gap.run(archive_root, path, self.cache, DAY, DAY)
            self.assertFalse(report['applied'])
            self.assertEqual(git(archive_root, 'status', '--porcelain'), '')
            report = gap.run(archive_root, path, self.cache, DAY, DAY, apply=True)
            self.assertTrue(report['applied'])
        self.assertEqual(git(archive_root, 'rev-parse', 'HEAD'), base)
        self.assertEqual(gap.receipts.read(archive_root, strict=True)[0], payload['receipts'])
        kline_archive_git.assert_archive(archive_root)
        gap.archive.verify(archive_root, base)
        original_manifest = (archive_root / 'manifest.json').read_bytes()
        (archive_root / gap.receipts.NAME).write_text('{"version":1,"receipts":{"broken":{}}}')
        with self.assertRaisesRegex(ValueError, 'Invalid TW zero-volume receipt'):
            gap.archive.verify(archive_root, base, refresh_manifest=True)
        self.assertEqual((archive_root / 'manifest.json').read_bytes(), original_manifest)
        with self.assertRaisesRegex(ValueError, 'clean dedicated archive'):
            gap.run(archive_root, path, self.cache, DAY, DAY, apply=True)

    def test_new_official_revision_cancels_receipt_even_before_expiry(self):
        _, _, _, update, _ = self.plan()
        gap.repair.write_json(self.path, update)
        self.client = official.OfficialClient(self.cache)
        self.client.neighbors = Mock(return_value=NEIGHBORS)
        self.payload['tables'][0]['data'][2] = ['7710', *(['100'] * 4), '55']
        health, _, ops, update, calls = self.plan(NOW+timedelta(days=1))
        self.assertEqual(calls, 1)
        self.assertEqual(health['confirmedNoBar'], 0)
        self.assertNotIn(self.key, update['receipts'])
        self.assertIn('7710.TW', [item['symbol'] for item in ops])

    def test_tpex_proof_is_market_specific_and_requires_roc_date(self):
        payload = report_payload('tpex')
        table = payload['tables'][0]
        table['data'].append(['7710', '--', '--', '--', '--', '0'])
        table['total'] += 1
        parsed = official.daily_quotes(payload, 'tpex', DAY)
        self.assertEqual(official.explicit_zero_report(payload, 'tpex', DAY, parsed)['zero'], {'7710.TWO'})
        del table['date']
        parsed = official.daily_quotes(payload, 'tpex', DAY)
        self.assertIsNone(official.explicit_zero_report(payload, 'tpex', DAY, parsed))
