import { describe, expect, it } from 'vitest';
import { parseRoute, serializeRoute } from '../src/app/routes';
import { comparisonEmptyLabel, nearMaEvidence, screenerDataDate, screenerInitialGroup } from '../src/pages/screenerContext';
import { screenerGroupLabel } from '../src/pages/ScreenerGroups';

describe('stock-scan context and evidence', () => {
  const groups = [{ key: 'tw_g1', market: 'TW' }, { key: 'us_all', market: 'US' }] as const;

  it('keeps market and an explicit group in a deep link; ignores unsupported markets', () => {
    expect(parseRoute('?page=screener&market=US&group=us_all').route).toEqual({
      page: 'screener', market: 'us', group: 'us_all',
    });
    expect(serializeRoute({ page: 'screener', market: 'us' })).toBe('?page=screener&market=us');
    expect(parseRoute('?page=screener&market=eu').route).toEqual({ page: 'screener' });
    expect(screenerInitialGroup(groups, undefined, 'us')).toBe('us_all');
    expect(screenerInitialGroup(groups, 'tw_g1', 'us')).toBe('tw_g1');
    expect(screenerInitialGroup(groups, 'retired', 'us')).toBe('us_all');
    expect(screenerInitialGroup(groups.slice(0, 1), undefined, 'us')).toBe('universe-us');
  });

  it('labels US observations separately from a Taipei generation date without inferring an unknown session', () => {
    const report = { reportDate: '2026-12-15', generatedAt: '2026-12-15T08:30:00+08:00' };
    expect(screenerDataDate('US', null, '2026/12/14', report)).toEqual({
      date: '2026/12/14（美東）', generated: '報告產生時間 2026/12/15 08:30（台北）',
    });
    expect(screenerDataDate('US', null, null, report).date).toBe('未確認（美東）');
    expect(screenerDataDate('US', '2026-12-11', '2026/12/10', report).date).toBe('2026/12/11（美東）');
  });

  it('names historic us_all narrowly without changing the Taiwan alias or pretending it is the full market', () => {
    expect(screenerGroupLabel({ key: 'us_all', kind: 'fixed', name: '美股-全市場潛伏' })).toBe('標普 500 成分股潛伏');
    expect(screenerGroupLabel({ key: 'tw_all', kind: 'fixed', name: '台股-全市場潛伏' })).toBe('全市場潛伏');
  });

  it('shows a single no-change sentence only with comparable snapshots and no unknown transitions', () => {
    expect(comparisonEmptyLabel('12/15', { rows: [{ kind: 'retained' }] }, null)).toBe('12/15 名單無變化');
    expect(comparisonEmptyLabel('12/15', { rows: [] }, null)).toBe('12/15 名單無變化');
    expect(comparisonEmptyLabel('12/15', null, null)).toBeNull();
    expect(comparisonEmptyLabel('12/15', { rows: [] }, '缺資料')).toBeNull();
    expect(comparisonEmptyLabel('12/15', { rows: [{ kind: 'unavailable' }] }, null)).toBeNull();
  });

  it('formats reported numeric MA distances with signed one-decimal percentages and no inferred evidence', () => {
    expect(nearMaEvidence('均線潛伏 | 現價:39.51 | 近MA22(-2.56%) / 近MA64(-0.70%) / MA200 差距（0.347%）'))
      .toEqual(['MA22（-2.6%）', 'MA64（-0.7%）', 'MA200（+0.3%）']);
    expect(nearMaEvidence('MA22:40.55 / 近MA30（無資料）')).toEqual([]);
  });
});
