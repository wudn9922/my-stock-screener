import { describe, expect, it } from 'vitest';
import { pageTitleOf } from '../src/app/siteNavigation';
import {
  chartDayLabel, chartMonthLabel, completedCryptoDayAt, durationSourceLabel, expiredWarningSummary, fxDirectionLabel,
  indexSeriesHue, MARGIN_COLD_RANGE, rateMoveLabel, trendPresentation,
} from '../src/ui/marketPresentation';
import { formatDateTime } from '../src/ui/format';

describe('batch 13 market displays', () => {
  it('preserves trading date anchors, with full crosshair and month-only axis labels', () => {
    const bar = Date.parse('2026-10-08T12:00:00Z') / 1000;
    expect(chartDayLabel(bar)).toBe('2026/10/08');
    expect(chartDayLabel({ year: 2026, month: 10, day: 8 })).toBe('2026/10/08');
    expect(chartDayLabel('2026-10-08')).toBe('2026/10/08');
    expect(chartMonthLabel(bar)).toBe('2026/10');
  });
  it('has the same global h1 on all five subviews and no change to the warrant h1', () => {
    for (const view of [undefined, 'indices', 'commodities', 'fx', 'jp-bonds'] as const) expect(pageTitleOf({ page: 'world', view })).toBe('市場 · 全球');
    expect(pageTitleOf({ page: 'warrants' })).toBe('權證查詢');
  });
  it('uses neutral directions, clear donor attribution, and distinct Taiwan OTC and Korea colors', () => {
    expect(rateMoveLabel(-5)).toBe('▼ 5 bp');
    expect(rateMoveLabel(25)).toBe('▲ 25 bp');
    expect(rateMoveLabel(0)).toBe('0 bp');
    expect(durationSourceLabel('15.0', 'published', 'TLT')).toBe('參考 TLT 15.0 年');
    expect(durationSourceLabel('16.0', 'model', 'TLT')).toBe('D 16.0 年（模型）');
    expect(indexSeriesHue('^KS11', '#FFAA78')).not.toBe(indexSeriesHue('^TWOII', '#FFAA78'));
  });
  it('does not use report emoji or conflate the bigger trend with the short direction', () => {
    expect(trendPresentation('bear', '♥ 空頭趨勢中的空頭走勢', '空頭')).toEqual({ text: '空頭趨勢中的空頭走勢', direction: '▼' });
    expect(trendPresentation('bull', '💡 多頭趨勢中的空頭走勢', '多頭')).toEqual({ text: '多頭趨勢中的空頭走勢', direction: '▼' });
    expect(trendPresentation('bear', '⚡ 空頭趨勢中的多頭走勢', '空頭').direction).toBe('▲');
    expect(trendPresentation('neutral', undefined, '盤整')).toEqual({ text: '盤整', direction: '●' });
  });
  it('keeps the gauge and history scale aligned and explains expired versus current percentile', () => {
    expect(MARGIN_COLD_RANGE).toEqual([-100, 0]);
    expect(expiredWarningSummary('2026-11-04', 29, true, 4.62)).toBe('上次提醒 11/04 開始，至資料日已過 29 個交易日，提醒期已結束；目前達成率仍偏低（P4.6）');
    expect(expiredWarningSummary(null, null, false, null)).not.toContain('目前達成率');
  });
  it('formats exchange-rate directions and the last completed BTC UTC day as a Taipei close, not a live quote', () => {
    expect(fxDirectionLabel('usdtwd')).toBe('1 美元兌台幣');
    expect(fxDirectionLabel('eurusd')).toBe('1 歐元兌美元');
    expect(fxDirectionLabel('copper')).toBeUndefined();
    expect(formatDateTime(completedCryptoDayAt('2026-12-14'))).toBe('2026/12/15 08:00');
    expect(completedCryptoDayAt('2026-02-29')).toBeNull();
  });
});
