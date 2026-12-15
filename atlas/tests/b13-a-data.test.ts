import { describe, expect, it, vi } from 'vitest';
import { reportIndicatorDate, usableTaiwanIndexQuote } from '../src/pages/taiwanIndexObservation';
import { latestConfirmedWorldIndexPrint, performanceRow, repeatedDailyCandle, worldClosedIndexQuote, worldCloseDayFloor } from '../src/pages/worldPerformance';
import { assetSnapshotDates, currentTaiwanFxReference } from '../src/pages/worldAssetDates';
import { dailyReportPublicationLabel } from '../src/report/dataStatus';
import { japanMonthlyFitNotice } from '../src/report/bondResearch';
import { readFileSync } from 'node:fs';
import { MarketCalendarStore } from '../src/market-data/MarketCalendar';
import { marketReportDateLabel, previousReportDateText } from '../src/ui/PreviousReportDate';
import { copyAccountKey, maskedAccountKey } from '../src/ui/StorageAdminPanel';
import { extendVolumeWithSettledDay, isCompleteResearchDay } from '../src/pages/researchClosingData';
import type { LiveDaily } from '../src/market-data/LiveQuotes';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import type { VolumeResearch, WorldAsset } from '../src/report/research';

const t = (value: string) => Date.parse(value) / 1000;
const today = '2026-12-15';
const close = t(today + 'T13:30:00+08:00');
const snap = (symbol: string, asOf = close): LiveDaily => ({ symbol, bars: [], source: 'fixture', retrievedAt: close + 600,
  quote: { symbol, asOf, price: 36001, change: 11, changePercent: 1, dataState: 'live' } });

describe('Atlas XIII verified observations', () => {
  it('keeps the published indicators on the report date and rejects an older or simulated quote', () => {
    expect(reportIndicatorDate('2026-12-14')).toBe('指標依 12/14 報告');
    expect(reportIndicatorDate(today)).toBe('指標依 12/15 報告');
    expect(reportIndicatorDate(null)).toBe('指標報告日未確認');
    expect(usableTaiwanIndexQuote('^TWII', today, snap('^TWII', close - 86400))).toBeUndefined();
    expect(usableTaiwanIndexQuote('^TWII', '2026-12-14', snap('^TWII'))?.quote?.price).toBe(36001);
    const simulated = snap('^TWOII');
    simulated.quote!.dataState = 'simulated';
    expect(usableTaiwanIndexQuote('^TWOII', today, simulated)).toBeUndefined();
  });

  it('uses exact Taipei final in both views and venue-defined close for Japan, not intraday quote', () => {
    expect(worldClosedIndexQuote('^TWII', '2026-12-14', snap('^TWII'), close + 600)).toEqual({ day: '2026-12-15', last: 36001, r1d: 1, stamp: '收盤 2026-12-15', asOf: close, retrievedAt: close + 600 });
    expect(worldClosedIndexQuote('^TWOII', '2026-12-14', snap('^TWOII', close - 1), close + 200)).toBeNull();
    const end = t(today + 'T15:30:00+09:00');
    const jp = snap('^N225', end);
    jp.retrievedAt = end + 60;
    jp.quote!.indexObservation = { regular: { start: t(today + 'T09:00:00+09:00'), end }, asOf: end };
    expect(worldClosedIndexQuote('^N225', '2026-12-14', jp, end + 60)?.last).toBe(36001);
    jp.quote!.indexObservation.asOf = end - 60;
    expect(worldClosedIndexQuote('^N225', '2026-12-14', jp, end + 60)).toBeNull();
  });

  it('keeps a final quote on the same market day but never lets an older close replace newer daily data', () => {
    const index = { symbol: '^TWII', asOf: '2026-12-12' };
    const perf = performanceRow([{ time: close - 4.5 * 3600, close: 36102 }]);
    for (const archive of [today, undefined]) {
      const floor = worldCloseDayFloor(index, perf, archive);
      expect(floor).toBe(today);
      const older = { ...snap(index.symbol, close - 86400), retrievedAt: close + 610 };
      expect(worldClosedIndexQuote(index.symbol, floor, older, close + 620)).toBeNull();
      const current = snap(index.symbol);
      expect(worldClosedIndexQuote(index.symbol, floor, current, close + 620)?.asOf).toBe(close);
      expect(latestConfirmedWorldIndexPrint(index.symbol, current, older, close + 620)).toBe(current);
      const corrected = { ...current, retrievedAt: close + 615 };
      expect(latestConfirmedWorldIndexPrint(index.symbol, current, corrected, close + 620)).toBe(corrected);
      expect(latestConfirmedWorldIndexPrint(index.symbol, corrected, current, close + 620)).toBe(corrected);
    }
  });

  it('does not call a genuine unchanged close a duplicated candle', () => {
    const previous = { time: 1, open: 100, high: 105, low: 99, close: 102, volume: 0 };
    expect(repeatedDailyCandle(previous, { ...previous, time: 2 })).toBe(true);
    expect(repeatedDailyCandle(previous, { ...previous, time: 2, high: 106 })).toBe(false);
    expect(repeatedDailyCandle({ time: 1, close: 102 }, { time: 2, close: 102 })).toBe(false);
  });

  it('displays a dated USD/TWD print separately from the actual range of completed candle dates', () => {
    const a = { symbol: 'FX-USDTWD', candlePath: 'candles/usdtwd.json', asOf: '2026-12-14', status: 'ok',
      referenceQuote: { price: 31.25, asOf: today, observedAt: today + 'T13:29:00+08:00' } } as WorldAsset;
    expect(currentTaiwanFxReference(a, close * 1000)?.price).toBe(31.25);
    expect(currentTaiwanFxReference(a, (close - 90) * 1000)).toBeUndefined();
    expect(currentTaiwanFxReference(a, (close + 86400) * 1000)).toBeUndefined();
    expect(currentTaiwanFxReference({ ...a, status: 'stale' }, close * 1000)).toBeUndefined();
    expect(assetSnapshotDates([a, { ...a, asOf: '2026-12-12' }, undefined])).toBe('2026-12-12～2026-12-14');
  });

  it('requires a proved complete close, aligned previous session, and valid volume for causal RVOL', () => {
    const s = '2330.TW';
    const quote = { ...snap(s).quote!, price: 115 };
    const old = { time: close - 86400, open: 100, high: 111, low: 98, close: 110, volume: 100 };
    const last = { time: close - 4.5 * 3600, open: 110, high: 118, low: 109, close: 115, volume: 200 };
    const result = { bars: [old, last], quote, asOf: close + 600, source: 'fixture', adjusted: true,
      delayed: false, session: 'regular' } as BarResult;
    expect(isCompleteResearchDay(result, s, today, close)).toBe(true);
    expect(isCompleteResearchDay({ ...result, quote: { ...quote, asOf: close - 20 } }, s, today, close)).toBe(false);
    const feature = { date: '2026-12-14', close: 110, valid: true, volume: 100 };
    const data = { symbol: s, market: 'TW', latest: feature, features: Array.from({ length: 20 }, () => feature) } as VolumeResearch;
    expect(extendVolumeWithSettledDay(data, result, '2026-12-14').latest).toMatchObject({ date: today, priorAvg20: 100, rvol: 2 });
    expect(extendVolumeWithSettledDay(data, { ...result, missingVolumeAt: [last.time] }, '2026-12-14')).toBe(data);
    expect(extendVolumeWithSettledDay(data, result, '2026-12-12')).toBe(data);
  });

  it('accepts a corroborated US regular close for the same causal volume update', () => {
    const symbol = 'AAPL';
    const prior = { time: t('2026-12-14T09:30:00-05:00'), open: 100, high: 110, low: 99, close: 105, volume: 250 };
    const last = { ...prior, time: t(today + 'T09:30:00-05:00'), high: 112, close: 110, volume: 400 };
    const usClose = t(today + 'T16:00:00-05:00');
    const result: BarResult = { source: 'fixture', session: 'regular', delayed: true, adjusted: true, bars: [prior, last], asOf: usClose + 200,
      quote: { symbol, dataState: 'delayed', price: 110, change: 5, changePercent: 4.76, asOf: usClose,
        regularSessionPrint: { price: 110, asOf: usClose } } };
    const feature = { date: '2026-12-14', close: 105, valid: true, volume: 250 };
    const data = { symbol, market: 'US', latest: feature, features: Array.from({ length: 20 }, () => feature) } as VolumeResearch;
    expect(isCompleteResearchDay(result, symbol, today, usClose)).toBe(true);
    expect(extendVolumeWithSettledDay(data, result, feature.date).latest.rvol).toBe(1.6);
  });

  it('labels Taiwan today and the previous US trading day at Taipei late evening', async () => {
    const date = Date.parse('2026-12-15T23:42:00+08:00');
    const fixture = readFileSync(new URL('./fixtures/market-calendar.json', import.meta.url));
    const calendar = new MarketCalendarStore({ url: 'https://fixture.invalid/calendar', fetcher: async () => new Response(new Uint8Array(fixture)) });
    expect(marketReportDateLabel('2026-12-15', 'TW', date, calendar)).toBe('台股 12/15');
    await calendar.ensure(date);
    expect(marketReportDateLabel('2026-12-15', 'TW', date, calendar)).toBe('台股 12/15（今日）');
    expect(marketReportDateLabel('2026-12-14', 'US', date, calendar)).toBe('美股 12/14（上一交易日）');
    expect(marketReportDateLabel('2026-12-14', 'TW', Date.parse('2026-12-16T01:42:00+08:00'), calendar)).toBe('台股 12/14');
  });

  it('does not confuse refreshed workflow, previous market day, or waiting monthly data', () => {
    const job = { conclusion: 'success' as const, startedAt: today + 'T05:39:49Z' };
    const source = { dataDate: '2026-12-14', generatedAt: '2026-12-14T09:31:00Z' };
    expect(dailyReportPublicationLabel(job, source)).toContain('未見新版每日報告');
    expect(dailyReportPublicationLabel(job, { ...source, generatedAt: today + 'T06:00:00Z' })).toBeNull();
    expect(dailyReportPublicationLabel(job, { ...source, generatedAt: today })).toBeNull();
    expect(previousReportDateText('2026-12-14', '2026-12-14')).toBe('報告日 12/14（上一交易日）');
    expect(previousReportDateText('2026-12-14', '2026-12-15')).toBe('報告日 12/14');
    expect(japanMonthlyFitNotice({ asOf: '2026-11-17', reason: 'waiting' })).toContain('尚未公布新的完整月');
    expect(japanMonthlyFitNotice({ asOf: '2026-11-17', reason: 'failed' })).toContain('未通過檢查');
  });

  it('masks the key and copies the original only on an explicit action', async () => {
    const key = 'U' + 'a'.repeat(28) + '1234';
    const writeText = vi.fn(async () => {});
    expect(maskedAccountKey(key)).toBe('••••1234');
    expect(writeText).not.toHaveBeenCalled();
    await copyAccountKey(key, { writeText });
    expect(writeText).toHaveBeenCalledExactlyOnceWith(key);
    await expect(copyAccountKey(key, undefined)).rejects.toThrow('Clipboard unavailable');
  });
});
