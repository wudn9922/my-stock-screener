import { renderToStaticMarkup } from 'react-dom/server';
import { describe, it, expect } from 'vitest';
import type { VolumeForecast } from '../src/market-data/VolumeEstimator';
import { chartClosingVolume } from '../src/market-data/stockClosingQuote';
import type { BarResult } from '../src/market-data/MarketDataProvider';
import { StockVolumeForecastPanel } from '../src/ui/StockVolumeForecast';
import { SameTimeVolumeChip } from '../src/ui/SameTimeVolumeChip';

const sample: VolumeForecast = {
  status: 'ok', statusReason: '', date:'2026-10-08', timeKey:'10:30', source:'fugle-regular-lots',
  currentCumVolume:486000, estimatedFullDayVolume:1313442, historicalProgressF:1 / 3, refDate:'2026-10-07',
  refFullDayVolume:1080000, isRefDateRolledBack:false, refRollbackReason:null, vsRefRatio:1.21615,
  vsRefChangePct:21.615, rvol20SameTime:1.35, vsRefSameTimeRatio:1.35, validHistoryDays:19,
  activeBarRatio:.999, densityHistoryDays:20, lowDensityWarning:false, delayMinutes:2, infoBadge:null,
};
const chip = (f: Partial<VolumeForecast> = {}) => renderToStaticMarkup(
  <SameTimeVolumeChip symbol="2330.TW" forecast={{...sample, ...f}} ratio={null} indexVolume={null} indexVolumeMissing={false} />,
);
const panel = (f: Partial<VolumeForecast> = {}, symbol = '2330.TW') =>
  renderToStaticMarkup(<StockVolumeForecastPanel symbol={symbol} forecast={{...sample, ...f}} />);

describe('native stock volume readouts', () => {
  describe('index turnover', () => {
    const money = { metric:'turnover', unit:'TWD', source:'fugle-index-turnover', currentCumVolume:182_300_000_000,
      estimatedFullDayVolume:541_960_000_000, refFullDayVolume:458_412_000_000, vsRefRatio:1.1823, vsRefChangePct:18.23 } as const;
    const words = (f: Partial<VolumeForecast> = {}) => chip({ ...money, ...f }).replace(/<[^>]+>/g, '');
    it('states the day in 億, never in 張, shares or 量', () => {
      expect(words()).toContain('估全日 5,420億 · 較昨 +18.2%');
      expect(words({ status:'post_close', currentCumVolume:535_660_000_000, vsRefChangePct:16.85 })).toContain('成交 5,357億 · 較昨 +16.9%');
      expect(words({ isRefDateRolledBack:true })).toContain('較 10/07 +18.2%');
      for (const f of [{}, { status:'post_close' as const }]) expect(words(f)).not.toMatch(/張|股|量/);
    });
    it('keeps the early-session note and the amount so far when no estimate can be made', () => {
      expect(words({ status:'early_noise', timeKey:'09:10' })).toContain('早盤 15 分波動大');
      expect(words({ status:'unavailable', estimatedFullDayVolume:null, vsRefChangePct:null })).toContain('累計 1,823億');
      expect(words({ status:'special_day_skipped' })).toContain('累計 1,823億');
    });
    it('shows nothing without a verified amount, and never on the 價量 page', () => {
      expect(chip({ ...money, currentCumVolume:null, estimatedFullDayVolume:null })).toBe('');
      expect(panel(money,'^TWOII')).toBe('');
    });
  });
  it('puts the predicted change (not either same-time ratio) on the chip and discloses both ratios and the cutoff', () => {
    expect(chip()).toContain('估量較昨 +21.6%');
    expect(chip()).not.toContain('1.35×');
    const text = panel({ vsRefSameTimeRatio: 1.25 });
    for (const s of ['486 張（486,000 股）','1,313.442 張（1,313,442 股）','2026/10/07','33.3%','1.35×（有效 19 日）','1.25×','19 日（最多 20 日）','99.9%（20 日）','沒有成交的時段以 0 計','累計至 10:30（台北）','落後 2 分鐘','富果']) expect(text).toContain(s);
  });
  it('drops rows without a value on the 價量 page and keeps the secondary figures in a fold', () => {
    const text = panel({ vsRefSameTimeRatio: null, refFullDayVolume: null });
    expect(text).not.toContain('基準日同期量比');
    expect(text).not.toContain('基準日正式盤總量');
    expect(text).not.toContain('—');
    const fold = text.indexOf('更多數字');
    expect(text.indexOf('預估全日量')).toBeLessThan(fold);
    expect(text.indexOf('歷史累計進度')).toBeGreaterThan(fold);
  });
  it('labels an actual decline as volume on the chip and in the reference-day detail', () => {
    const closed = { status: 'post_close' as const, vsRefChangePct: -26.3, vsRefRatio: 0.737 };
    expect(chip(closed)).toContain('收盤量較昨 -26.3%');
    expect(panel(closed)).toContain('<dt>收盤量較基準日</dt><dd>-26.3%（0.74×）</dd>');
    expect(panel()).toContain('<dt>估量較基準日</dt><dd>+21.6%（1.22×）</dd>');
  });
  it('distinguishes an actual close, rolled comparison, early noise, and optional information', () => {
    expect(chip({ status:'post_close', refDate:'2026-09-17', isRefDateRolledBack:true })).toContain('收盤量較 09/17 +21.6%');
    expect(panel({status:'post_close', refDate:'2026-09-17', isRefDateRolledBack:true,
      refRollbackReason:'TW_FTSE_REBALANCE'})).toContain('基準日已回溯');
    expect(panel({ status:'post_close' })).not.toContain('預估全日量');
    expect(chip({ status:'early_noise', timeKey:'09:05' })).toContain('早盤 15 分波動大');
    expect(chip({ lowDensityWarning:true })).toContain('量少僅供參考');
    expect(chip({})).not.toContain('量少僅供參考');
    const late = chip({ lowDensityWarning:true, delayMinutes:7, timeKey:'12:40' });
    expect(late).toContain('<small>量少，至 12:40</small>'); // one small line, not two, in the phone header
    expect(late.match(/<small>/g)).toHaveLength(1);
    expect(panel({ status:'early_noise', infoBadge:'FOMC 利率決議' })).toContain('早盤波動大，僅供參考');
    expect(panel({ date:'2026-12-10', source:'yahoo-us-rth', infoBadge:'FOMC 利率決議' }, 'AAPL')).toContain('非回測 SIP');
  });
  it('shows only actual quantity and reason on a special session, regardless of any supplied stale ratio', () => {
    const f = { status:'special_day_skipped' as const, statusReason:'US_HALF_DAY' };
    expect(chip(f)).toContain('特殊日略過估量');
    expect(chip(f)).not.toContain('+21.6%');
    expect(panel(f)).toContain('486,000 股');
    expect(panel(f)).not.toMatch(/預估全日量|估量較基準日|20 日同期量比|1,313,442/);
  });
  it.each(['trading_halted_or_locked', 'insufficient_liquidity'] as const)('suppresses model output for %s but retains supported readings', status => {
    const fields = {status, statusReason:'原因已核對', estimatedFullDayVolume:null, vsRefChangePct:null, vsRefRatio:null};
    expect(chip(fields)).toContain('20日同期 1.35×（有效 19 日）');
    expect(chip({...fields, validHistoryDays:1})).toContain('20日同期 1.35×（有效 1 日）');
    expect(chip({...fields, validHistoryDays:20})).not.toContain('（有效');
    expect(chip({...fields, rvol20SameTime:null})).toContain('累計 486 張');
    expect(panel(fields)).toContain('原因已核對');
    expect(panel(fields)).not.toContain('+21.6%');
  });
  it('uses the stock chip on a known holiday even without a forecast, not on an unknown day', () => {
    const view = (holiday?: boolean) => renderToStaticMarkup(<SameTimeVolumeChip symbol="2330.TW" forecast={null}
      ratio={null} indexVolume={null} indexVolumeMissing={false} holiday={holiday} />);
    expect(view(true)).toContain('今日休市');
    expect(view()).toBe('');
  });
  it('never falls back to daily totals when the stock source is pending or has zero observations', () => {
    const legacy = { status:'ok', ratio:22, currentVolume:22_000, previousVolume:1_000, date:sample.date,
      previousDate:'2026-10-07', cutoff:'', source:'daily', stale:false, comparison:'full-session' } as const;
    expect(renderToStaticMarkup(<SameTimeVolumeChip symbol="2330.TW" forecast={null} ratio={legacy} indexVolume={null} indexVolumeMissing={false} />)).toBe('');
    expect(chip({status:'unavailable', rvol20SameTime:null, currentCumVolume:null})).toContain('收盤量暫不估算');
  });
});

describe('daily volume as a separate post-close readout', () => {
  const date = '2026-12-29', close = Date.parse(date + 'T05:30:00Z') / 1000;
  const bar = { time: Date.parse(date + 'T01:00:00Z') / 1000, open: 100, high: 101, low: 99, close: 100, volume: 16_697_000 };
  const daily: BarResult = { bars: [bar], archive: { status: 'archive', lastDate: date }, asOf: close,
    source: 'fixture archived daily', session: 'regular', delayed: true, adjusted: false };
  const fallback = { ...sample, status: 'unavailable' as const, date, currentCumVolume: null, rvol20SameTime: null };
  const view = (result: BarResult | null, now: number, f: VolumeForecast = fallback, provisional = false) =>
    renderToStaticMarkup(<SameTimeVolumeChip symbol="2330.TW" forecast={f} ratio={null} indexVolume={null}
      indexVolumeMissing={false} dailyClose={chartClosingVolume('2330.TW', result, now, provisional)} />);
  it('accepts a published single daily bar without requiring a previous bar; never converts it into a ratio', () => {
    expect(view(daily, close + 60)).toContain('收盤量 16,697 張');
    expect(view(daily, close + 60)).not.toContain('較昨');
    expect(view(daily, close - 1)).toContain('收盤量暫不估算');
    expect(view(daily, close + 60, { ...sample, status: 'post_close' })).toContain('收盤量較昨 +21.6%');
    expect(view(daily, close + 60, { ...sample, status: 'special_day_skipped' })).toContain('特殊日略過估量');
    expect(view({ ...daily, bars:[{ ...bar, volume: 0 }] }, close + 60)).toContain('收盤量 0 股');
  });
  it('does not call yesterday’s, unknown, provisional or pre-close snapshot volume today’s closing volume', () => {
    const yesterday = { ...bar, time: bar.time - 86400 };
    for (const input of [null, { ...daily, bars:[yesterday] }, { ...daily, missingVolumeAt:[bar.time] },
      { ...daily, archive:undefined, quote:{ symbol:'2330.TW', price:100, asOf:close-60, change:0, changePercent:0 } }]) {
      expect(view(input, close + 60)).toContain('今日量尚未取得');
    }
    expect(view(daily, close + 60, fallback, true)).toContain('今日量尚未取得');
  });
  it('uses compact shares instead of Taiwan lots for a US close', () => {
    expect(renderToStaticMarkup(<SameTimeVolumeChip symbol="NVDA" forecast={fallback} ratio={null} indexVolume={null}
      indexVolumeMissing={false} dailyClose={{ date, shares:285_019_409 }} />)).toContain('收盤量 2.85億 股');
  });
});
