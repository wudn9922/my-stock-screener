"""Mock official gap recovery; all archive paths are temporary and local."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import yaml

from scripts import tw_archive_gap_recovery as gap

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
        'version': 1, 'symbol': symbol, 'years': {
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
