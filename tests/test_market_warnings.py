import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import _test_paths  # noqa: F401  (legacy unittest and fixture CLIs)
import build_market_warnings as mw
import market_warnings_log as log
from index_daily import IndexDailyBars
from swing_breakouts import SwingHigh, SwingHighTrace
from swing_cohort import diagnostics, included, swing_attempts


def frame(close, volume=None):
    close = np.asarray(close, dtype=float)
    return pd.DataFrame(dict(Open=close, High=close + 1, Low=close - 1, Close=close,
                             Volume=np.asarray(volume if volume is not None else [1e7] * len(close), dtype=float)),
                        index=pd.bdate_range('2022-01-03', periods=len(close)))


def trace_for(bars, hits, previous=90, level=100):
    series = lambda x: pd.Series(x, index=bars.index)
    return SwingHighTrace(series([i in hits for i in range(len(bars))]), series([level]*len(bars)),
                          series([True]*len(bars)), series([20]*len(bars)), series([25]*len(bars)),
                          series([1]*len(bars)), (SwingHigh(10, 15, previous, 2), SwingHigh(20, 25, level, 2)))


class VolumeTest(unittest.TestCase):
    def test_separate_denominators_equal_volume_invalid_and_both_windows(self):
        bars = frame([100]*50 + [100,101,100,102,101,103,102,104,103,105], [100]*50 + [100,110,110,100,90,80,0,120,100,130])
        values = mw.volume_series(bars, bars.index).iloc[-1]
        self.assertAlmostEqual(values.up_vol_up_ratio_5, .5)
        self.assertAlmostEqual(values.down_vol_down_ratio_5, 1)
        self.assertAlmostEqual(values.up_vol_up_ratio_60, .5)
        self.assertAlmostEqual(values.down_vol_down_ratio_60, 2/3)
        # The invalid day and its next day do not bridge to the last valid volume.
        bars.loc[bars.index[-3], 'High'] = 0
        self.assertTrue(pd.isna(mw.volume_series(bars, bars.index).iloc[-1].down_vol_down_ratio_5))

    def test_zero_denominator_and_missing_session_are_not_zero_ratios(self):
        bars = frame(range(100, 170))
        values = mw.volume_series(bars, bars.index).iloc[-1]
        self.assertEqual(values.up_vol_up_ratio_60, 0)
        self.assertTrue(pd.isna(values.down_vol_down_ratio_60))
        missing = bars.drop(bars.index[-2])
        result = mw.volume_series(missing, bars.index)
        self.assertEqual(result.iloc[-1].up_vol_up_ratio_5, 0)

    def test_median_excludes_today_and_all_future_information(self):
        bars = frame(100 + np.arange(1000) % 2, 100 + (np.arange(1000)*7)%13)
        result = mw.volume_series(bars, bars.index)
        t = 800
        self.assertAlmostEqual(result.median756.iloc[t], result.avg60.iloc[max(0,t-756):t].median())
        changed = bars.copy()
        changed.iloc[t+1:, changed.columns.get_loc('Volume')] = 1e20
        pd.testing.assert_frame_equal(result.iloc[:t+1], mw.volume_series(changed, bars.index).iloc[:t+1])
        self.assertTrue(result.median756.iloc[:559].isna().all())


class SwingCountingTest(unittest.TestCase):
    def test_three_failed_intraday_attempts_are_one_first_and_two_retries(self):
        bars = frame([99]*40)
        attempts = swing_attempts(bars, list(bars.index), trace_for(bars, [30,31,32]))
        stats = diagnostics(attempts)
        self.assertEqual((stats['first_attempts'], stats['retry_failures'], stats['retry_attempts']), (1,2,2))
        self.assertEqual(stats['close_fail_share'], 1)
        self.assertFalse(any(included(a) for a in attempts))

    def test_lower_high_and_unknown_first_high_never_enter_success_denominator(self):
        bars = frame([102]*40)
        lower = swing_attempts(bars, list(bars.index), trace_for(bars, [30], previous=110))
        self.assertFalse(included(lower[0]))
        self.assertEqual(diagnostics(lower)['lower_high_share'], 1)
        trace = trace_for(bars, [30])
        trace = SwingHighTrace(trace.fresh, trace.levels, trace.known, trace.pivot_indices,
                               trace.confirmed_indices, trace.atr, trace.highs[1:])
        self.assertEqual(diagnostics(swing_attempts(bars, list(bars.index), trace))['unknown_previous_high'], 1)

    def test_qualified_close_needs_five_complete_future_sessions(self):
        bars = frame([102]*40)
        result = swing_attempts(bars, list(bars.index), trace_for(bars, [36]))[0]
        self.assertTrue(included(result))
        self.assertEqual(result['outcome']['status'], 'pending')
        result = swing_attempts(bars.drop(bars.index[33]), list(bars.index), trace_for(bars.drop(bars.index[33]), [30]))[0]
        self.assertEqual(result['outcome']['status'], 'missing')


class LeadersTest(unittest.TestCase):
    def test_known_zero_volume_counts_in_liquidity_but_unknown_does_not(self):
        bars = frame(np.linspace(100,200,180))
        bars.iloc[159,bars.columns.get_loc('Volume')] = 0
        close,volume,active = mw.stock_matrices({'X':bars},bars.index)
        self.assertFalse(active.iloc[159,0])
        self.assertEqual(volume.iloc[159,0],0)
        self.assertTrue(mw.leader_membership(close,volume,'tw').iloc[160,0])
        bars.attrs[mw.UNKNOWN_VOLUME_DATES] = (bars.index[159].isoformat(),)
        close,volume,_ = mw.stock_matrices({'X':bars},bars.index)
        self.assertTrue(pd.isna(volume.iloc[159,0]))
        self.assertFalse(mw.leader_membership(close,volume,'tw').iloc[160,0])
    def test_todays_extreme_price_cannot_change_todays_leader_selection(self):
        dates = pd.bdate_range('2022-01-03', periods=180)
        close = pd.DataFrame({'strong': np.linspace(100,200,180), 'weak': np.linspace(100,110,180)}, index=dates)
        volume = close*0 + 1e7
        membership = mw.leader_membership(close, volume, 'tw')
        self.assertTrue(membership.iloc[160]['strong'])
        close.iloc[160, 1] = 1e8
        pd.testing.assert_series_equal(membership.iloc[160], mw.leader_membership(close, volume, 'tw').iloc[160])
        self.assertFalse(membership.iloc[:127].any().any())

    def test_rates_only_include_event_days_t_minus_five_or_earlier(self):
        dates = pd.bdate_range('2022-01-03', periods=30)
        leaders = pd.DataFrame({'X': True}, index=dates)
        params = {**mw.PARAMS, 'minBreakouts': 1, 'smoothDays': 1}
        event = lambda i: ('X', dict(first=True,higher=True,qualified=True,date=dates[i],outcome={'status':'complete','wins':{'hold5':True}}))
        result = mw.matured_rates([event(24), event(25)], leaders, dates, 3, params)
        self.assertEqual(result.iloc[29].market_success_n, 1)
        self.assertEqual(result.iloc[28].market_success_n, 0)
        self.assertTrue(pd.isna(result.iloc[28].market_success))

    def test_observation_uses_its_own_t_minus_one_leader_list(self):
        dates = pd.bdate_range('2022-01-03', periods=25)
        leaders = pd.DataFrame({'X':False},index=dates)
        leaders.loc[dates[15],'X'] = True
        attempt = dict(first=True,higher=True,qualified=True,date=dates[10],
                       outcome={'status':'complete','wins':{'hold5':True}})
        result = mw.matured_rates([('X',attempt)],leaders,dates,3,
                                  {**mw.PARAMS,'minBreakouts':1,'smoothDays':1})
        self.assertEqual(result.iloc[15].leader_success_n,1)
        self.assertEqual(result.iloc[15].leader_success,1)
        self.assertEqual(result.iloc[16].leader_success_n,0)

    def test_thresholds_only_use_the_past_and_flags_handle_unknown_and_us(self):
        self.assertEqual(mw.warning_flags(dict(vol60_weak=True,leader_lag=True,breadth_divergence=True), 'tw'), {'warning_level':3,'warning_complete':True})
        self.assertEqual(mw.warning_flags(dict(vol60_weak=True,leader_lag=False,breadth_divergence=None), 'us'), {'warning_level':0,'warning_complete':False})

    def test_count_unique_stock_denominator_and_quantile_are_causal(self):
        dates = pd.bdate_range('2022-01-03', periods=30)
        valid = pd.DataFrame({'A':True,'B':True}, index=dates)
        good = dict(first=True,higher=True,qualified=True,date=dates[25])
        events = [('A', good), ('A',{**good,'first':False,'date':dates[26]}),
                  ('B',{**good,'higher':False,'date':dates[27]}), ('B',{**good,'qualified':False,'date':dates[28]})]
        self.assertEqual(mw.breakout_counts(events, valid, 2).iloc[-1], 500)
        valid.iloc[-1,1] = False
        self.assertTrue(pd.isna(mw.breakout_counts(events, valid, 2).iloc[-1]))
        values = pd.Series(np.arange(1000)%37, index=pd.bdate_range('2020-01-01',periods=1000), dtype=float)
        original = mw.past_quantile(values)
        values.iloc[801:] = 1e10
        pd.testing.assert_series_equal(original.iloc[:801], mw.past_quantile(values).iloc[:801])
        self.assertAlmostEqual(original.iloc[800], values.iloc[44:800].quantile(.3))


    def test_quantile_sample_count_excludes_today_missing_and_expired_values(self):
        params = {**mw.PARAMS, 'quantileWindow': 4, 'quantileMinValid': 3}
        values = pd.Series([42., np.nan, np.nan, 0., 7., 99.])
        self.assertEqual(mw.latest_quantile_sample_count(values, params), 2)
        self.assertTrue(pd.isna(mw.past_quantile(values, params).iloc[-1]))
        values.iloc[2] = 10.
        self.assertEqual(mw.latest_quantile_sample_count(values, params), 3)
        self.assertTrue(pd.notna(mw.past_quantile(values, params).iloc[-1]))
        self.assertEqual(mw.latest_quantile_sample_count(values.iloc[:1], params), 0)


class ArchiveFixture:
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.journal = self.root / 'docs/report/kline-corrections.json'
        self.journal.parent.mkdir(parents=True)
        self.journal.write_text(json.dumps({'version':1, 'events':[], 'quarantined':[]}))

    def save(self, symbol, bars):
        import kline_archive as archive
        stats = {}
        for year, part in bars.groupby(bars.index.year):
            key = f'tw/{symbol}/{year}.csv'
            path = self.root / key
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = archive.frame_rows(part)
            body = archive.csv_text(rows).encode()
            path.write_bytes(body)
            stats[key] = archive._row_stats(rows, len(body), archive.digest(body))
        for key, doc in archive._index_documents(stats).items():
            archive.json_write(self.root / key, doc)


class ArchivedCountTest(ArchiveFixture, unittest.TestCase):
    def test_backfill_uses_existing_roster_and_counts_only_before_observed_values(self):
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        days = mw.completed_calendar('tw', now, '2023-01-01')[-630:]
        bars = frame(100 + np.arange(len(days)) * .1 + 8*np.sin(np.arange(len(days)) / 6)).round(4).set_axis(days)
        spec = {'frames': {s:bars.tail(320) for s in ('1234.TW', '5678.TWO')},
                'listed':2, 'listingAsOf':'2026-12-12'}
        params = {**mw.PARAMS, 'minEvaluated':2}
        for symbol in spec['frames']:
            self.save(symbol, bars)
        old = mw.build_market(spec, {'^TWII':bars}, 'tw', now, params)
        self.assertEqual(old['countP30PriorSamples'], 319 - mw.COUNT_WARMUP)
        self.assertIsNone(old['latest']['count_p30'])
        old['series'][-311]['breakout_count_per_1000'] = 123.4
        filled = mw.build_market(spec, {'^TWII':bars}, 'tw', now, params, old, self.root)
        self.assertEqual(filled['series'][-311]['breakout_count_per_1000'],123.4)
        self.assertIsNotNone(filled['series'][-310]['breakout_count_per_1000'])
        self.assertGreaterEqual(filled['countP30PriorSamples'], 400)
        self.assertIsNotNone(filled['latest']['count_p30'])
        self.assertIn('事後回算',filled['limitations'][-1])
        self.assertEqual(filled['countReconstruction']['through'], old['series'][-321 + mw.COUNT_WARMUP]['date'])
        for prev, row in zip(old['series'],filled['series'],strict=True):
            if prev['breakout_count_per_1000'] is not None:
                self.assertEqual(row['breakout_count_per_1000'], prev['breakout_count_per_1000'])
            self.assertEqual(row['market_success'], prev['market_success'])
            self.assertEqual(row['leader_success'], prev['leader_success'])
        with patch.object(mw, 'archive_counts', side_effect=AssertionError('must reuse dated history')):
            again = mw.build_market(spec, {'^TWII':bars}, 'tw', now, params, filled, self.root)
        self.assertEqual(filled, again)
        log_path = self.root / 'forward.csv'
        payload = {'markets':{'tw':old},'generatedAt':now.isoformat()}
        log.append_observations(log_path,payload)
        initial = log_path.read_bytes()
        log.append_observations(log_path,{**payload,'markets':{'tw':filled}})
        self.assertEqual(log_path.read_bytes(), initial)
        self.assertEqual(len(log.read_rows(initial)),1)

    def test_partial_history_stays_unknown_and_reuses_saved_prefix(self):
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        days = mw.completed_calendar('tw', now, '2024-01-01')[-370:]
        bars = frame(np.linspace(100, 140, len(days))).round(4).set_axis(days)
        self.save('1234.TW', bars)
        recent = bars.tail(320).copy()
        recent.loc[recent.index[10], 'Volume'] = 0
        spec = {'frames': {'1234.TW':recent}, 'listed':1, 'listingAsOf':'2026-12-12'}
        params = {**mw.PARAMS, 'minEvaluated':1}
        result = mw.build_market(spec, {'^TWII':bars}, 'tw', now, params, archive_dir=self.root)
        self.assertEqual(result['countReconstruction']['samples'], 50)
        self.assertLess(result['countP30PriorSamples'], 400)
        self.assertIsNone(result['latest']['count_p30'])
        self.assertIsNone(result['latest']['breadth_divergence'])
        self.assertIsNone(result['series'][-300]['breakout_count_per_1000'])
        with patch.object(mw, 'archive_counts', side_effect=AssertionError('must not rescan')):
            self.assertEqual(result, mw.build_market(spec, {'^TWII':bars}, 'tw', now, params, result, self.root))

    def test_empty_backfill_is_remembered_and_retried_only_after_the_interval(self):
        now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        days = mw.completed_calendar('tw', now, '2024-01-01')[-370:]
        bars = frame(np.linspace(100, 140, len(days))).round(4).set_axis(days)
        # No archived years: the scan finds nothing usable.
        spec = {'frames': {'1234.TW': bars.tail(320)}, 'listed': 1, 'listingAsOf': '2026-12-12'}
        params = {**mw.PARAMS, 'minEvaluated': 1}
        result = mw.build_market(spec, {'^TWII': bars}, 'tw', now, params, archive_dir=self.root)
        self.assertEqual(result['countReconstruction'],
                         {'samples': 0, 'listingAsOf': '2026-12-12', 'checkedAsOf': result['asOf']})
        self.assertFalse(any('事後回算' in line for line in result['limitations']))
        self.assertIsNone(result['latest']['count_p30'])
        with patch.object(mw, 'archive_counts', side_effect=AssertionError('must not rescan')):
            self.assertEqual(result, mw.build_market(spec, {'^TWII': bars}, 'tw', now, params, result, self.root))
        stale = {**result, 'countReconstruction': {**result['countReconstruction'], 'checkedAsOf': '2026-11-01'}}
        with patch.object(mw, 'archive_counts', return_value=pd.Series(dtype=float)) as scan:
            retried = mw.build_market(spec, {'^TWII': bars}, 'tw', now, params, stale, self.root)
        scan.assert_called_once()
        self.assertEqual(retried['countReconstruction']['checkedAsOf'], result['asOf'])

    def test_no_missing_unknown_zero_volume_or_quarantined_observations(self):
        bars = frame(range(100,370))
        bars.loc[bars.index[175],'Volume'] = np.nan
        bars.loc[bars.index[200],'Volume'] = 0
        self.save('1234.TW',bars)
        self.journal.write_text(json.dumps({'version':1,'events':[], 'quarantined':[
            {'symbol':'1234.TW','date':str(bars.index[230].date())}]}))
        def historical(listed=1, use_liquidity=False):
            return mw.archive_counts(self.root,['1234.TW'],listed,'tw',bars.index,mw.PARAMS, use_liquidity=use_liquidity)
        for use_liquidity in (False, True):
            counts = historical(use_liquidity=use_liquidity)
            self.assertTrue(counts.iloc[:mw.COUNT_WARMUP].isna().all())
            for i in (175,200,230):
                self.assertTrue(counts.iloc[i:i+21].isna().all())
                self.assertEqual(counts.iloc[i+21],0)
        self.assertTrue(historical(2).empty)
        (self.root/'tw/1234.TW/2022.csv').write_text('corrupt')
        self.assertTrue(historical().empty)
        self.journal.unlink()
        self.assertTrue(historical().empty)

    def test_counts_only_are_identical_to_normal_attempts_without_reading_future_outcomes(self):
        bars = frame(100 + np.arange(300)*.15 + 8*np.sin(np.arange(300)/6)).round(4)
        bars["High"], bars["Low"] = bars.Close + .1, bars.Close - .1
        self.save('1234.TW',bars)
        events = [('1234.TW',a) for a in swing_attempts(bars,bars.index)]
        valid = pd.DataFrame({'1234.TW':True},index=bars.index)
        normal = mw.breakout_counts(events,valid,1).round(7)
        normal.iloc[:mw.COUNT_WARMUP] = np.nan
        self.assertGreater(normal.iloc[:200].max(),0)
        with patch('swing_cohort.evaluate_attempt',side_effect=AssertionError('no future prices')):
            prefix = mw.archive_counts(self.root,['1234.TW'],1,'tw',bars.index[:200],mw.PARAMS)
        pd.testing.assert_series_equal(prefix,normal.iloc[:200])


class CacheSeamTest(ArchiveFixture, unittest.TestCase):
    """The first cache months see no confirmed swing highs yet; they are not low readings."""
    COUNT = 'breakout_count_per_1000'

    def setUp(self):
        super().setUp()
        self.days = mw.completed_calendar('tw', datetime(2026, 12, 21, 12, tzinfo=timezone.utc), '2021-01-04')[-1000:]
        t = np.arange(1000)
        self.bars = {f'{1101 + i}.TW': frame(100 + t * .1 + 8 * np.sin((t + i * 5) / 6)).round(4).set_axis(self.days)
                     for i in range(8)}
        for bars in self.bars.values():
            bars['High'], bars['Low'] = (bars.Close + .1).round(4), (bars.Close - .1).round(4)
        self.index = {'^TWII': next(iter(self.bars.values()))}
        self.params = {**mw.PARAMS, 'minEvaluated': 8}
        for symbol, bars in self.bars.items():
            self.save(symbol, bars)
        self.truth = self.counts(self.build(0, 999, None, None))

    def build(self, first, last, previous, archive):
        bars = {s: b.iloc[first:last + 1] for s, b in self.bars.items()}
        day = self.days[last]
        return mw.build_market({'frames': bars, 'listed': 8, 'listingAsOf': str(day.date()), 'liquidity_market': 'tw'},
                               {'^TWII': self.index['^TWII'].iloc[:last + 1]}, 'tw',
                               day.to_pydatetime().replace(hour=12, tzinfo=timezone.utc), self.params, previous, archive)

    def counts(self, result):
        return pd.Series({pd.Timestamp(r['date']): r[self.COUNT] for r in result['series']}, dtype=float)

    def old_snapshot(self, last):
        """As published before the warm-up rule: archive prefix, then the cold cache as real values."""
        first = last - 319
        result = self.build(first, last, None, self.root)
        joint = first + 36  # 16 volume observations, then a full 21-session window
        cold = {str(d.date()): (i + 1) * .5 for i, d in enumerate(self.days[joint:first + mw.COUNT_WARMUP])}
        for row in result['series']:
            if row['date'] in cold:
                row.update({self.COUNT: cold[row['date']], 'market_success': 1., 'market_success_n': 20.})
        result['countReconstruction']['through'] = str(self.days[joint - 1].date())
        result['countReconstruction']['listingAsOf'] = '2026-01-05'
        result['countReconstruction']['samples'] = 500
        del result['countWarmupSessions']
        result['latest'] = result['series'][-1]
        return result, list(cold)

    def test_cold_cache_start_comes_from_the_archive_without_a_seam(self):
        result = self.build(670, 989, None, self.root)
        counts = self.counts(result)
        self.assertGreater(self.truth.median(), 300)
        self.assertEqual(counts.isna().sum(), 0)
        shared = counts.index.intersection(self.truth.index)
        # One close sits on its ATR threshold, where the smoothed ATR's own start decides the day.
        self.assertLessEqual((counts[shared] != self.truth[shared]).sum(), 1)
        self.assertEqual(result['countReconstruction']['through'], str(self.days[670 + mw.COUNT_WARMUP - 1].date()))
        self.assertTrue(all(r['market_success'] is None and r['market_success_n'] is None for r in result['series']
                            if r['date'] < str(self.days[670 + mw.COUNT_WARMUP].date())))
        self.assertGreater(result['latest']['market_success_n'], 0)

    def test_missing_archive_leaves_the_cold_start_unknown(self):
        result = self.build(670, 989, None, self.root / 'missing')
        counts = self.counts(result)
        warm = self.days[670 + mw.COUNT_WARMUP]
        self.assertTrue(counts[counts.index < warm].isna().all())
        self.assertTrue(counts[counts.index >= warm].notna().all())
        self.assertIsNone(result['latest']['count_p30'])
        self.assertIsNone(result['latest']['breadth_divergence'])
        self.assertEqual(result['countReconstruction']['samples'], 0)

    def test_old_snapshot_is_repaired_once_and_survives_cache_roll_off(self):
        old, cold = self.old_snapshot(984)
        # Five sessions later: days the old cache already measured warm stay untouched.
        repaired = self.build(670, 989, old, self.root)
        before, after = self.counts(old), self.counts(repaired)
        self.assertLess(before[cold].max(), 60)
        pd.testing.assert_series_equal(after[cold], self.truth[cold])
        kept = [d for d in before.index.intersection(after.index) if str(d.date()) not in cold]
        pd.testing.assert_series_equal(after[kept], before[kept])
        rebuilt = repaired['countReconstruction']
        self.assertEqual((rebuilt['from'], rebuilt['through'], rebuilt['samples']),
                         (old['countReconstruction']['from'], cold[-1], 500 + len(cold)))
        self.assertIn(f"2026-01-05、{rebuilt['listingAsOf']} 名單", repaired['limitations'][-1])
        self.assertTrue(all(r['market_success'] is None for r in repaired['series'] if r['date'] <= cold[-1]))
        with patch.object(mw, 'archive_counts', side_effect=AssertionError('must not rescan')):
            again = self.build(670, 989, repaired, self.root)
            self.assertEqual(self.build(670, 989, again, self.root), again)
            rolled = self.build(680, 999, repaired, self.root)
        pd.testing.assert_series_equal(self.counts(again), after)
        self.assertEqual((again['countReconstruction'], rolled['countReconstruction']), (rebuilt, rebuilt))
        later = self.counts(rolled)
        shared = later.index.intersection(after.index)
        pd.testing.assert_series_equal(later[shared], after[shared])
        self.assertEqual(later.isna().sum(), 0)

    def test_old_snapshot_without_archive_drops_the_cold_values_and_retries_later(self):
        old, cold = self.old_snapshot(970)
        result = self.build(651, 970, old, self.root / 'missing')
        counts, before = self.counts(result), self.counts(old)
        self.assertTrue(counts[cold].isna().all())
        pd.testing.assert_series_equal(counts.drop(pd.to_datetime(cold)), before.drop(pd.to_datetime(cold)))
        self.assertEqual(result['countReconstruction'], {**old['countReconstruction'], 'checkedAsOf': result['asOf']})
        self.assertIn('事後回算', result['limitations'][-1])
        with patch.object(mw, 'archive_counts', side_effect=AssertionError('must not rescan')):
            self.build(655, 974, result, self.root)
        retried = self.build(680, 999, result, self.root)
        pd.testing.assert_series_equal(self.counts(retried)[cold], self.truth[cold])
        self.assertNotIn('checkedAsOf', retried['countReconstruction'])

    def test_overlap_guard_refuses_an_archive_that_disagrees_with_the_cache(self):
        old, cold = self.old_snapshot(984)
        real = mw.archive_counts
        for factor in (.8, 1.2):
            with patch.object(mw, 'archive_counts', side_effect=lambda *a, f=factor, **k: real(*a, **k) * f), \
                    patch('builtins.print') as log_line:
                result = self.build(670, 989, old, self.root)
            self.assertIn('不接合並留空', ''.join(str(c.args[0]) for c in log_line.call_args_list))
            counts = self.counts(result)
            self.assertTrue(counts[:cold[-1]].isna().all())
            measured = counts[counts.index > cold[-1]].iloc[:-5]
            pd.testing.assert_series_equal(measured, self.counts(old)[measured.index])
            self.assertEqual(result['countReconstruction']['samples'], 0)
            self.assertIsNone(result['latest']['count_p30'])
        # Too few comparable sessions is not agreement either.
        with patch.object(mw, 'archive_counts', side_effect=lambda *a, **k: real(*a, **k).iloc[:-15]):
            self.assertEqual(self.build(670, 989, old, self.root)['countReconstruction']['samples'], 0)

    def test_failed_coverage_inside_the_cold_start_is_not_filled(self):
        for symbol in list(self.bars)[:2]:
            self.bars[symbol] = self.bars[symbol].copy()
            self.bars[symbol].loc[self.days[770], 'Volume'] = np.nan
        counts = self.counts(self.build(670, 989, None, self.root))
        self.assertEqual(list(counts.index[counts.isna()]), list(self.days[770:791]))


class SafetyTest(unittest.TestCase):
    def test_completed_sessions_exclude_taiwan_forming_bar_and_us_early_close(self):
        now = datetime(2026,11,5,4,tzinfo=timezone.utc) # TW noon
        self.assertEqual(mw.completed_calendar('tw', now, '2026-11-02')[-1], pd.Timestamp('2026-11-04'))
        now = datetime(2026,11,27,18,1,tzinfo=timezone.utc) # 13:01 New York early close
        self.assertEqual(mw.completed_calendar('us', now, '2026-11-20')[-1], pd.Timestamp('2026-11-27'))

    def test_cached_rows_older_than_the_exchange_calendar_are_clamped(self):
        now = datetime(2026, 11, 5, 13, tzinfo=timezone.utc)
        for market in ('tw', 'us'):
            days = mw.completed_calendar(market, now, '2000-05-01')
            self.assertGreaterEqual(days[0], pd.Timestamp('2001-01-01'))
            self.assertLess(days[-1], pd.Timestamp('2026-11-06'))

    def test_log_append_is_idempotent_and_never_rewrites_first_observation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'log.csv'
            payload = {'generatedAt':'2026-11-05T00:00:00Z','markets':{'tw':{'asOf':'2026-11-04','latest':{'warning_level':1}}}}
            log.append_observations(path, payload)
            old = path.read_bytes()
            payload['markets']['tw']['latest']['warning_level'] = 3
            log.append_observations(path, payload)
            self.assertEqual(old, path.read_bytes())
            payload['markets']['tw']['asOf'] = '2026-11-05'
            log.append_observations(path, payload)
            self.assertTrue(path.read_bytes().startswith(old))
            self.assertEqual(len(log.read_rows(path.read_bytes())), 2)
            with self.assertRaisesRegex(ValueError, 'append-only'):
                log.require_append(path.read_bytes(), old)

    def test_concurrent_logs_union_once_and_keep_first_observation(self):
        row = {field:'' for field in log.FIELDS}
        a = {**row,'asOf':'2026-11-04','market':'tw'}
        b = {**row,'asOf':'2026-11-05','market':'tw'}
        merged = log.merge(log.encode([a], True), log.encode([a,b], True))
        self.assertEqual(log.read_rows(merged), [a,b])
        self.assertEqual(merged, log.merge(merged, merged))
        self.assertEqual(merged, log.merge(merged, log.encode([{**a,'warning_level':'1'}],True)))

    def test_insufficient_coverage_or_bad_listing_preserves_output_and_log(self):
        with tempfile.TemporaryDirectory() as folder:
            out, forward = Path(folder)/'out.json', Path(folder)/'log.csv'
            out.write_bytes(b'old report')
            forward.write_bytes(b'old log')
            args = ['--out',str(out),'--log',str(forward)]
            with patch.object(mw, 'build_payload', side_effect=ValueError('覆蓋不足')):
                self.assertEqual(mw.main(args, inputs_loader=lambda *_:{}, indices_loader=lambda:{}), 1)
            self.assertEqual(out.read_bytes(), b'old report')
            bars = frame(range(100,280))
            spec = {'frames':{'A':bars,'B':bars},'listed':20,'listingAsOf':'2026-11-04'}
            self.assertEqual(mw.main(args, inputs_loader=lambda *_:{'tw':spec},
                                     indices_loader=lambda:{'^TWII':bars}), 1)
            self.assertEqual(out.read_bytes(), b'old report')
            self.assertEqual(forward.read_bytes(), b'old log')
            self.assertEqual(mw.main(args, inputs_loader=lambda *_: (_ for _ in ()).throw(ValueError('名單過期'))),1)
            self.assertEqual(out.read_bytes(), b'old report')

    def test_zigzag_is_retrospective_and_labels_depth(self):
        close = frame([100,105,110,100,98,109]).Close
        result = mw.correction_segments(close)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['start'], str(close.index[2].date()))
        self.assertEqual(result[0]['end'], str(close.index[4].date()))
        self.assertLessEqual(result[0]['drawdown'], -.07)

    def test_rolled_out_history_retains_rates_and_recalculates_its_matching_light(self):
        index = frame(range(100, 280))
        bars = index.tail(40)
        spec = {'frames': {'A':bars, 'B':bars}, 'listed':2, 'listingAsOf':'2022-09-01'}
        now = datetime(2022,10,1,tzinfo=timezone.utc)
        day = bars.index[-3].strftime('%Y-%m-%d')
        prior = {'countWarmupSessions':mw.COUNT_WARMUP, 'series':[{'date':day, 'breakout_count_per_1000':10,
                           'leader_success':.2, 'market_success':.4,
                           'leader_success_n':20, 'market_success_n':50}]}
        result = mw.build_market(spec, {'^TWII':index}, 'tw', now,
                                 {**mw.PARAMS,'minEvaluated':1}, prior)
        row = next(r for r in result['series'] if r['date']==day)
        self.assertEqual((row['leader_success'],row['market_success']),(.2,.4))
        self.assertTrue(row['leader_lag'])
        self.assertEqual(row['breakout_count_per_1000'],10)

    def test_revised_coverage_keeps_recent_count_and_light_unknown(self):
        now = datetime(2024, 1, 9, 12, tzinfo=timezone.utc)
        days = mw.completed_calendar('tw', now, '2021-01-04')[-600:]
        bars = frame(np.linspace(100, 200, len(days))).set_axis(days)
        params = {**mw.PARAMS, 'minEvaluated': 2}
        spec = {'frames': {'A': bars, 'B': bars}, 'listed': 2, 'listingAsOf': str(days[-1].date())}
        index = {'^TWII': bars}
        before = mw.build_market(spec, index, 'tw', now, params)
        self.assertEqual(before['latest']['breakout_count_per_1000'], 0)
        self.assertIs(before['latest']['breadth_divergence'], False)
        # The old snapshot also includes a valid, matured success-rate estimate
        # from before this input cache's usable warmup; keep that historic row.
        before['series'][0].update(leader_success=.2, market_success=.4,
                                   leader_success_n=20., market_success_n=50.)
        # Both still trade today. Correcting one stock to zero volume two sessions
        # earlier makes this 21-session window ineligible, not a market closure.
        revised = bars.copy()
        revised.loc[days[-3], 'Volume'] = 0
        spec['frames']['B'] = revised
        after = mw.build_market(spec, index, 'tw', now, params, previous=before)
        self.assertEqual(after['evaluated'], 2)
        self.assertEqual(after['countP30PriorSamples'],
                         sum(r['breakout_count_per_1000'] is not None for r in after['series'][:-1]))
        self.assertIsNotNone(after['latest']['count_p30'])  # 400 prior observations still available
        self.assertIsNone(after['latest']['breakout_count_per_1000'])
        self.assertIsNone(after['latest']['breadth_divergence'])
        self.assertFalse(after['latest']['warning_complete'])
        self.assertEqual(after['series'][-4]['breakout_count_per_1000'], 0)


class IndexCloseTest(unittest.TestCase):
    def test_each_index_series_contains_actual_close_or_null_not_proxy_price(self):
        bars = frame(range(100, 280))
        spec = {'frames': {'A': bars, 'B': bars}, 'listed': 2, 'listingAsOf': '2022-09-01'}
        params = {**mw.PARAMS, 'minEvaluated': 1}
        now = datetime(2022, 10, 1, tzinfo=timezone.utc)
        for market in ('tw', 'us'):
            with self.subTest(market=market):
                indices = {}
                for i, symbol in enumerate(params['markets'][market]['indices']):
                    price = frame(np.arange(100, 280) + i * 100)
                    price = price.drop(price.index[70])
                    indices[symbol] = price
                if market == 'us':
                    indices['SOXX'] = frame(np.arange(100, 280) + 1000)
                result = mw.build_market(spec, indices, market, now, params)
                for symbol, index in result['indices'].items():
                    by_date = {str(day.date()): float(value) for day, value in indices[symbol].Close.items()}
                    self.assertTrue(index['series'])
                    for row in index['series']:
                        self.assertIn('close', row)
                        self.assertEqual(row['close'], by_date.get(row['date']))
                    self.assertTrue(any(row['close'] is None for row in index['series']))
                    self.assertEqual(index['latest'], index['series'][-1])
                    self.assertIsNotNone(index['latest']['close'])


class DownloadIsolationTest(unittest.TestCase):
    def previous(self):
        value = json.loads((Path(__file__).resolve().parents[1] / 'atlas/tests/fixtures/market-warnings.sample.json').read_text())
        value['params'] = {**mw.PARAMS, 'swingCountingModel': mw.COUNTING_MODEL}
        return value

    def test_fetch_wrapper_keeps_seven_year_period_and_each_index_error(self):
        result = IndexDailyBars()
        result.errors['^IXIC'] = '^IXIC offline'
        with patch.object(mw,'read_index_daily',return_value=result) as read:
            self.assertIs(mw.fetch_indices(now=datetime(2026,11,5,tzinfo=timezone.utc)),result)
        self.assertEqual(set(read.call_args.args[0]),{'^TWII','^GSPC','^IXIC','^SOX','SOXX'})
        self.assertEqual(read.call_args.kwargs['period'],'7y')
        self.assertEqual(read.call_args.kwargs['min_bars'],60)

    def test_real_tw_calculation_completes_when_no_us_index_is_available(self):
        bars = frame(range(100,280))
        spec = {'frames':{'A':bars,'B':bars},'listed':2,'listingAsOf':'2022-09-01'}
        with patch.dict(mw.PARAMS,{'minEvaluated':1}):
            payload = mw.build_payload({'tw':spec},{'^TWII':bars},datetime(2022,10,1,tzinfo=timezone.utc))
        self.assertEqual(payload['markets']['tw']['update']['status'],'updated')
        self.assertEqual(payload['markets']['tw']['evaluated'],2)
        self.assertEqual(payload['markets']['tw']['latest']['date'],payload['markets']['tw']['asOf'])
        self.assertTrue(payload['markets']['tw']['indices']['^TWII']['series'])
        self.assertEqual(payload['markets']['us']['update']['status'],'unavailable')

    def test_coverage_partial_reuses_only_the_verified_risk_block_and_never_relogs_it(self):
        prior = self.previous()
        now = datetime(2026, 10, 15, 9, tzinfo=timezone.utc)
        indices = dict.fromkeys(["^TWII", "^GSPC", "^IXIC", "^SOX", "SOXX"])
        bad = mw.InsufficientCoverage("US 4643/5311")
        with tempfile.TemporaryDirectory() as folder:
            out, forward = Path(folder) / "report.json", Path(folder) / "log.csv"
            out.write_text(json.dumps(prior))
            def run():
                return mw.main(["--out", str(out), "--log", str(forward)],
                               inputs_loader=lambda *_: {"tw": {}, "us": {}}, indices_loader=lambda: indices, now=now)
            with patch.object(mw, "build_market", side_effect=[prior["markets"]["tw"], bad]):
                self.assertEqual(run(), 0)
            report = json.loads(out.read_text())
            us = report["markets"]["us"]
            update = us.pop("update")
            self.assertIn("美股覆蓋不足，沿用 2026-10-13", update["reason"])
            self.assertEqual(us, prior["markets"]["us"])
            self.assertEqual([r["market"] for r in log.read_rows(forward.read_bytes())], ["tw"])
            saved = out.read_bytes(), forward.read_bytes()
            with patch.object(mw, "build_market", side_effect=bad):
                self.assertEqual(run(), 1)
            self.assertEqual((out.read_bytes(), forward.read_bytes()), saved)

    def test_only_us_download_failure_updates_tw_retains_us_and_never_relogs_us(self):
        previous = self.previous()
        indices = IndexDailyBars()
        indices['^TWII'] = frame(range(100,280))
        indices.errors['^IXIC'] = '^IXIC Yahoo 與封存都沒有完整資料'
        now = datetime(2026,10,15,9,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as folder:
            out, forward = Path(folder)/'report.json', Path(folder)/'log.csv'
            out.write_text(json.dumps(previous))
            old_row = {field:'' for field in log.FIELDS}
            old_row.update(asOf='2026-10-12',market='tw')
            forward.write_bytes(log.encode([old_row],True))
            original_bytes = forward.read_bytes()
            original_us = copy.deepcopy(previous['markets']['us'])
            with patch.object(mw, 'build_market', return_value=copy.deepcopy(previous['markets']['tw'])) as build:
                self.assertEqual(mw.main(['--out',str(out),'--log',str(forward)],
                    inputs_loader=lambda *_:{'tw':{}}, indices_loader=lambda:indices, now=now),0)
                self.assertEqual(build.call_count,1)
            payload = json.loads(out.read_text())
            self.assertEqual(payload['markets']['tw']['update']['status'],'updated')
            self.assertEqual(payload['markets']['us']['update']['status'],'retained')
            self.assertIn('^IXIC',payload['markets']['us']['update']['reason'])
            self.assertEqual(payload['markets']['us']['update']['generatedAt'],previous['generatedAt'])
            retained = copy.deepcopy(payload['markets']['us'])
            retained.pop('update')
            self.assertEqual(retained,original_us)
            self.assertTrue(forward.read_bytes().startswith(original_bytes))
            self.assertEqual([r['market'] for r in log.read_rows(forward.read_bytes())],['tw','tw'])

    def test_first_publication_without_old_us_keeps_tw_and_marks_us_unavailable(self):
        prior = self.previous()
        with patch.object(mw,'build_market',return_value=copy.deepcopy(prior['markets']['tw'])):
            result = mw.build_payload({'tw':{}},{'^TWII':frame(range(100,280))},datetime(2026,10,15,tzinfo=timezone.utc))
        self.assertEqual(result['markets']['us']['update']['status'],'unavailable')
        self.assertEqual(set(result['markets']['us']),{'update'})

    def test_both_markets_missing_preserves_entire_report_and_log(self):
        with tempfile.TemporaryDirectory() as folder:
            out, forward = Path(folder)/'report.json', Path(folder)/'log.csv'
            out.write_text(json.dumps(self.previous()))
            forward.write_bytes(b'unchanged log')
            before = out.read_bytes()
            self.assertEqual(mw.main(['--out',str(out),'--log',str(forward)],
                inputs_loader=lambda *_:{},indices_loader=lambda:{},now=datetime(2026,10,15,tzinfo=timezone.utc)),1)
            self.assertEqual(out.read_bytes(),before)
            self.assertEqual(forward.read_bytes(),b'unchanged log')

    def test_volume_proxy_failure_only_retains_its_market(self):
        prior = self.previous()
        indices = {s:frame(range(100,280)) for s in ['^TWII','^GSPC','^IXIC','^SOX']}
        with patch.object(mw,'build_market',return_value=copy.deepcopy(prior['markets']['tw'])):
            result = mw.build_payload({'tw':{}},indices,datetime(2026,10,15,tzinfo=timezone.utc),prior)
        self.assertEqual(result['markets']['us']['update']['status'],'retained')
        self.assertIn('SOXX',result['markets']['us']['update']['reason'])


if __name__ == '__main__':
    unittest.main()
