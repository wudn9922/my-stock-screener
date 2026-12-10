import csv
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from test_full_market_breakouts import full
from test_breakouts import make_bars, flat_then

r = full.regimes


class BreakoutRegimeTest(unittest.TestCase):
    def test_boundaries_and_unavailable(self):
        assert [r.regime(x) for x in (0, 39.99, 40, 59.99, 60, 100)] == ['weak', 'weak', 'medium', 'medium', 'strong', 'strong']
        assert all(r.regime(x) is None for x in (None, float('nan'), float('inf'), -1, 101, True))


    def test_signal_day_only_same_cohorts_and_distinct_median_denominator(self):
        frame = make_bars(flat_then([102, 103, 104, 105, 106, 107, 108]))
        frames = {'TEST': frame}
        spec = [s for s in full.bo.STRATEGIES if s['key'] == 'box20']
        def compute(breadth):
            return full.bo.build_market(frames, 'test', 'us', strategy_specs=spec, breadth=breadth)
        signal = frame.index[-7].date().isoformat()
        today = frame.index[-1].date().isoformat()
        old = compute(None)
        new = compute({signal: 20, today: 70})
        assert new['currentRegime'] == 'strong'
        for window, value in new['windows'].items():
            bucket = value['strategies']['box20'].pop('byRegime')
            stats = old['windows'][window]['strategies']['box20']
            assert bucket['weak']['comparison'] == stats['comparison']
            assert bucket['weak']['returnN'] == stats['maturedN']
            assert bucket['weak']['medianReturn'] == stats['medianReturn']
            assert bucket['strong']['comparison']['completeN'] == 0
        assert new.pop('currentRegime') == 'strong' and new == old
        assert old['windows']['1m']['strategies']['box20']['comparison']['completeN'] == 1
        missing = compute({today: 70})['windows']['1m']['strategies']['box20']['byRegime']
        assert missing['unclassifiedN'] == 1 and missing['strong']['comparison']['n'] == 0


    def test_breadth_readers_do_not_fabricate_on_missing_or_duplicate_dates(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        us = tmp_path/'us.csv'
        us.write_text('date,pct60\n2025-01-01,54\n2025-01-02,60\n2025-01-02,10\n2025-01-03,nan\n')
        assert r.us_history(us) == {'2025-01-01': 54, '2025-01-02': None, '2025-01-03': None}
        tw = tmp_path/'breadth.json'
        tw.write_text(json.dumps({'markets': {'tw': {'scope':'full', 'history':{'dates':['2025-01-01','2025-01-02'],'ma60Pct':[40,None]}}}}))
        assert r.tw_history(tw) == {'2025-01-01': 40}
        assert r.tw_history(tmp_path/'absent') == {}


    def test_archive_breadth_rolls_without_future_crosses_years_and_rejects_sparse_roster(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        sessions = pd.bdate_range('2025-10-31', periods=67)
        rows = [(d.date().isoformat(), *(f'{i + 1:.4f}',) * 4, '100') for i,d in enumerate(sessions)]
        # An enormous future decline cannot change the past classification.
        rows[-1] = (rows[-1][0], *('1.0000',) * 4, '100')
        folder = tmp_path/'tw'/'2330.TW'
        folder.mkdir(parents=True)
        for year in (2025, 2026):
            with (folder/f'{year}.csv').open('w') as f:
                w = csv.writer(f); w.writerow(['Date','Open','High','Low','Close','Volume'])
                w.writerows(row for row in rows if row[0].startswith(str(year)))
        wanted = {rows[58][0], rows[59][0], rows[-2][0]}
        assert r.archive_breadth(tmp_path, ['2330.TW'], 1, wanted, set(), .9) == {}  # no integrity journal
        journal = tmp_path/'docs/report/kline-corrections.json'
        journal.parent.mkdir(parents=True)
        journal.write_text('{"version":1,"quarantined":[],"events":[]}')
        assert r.archive_breadth(tmp_path, ['2330.TW'], 1, wanted, set(), .9) == {rows[59][0]:100, rows[-2][0]:100}
        extended = r.archive_breadth(tmp_path, ['2330.TW'], 1, wanted | {rows[-1][0]}, set(), .9)
        assert extended[rows[-2][0]] == 100 and extended[rows[-1][0]] == 0
        assert r.archive_breadth(tmp_path, ['2330.TW'], 2, wanted, set(), .9) == {}
        second = tmp_path/'tw'/'7777.TWO'
        second.mkdir(parents=True)
        for year in (2025, 2026):
            with (second/f'{year}.csv').open('w') as f:
                w = csv.writer(f); w.writerow(['Date','Open','High','Low','Close','Volume'])
                w.writerows((row[0], *('42.0100',) * 4, '100') for row in rows if row[0].startswith(str(year)))
        mixed = r.archive_breadth(tmp_path, ['2330.TW', '7777.TWO'], 2, wanted, set(), .9)
        assert mixed[rows[-2][0]] == 50 and r.regime(mixed[rows[-2][0]]) == 'medium'
