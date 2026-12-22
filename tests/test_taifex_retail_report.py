"""Offline regression for the exact residual definition and commit-or-hold contract."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from scripts import build_taifex_retail as sut


def both(total=100, long=40, short=50):
    return {symbol: {'totalOi': total, 'institutionalLong': long, 'institutionalShort': short} for symbol in sut.SYMBOLS}


# Source: TAIFEX 2026-12-11 futDailyMarketReport (general session, all outright
# expiries) and futContractsDate (open interest, three institutional categories).
# MTX's weekly 202612W4 contributes 12 to total OI, not to both sides twice.
REAL = {'TMF': {'totalOi': 94606, 'institutionalLong': 9784, 'institutionalShort': 57571},
        'MTX': {'totalOi': 34289, 'institutionalLong': 11232, 'institutionalShort': 7825}}


class TestReport(unittest.TestCase):
    def test_live_reference_and_refusal_on_mismatch(self):
        days = [sut.INCEPTION, sut.ANCHOR]
        history = {days[0]: both(), days[1]: deepcopy(REAL)}
        row = sut.build(history, days)['history'][-1]
        self.assertEqual((row['TMF']['retailLong'], row['TMF']['retailShort']), (84822, 37035))
        self.assertEqual((row['MTX']['retailLong'], row['MTX']['retailShort']), (23057, 26464))
        self.assertEqual(round(row['TMF']['ratioPct'], 2), 50.51)
        self.assertEqual(round(row['MTX']['ratioPct'], 2), -9.94)
        history[days[1]]['MTX']['totalOi'] -= 12
        with self.assertRaisesRegex(sut.IntegrityError, 'audit failed'):
            sut.build(history, days)

    def test_week_compares_fifth_session_across_weekend_and_not_observation_zero(self):
        days = sut.tw_sessions(date(2024, 8, 6))
        self.assertEqual(days, [date(2024, 7, 29),date(2024, 7, 30), date(2024, 7, 31),
                                date(2024, 8, 1), date(2024, 8, 2), date(2024, 8, 5), date(2024, 8, 6)])
        rows = sut.build({d:both(1000, 80+i**2, 200) for i, d in enumerate(days)}, days)['history']
        self.assertIsNone(rows[4]['TMF']['weekChangePp'])
        self.assertEqual(rows[5]['TMF']['weekChangePp'], -2.5)
        self.assertEqual(rows[6]['MTX']['weekChangePp'], -3.5)
        self.assertIsNone(rows[6]['TMF']['percentile1y'])

    def test_percentile_uses_one_calendar_year_ties_and_excludes_left_endpoint(self):
        days = sut.tw_sessions(date(2025, 7, 30))
        records = {d:both() for d in days}
        records[days[0]] = both(100, 90, 2)
        rows = sut.build(records, days)['history']
        by_day = {r['date']:r['TMF'] for r in rows}
        self.assertIsNone(by_day['2025-07-28']['percentile1y'])
        self.assertEqual(by_day['2025-07-29']['percentile1y'], 50)
        records[days[-1]]['TMF']['institutionalShort'] += 10
        row = sut.build(records, days)['history'][-1]['TMF']
        n = sum(d > date(2024, 7, 30) for d in days)
        self.assertAlmostEqual(row['percentile1y'], 100*(n-.5)/n, places=5)
        self.assertEqual(sut.year_before(date(2028, 2, 29)), date(2027, 2, 28))

    def test_official_closures_are_not_observations_or_substituted_days(self):
        actual = set(sut.tw_sessions(date(2026, 12, 22)))
        self.assertEqual(len(actual), 585)
        for day in (date(2024, 10, 31), date(2026, 7, 10), date(2026, 10, 23)):
            self.assertNotIn(day, actual)
        self.assertIn(date(2026, 7, 13), actual)
        self.assertIn(date(2026, 10, 27), actual)

    def test_bad_counts_and_partial_pair(self):
        for bad in [True, 0, -1, 100.0, float('nan'), 2**53]:
            with self.subTest(bad=bad), self.assertRaises(sut.IntegrityError):
                sut.ratio_of(both(total=bad)['TMF'], 'bad')
        for long,short in [(101, 1), (1, 101), (-1, 1), (1, -1)]:
            with self.assertRaises(sut.IntegrityError):
                sut.ratio_of(both(long=long,short=short)['TMF'], 'bad')
        day = sut.INCEPTION
        with self.assertRaises(sut.IntegrityError):
            sut.build({day:{'MTX':both()['MTX']}}, [day])

    def test_atomic_incremental_holds_first_file_through_every_error(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp)/'report.json'
            days = sut.tw_sessions(date(2024, 8, 1))
            fetch = Mock(return_value={d:both() for d in days[:2]})
            self.assertEqual(sut.refresh(file, days[1], fetch=fetch), 'updated')
            fetch.assert_called_once_with(days[0], days[1]); original = file.read_bytes()
            for value in ({}, {days[2]:both()}):
                self.assertEqual(sut.refresh(file, days[3], fetch=lambda *_, v=value:v), 'not_published')
                self.assertEqual(file.read_bytes(), original)
            for bad in ({days[3]:both()}, {days[2]:both(),days[3]:{'TMF':both()['TMF']}},
                        {days[2]:both(),days[3]:both(total=0)}, {days[0]:both()}):
                with self.assertRaises(sut.IntegrityError):
                    sut.refresh(file, days[3], fetch=lambda *_, v=bad:v)
                self.assertEqual(file.read_bytes(), original)
            with self.assertRaises(sut.SourceError):
                sut.refresh(file, days[3], fetch=Mock(side_effect=sut.SourceError('schema drift')))
            self.assertEqual(file.read_bytes(), original)
            good = Mock(return_value={day:both() for day in days[2:]})
            self.assertEqual(sut.refresh(file, days[3], fetch=good), 'updated')
            good.assert_called_once_with(days[2], days[3])
            saved = json.loads(file.read_text())
            self.assertEqual(saved['history'][:2], json.loads(original)['history'])
            never = Mock(side_effect=AssertionError('No network for duplicate/holiday'))
            self.assertEqual(sut.refresh(file, days[3], fetch=never), 'current')
            self.assertEqual(sut.refresh(file, days[3]+timedelta(days=2), fetch=never), 'closed')
            saved['history'][0]['TMF']['ratioPct'] = 99
            file.write_text(json.dumps(saved)); corrupt = file.read_bytes()
            with self.assertRaisesRegex(sut.IntegrityError, 'reconcile'):
                sut.refresh(file, date(2024,8,2), fetch=never)
            never.assert_not_called()
            self.assertEqual(file.read_bytes(), corrupt)


if __name__ == '__main__':
    unittest.main()
